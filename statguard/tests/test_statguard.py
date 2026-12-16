"""Generated fixtures and one public library cross-check. No official cases."""
import json
import sys
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats as st
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.oneway import anova_oneway

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from estimates import contrast, omnibus, adjust, delta, summary, shape, outliers
from data import clean, compare, load, Stop
from analysis import analyze
from run_analysis import run, parser
from validate import verify
from contract import check


def dictionary(cols):
    return pd.DataFrame([dict(field=k, type=v, unit="1", meaning=k, source="synthetic test generator")
                         for k,v in cols.items()])


class Reference(unittest.TestCase):
    def setUp(self):
        self.rng=np.random.default_rng(44)
        self.args=(self.rng,.05,400)
        self.a=np.array([.5,1,2,2,3,4,6,9])
        self.b=np.array([1,2,4,6,9,11,12,18])
        self.c=np.array([2,2,3,3.5,4,4,5])

    def test_welch_unequal(self):
        r=contrast([self.b,self.c],"welch",False,*self.args)
        ref=st.ttest_ind(self.b,self.c,equal_var=False)
        np.testing.assert_allclose([r["statistic"],r["p"],r["df"]],[ref.statistic,ref.pvalue,ref.df])
        np.testing.assert_allclose(r["ci"],ref.confidence_interval())

    def test_rank_ties(self):
        r=contrast([self.a,self.b],"rank",False,*self.args)
        self.assertAlmostEqual(r["estimate"],np.mean(np.sign(self.a[:,None]-self.b)))
        self.assertAlmostEqual(r["p"],st.mannwhitneyu(self.a,self.b).pvalue)

    def test_signed_rank(self):
        r=contrast([self.a,self.b],"rank",True,*self.args)
        self.assertEqual(r["estimate"],-1.)
        self.assertAlmostEqual(r["p"],st.wilcoxon(self.a-self.b).pvalue)

    def test_anova(self):
        for method,refmethod in [("welch","unequal"),("pooled","equal")]:
            xs=[self.a,self.b,self.c]
            r=omnibus(xs,method,False,*self.args)
            ref=anova_oneway(xs,use_var=refmethod)
            np.testing.assert_allclose([r["statistic"],r["p"],*r["df"]],[ref.statistic,ref.pvalue,*ref.df])
            self.assertTrue(0<=r["estimate"]<=1)

    def test_rank_omnibus(self):
        xs=[self.a,self.b,self.c]
        r=omnibus(xs,"rank",False,*self.args)
        self.assertAlmostEqual(r["statistic"],st.kruskal(*xs).statistic)
        self.assertEqual(r["df"],2)
        self.assertTrue(0<=r["estimate"]<=1)

    def test_friedman(self):
        xs=[self.a,self.b,self.a[::-1]]
        r=omnibus(xs,"rank",True,*self.args)
        self.assertAlmostEqual(r["p"],st.friedmanchisquare(*xs).pvalue)
        self.assertTrue(0<=r["estimate"]<=1)

    def test_multiplicity(self):
        for method,compare_method in [("holm","holm"),("bh","fdr_bh"),("bonferroni","bonferroni")]:
            p=[.5,.02,.0001,.05,.02,.7]
            rows=[dict(p=v) for v in p]
            adjust(rows,method,.05,"endpoint")
            np.testing.assert_allclose([r["p_adjusted"] for r in rows],multipletests(p,method=compare_method)[1])

    def test_constant(self):
        with self.assertRaises(Stop):
            contrast([np.ones(5),self.b],"welch",False,*self.args)
        self.assertIn("reason",shape(np.ones(8)))

    def test_one(self):
        self.assertNotIn("sd",summary(np.array([1.]),3,.05))
        with self.assertRaises(Stop):
            contrast([self.a[:1],self.b],"welch",False,*self.args)

    def test_anomaly(self):
        for rule in ("iqr","mad"):
            mask,_=outliers(np.array([1,2,3,4,5,6,99.]),rule)
            self.assertEqual(np.flatnonzero(mask).tolist(),[6])

    def test_multiset(self):
        x=pd.DataFrame(dict(k=[1,1,2]))
        y=pd.DataFrame(dict(code=["1.0","2","2"]))
        r=compare(x,y,{"k":"code"},{"k"})
        self.assertEqual((r["primary_only"],r["reference_only"]),(1,1))
        self.assertTrue(compare(x,x.iloc[::-1],{"k":"k"},{"k"})["matches"])


