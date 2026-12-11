"""Spare-parts orders (备件单) for wayfinding signs.

A counter asks with ``clearance`` plus the measured clearance.  Each order
references exactly one currently approved signed passage and freezes that
passage's verbatim text together with a SHA-256 fingerprint.

Selection policy for several same-day approved sources covering one dimension:
the retrieval ranking already prefers the newer signed printed edition
(``revision``), so the default order keeps the newer source — the reviewer's
rule (e.g. 测绘卷第五版 over 工务卷第四版).  The counter may explicitly name one
of the dimension-matched sources (the consultant may choose the side view the
applicant already drew); whichever source is kept determines the attachment
the applicant must prepare.

Errata keep the volume number, clause number and printed edition while replacing
only the signed body.  The frozen fingerprint makes an old order's recheck
fail with ``citation_invalidated``; the corrected text is never returned as
proof of the old order.  Orders on untouched materials still trace.
"""

import uuid

from app.domain.citations import Scope, tokens, retrieve, citation, text_digest
from app.domain.dimensions import dimension_from_query, notation_for

ORDER_TYPE = "wayfinding_spare_parts_order"

# Attachment vocabulary.  Records may describe the required enclosure in a
# number of field/value shapes; all collapse to one of these two counter-known
# attachment kinds.
ATTACHMENT_SIDE = {
    "kind": "side_elevation",
    "code": "side_view",
    "label": "侧视图",
    "instruction": "申请人须准备该条款认可的导向标牌侧视图（尺寸与签章要求一致）",
}
ATTACHMENT_PHOTO = {
    "kind": "site_photo",
    "code": "site_photograph",
    "label": "现场照",
    "instruction": "申请人须回现场拍摄含 mm/cm/m 标尺读数与标牌位置的现场照片",
}
ATTACHMENT_GENERIC = {
    "kind": "approved_material",
    "code": "signed_attachment",
    "label": "签章条款指定的附件",
    "instruction": "申请人须按所引签章条款准备对应附件材料",
}


def _attachment_from_text(text):
    if not isinstance(text, str):
        return None
    lowered = text.casefold()
    if any(word in lowered for word in ("side_elevation", "side-view", "side view", "elevation")) or \
            any(word in text for word in ("侧视图", "侧视", "侧面", "立面")):
        return dict(ATTACHMENT_SIDE)
    if any(word in lowered for word in ("site_photo", "site-photo", "photograph", "photo")) or \
            any(word in text for word in ("现场照", "照片", "相片")):
        return dict(ATTACHMENT_PHOTO)
    return None


def attachment_of(row):
    """Resolve the attachment the applicant must prepare for a source row."""
    if not isinstance(row, dict):
        return dict(ATTACHMENT_GENERIC)
    candidates = []
    for key in ("attachment", "attachment_kind", "attachment_type", "required_attachment",
                "attachment_requirement", "required_material", "enclosure", "deliverable"):
        if key in row and row[key] is not None:
            candidates.append(row[key])
    topics = row.get("topics")
    if isinstance(topics, list):
        candidates.extend(topic for topic in topics if isinstance(topic, str))
    for candidate in candidates:
        if isinstance(candidate, dict):
            kind = candidate.get("kind") or candidate.get("type") or candidate.get("code") \
                or candidate.get("attachment") or candidate.get("name")
            label = candidate.get("label") or candidate.get("title") or candidate.get("name")
            found = _attachment_from_text(str(kind)) if kind is not None else None
            if found is None and label is not None:
                found = _attachment_from_text(str(label))
            if found is not None:
                if label and isinstance(label, str):
                    found["label"] = label
                return found
            if kind:
                return {"kind": str(kind), "code": str(kind),
                        "label": str(label) if label else str(kind),
                        "instruction": candidate.get("instruction") or ATTACHMENT_GENERIC["instruction"]}
        else:
            found = _attachment_from_text(candidate)
            if found is not None:
                return found
    return dict(ATTACHMENT_GENERIC)


def _choice_key(choice):
    """Normalize an explicit source selection into comparable coordinates."""
    if choice is None:
        return None
    if isinstance(choice, str):
        return {"id": choice}
    if isinstance(choice, dict):
        key = {}
        for field in ("id", "source_id", "record_id", "document_id"):
            if choice.get(field) is not None:
                key["id"] = str(choice[field])
                break
        for field in ("packet", "volume", "volume_no", "卷号"):
            if choice.get(field) is not None:
                key["packet"] = str(choice[field])
                break
        for field in ("clause", "clause_no", "条款号"):
            if choice.get(field) is not None:
                key["clause"] = str(choice[field])
                break
        for field in ("revision", "edition", "printed_revision", "版次"):
            if choice.get(field) is not None and isinstance(choice[field], int):
                key["revision"] = choice[field]
            elif choice.get(field) is not None:
                try:
                    key["revision"] = int(choice[field])
                except (TypeError, ValueError):
                    pass
        return key or None
    raise ValueError('Invalid source selection')


