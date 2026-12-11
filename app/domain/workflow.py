from .citations import label, revision, citation, calendar_day, tokens


def apply(command,payload,records,policy,context):
    target=next((row for row in records if row['id']==payload.get('id')),None)
    if target is None:
        raise ValueError('Unknown permit source')
    expected=revision(payload.get('revision'))
    if expected!=target['revision']:
        raise ValueError('Permit revision changed')
    if command=='revoke_packet':
        if target['state']!='approved':
            raise ValueError('Approved source required')
        reason=label(payload.get('reason'))
        updated={**target,'state':'revoked','reason':reason,'revision':expected+1}
    elif command=='approve_revision':
        signature=label(payload.get('signature'))
        start=calendar_day(payload.get('from_date'))
        stop=calendar_day(payload.get('to_date'))
        if start>=stop:
            raise ValueError('Invalid permission date interval')
        topics=payload.get('topics')
        if not isinstance(topics,list) or not topics or len(topics)>40 or not all(tokens(topic,policy['synonyms']) for topic in topics):
            raise ValueError('Approved topics required')
        roles=payload.get('roles')
        if not isinstance(roles,list) or not roles or len(set(roles))!=len(roles) or any(role not in ('viewer','editor','publisher') for role in roles):
            raise ValueError('Invalid reader roles')
        updated={**target,'state':'approved','revision':expected+1,'signature':signature,'from_date':start,
                 'to_date':stop,'topics':topics,'body':payload.get('body'),'roles':roles}
        citation(updated)
    else:
        raise ValueError('Unknown permit packet operation')
    return {'changes':[updated],'response':{'id':updated['id'],'revision':updated['revision'],'state':updated['state']}}
