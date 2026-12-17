"""Cross-check deliverables and observed numerical evidence. No repair by guessing."""
import math,re,json
from collections import defaultdict,Counter
from evidence import digest,inside,read,save,walk
from interpretation import report
from contract import schema,check
from checks import identities

token=re.compile(r'(?<![A-Za-z0-9_])[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?%?(?![0-9_])')
aliases={'low':'ci/0','lower':'ci/0','high':'ci/1','upper':'ci/1','adjusted':'p_adjusted',
         'p_adj':'p_adjusted','p_value':'p','p_raw':'p','adj_p':'p_adjusted','effect_size':'estimate'}
bad=[
    r'证明(?:了)?(?:干预|处理|治疗|药物|其)?有效|证实(?:了)?有效|proves? (?:efficacy|effective)',
    r'无(?:任何|组间|统计学)?差异|没有(?:任何)?差异|完全相同|证明等效|no difference|proves? equivalence',
    r'(?:相关|关联).{0,12}(?:导致|引起|决定|证明因果)|(?:直接|必然)?导致|引起了|causes?\b|causal effect',
    r'(?:置信区间|CI).{0,18}(?:个体范围|个体取值|个体分布|个体落在|individual values)',
    r'(?:未校正|原始|raw).{0,12}(?:显著|有效|significant)'
]
def language(s):
    for clause in re.split(r'[。！；;\n]',s):
        for pat in bad:
            for m in re.finditer(pat,clause,re.I):
                pre=clause[max(0,m.start()-18):m.start()]
                if re.search(r'(?:不能|不可|不应|并非|不代表|不足以|无法|不意味|未能|不等于|不能说|不表示|非因果|does not|not|cannot|≠).{0,10}$',pre,re.I):continue
                return 'revise unsupported inference '+m.group()
    return None

def eq(v,x):
    return math.isclose(float(v),float(x),rel_tol=2e-6,abs_tol=0)

def match(v,k,src):
    if not eq(v,src[1]):return False
    path=src[0]
    if k=='p_adjusted' and path.endswith('/unadjusted/p'):return True
    return path.endswith('/'+k) if k in ('n','p','p_adjusted','low','high','statistic','mean','estimate','sd','ci/0','ci/1','se','median','hedges_g','df') else True

