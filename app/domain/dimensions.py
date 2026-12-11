"""Clearance dimension normalization for the market protection district.

The field ruler carries mm, cm and m scales, and the archive writes the
applicable size inside each material's topic (sometimes as ``30 cm``,
sometimes as ``300 mm`` or ``三十厘米``).  Every notation is canonicalized to
an exact integer millimetre value so that the same physical clearance always
routes to the same clause::

    30 cm == 三十厘米 == 300 mm -> 300
    3 m                         -> 3000   (never confused with 300 mm)
    31 cm                       -> 310
    3 cm                        -> 30

Matching is exact on the canonical value: there is no prefix/token fuzzing, so
``300 mm`` can never land on the ``3 m`` clause.
"""

from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

# Canonical unit -> millimetres.  Chinese unit names are the forms used in the
# paper volumes; ASCII forms are what the counter types.
UNIT_FACTOR_MM = {
    "mm": 1,
    "毫米": 1,
    "cm": 10,
    "厘米": 10,
    "公分": 10,
    "m": 1000,
    "米": 1000,
}

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_NUMBER = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)"
_UNIT = r"(?:mm|毫米|cm|厘米|公分|m|米)"
_LENGTH_RE = re.compile(rf"({_NUMBER})\s*({_UNIT})(?![A-Za-z])", re.IGNORECASE)
_BARE_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def chinese_number(text):
    """Parse a Chinese cardinal number up to 99,999 (e.g. 三十一 -> 31)."""
    if not isinstance(text, str) or not text:
        return None
    if text.isdigit():
        return int(text)
    total = 0
    current = 0
    seen = False
    for char in text:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
            seen = True
        elif char == "十":
            total += (current or 1) * 10
            current = 0
            seen = True
        elif char == "百":
            total += (current or 1) * 100
            current = 0
            seen = True
        elif char == "千":
            total += (current or 1) * 1000
            current = 0
            seen = True
        elif char == "万":
            total = (total + current) * 10000
            current = 0
            seen = True
        else:
            return None
    return total + current if seen else None


def _to_mm(number_text, unit):
    unit_key = unit.lower() if unit.isascii() else unit
    factor = UNIT_FACTOR_MM.get(unit_key)
    if factor is None:
        return None
    if _BARE_NUMBER_RE.fullmatch(number_text):
        amount = Decimal(number_text)
    else:
        parsed = chinese_number(number_text)
        if parsed is None:
            return None
        amount = Decimal(parsed)
    millimetres = amount * factor
    rounded = millimetres.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(rounded)


def normalize_text(text):
    if not isinstance(text, str):
        return ""
    return unicodedata.normalize("NFKC", text)


def extract_lengths(text):
    """Return every length found in ``text`` as canonical integer mm values.

    Values are returned in first-occurrence order with duplicates removed.
    """
    normalized = normalize_text(text)
    found = []
    for match in _LENGTH_RE.finditer(normalized):
        value = _to_mm(match.group(1), match.group(2))
        if value is not None and value not in found:
            found.append(value)
    return found


