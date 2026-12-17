from contextlib import closing
from collections import Counter
from decimal import Decimal,InvalidOperation
import sqlite3
from pathlib import Path

def db(path):
    con=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    con.execute('PRAGMA query_only=ON')
    con.execute('PRAGMA trusted_schema=OFF')
    return con

def q(s):
    return '"'+s.replace('"','""')+'"'

def joins(con,left,right,lk,rk):
    def counts(table,k):
        return Counter(v for v, in con.execute(f'SELECT {q(k)} FROM {q(table)}') if v is not None)
    a,b=counts(left,lk),counts(right,rk)
    sql=f'SELECT COUNT(*) FROM {q(left)} a LEFT JOIN {q(right)} b ON a.{q(lk)}=b.{q(rk)}'
    n=con.execute(f'SELECT COUNT(*) FROM {q(left)}').fetchone()[0]
    m=con.execute(sql).fetchone()[0]
    py=n+sum(c*max(0,b[x]-1) for x,c in a.items())
    return dict(sql=sql,pre=n,post=m,extra=m-n,python_rows=py,agrees=m==py,
                left_duplicates=sum(v>1 for v in a.values()),right_duplicates=sum(v>1 for v in b.values()),
                unmatched_nonnull=sum(v for k,v in a.items() if k not in b))

def inspect_db(path,links=()):
    audit={'tables':{},'joins':[]}
    with closing(db(path)) as con:
        for name,ddl in con.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            n=con.execute('SELECT count(*) FROM '+q(name)).fetchone()[0]
            cols=con.execute('PRAGMA table_info('+q(name)+')').fetchall()
            fk=con.execute('PRAGMA foreign_key_list('+q(name)+')').fetchall()
            storage={col[1]:dict(con.execute(f'SELECT typeof({q(col[1])}),count(*) FROM {q(name)} GROUP BY 1')) for col in cols}
            audit['tables'][name]=dict(ddl=ddl,rows=n,columns=cols,foreign_keys=fk,storage=storage)
            for k in fk:
                if k[4] and sum(z[0]==k[0] for z in fk)==1:audit['joins'].append(joins(con,k[2],name,k[4],k[3]))
        for link in links:audit['joins'].append(joins(con,*link))
    return audit

def fetch(path,spec):
    import pandas as pd
    with closing(db(path)) as con:
        cols={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        sql=spec.get('query')
        if not sql:
            if spec.get('table') not in cols:raise ValueError('Select an existing table')
            sql='SELECT * FROM '+q(spec['table'])
        if sql.lstrip().split()[0].upper() not in ('SELECT','WITH'):raise ValueError('read-only SELECT required')
        cur=con.execute(sql)
        names=[d[0] for d in cur.description]
        if len(names)!=len(set(names)):raise ValueError('Alias duplicate names in SQL')
        return pd.DataFrame(cur.fetchall(),columns=names,dtype=object),sql

def reconcile(a,b,mapping,numeric):
    if not mapping or len(set(mapping.values()))!=len(mapping):raise ValueError('one-to-one field map required')
    def val(c,v):
        if v is None:return ('NULL',)
        if c in numeric:
            try:
                d=Decimal(str(v))
                if d.is_finite():return ('N',d)
            except InvalidOperation:pass
        return ('S',str(v))
    def keys(df,cols):
        return Counter(tuple(val(c,z) for c,z in zip(mapping,row)) for row in df[list(cols)].itertuples(index=False,name=None))
    x,y=keys(a,mapping),keys(b,mapping.values())
    return dict(matches=x==y,primary_only=sum((x-y).values()),reference_only=sum((y-x).values()),
                primary_n=len(a),reference_n=len(b),mapping=mapping)
