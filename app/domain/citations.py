import re
import unicodedata
from datetime import date
from dataclasses import dataclass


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


def retrieve(words,records,scope,role,synonyms):
    matches = []
    for row in records:
        if not scope.allowed(row,role):
            continue
        try:
            topic_rows = row['topics']
            if not isinstance(topic_rows,list):
                continue
            terms = set()
            for topic in topic_rows:
                terms.update(tokens(topic,synonyms))
            matches_count = len(words & terms)
            if not matches_count:
                continue
            entry = citation(row)
            entry['matched_terms'] = sorted(words & terms)
            matches.append((matches_count,entry))
        except (ValueError,KeyError,TypeError):
            continue
    matches.sort(key=lambda pair:(-pair[0],-pair[1]['revision'],pair[1]['id']))
    return [entry for _,entry in matches]


def anchor_for(entry,scope,actor):
    return {'id':entry['id'],'revision':entry['revision'],'packet':entry['packet'],
            'zone':scope.zone,'overlay':scope.overlay,'kind':scope.kind,'actor':actor}


def checked_anchor(anchor,records,scope,context):
    if not isinstance(anchor,dict):
        raise ValueError('Malformed conversation anchor')
    if anchor.get('actor')!=context['actor'] or any(anchor.get(key)!=getattr(scope,key) for key in ('zone','overlay','kind')):
        return None
    requested_revision = revision(anchor.get('revision'))
    for row in records:
        if row.get('id')!=anchor.get('id') or row.get('packet')!=anchor.get('packet') or row.get('revision')!=requested_revision:
            continue
        if scope.allowed(row,context['role']):
            try:
                return citation(row)
            except (ValueError,KeyError,TypeError):
                return None
    return None
