"""Preserve lexical cells and row locators. No database writes or implicit unit inference."""
import csv,io,re,json,math
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
from evidence import risk

class Stop(Exception):
    def __init__(self,msg,status='NEEDS_CONFIRMATION'):
        super().__init__(msg)
        self.status=status

sentinels={'-999','9999','na','n/a','nan','.','<lod','null','nd','n.d.','-9999'}
pattern=re.compile(r'([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)\s*([^\d\s].*)?')

def parts(s):
    m=pattern.fullmatch(s.strip())
    if not m:return None,''
    return float(m[1].replace(',','')),(m[2] or '').strip()

def decode(raw,encoding=None):
    if encoding:return raw.decode(encoding),encoding
    for e in (['utf-16'] if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else ['utf-8-sig','gb18030','cp1252']):
        try:return raw.decode(e),e
        except UnicodeError:pass
    raise Stop('Specify a verified encoding')

def read_table(path,spec):
    if spec.get('table') or spec.get('query') or path.suffix.lower() in ('.db','.sqlite','.sqlite3'):
        from database import fetch
        f,sql=fetch(path,spec)
        return f,dict(sql=sql)
    if path.suffix.lower()=='.xlsx':
        from sheet import matrix
        rows,info=matrix(path,spec.get('sheet'))
        frame,meta=make_frame(rows,spec)
        return frame,dict(info,**meta)
    text,enc=decode(path.read_bytes(),spec.get('encoding'))
    if path.suffix.lower() in ('.json','.jsonl'):
        raw=[json.loads(x) for x in text.splitlines() if x.strip()] if path.suffix.lower()=='.jsonl' else json.loads(text)
        if not isinstance(raw,list) or not raw or not isinstance(raw[0],dict):raise Stop('expected record array')
        return pd.DataFrame(raw,dtype=object),dict(encoding=enc)
    sep=spec.get('sep')
    if not sep:
        try:sep=csv.Sniffer().sniff(text[:32768],delimiters=',\t;|').delimiter
        except csv.Error:sep=max(',\t;|',key=lambda c:text.splitlines()[0].count(c))
    rows=list(csv.reader(io.StringIO(text),delimiter=sep,strict=True))
    frame,meta=make_frame(rows,spec)
    return frame,dict(meta,encoding=enc,sep=sep)

def make_frame(rows,spec):
    if not rows or not rows[0]:raise Stop('Empty table','INSUFFICIENT_DATA')
    if any(len(r)!=len(rows[0]) for r in rows):raise Stop('Ragged records: confirm delimiter and blank lines')
    n=len(rows[0])
    first=rows[0]
    numeric=lambda x:parts(x)[0] is not None
    header=spec.get('header')
    inferred=header is None
    if inferred:
        # Only strip a text header when following rows provide type evidence.
        header=not any(numeric(x) for x in first) and any(
            sum(numeric(row[j]) for row in rows[1:21])>=max(1,min(len(rows)-1,20)*.6)
            for j in range(n))
    names=spec.get('names') or (first if header else ['col_'+str(i+1) for i in range(n)])
    if len(names)!=n or len(set(names))!=n or not all(k.strip() for k in names):raise Stop('Check header and unique names')
    df=pd.DataFrame(rows[int(header):],columns=names)
    return df,dict(header=header,inferred=inferred,first_record=first)

def profile(df):
    result={}
    for k in df:
        v=df[k].dropna().astype(str).str.strip()
        tokens=Counter(s for s in v if s.lower() in sentinels or s.startswith('<'))
        ok=[s for s in v if s and s not in tokens]
        parsed=[parts(s) for s in ok]
        suf=sorted({u for val,u in parsed if val is not None and u})
        nums=[val for val,u in parsed if val is not None]
        coded=bool(nums) and len(set(nums))<=12 and all(v.is_integer() for v in nums)
        kind='numeric' if ok and len(nums)==len(ok) and not coded else 'review'
        result[k]=dict(type_hint=kind,integer_code_candidate=coded,unit='unknown',suffixes=suf,
            possible_missing=dict(tokens),empty=int(df[k].isna().sum()+(v=='').sum()),distinct=int(v.nunique()),
            duplicate_rows=int(v.duplicated(False).sum()),examples=v.unique().tolist()[:4])
    return result

def numeric(s,m):
    value,unit=parts(s)
    if value is None or not math.isfinite(value):raise ValueError('invalid numeric')
    if ',' in s and m.get('thousands')!=',':raise ValueError('confirm thousands separator')
    if unit and unit!=m.get('unit'):
        factor=m.get('scale',{}).get(unit)
        if factor is None or not m.get('basis') or m.get('unit','unknown')=='unknown':
            raise ValueError('unresolved unit '+unit)
        value*=float(factor)
    if not math.isfinite(value) or not m.get('min',-math.inf)<=value<=m.get('max',math.inf):
        raise ValueError('outside hard bounds')
    return value

