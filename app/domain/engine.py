from .citations import Scope, tokens, retrieve, checked_anchor, anchor_for
from .dimensions import dimension_from_query


INVALID_NOTICE = ('原引文已失效：该出处的签章正文已被勘误、换版或撤回，'
                  '不能用更正后的原话证明此前开出的单；请按当前有效条款重新提问或开单。')


def evaluate(query,records,policy,context):
    scope=Scope.parse(query,policy)
    words=tokens(query.get('text',''),policy['synonyms'])
    dimension=dimension_from_query(query)
    if 'previous' in query:
        prior=checked_anchor(query['previous'],records,scope,context)
        if prior is None:
            return {'items':[],'status':'citation_invalidated','answer':'Previous citation is no longer usable. Ask a new question.',
                    'notice':INVALID_NOTICE}
        # Follow-up remains tied to the cited packet; it cannot find restricted material through a prior reference.
        linked=[row for row in records if row.get('packet') == prior['packet']]
        hits=retrieve(words,linked,scope,context['role'],policy['synonyms'],dimension=dimension)
        if not words or words <= {'detail','source','clause','repeat','more'}:
            hits=[prior]
    else:
        hits=retrieve(words,records,scope,context['role'],policy['synonyms'],dimension=dimension)
    max_hits=policy['max_hits']
    if type(max_hits) is not int or not 1<=max_hits<=15:
        raise ValueError('Invalid answer citation limit')
    matches=hits[:max_hits]
    if not matches:
        return {'items':[],'status':'no_approved_support','answer':'No approved passage supports this question.'}
    result={'items':matches,'status':'cited','answer':'\n'.join(f"[{row['packet']} §{row['clause']} r{row['revision']}] {row['quotation']}" for row in matches),
            'anchor':anchor_for(matches[0],scope,context['actor'])}
    if dimension is not None:
        result['dimension_mm']=dimension
    return result
