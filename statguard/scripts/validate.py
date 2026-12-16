"""Check file digests, provenance, arithmetic and independent reference calculations."""
import argparse
from pathlib import Path
import math
import numpy as np
import pandas as pd
from scipy import stats as st
from contract import read
from data import digest
from report import render


def close(x,y):
    return math.isclose(x,y,rel_tol=2e-8,abs_tol=1e-12)


def verify(out,manifest=True):
    out=Path(out)
    err=[]
    def expect(ok,msg):
        if not ok:
            err.append(msg)
    try:
        if manifest:
            for name,sha in read(out/"manifest.json").items():
                expect(digest(out/name)==sha,"digest mismatch "+name)
        r=read(out/"result.json")
        if (out/"schemas/result.schema.json").exists():
            try:
                import jsonschema
            except ImportError:
                pass
            else:
                jsonschema.validate(r,read(out/"schemas/result.schema.json"))
        expect((out/"report.md").read_text(encoding="utf8")==render(r),"report inconsistent")
        for name,info in r["sources"].items():
            expect(digest(out/"source"/name)==info["sha256"],"source changed")
        if "quality" not in r:
            return err
        qc=r["quality"]
        df=pd.read_csv(out/"data/clean.csv",dtype=str,keep_default_na=False).set_index("__row")
        df.index=df.index.astype(int)
        expect(len(df)==qc["retained"]==qc["raw"]-qc["excluded"],"row count")
        for field in qc["profile"]:
            expect(field["valid"]+field["missing"]+field["invalid"]==qc["raw"],"profile denominator")
        families={}
        for a in r["analyses"]:
            if a["status"] not in ("SUCCESS","PARTIAL") or "rows" not in a:
                continue
            aid=a["id"]
            plan=a["plan"]
            frame=df.loc[a["rows"]]
            expect(len(frame)==a["n"]==len(set(a["rows"])),"duplicate row locator")
            expect(len(frame)+len(a["excluded_rows"])==len(df),"analysis exclusions")
            def sample(label):
                sub=frame[frame[plan["group"]]==label] if plan.get("group") else frame
                return sub[a["y"]].astype(float).to_numpy()
            for group,s in a.get("descriptive",{}).items():
                x=sample(group)
                expect(len(x)==s["n"] and close(math.fsum(x)/len(x),s["mean"]),aid+" mean")
                expect(close(np.median(x),s["median"]),aid+" median")
                if len(x)>1:
                    expect(close(np.std(x,ddof=1),s["sd"]),aid+" SD")
            for t in a["tests"]:
                families.setdefault(t["family"],[]).append(t)
                expect(0<=t["p"]<=t["p_adjusted"]+1e-15 and t["p_adjusted"]<=1,aid+" p")
                if t["reject"] is not None:
                    expect(t["reject"]==(t["p_adjusted"]<=r["alpha"]),aid+" decision")
                if t["ci"]:
                    lo,hi=t["ci"]
                    expect(lo<=hi,aid+" CI order")
                if t["effect"]=="mean difference":
                    v,w=map(sample,t["direction"])
                    ref=st.ttest_rel(v,w) if plan["kind"]=="paired" else st.ttest_ind(v,w,equal_var=t["method"]=="Student t")
                    expect(close(t["estimate"],v.mean()-w.mean()) and close(t["statistic"],ref.statistic)
                           and close(t["p"],ref.pvalue),aid+" t reference")
                    if hasattr(ref,"df"):
                        expect(close(ref.df,t["df"]),aid+" df")
                        interval=ref.confidence_interval(confidence_level=1-r["alpha"])
                        expect(close(interval.low,lo) and close(interval.high,hi),aid+" t interval")
                if t["method"] in ("Welch ANOVA","one-way ANOVA"):
                    expect(close(st.f.sf(t["statistic"],*t["df"]),t["p"]),aid+" F tail")
        for ts in families.values():
            expect(all(t["family_size"]==len(ts) for t in ts),"family size")
            if ts[0]["correction"]=="holm":
                prev=0
                for i,t in enumerate(sorted(ts,key=lambda t:t["p"])):
                    prev=min(1,max(prev,t["p"]*(len(ts)-i)))
                    expect(close(prev,t["p_adjusted"]),"Holm")
    except Exception as e:
        err.append(f"{type(e).__name__}: {e}")
    return err


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    issues=verify(args.output)
    print({"errors":issues,"status":read(args.output/"result.json")["status"]})
    raise SystemExit(bool(issues))