class Quality(unittest.TestCase):
    def setUp(self):
        self.df=pd.DataFrame(dict(id=["01","02","02","03"],y=["1","2","2","NA"]))
        self.d=dictionary(dict(id="id",y="numeric"))
        self.d["missing"]=["","NA|-99"]
        self.rule=dict(key=["id"],duplicates="unique_key",duplicate_basis="synthetic one observation per ID")

    def test_missing_exact(self):
        data,_,audit,q=clean(self.df,self.d,self.rule,[])
        self.assertEqual((q["raw"],q["excluded"],q["retained"]),(4,1,3))
        self.assertEqual(data.y.count(),2)
        self.assertEqual(data.id.iloc[0],"01")
        self.assertEqual(audit[0]["raw"],"NA")

    def test_key_conflict(self):
        self.df.loc[1,"y"]="4"
        data,_,_,q=clean(self.df,self.d,self.rule,[])
        self.assertEqual(data.index.tolist(),[1,4])
        self.assertEqual(q["excluded"],2)

    def test_units(self):
        self.d.loc[1,"unit"]="?"
        with self.assertRaises(Stop):
            clean(self.df,self.d,self.rule,[])
        self.d.loc[1,"unit"]="mg"
        self.d["unit_field"]=["","u"]
        self.df["u"]=["mg","ug","mg","mg"]
        du=dictionary({"u":"category"})
        with self.assertRaises(Stop):
            clean(self.df,pd.concat([self.d,du]).fillna(""),self.rule,[])

    def test_dates_ranges(self):
        self.df["day"]=["2025-01-01","2025-02-30","2025-02-01","2025-04-01"]
        d=pd.concat([self.d,dictionary({"day":"date"})]).fillna("")
        d["format"]=["","","%Y-%m-%d"]
        d["max"]=["","1",""]
        data,_,_,qc=clean(self.df,d,{},[])
        self.assertEqual(data.day.count(),3)
        self.assertEqual(qc["profile"][1]["invalid"],2)

    def test_no_silent_collapse(self):
        data,_,_,q=clean(self.df,self.d,{},[])
        self.assertEqual(len(data),4)
        self.assertEqual(q["identical_candidates"],2)