def audit(args):
    out=args.output
    errors,notes,links=[],[],{}
    def file(p):
        try:
            q=inside(out,p)
            if not q.is_file() or not q.stat().st_size:raise ValueError('missing or empty')
            if q.suffix.lower()=='.png':
                from figures import validate_png
                validate_png(q)
            return q
        except Exception as e:errors.append(f'{p}: regenerate file ({e})')
    try:
        case=read(args.case)
        result=read(out/'result.json')
        calc=read(out/'calculation.json')
        c=schema(case.get('output_contract'))
        errors+=check(result,c)
        manual=any(set(k.split('/')) & {'manual','$ref','if','dependentRequired','not','patternProperties','contains','prefixItems'} for k,_ in walk(c))
        if manual:notes.append('Manual contract review required for unsupported schema features')
        if not result and not (result==[] and c.get('type')=='array'):errors.append('empty result')
        if isinstance(result,dict) and case.get('case_id') is not None and 'case_id' not in result:errors.append('include case_id')
        if case.get('case_id') not in (None,calc['case_id']) or (isinstance(result,dict) and result.get('case_id',calc['case_id'])!=calc['case_id']):
            errors.append('case_id mismatch')
        if isinstance(result,dict) and str(result.get('status','')).upper()=='SUCCESS' and calc['status']!='SUCCESS':errors.append('disclose partial execution')
        manifest=read(out/'manifest.json')
        for p in ['calculation.json','raw.csv','clean.csv','changes.csv','plan.json','execution.jsonl','evidence_registry.json','reproduce.py','environment.json']:
            if p not in manifest:errors.append(p+' absent from manifest, rerun')
        for p,h in manifest.items():
            q=file(p)
            if q and digest(q)!=h:errors.append(p+' changed: rerun from snapshot')
        for item in calc['figures']:
            if item['path'] not in manifest or not item['unit'] or not item['n']:errors.append('chart evidence incomplete '+item['path'])
        errors+=identities(calc,out)
        fields=dict(walk(calc))
        reg=read(out/'evidence_registry.json')
        if reg!={k:x for k,x in fields.items() if type(x) in (float,int)}:errors.append('rebuild evidence registry')
        pool={k:x for k,x in reg.items() if not re.search(r'/(?:rows|excluded_rows|excluded_ids|residuals|fitted|cooks_D|flagged|pixels|seed|table|cooks_rows)(/|$)',k)}
        pool['/confidence']=1-calc['alpha']
        index=defaultdict(list)
        for k,v in pool.items():index[float(v)].append((k,v))
        bindings=read(out/'bindings.json') if (out/'bindings.json').exists() else {}
        def trace(path,v,key='',prefix=None):
            if path in bindings:
                k=bindings[path]
                opts=[(k,reg[k])] if k in reg else []
            else:opts=index[float(v)] or pool.items()
            possible=[p for p in opts if match(v,key,p) and (not prefix or p[0].startswith(prefix))]
            if not possible:
                errors.append(f'{path} = {v}: restore {key} from calculation.json or bind exact pointer')
                return []
            links[path]=possible[0][0]
            return [p[0] for p in possible]
        tests={t['claim']:(f'/analyses/{i}/tests/{j}/',t) for i,r in enumerate(calc['analyses']) for j,t in enumerate(r['tests'])}
        def prose(path,s):
            issue=language(s)
            if issue:errors.append(path+' '+issue)
            for link in re.findall(r'\]\(([^)]+)\)',s):
                if not link.startswith(('https://','http://','#')):file(link.split('#')[0])
            s=re.sub(r'`?[\w./-]+\.(?:csv|jsonl?|png|md|py|sql|txt|db|sqlite)`?','',s)
            claims=[v for k,v in tests.items() if k in s]
            prefix=claims[0][0] if len(claims)==1 else None
            if prefix and claims[0][1]['reject'] is not True and re.search(r'(?<!不)(?<!未)(?:显著|达到阈值|significant\b)',s,re.I):
                errors.append(path+' conclusion inconsistent with adjusted p')
            for i,m in enumerate(token.finditer(s)):
                raw=m[0].replace('−','-')
                val=float(raw.rstrip('%'))/(100 if raw.endswith('%') else 1)
                pre=s[:m.start()].lower()
                key=''
                if re.search(r'(?:调整后|校正后|adj(?:usted)?[ _-]?|校正)[ ]*p\s*[=:：]?\s*$',pre):key='p_adjusted'
                elif re.search(r'\bp\s*[=:：]?\s*$',pre):key='p'
                elif re.search(r'\bn\s*[=:：]?\s*$',pre):key='n'
                if val==calc['alpha'] and re.search(r'(?:α|alpha|[><≤≥])\s*=?\s*$',pre):key='alpha'
                trace(f'{path}#{i}',val,key,prefix if key.startswith('p') else None)
        siblings=defaultdict(list)
        labels={z for z in fields.values() if isinstance(z,str) and len(z)<100}
        json_leaves=list(walk(result))
        for p,v in json_leaves:
            name=p.split('/')[-1]
            key=aliases.get(name.lower(),name.lower())
            if type(v) in (int,float):
                if name=='case_id' and v==calc['case_id']:links[p]='/case_id';continue
                hits=trace(p,v,key)
                if p=='/n' and p not in bindings and not any(re.fullmatch('/analyses/[0-9]+/n',x) for x in hits):
                    errors.append('/n: use endpoint count or bind the required denominator')
                if key in ('estimate','ci/0','ci/1','p','p_adjusted','statistic') and hits:
                    siblings[p.rsplit('/',1)[0]].append((p,{x.split('/ci/')[0] if '/ci/' in x else x.rsplit('/',1)[0] for x in hits}))
            elif isinstance(v,str):
                if re.fullmatch(r'[^ \n]+\.(?:csv|tsv|png|py|md|sql|json|jsonl|db|sqlite|txt)',v,re.I):file(v)
                elif name not in ('case_id','id','term','group','unit','field','column','direction','claim','method','source_id','sha256','version','label') and v not in labels:
                    prose(p,v)
                elif language(v):errors.append(p+' '+language(v))
        for parent,items in siblings.items():
            if len(items)<2:continue
            common=set.intersection(*(s for p,s in items))
            if not common:errors.append(parent+' combines different estimates/p/CI, match one claim')
            else:
                base=sorted(common)[0]
                for p,_ in items:
                    metric=p.rsplit('/',1)[1].lower()
                    leaf=aliases.get(metric,metric)
                    links[p]=base+'/'+('p' if base.endswith('/unadjusted') and leaf=='p_adjusted' else leaf)
        md=(out/'report.md').read_text(encoding='utf-8-sig')
        if 'Data Traps & Guardrails Summary' not in md:errors.append('restore guardrails summary in report.md')
        exact=Counter(report(calc).splitlines())
        canonical=report(calc).splitlines()
        for lineno,s in enumerate(md.splitlines(),1):
            if not s.strip():continue
            if exact[s]:
                exact[s]-=1
                links[f'report:{lineno}']='calculation.json via code/interpretation.py line '+str(canonical.index(s)+1)
            else:
                if any(s.startswith('- '+claim+' · ') for claim in tests):
                    errors.append(f'report:{lineno} altered generated test line, restore from calculation and append interpretation separately')
                prose(f'report:{lineno}',s)
        for claim,(pre,t) in tests.items():
            if not any(s.startswith('- '+claim+' · ') and 'statistic' in s and str(format(t['p_adjusted'],'.7g')) in s for s in md.splitlines()):
                errors.append('restore generated primary line for '+claim)
        if args.strict and manual:errors.append('supply a supported typed contract projection and manually verify original')
        if args.strict and not calc['figures'] and read(out/'plan.json').get('plots',True) and any(r.get('n') for r in calc['analyses']):
            errors.append('all figures missing, inspect plot warnings')
    except Exception as e:errors.append('restore inputs and inspect '+type(e).__name__+': '+str(e))
    save(out/'audit_report.json',dict(passed=not errors,errors=errors,notes=notes,links=links))
    print('PASS' if not errors else 'FAIL',len(links),'references',*errors[:10],sep='\n')
    return 2 if errors else 0
