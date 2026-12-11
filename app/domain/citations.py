import hashlib
import re
import unicodedata
from datetime import date
from dataclasses import dataclass

from app.domain.dimensions import record_dimensions


def text_digest(body):
    """Stable fingerprint of the exact signed passage text."""
    if not isinstance(body, str):
        raise ValueError('Approved passage missing')
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def calendar_day(value):
    if type(value) is not int or not 19000101 <= value <= 21991231:
        raise ValueError('Supply a calendar date as YYYYMMDD')
    date(value//10000,value//100%100,value%100)
    return value


def vocabulary(value,choices):
    if not isinstance(value,str) or value not in choices:
        raise ValueError('Invalid permit scope')
    return value


def tokens(text,synonyms):
    if not isinstance(text,str) or len(text)>400:
        raise ValueError('Question must be short text')
    normalized = unicodedata.normalize('NFKC',text).casefold()
    return {synonyms.get(word,word) for word in re.findall(r'[^\W_]+',normalized)}


def label(value):
    if not isinstance(value,str) or not value.strip() or len(value)>100:
        raise ValueError('Expected source label')
    return value.strip()


def revision(value):
    if type(value) is not int or not 1 <= value <= 100000:
        raise ValueError('Invalid source revision')
    return value


@dataclass(frozen=True)
class Scope:
    zone: str
    overlay: str
    kind: str
    day: int

    @classmethod
    def parse(cls,query,policy):
        return cls(vocabulary(query.get('zone'),policy['zones']),vocabulary(query.get('overlay'),policy['overlays']),
                   vocabulary(query.get('kind'),policy['kinds']),calendar_day(query.get('as_of')))

    def allowed(self,row,role):
        if row.get('state')!='approved' or any(row.get(key)!=getattr(self,key) for key in ('zone','overlay','kind')):
            return False
        try:
            start = calendar_day(row['from_date'])
            stop = calendar_day(row['to_date'])
            roles = row['roles']
            if not isinstance(roles,list) or any(value not in ('viewer','editor','publisher') for value in roles):
                return False
            return start <= self.day < stop and role in roles and bool(row['body'])
        except (ValueError,KeyError,TypeError):
            return False


def citation(row):
    body = row.get('body')
    if not isinstance(body,str) or not body.strip() or len(body)>1800:
        raise ValueError('Approved passage missing')
    return {'id':label(row['id']),'title':label(row['title']),'packet':label(row['packet']),
            'clause':label(row['clause']),'revision':revision(row['revision']),'quotation':body,
            'valid_until':calendar_day(row['to_date'])}


def retrieve(words,records,scope,role,synonyms,dimension=None,prepared=None):
    matches = []
    for row in records:
        if not scope.allowed(row,role):
            continue
        try:
            topic_rows = row['topics']
            if not isinstance(topic_rows,list):
                continue
            cached = prepared.get(row.get('id')) if isinstance(prepared,dict) else None
            if cached is not None:
                declared, terms = cached
            else:
                declared = record_dimensions(row)
                terms = set()
                for topic in topic_rows:
                    terms.update(tokens(topic,synonyms))
            # A measured clearance is an exact canonical-size constraint:
            # 300 mm and 30 cm are the same value, 3 m (3000 mm) is not.
            if dimension is not None and dimension not in declared:
                continue
            matches_count = len(words & terms)
            if not matches_count and dimension is None:
                continue
            entry = citation(row)
            entry['matched_terms'] = sorted(words & terms)
            if dimension is not None:
                entry['dimension_mm'] = dimension
                entry['declared_dimensions_mm'] = sorted(declared)
            matches.append((matches_count,entry))
        except (ValueError,KeyError,TypeError):
            continue
    if dimension is not None:
        # Same physical size may be encoded with different units, so lexical
        # overlap must not decide the winner.  The review policy prefers the
        # newer signed printed edition (e.g. 测绘卷第五版 over 工务卷第四版);
        # lexical relevance and id only break ties.
        matches.sort(key=lambda pair:(-pair[1]['revision'],-pair[0],pair[1]['id']))
    else:
        matches.sort(key=lambda pair:(-pair[0],-pair[1]['revision'],pair[1]['id']))
    return [entry for _,entry in matches]


def prepare_index(records,synonyms):
    """Precompute dimension sets and topic term sets for a cached snapshot."""
    index = {}
    for row in records:
        try:
            topic_rows = row.get('topics')
            terms = set()
            if isinstance(topic_rows,list):
                for topic in topic_rows:
                    terms.update(tokens(topic,synonyms))
            index[row.get('id')] = (record_dimensions(row), terms)
        except (ValueError,KeyError,TypeError):
            index[row.get('id')] = (set(), set())
    return index


def anchor_for(entry,scope,actor):
    return {'id':entry['id'],'revision':entry['revision'],'packet':entry['packet'],
            'clause':entry.get('clause'),'text_digest':text_digest(entry['quotation']),
            'zone':scope.zone,'overlay':scope.overlay,'kind':scope.kind,'actor':actor}


def checked_anchor(anchor,records,scope,context):
    if not isinstance(anchor,dict):
        raise ValueError('Malformed conversation anchor')
    if anchor.get('actor')!=context['actor'] or any(anchor.get(key)!=getattr(scope,key) for key in ('zone','overlay','kind')):
        return None
    requested_revision = revision(anchor.get('revision'))
    requested_digest = anchor.get('text_digest')
    requested_clause = anchor.get('clause')
    for row in records:
        if row.get('id')!=anchor.get('id') or row.get('packet')!=anchor.get('packet') or row.get('revision')!=requested_revision:
            continue
        # Errata keeps the printed clause number, but a renamed clause is still
        # a different coordinate and must not prove the old citation.
        if requested_clause is not None and str(row.get('clause')) != str(requested_clause):
            continue
        if scope.allowed(row,context['role']):
            try:
                entry = citation(row)
            except (ValueError,KeyError,TypeError):
                return None
            # An errata changes only the signed body while volume/clause and
            # the printed edition stay identical.  The frozen fingerprint
            # catches that: the old anchor must not resolve to the new words.
            if isinstance(requested_digest,str) and requested_digest and \
                    requested_digest != text_digest(entry['quotation']):
                return None
            return entry
    return None