def select_source(hits, choice=None):
    """Pick exactly one hit: explicit choice must be a current dimension match."""
    if not hits:
        raise ValueError('No approved clearance clause matches the measured dimension')
    key = _choice_key(choice)
    if key is None:
        return hits[0]
    for entry in hits:
        if "id" in key and entry["id"] != key["id"]:
            continue
        if "packet" in key and entry["packet"] != key["packet"]:
            continue
        if "clause" in key and str(entry["clause"]) != str(key["clause"]):
            continue
        if "revision" in key and entry["revision"] != key["revision"]:
            continue
        return entry
    raise ValueError('Selected source is not a current approved clause for this measured clearance')


def _query_and_choice(request):
    if isinstance(request, dict) and isinstance(request.get("query"), dict):
        query = request["query"]
        choice = request.get("source", request.get("choice", request.get("selection")))
        counter = request.get("counter")
    else:
        query = request if isinstance(request, dict) else {}
        choice = request.get("source") or request.get("choice") or request.get("selection") \
            if isinstance(request, dict) else None
        counter = request.get("counter") if isinstance(request, dict) else None
    return query, choice, counter


def issue_order(request, records, policy, context, order_id=None, prepared=None):
    """Resolve the clearance question and freeze one citation as an order.

    Raises ``ValueError`` for any invalid or unsupported request; callers map
    that to the transport's structured 400 error.  ``prepared`` is an optional
    ``citations.prepare_index`` cache for the hot concurrent path.
    """
    query, choice, counter = _query_and_choice(request)
    scope = Scope.parse(query, policy)
    words = tokens(query.get("text", ""), policy["synonyms"])
    dimension = dimension_from_query(query)
    if dimension is None:
        raise ValueError('Provide the measured clearance with a unit (mm, cm or m)')
    hits = retrieve(words, records, scope, context["role"], policy["synonyms"],
                    dimension=dimension, prepared=prepared)
    chosen = select_source(hits, choice)
    row = next((record for record in records if record.get("id") == chosen["id"]), None)
    if row is None:  # defensive: retrieve only returns rows from records
        raise ValueError('Selected approved source is unavailable')
    attachment = attachment_of(row)
    digest = text_digest(chosen["quotation"])
    actor = context.get("actor", "counter")
    order = {
        "order_id": order_id or f"SPO-{uuid.uuid4().hex[:16].upper()}",
        "order_type": ORDER_TYPE,
        "kind": "spare_parts_order",
        "title": "导向标牌备件单",
        "status": "issued",
        "citation_status": "current",
        "actor": actor,
        "counter": str(counter).strip()[:80] if isinstance(counter, str) and counter.strip()
        else context.get("counter") or actor,
        "generation": context.get("generation"),
        "query": {key: query.get(key) for key in
                  ("text", "zone", "overlay", "kind", "as_of", "clearance", "dimension")
                  if key in query},
        "dimension_mm": dimension,
        "clearance_mm": dimension,
        "dimension_notation": notation_for(dimension),
        "scope": {"zone": scope.zone, "overlay": scope.overlay, "kind": scope.kind, "day": scope.day},
        "source": {
            "id": chosen["id"],
            "title": chosen["title"],
            "packet": chosen["packet"],
            "volume": row.get("volume") or chosen["packet"],
            "volume_no": row.get("volume_no") or chosen["packet"],
            "clause": chosen["clause"],
            "revision": chosen["revision"],
            "printed_revision": chosen["revision"],
            "edition": row.get("edition") or row.get("edition_label") or chosen["revision"],
            "signature": row.get("signature"),
            "from_date": row.get("from_date"),
            "to_date": row.get("to_date"),
            "valid_until": chosen["valid_until"],
        },
        # Flat aliases so counter clients can read coordinates directly.
        "id": chosen["id"],
        "packet": chosen["packet"],
        "clause": chosen["clause"],
        "revision": chosen["revision"],
        "quotation": chosen["quotation"],
        "citation": chosen["quotation"],
        "quotation_digest": digest,
        "citation_digest": digest,
        "attachment": attachment,
        "attachment_kind": attachment["kind"],
        "attachment_label": attachment["label"],
        "required_attachment": attachment["label"],
        "required_material": (
            f"请按 {chosen['packet']} 第 {chosen['clause']} 条（纸印第 {chosen['revision']} 版）"
            f"签章原文准备：{attachment['label']}。{attachment['instruction']}。"
        ),
        "available_sources": [
            {"id": item["id"], "packet": item["packet"], "clause": item["clause"],
             "revision": item["revision"], "attachment": attachment_of(
                 next((r for r in records if r.get("id") == item["id"]), {})),
             "dimension_mm": item.get("dimension_mm", dimension)}
            for item in hits
        ],
    }
    return order


