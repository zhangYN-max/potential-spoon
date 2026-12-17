"""Check the raw case contract as well as independently transcribed prose rules."""
import re
from common import need,inside,read

def walk(x,at=''):
    yield at,x
    if isinstance(x,(dict,list)):
        for k,v in (x.items() if isinstance(x,dict) else enumerate(x)):
            yield from walk(v,(at+'.'+str(k)).lstrip('.'))

def bind(result,case):
    need(isinstance(result,dict) and 'case_id' in case,'expected a JSON object and input case_id')
    if 'case_id' in result:
        need(type(result['case_id']) is type(case['case_id']) and result['case_id']==case['case_id'],
             'case_id mismatch: do not overwrite a different case')
    return {'case_id':case['case_id'],**result}

def check(root,case,facts,result=None):
    if result is None:
        result=read(root/'result.json')
    need(isinstance(result,dict) and 'case_id' in result and
         type(result.get('case_id')) is type(case['case_id']) is type(facts['case_id']) and
         result['case_id']==case['case_id']==facts['case_id'],'case_id mismatch')
    items=dict(walk(result))
    raw=case.get('output_contract')
    contract=raw if isinstance(raw,dict) else {}
    warnings=[]
    kinds={'string':str,'object':dict,'array':list,'boolean':bool,'number':(int,float),
           'integer':int,'null':type(None),'list':list,'dict':dict}
    def field(k,kind=None):
        need(k in items,"missing field "+str(k))
        if isinstance(kind,dict):
            kind=kind.get('type')
        if kind in ('file','path'):
            need(isinstance(items[k],str) and inside(root,items[k]).is_file(),f"broken path {k}")
        elif isinstance(kind,str) and kind in kinds:
            v=items[k]
            need(isinstance(v,kinds[kind]) and not(kind in ('integer','number') and type(v) is bool),
                 f"{k} expected {kind}")
        elif kind:
            warnings.append(f"review field {k}: {kind}")
    for req in [contract.get('required_fields'),contract.get('required'),facts.get('required')]:
        if isinstance(req,dict):
            for k,v in req.items():
                field(k,v.get("type") if isinstance(v,dict) else v)
        elif isinstance(req,list):
            for v in req:
                if isinstance(v,str):
                    field(v)
                elif isinstance(v,dict) and ('name' in v or 'key' in v):
                    field(v.get('name',v.get('key')),v.get('type'))
                else:
                    warnings.append('review required field '+str(v))
        elif req is not None:
            warnings.append('review nonstandard required fields')
    for name in ('required_files','required_paths'):
        for val in contract.get(name,[]) or []:
            path=val.get('path',val.get('name')) if isinstance(val,dict) else val
            if isinstance(path,str) and re.fullmatch(r'[^{}*?<>|]+\.\w+',path):
                need(inside(root,path).is_file(),'missing '+path)
            else:
                warnings.append('review path '+str(val))
    for k,v in items.items():
        if k!='case_id' and isinstance(v,str) and re.fullmatch(r'[^\n]+\.(?:svg|png|jpeg|jpg|pdf|json|csv|txt)',v,re.I):
            if k not in facts.get('nonpaths',[]):
                need(inside(root,v).is_file(),'broken output path '+k+'='+v)
    used=False
    for s in [contract,contract.get('result_schema'),contract.get('schema'),contract.get('result.json')]:
        if not isinstance(s,dict) or not any(x in s for x in ('properties','$schema','allOf','anyOf','oneOf','type','not','$ref','if','const','additionalProperties')):
            continue
        if any(key.endswith(('$ref','$dynamicRef','$recursiveRef')) and not str(value).startswith('#')
               for key,value in walk(s)):
            warnings.append('unavailable: external schema reference')
            continue
        try:
            from jsonschema.validators import validator_for
            cls=validator_for(s)
            cls.check_schema(s)
            errs=list(cls(s).iter_errors(result))
            used=True
        except ImportError:
            warnings.append('unavailable: jsonschema')
        except Exception as exc:
            warnings.append('schema not resolved: '+str(exc)[:150])
        else:
            need(not errs,'schema '+', '.join(e.json_path+' '+e.message[:120] for e in errs[:6]))
    if not used:
        warnings.append('Only explicit fields/paths tested. Read remaining contract and prose.')
    return warnings