class Designs(unittest.TestCase):
    def setUp(self):
        self.rng=np.random.default_rng(26)
        self.frame=pd.DataFrame(dict(id=list(map(str,range(8)))*2,g=["a"]*8+["b"]*8,
                           y=[5.,9,6,8,7,12,13,14,1,2,3,4,5,6,7,8],
                           z=["no","yes"]*4+["no"]*7+["yes"],x=self.rng.normal(size=16)))
        self.meta=dictionary(dict(id="id",g="category",y="numeric",z="category",x="numeric")).set_index("field").to_dict("index")
        self.a=dict(kind="independent",y="y",group="g",estimand="mean",basis="synthetic")
        self.r=dict(warnings=[],tests=[],assumptions={})

    def simulate(self):
        analyze(self.frame,self.meta,self.a,dict(reps=300),self.r,self.rng)
        return self.r["tests"][0]

    def test_pair_alignment(self):
        self.a.update(kind="paired",id="id")
        self.frame.loc[2,"y"]=np.nan
        self.frame=self.frame.sample(frac=1,random_state=5)
        t=self.simulate()
        self.assertEqual(self.r["n_pairs"],7)
        self.assertAlmostEqual(t["estimate"],np.mean([4,7,4,2,6,6,6]))

    def test_paired_overlap(self):
        self.a.update(kind="paired",id="id")
        self.frame.loc[1,"id"]="0"
        with self.assertRaises(Stop):
            self.simulate()

    def test_sparse_binary(self):
        self.a.update(kind="binary",y="z",event="yes")
        t=self.simulate()
        self.assertEqual(t["table"],[[4,4],[1,7]])
        self.assertAlmostEqual(t["estimate"],.375)
        self.assertAlmostEqual(t["p"],st.fisher_exact(t["table"]).pvalue)

    def test_mcnemar(self):
        self.a.update(kind="mcnemar",y="z",event="yes",id="id")
        self.assertAlmostEqual(self.simulate()["p"],.25)

    def test_correlation(self):
        self.a=dict(kind="correlation",method="pearson",x="x",y="y",basis="synthetic")
        self.assertAlmostEqual(self.simulate()["estimate"],st.pearsonr(self.frame.x,self.frame.y)[0])

    def test_regression(self):
        self.a=dict(kind="ols",predictors=["x"],y="y",basis="synthetic")
        self.assertAlmostEqual(self.simulate()["estimate"],st.linregress(self.frame.x,self.frame.y).slope)

    def test_logistic(self):
        self.a=dict(kind="logit",predictors=["x"],y="z",event="yes",basis="synthetic")
        self.assertGreater(self.simulate()["estimate"],0)

    def test_sensitivity(self):
        self.frame.loc[7,"y"]=200
        self.simulate()
        self.assertEqual(self.r["n"],16)
        self.assertEqual(self.r["sensitivity"]["n"],[7,8])

    def test_high_missing(self):
        self.frame.loc[1:10,"y"]=np.nan
        with self.assertRaises(Stop) as e:
            self.simulate()
        self.assertEqual(e.exception.status,"INSUFFICIENT_DATA")

    def test_three_groups(self):
        self.frame.loc[4:7,"g"]="c"
        self.a.update(pairwise=True)
        self.assertEqual(self.simulate()["method"],"Welch ANOVA")
        self.assertEqual(len(self.r["tests"]),4)

    def test_category_description(self):
        self.a=dict(kind="describe",y="z")
        analyze(self.frame,self.meta,self.a,dict(reps=300),self.r,self.rng)
        self.assertEqual(self.r["frequencies"][0]["counts"]["yes"],5)
        self.assertFalse(self.r["tests"])