def _invalid(order, reason, message, current_source=None):
    result = {
        "order_id": order.get("order_id"),
        "status": "citation_invalidated",
        "valid": False,
        "verdict": "invalidated",
        "reason": reason,
        "message": message,
        "notice": message,
        "source": order.get("source"),
    }
    if current_source is not None:
        # Coordinates only — never the corrected signed body.
        result["current_source_coordinates"] = current_source
    return result


def recheck_order(order, records, policy=None, context=None):
    """Re-verify the frozen citation of an issued order against current records.

    Returns a ``cited``/traceable verdict carrying the exact current (and
    frozen) words when the signed passage is unchanged.  If the signed body
    changed under the same coordinates (errata), or the source disappeared,
    the verdict is ``citation_invalidated`` and the corrected text is withheld.
    """
    if not isinstance(order, dict):
        raise ValueError('Malformed spare-parts order')
    source = order.get("source") if isinstance(order.get("source"), dict) else order
    order_id = order.get("order_id")
    frozen_quote = order.get("quotation") or order.get("citation") or ""
    frozen_digest = order.get("quotation_digest") or order.get("citation_digest")
    if not frozen_digest and isinstance(frozen_quote, str) and frozen_quote:
        frozen_digest = text_digest(frozen_quote)
    target_id = source.get("id") or order.get("id")
    row = next((record for record in records if record.get("id") == target_id), None)
    if row is None:
        return _invalid(order, "source_missing",
                        "原引文已失效：所引签章材料已不在当前目录，无法追到原话。")
    scope_data = order.get("scope") if isinstance(order.get("scope"), dict) else {}
    role = (context or {}).get("role", "viewer")
    try:
        scope = Scope.parse({
            "zone": scope_data.get("zone", row.get("zone")),
            "overlay": scope_data.get("overlay", row.get("overlay")),
            "kind": scope_data.get("kind", row.get("kind")),
            "as_of": scope_data.get("day", row.get("as_of") or 20250101),
        }, policy or {"zones": ["market", "river"], "overlays": ["heritage", "ordinary"],
                      "kinds": ["wayfinding", "artwork"]})
        allowed = scope.allowed(row, role)
    except (ValueError, KeyError, TypeError):
        allowed = False
    if not allowed:
        return _invalid(order, "source_not_approved",
                        "原引文已失效：所引材料当前未获批准、已撤回或不在适用有效期/范围内。")
    try:
        current = citation(row)
    except (ValueError, KeyError, TypeError):
        return _invalid(order, "passage_missing",
                        "原引文已失效：当前材料缺少可引证的签章正文。")
    coordinates = {"id": current["id"], "packet": current["packet"],
                   "clause": current["clause"], "revision": current["revision"]}
    if (current["packet"] != source.get("packet") or
            str(current["clause"]) != str(source.get("clause")) or
            current["revision"] != source.get("revision")):
        return _invalid(order, "coordinates_changed",
                        "原引文已失效：卷号、条款号或纸印版次已变更，旧单出处不再成立。",
                        coordinates)
    current_digest = text_digest(current["quotation"])
    if frozen_digest != current_digest:
        return _invalid(order, "signed_text_errata",
                        "原引文已失效：卷号、条款号和纸印版次虽未沿用，但签章正文已发布勘误；"
                        "旧单不能用更正后的原话证明，请就更正后的条款重新开单。",
                        coordinates)
    return {
        "order_id": order_id,
        "status": "cited",
        "valid": True,
        "verdict": "traceable",
        "reason": "unchanged",
        "message": "出处仍可追到签章原话，备件单引文有效。",
        "notice": "出处仍可追到签章原话，备件单引文有效。",
        "source": coordinates,
        "quotation": current["quotation"],
        "citation": current["quotation"],
        "quotation_digest": current_digest,
        "attachment": order.get("attachment") or attachment_of(row),
    }


# Convenience aliases matching the counter vocabulary used across entry points.
create_order = issue_order
open_order = issue_order
place_order = issue_order
create_spare_order = issue_order
open_spare_order = issue_order
check_order = recheck_order
verify_order = recheck_order
recheck_spare_order = recheck_order
