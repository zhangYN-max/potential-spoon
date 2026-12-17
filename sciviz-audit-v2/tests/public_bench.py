"""Optional public stress test. User supplies UCI files and an empty scratch folder, no downloads.
python -B tests/public_bench.py SKILL_ROOT DATA_DIR OUT [repeats]
Equal specifications for both versions. No official tasks, no inferred Agent score.
"""
import csv
import json
import sqlite3
import sys
from pathlib import Path
import numpy as np
import pandas as pd

root, data, out = (Path(s).resolve() for s in sys.argv[1:4])
sys.path.insert(0,str(root/"scripts"))
from run import run
from case import read, write, sha

out.mkdir(parents=True,exist_ok=False)
iris=data/"bezdekIris.data"
wine=data/"wine.data"
concrete=data/"Concrete_Data.xls"
ih=["SL","SW","PL","PW","species"]
wh=["class","alcohol","malic","ash","alkalinity","Mg","phenols","flav","nonflav","proanth","intensity","hue","OD","proline"]
ci=pd.read_excel(concrete)
ch=["cement","slag","ash","water","plastic","coarse","fine","age","strength"]
ci.columns=ch
ii=pd.read_csv(iris,names=ih)
wi=pd.read_csv(wine,names=wh)
assert (len(ci),len(ii),len(wi))==(1030,150,178)
db=out/"public.sqlite"
with sqlite3.connect(db) as con:
    for k,d in (("mix",ci),("flower",ii),("chem",wi)):
        d.to_sql(k,con,index=False)
con.close()
sql=lambda table:dict(input=str(db),sql="select * from "+table+" order by rowid")
ss=dict(kind="scatter",x="PL",y="PW",group="species")
mix=dict(kind="mean",group="age",y="strength",error="sd",where=[dict(field="age",op="le",value=7)])
ird=dict(input=str(iris),header=ih)
wnd=dict(input=str(wine),header=wh)
c_dic={"strength":{"unit":"MPa","label":"Strength"}}
cases=[
 ("I1",ird,ss,150,"layout"),
 ("I2",dict(input=str(iris)),dict(kind="hist",y="column_1"),150,"n"),
 ("I3",sql("flower"),dict(kind="box",y="PL",group="species"),150,"median"),
 ("I4",ird,dict(kind="correlation",columns=ih[:4]),150,"matrix"),
 ("W1",wnd,dict(kind="correlation",columns=wh),178,"reject"),
 ("W2",wnd,dict(kind="correlation",columns=wh[1:]),178,"matrix"),
 ("W3",sql("chem"),dict(kind="mean",y="alcohol",group="class",order=[1,2,3],error="ci95"),178,"mean"),
 ("W4",wnd,dict(kind="scatter",y="hue",x="alcohol",filter={"class":[1,3]}),len(wi[wi["class"]!=2]),"n"),
 ("C1",dict(input=str(concrete)),dict(kind="hist",y=pd.read_excel(concrete,nrows=0).columns[-1],xlabel="Strength (MPa)"),1030,"n"),
 ("C2",dict(**sql("mix"),dictionary=c_dic),mix,int((ci.age<=7).sum()),"filter"),
 ("C3",dict(**sql("mix"),dictionary=c_dic),dict(kind="hist",y="strength",xlabel="Strength (Pa)"),1030,"reject"),
 ("C4",dict(**sql("mix"),dictionary=c_dic),dict(kind="scatter",y="strength",x="age",log_x=True),1030,"n")
]
records=[]
for rep in range(int(sys.argv[4]) if len(sys.argv)>4 else 3):
    for key,opts,fig,n,criterion in cases:
        folder=out/(key+"-"+str(rep))
        ex={"formats":["png","svg"],"width_mm":85 if key=="I1" else 180,"height_mm":120,"dpi":300}
        doc=run(dict(**opts,export=ex,figures=[fig]),folder,key)
        entry=doc["figures"].get("fig01",{})
        reason=entry.get("error",doc.get("error",entry.get("failed")))
        path=folder/"fig01"
        ok=doc["status"] in ("PASS","WARN") and entry.get("counts",{}).get("used")==n
        more=[]
        if ok:
            check=read(path/"audit.json")
            more=check["layout_after"]["issues"]
            ok=not more and all(x["status"]=="PASS" for x in check["exports"]+check["probes"])
            stats=read(path/"statistics.json")["A"]
            if criterion=="matrix":
                values=(ii[ih[:4]] if key[0]=="I" else wi[wh[1:]]).values
                ok=ok and np.allclose(stats["matrix"]["data"],np.corrcoef(values.T))
            if criterion in ("median","mean","filter"):
                frame,col,g,func={"median":(ii,"PL","species","median"),"mean":(wi,"alcohol","class","mean"),
                                  "filter":(ci[ci.age<=7],"strength","age","mean")}[criterion]
                expect=getattr(frame.groupby(g)[col],func)()
                ok=ok and all(np.isclose(stats["groups"][str(k)][func],v) for k,v in expect.items())
        if criterion=="reject":
            ok=doc["status"]=="FAIL" and ("nominal" if key[0]=="W" else "Unit conflict") in str(reason)
        result=dict(id=key,repeat=rep,criterion=criterion,ok=bool(ok),status=doc["status"],
            observed_n=entry.get("counts",{}).get("used"),expected_n=n,reason=reason,layout=more,seconds=doc["seconds"],
            png_sha256=sha(path/"figure.png") if (path/"figure.png").exists() else None)
        records.append(result)
        write(out/"bench.json",records)
        print(key,rep,"OK" if ok else "MISS",str(reason)[:120],str(more)[:120],flush=True)
print(sum(r["ok"] for r in records),"/",len(records))