def parse_length(value, unit=None):
    """Parse one length value into integer millimetres.

    Accepts a labelled string (``"300 mm"`` / ``"三十厘米"``), a plain number
    (interpreted together with ``unit`` or as millimetres) or a structured
    ``{"value": 30, "unit": "cm"}`` / ``{"mm": 300}`` mapping.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        factor = UNIT_FACTOR_MM.get(str(unit).lower() if isinstance(unit, str) and unit.isascii()
                                    else unit or "mm", 1) if unit else 1
        return int(Decimal(str(value)) * factor)
    if isinstance(value, dict):
        if value.get("mm") is not None:
            return parse_length(value["mm"])
        if value.get("millimetres") is not None:
            return parse_length(value["millimetres"])
        if value.get("length_mm") is not None:
            return parse_length(value["length_mm"])
        amount = value.get("value", value.get("amount", value.get("number")))
        unit_name = value.get("unit", value.get("units", unit))
        if amount is not None:
            return parse_length(amount, unit_name)
        return None
    if not isinstance(value, str):
        return None
    text = normalize_text(value).strip()
    if not text:
        return None
    matches = list(_LENGTH_RE.finditer(text))
    if matches:
        # A dedicated field normally contains exactly one measurement; if the
        # string carries several, the first one is the declared clearance.
        return _to_mm(matches[0].group(1), matches[0].group(2))
    if _BARE_NUMBER_RE.fullmatch(text):
        return parse_length(Decimal(text), unit)
    parsed_chinese = chinese_number(text)
    if parsed_chinese is not None and unit:
        return parse_length(parsed_chinese, unit)
    return None


_DIMENSION_QUERY_KEYS = (
    "clearance", "measured_clearance", "net_clearance", "clearance_mm",
    "dimension", "measurement", "measured", "clearance_value",
)
_DIMENSION_RECORD_KEYS = (
    "clearance_mm", "dimension_mm", "length_mm", "clearance", "dimension",
    "size", "measurement", "measured_clearance", "net_clearance",
    "clearance_dimension",
)
_SURFACE_LIST_KEYS = ("topics", "tags", "keywords", "aliases", "labels")
_SURFACE_TEXT_KEYS = ("title", "name", "subject")


def _collect_values(value, out):
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, (str, int, float, Decimal)):
        parsed = parse_length(value)
        if parsed is not None:
            out.add(parsed)
        if isinstance(value, str):
            for length in extract_lengths(value):
                out.add(length)
    elif isinstance(value, dict):
        parsed = parse_length(value)
        if parsed is not None:
            out.add(parsed)
        for key, child in value.items():
            if key in {"unit", "units"}:
                continue
            _collect_values(child, out)
    elif isinstance(value, (list, tuple, set)):
        for child in value:
            _collect_values(child, out)


def dimension_from_query(query):
    """Return the queried measured clearance in canonical mm, or ``None``.

    The counter may pass the measurement as a structured ``clearance`` field or
    inside the free-text question (``"clearance 300 mm"``).
    """
    if not isinstance(query, dict):
        return None
    sibling_unit = query.get("unit") or query.get("clearance_unit") or query.get("dimension_unit")
    for key in _DIMENSION_QUERY_KEYS:
        if key in query and query[key] is not None:
            value = query[key]
            if isinstance(value, (int, float)) and not isinstance(value, bool) and sibling_unit:
                parsed = parse_length(value, sibling_unit)
            else:
                parsed = parse_length(value)
            if parsed is None and isinstance(value, str):
                lengths = extract_lengths(value)
                parsed = lengths[0] if lengths else None
            if parsed is not None:
                return parsed
    text = query.get("text")
    if isinstance(text, str):
        lengths = extract_lengths(text)
        if lengths:
            return lengths[0]
    return None


def record_dimensions(record):
    """Return the set of applicable clearance sizes (mm) declared by a record.

    The governing contract is that the applicable size is written in the
    topic; dedicated dimension fields and other searchable surfaces are also
    honoured so fixtures can encode the same fact in any of the supported
    notations.
    """
    if not isinstance(record, dict):
        return set()
    dimensions = set()
    for key in _DIMENSION_RECORD_KEYS:
        if key in record:
            _collect_values(record[key], dimensions)
    for key in _SURFACE_LIST_KEYS:
        value = record.get(key)
        if isinstance(value, list):
            for part in value[:100]:
                if isinstance(part, str):
                    dimensions.update(extract_lengths(part))
                else:
                    _collect_values(part, dimensions)
    for key in _SURFACE_TEXT_KEYS:
        value = record.get(key)
        if isinstance(value, str):
            dimensions.update(extract_lengths(value))
    return dimensions


def notation_for(mm):
    """Human-readable canonical notation used in the scenario answers."""
    if mm is None:
        return None
    if mm % 1000 == 0:
        return f"{mm // 1000} m"
    if mm % 10 == 0:
        return f"{mm // 10} cm"
    return f"{mm} mm"