def clean(raw,plan,risks):
    if raw.empty:raise Stop('No input records','INSUFFICIENT_DATA')
    if '__row' in raw:raise Stop('Reserved name __row')
    raw=raw.copy()
    raw.index=pd.RangeIndex(1,len(raw)+1,name='__row')
    frame=raw.copy()
    audit=[]
    blocked=set()
    meta=plan['fields']
    def log(i,k,rule,action):
        audit.append(dict(row=int(i),field=k,raw=str(raw.at[i,k]) if k else '',rule=rule,action=action))
    for k in raw:
        m=meta.setdefault(k,{'type':'review'})
        typ=m.get('type','review')
        if typ=='numeric':
            if str(m.get('unit','')).strip().lower() in ('','?','unknown','未知','none'):
                m['unit']='unknown'
                risk(risks,'unit', 'native scale only',k,f'Confirm unit and common scale for {k}?')
            if profile(raw[[k]])[k]['integer_code_candidate'] and not m.get('basis'):
                blocked.add(k)
                risk(risks,'coding','withhold quantitative model',k,f'Is {k} a measured quantity or a category code?')
        if typ=='review':
            blocked.add(k)
            risk(risks,'type','preserve only',k,f'Confirm role of {k}?')
        suspect,invalid,censored=[],[],[]
        vals=[]
        for i,v in raw[k].items():
            s='' if pd.isna(v) else str(v)
            if typ!='id':s=s.strip()
            if not s.strip() or s in [str(z) for z in m.get('missing',[])]:
                vals.append(None)
                log(i,k,'missing','NA')
                if s.lower().startswith('<'):censored.append(i)
                continue
            if typ not in ('id','text') and (s.lower() in sentinels or s.startswith('<')) and s not in m.get('valid_tokens',[]):
                (censored if s.startswith('<') else suspect).append(i)
                log(i,k,'unconfirmed sentinel/censor','hold')
                vals.append(None)
                continue
            try:
                if typ=='numeric':
                    token=s
                    if m.get('unit_field'):
                        label=raw.at[i,m['unit_field']]
                        if pd.isna(label) or not str(label).strip():raise ValueError('missing unit label')
                        token+=' '+str(label)
                    value=numeric(token,m)
                    if parts(token)[1] or ',' in token:log(i,k,'scale or separator',str(value))
                elif typ=='date':
                    value=pd.to_datetime(s,format=m['format'],errors='raise').isoformat()
                else:
                    if m.get('levels') and s not in m['levels']:raise ValueError('invalid level')
                    value=s
                vals.append(value)
            except (ValueError,KeyError,TypeError) as exc:
                if 'unit' in str(exc) or 'separator' in str(exc):blocked.add(k)
                invalid.append(i)
                vals.append(None)
                log(i,k,str(exc),'NA')
        frame[k]=pd.Series(vals,index=raw.index,dtype=float if typ=='numeric' else object)
        for name,ids in [('sentinel',suspect),('censor',censored),('invalid',invalid)]:
            if ids:
                risk(risks,name,'hold affected cells',dict(field=k,rows=ids),f'Confirm {name} rule for {k}?')
                if name in ('sentinel','censor') and not m.get('complete_case_basis'):blocked.add(k)
    keys=plan.get('key',[])
    if isinstance(keys,str):keys=[keys]
    remove=pd.Series(False,index=frame.index)
    if keys:
        if any(k not in raw for k in keys):raise Stop('Declared key absent')
        bad=frame[keys].isna().any(axis=1)
        dup=raw.duplicated(keep='first')
        conflict=raw.loc[~dup].duplicated(keys,keep=False)
        amb=raw.set_index(keys).index.isin(raw.loc[conflict[conflict].index].set_index(keys).index)
        for i in frame.index[dup|bad|amb]:
            rule='key conflict' if amb[i-1] else 'missing key' if bad[i] else 'exact key repeat'
            log(i,'',rule,'quarantine' if rule!='exact key repeat' else 'keep first only')
        remove=dup|bad|amb
        if remove.any():risk(risks,'key','exclude repeats and quarantine unresolved',frame.index[remove].tolist(),
                              'Resolve missing/conflicting keys?' if (bad|amb).any() else None)
    unkeyed=[] if keys else frame.index[raw.duplicated()].tolist()
    if unkeyed:
        risk(risks,'no_key','retain primary, repeat without subsequent identical rows',unkeyed,
             'Are identical records independent units or duplicate exports?')
        for i in unkeyed:log(i,'','same raw values without key','retain and retest')
    kept=frame.loc[~remove]
    flow=dict(raw=len(raw),kept=len(kept),excluded=int(remove.sum()),key=keys,unkeyed_repeats=unkeyed,
              blocked_fields=sorted(blocked),missing=kept.isna().sum().to_dict())
    return kept,flow,audit