class Integration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.out=self.base/"out"
        self.args=parser().parse_args(["--input",str(ROOT/"examples/example.csv"),"--dictionary",
             str(ROOT/"examples/dictionary.csv"),"--config",str(ROOT/"examples/config.json"),"--output",str(self.out)])
        self.cfg=read_json(self.args.config)
        self.cfg["plots"]=False

    def execute(self):
        self.args.config=str(self.base/"plan.json")
        Path(self.args.config).write_text(json.dumps(self.cfg),encoding="utf8")
        return run(self.args)

    def test_sqlite(self):
        db=self.base/"demo.sqlite"
        con=sqlite3.connect(db)
        df=pd.read_csv(self.args.input,keep_default_na=False,dtype=str)
        df.to_sql("measurements",con,index=False)
        con.close()
        self.cfg["reference"]=dict(table="measurements",mapping={k:k for k in df})
        self.args.reference=str(db)
        r=self.execute()
        self.assertTrue(r["reference"]["matches"])
        self.assertEqual(r["status"],"SUCCESS")
        with self.assertRaises(Stop):
            load(db,dict(query="DELETE FROM measurements"),{})

    def test_query_failure(self):
        db=self.base/"demo.sqlite"
        sqlite3.connect(db).close()
        self.args.input=str(db)
        self.cfg["query"]="SELECT * FROM missing_table"
        r=self.execute()
        self.assertEqual(r["status"],"EXECUTION_ERROR")
        self.assertIn("missing_table",r["warnings"][0])

    def test_missing_file(self):
        self.args.input=str(self.base/"absent.csv")
        self.assertEqual(self.execute()["status"],"MISSING_INPUT")

    def test_contract(self):
        case=dict(case_id="s",output_contract={"fields":[{"name":"result"},"limits"]})
        with self.assertRaises(ValueError):
            check(case,{"case_id":"s","result":2})

    def test_actual_measurement_scale(self):
        """Brownlee Stack Loss. Source definition in statsmodels.datasets.stackloss.NOTE."""
        from statsmodels.datasets import stackloss
        raw=stackloss.load_pandas().data[["STACKLOSS"]]
        source=self.base/"scale.csv"
        raw.to_csv(source,index=False)
        fields=dictionary({"STACKLOSS":"numeric"})
        fields["unit"]="0.1 percentage point"
        fields["meaning"]="10 times the percentage escaping"
        fields["source"]="Brownlee (1965), statsmodels.datasets.stackloss.NOTE"
        path=self.base/"fields.csv"
        fields.to_csv(path,index=False)
        self.args.input,self.args.dictionary=str(source),str(path)
        self.cfg=dict(case_id="public-scale-check",plots=False,analyses=[dict(kind="describe",y="STACKLOSS")])
        r=self.execute()
        desc=r["analyses"][0]["descriptive"]["all"]
        self.assertEqual(desc["n"],21)
        self.assertEqual(r["quality"]["excluded"],0)
        self.assertAlmostEqual(desc["mean"]/10,sum(raw.STACKLOSS)/(21*10))
        self.assertNotEqual(desc["mean"],raw.STACKLOSS.drop_duplicates().mean())
        self.assertEqual(r["analyses"][0]["unit"],fields.unit[0])
        self.assertFalse(verify(self.out))

    def test_incomplete_family(self):
        self.cfg["analyses"].append(dict(kind="independent",y="undeclared",basis="synthetic"))
        r=self.execute()
        self.assertEqual(r["status"],"PARTIAL")
        self.assertIsNone(r["analyses"][0]["tests"][0]["reject"])

    def test_contrast_sensitivity(self):
        data=pd.DataFrame(dict(sample=range(1,31),arm=list("A"*10+"B"*10+"C"*10),
             reading=[9,10,11,10,8,10,12,10,11,9,12,13,14,13,14,11,15,12,13,14,
                      16,14,15,17,15,14,16,15,36,""]))
        self.args.input=str(self.base/"three.csv")
        data.to_csv(self.args.input,index=False)
        self.args.dictionary=str(self.base/"three-dict.csv")
        dictionary(dict(sample="id",arm="category",reading="numeric")).to_csv(self.args.dictionary,index=False)
        self.cfg["analyses"][0].update(order=["A","B","C"],pairwise=True)
        r=self.execute()
        a=r["analyses"][0]
        alt=a["sensitivity"]["tests"][-1]
        self.assertFalse(a["tests"][-1]["reject"])
        self.assertTrue(alt["changed"] and alt["reject"])
        self.assertEqual(alt["family_size"],4)
        self.assertAlmostEqual(alt["p_adjusted"],0.0008804348360480774)
        self.assertEqual(a["sensitivity"]["excluded"],[29])

    def test_replay_and_tamper(self):
        r=self.execute()
        self.assertEqual(r["status"],"SUCCESS")
        t=r["analyses"][0]["tests"][0]
        self.assertAlmostEqual(t["estimate"],3.)
        self.assertAlmostEqual(t["statistic"],3/np.sqrt(7/6))
        self.assertAlmostEqual(t["df"],10)
        self.assertFalse(verify(self.out))
        subprocess.run([sys.executable,"-B",str(self.out/"reproduce.py"),str(self.base/"redo")],check=True)
        self.assertEqual(r,read_json(self.base/"redo/result.json"))
        (self.out/"report.md").write_text("changed",encoding="utf8")
        self.assertTrue(verify(self.out))


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf8"))
