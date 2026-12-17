"""Small explicit schema subset. No network, no implicit insertion of answers."""
import re
from evidence import read

def schema(c):
    if isinstance(c,str):
        import json
        try:return schema(json.loads(c)) if c.lstrip().startswith(('{','[')) else {'manual':c}
        except ValueError:return {'manual':c}
    if isinstance(c,list):
        props,required={},[]
        for f in c:
            if isinstance(f,str): f={'name':f}
            if not isinstance(f,dict):continue
            k=f.get('name') or f.get('key') or f.get('field')
            if not k:continue
            if f.get('required',True):required.append(k)
            props[k]={a:b for a,b in f.items() if a!='required'}
        return dict(type='object',properties=props,required=required)
    if not isinstance(c,dict):return {'manual':'no contract'}
    if 'properties' in c or '$ref' in c:return c
    if 'fields' in c or 'required_fields' in c:
        sub=schema(c.get('fields',c.get('required_fields')))
        if isinstance(c.get('required'),list):sub['required']=c['required']
        return sub
    if c.get('type') in ('array','object','boolean','string','integer','number','null') or any(k in c for k in ('oneOf','allOf','anyOf')):return c
    if isinstance(c.get('required'),list):return schema(c['required'])
    props={}
    required=[]
    for k,v in c.items():
        if isinstance(v,str):v={'type':v} if v in ('string','integer','number','array','object','boolean') else {'description':v}
        if not isinstance(v,dict):v={'description':str(v)}
        if v.get('required',True) is not False:required.append(k)
        if isinstance(v.get('required'),bool):v={a:b for a,b in v.items() if a!='required'}
        props[k]=v
    return dict(type='object',properties=props,required=required)

def outline(s,path='$',required=True):
    yield dict(path=path,type=s.get('type','manual'),required=required,
               constraints={k:v for k,v in s.items() if k not in ['properties','items','required']},status='PENDING')
    for k,t in s.get('properties',{}).items():
        yield from outline(t,path+'.'+k,k in s.get('required',[]))
    if isinstance(s.get('items'),dict):yield from outline(s['items'],path+'[]',False)

def check(x,s,path='$'):
    errors=[]
    if not isinstance(s,dict):return [] if s is True else [path+' prohibited']
    for key in ('oneOf','anyOf','allOf'):
        if key in s:
            n=sum(not check(x,o,path) for o in s[key])
            if (key=='oneOf' and n!=1) or not n or (key=='allOf' and n!=len(s[key])):errors.append(path+' violates '+key)
    if 'enum' in s and x not in s['enum']:errors.append(path+' use '+str(s['enum']))
    if 'const' in s and x!=s['const']:errors.append(path+' incorrect const')
    allowed=s.get('type')
    types={'array':list,'object':dict,'boolean':bool,'integer':int,'number':(int,float),'string':str,'null':type(None)}
    allowed=[allowed] if isinstance(allowed,str) else allowed
    if allowed and not any(k in types and isinstance(x,types[k]) and not (type(x)==bool and k in ['integer','number']) for k in allowed):
        return errors+[path+' expected '+str(allowed)]
    if isinstance(x,dict):
        props=s.get('properties',{})
        for k in s.get('required',[]):
            if k not in x:errors.append(path+'.'+k+' missing: supply from evidence')
        for k,v in x.items():
            errors+=check(v,props.get(k,s.get('additionalProperties',True)),path+'.'+k)
    if isinstance(x,list):
        if len(x)<s.get('minItems',0) or len(x)>s.get('maxItems',float('inf')):errors.append(path+' item count')
        for i,v in enumerate(x):errors+=check(v,s.get('items',True),f'{path}[{i}]')
    if isinstance(x,str):
        if len(x)<s.get('minLength',0) or not re.search(s.get('pattern',''),x):errors.append(path+' invalid text')
    if type(x) in (float,int) and not s.get('minimum',-float('inf'))<=x<=s.get('maximum',float('inf')):errors.append(path+' range')
    return errors
