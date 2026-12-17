"""Run with python -B -m unittest discover -s tests -v. Synthetic fixtures only."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from case import read, write, finish, inspect_case, sha
from run import run
from queries import execute
from source import obtain, parity
from stats import contrasts
from checks import verify_file
from matplotlib import font_manager


class Workflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.data = self.base/"table.csv"
        self.out = self.base/"analysis"
        self.df = pd.DataFrame({"id":range(1,9),"g":list("AAAABBBB"),"block":list("XYXYXYXY"),
                                "x":[1,2,3,4]*2, "y":[1,4,3,8,8,9,10,11],"z":[1,1,2,3,4,4,6,6]})
        self.df.to_csv(self.data,index=False)
        self.spec = {"case_id":"local","input":str(self.data),"key":"id",
                     "export":{"formats":["png"],"dpi":300,"width_mm":140,"height_mm":92}}

    def run_figs(self, figs, **kw):
        spec = dict(self.spec,figures=figs,**kw)
        return run(spec,self.out)

    def passed(self, doc):
        self.assertIn(doc["status"],("PASS","WARN"),doc.get("error",doc["figures"]))
        for entry in doc["figures"].values():
            self.assertEqual(entry["failed"],[])
            self.assertGreater(entry["checks"],2)

    def test_minimal_full_replay(self):
        spec = read(ROOT/"examples/spec.json")
        spec["input"] = str(ROOT/spec["input"])
        case = read(ROOT/"examples/case.json")
        doc = run(spec,self.out,case["case_id"])
        self.passed(doc)
        self.assertEqual(doc["status"],"WARN")
        result = finish(case,self.out,read(ROOT/"examples/bind.json"))
        self.assertEqual(result["issues"],[])
        self.assertEqual(read(self.out/"result.json")["means_mV"],{"Low":6.0,"High":10.5})
        repro = self.base/"replay"
        self.passed(run(spec,repro,case["case_id"],self.out/"source.json"))
        for file in ("signal/statistics.json","signal/mapping.json","signal/figure.png"):
            self.assertEqual(sha(self.out/file),sha(repro/file))
        (self.out/"signal/figure.png").write_bytes(b"changed")
        self.assertTrue(finish(case,self.out,{},check=True)["issues"])

    def test_plots(self):
        figs = [dict(kind=k,x="x",y="y",group="g") for k in ["box","scatter","hist","bar","mean","line"]]
        figs[1]["facet"]="block"
        figs[3].update(error="sd",test="welch",assumptions="Synthetic independent samples",show_p=True)
        figs[4].update(error="sem")
        figs[5].update(log_y=True)
        figs += [dict(kind="correlation",columns=["x","y","z"],method="spearman"),
                 dict(kind="heatmap",row="g",x="x",y="y")]
        self.passed(self.run_figs(figs))
        stats = read(self.out/"fig04/statistics.json")["A"]
        self.assertAlmostEqual(stats["groups"]["B"]["mean"],9.5)
        self.assertAlmostEqual(stats["comparisons"][0]["p"],stats["comparisons"][0]["holm_p"])

    def test_aggregated_line_and_interval(self):
        self.df["lo"] = self.df.y-.2
        self.df["hi"] = self.df.y+.4
        self.df.to_csv(self.data,index=False)
        self.passed(self.run_figs([dict(x="x",y="y",kind="line",aggregate="mean",error="sd"),
            dict(kind="line",group="g",x="x",y="y",low="lo",high="hi",interval_label="instrument bounds")]))
        stats=read(self.out/"fig01/statistics.json")["A"]["groups"]["All"]
        self.assertEqual(stats[0]["n"],2)
        self.assertAlmostEqual(stats[0]["mean"],4.5)

    def test_wide_pairs(self):
        doc=self.run_figs([dict(wide=["x","y"],measure="Length",yunit="cm",pair="id",test="paired",
                                assumptions="Matched units, independent differences.")])
        self.passed(doc)
        stats=read(self.out/"fig01/statistics.json")["A"]
        self.assertEqual(stats["comparisons"][0]["n_left"],8)
        self.assertEqual(doc["figures"]["fig01"]["counts"]["used"],16)

    def test_dates_and_mixed(self):
        self.data.write_text("编号,日期,指标\n01,2025-03-05,4\n02,2025-02-28,3\n03,bad,1\n04,2025-07-02,NA\n05,2025-08-01,50\n",encoding="utf8")
        self.spec.update(key="编号",dictionary={"指标":{"range":[0,10],"missing":["NA"]}})
        fonts={f.name for f in font_manager.fontManager.ttflist}
        latin={} if fonts.intersection({"Noto Sans CJK SC","Microsoft YaHei","Noto Sans SC","SimHei"}) else {"xlabel":"Date","ylabel":"Value"}
        self.spec["export"]["font"] = None if not latin else "DejaVu Sans"
        doc=self.run_figs([dict(x="日期",y="指标",date="%Y-%m-%d",**latin)])
        self.passed(doc)
        self.assertEqual(doc["figures"]["fig01"]["counts"]["actions"],{"exclude_this_panel":2,"flag_keep":1})
        self.assertEqual(read(self.out/"fig01/statistics.json")["A"]["groups"]["All"][0]["mean"],3)

    def test_partial_and_invalid(self):
        doc=self.run_figs([dict(y="z"),dict(y="bad"),dict(x="x",y="y",kind="line"),
                           dict(y="y",kind="bar",log_y=True),dict(y="x",kind="hist",bins=[2,3])])
        self.assertEqual(doc["status"],"PARTIAL")
        self.assertEqual([v["status"] for v in doc["figures"].values()].count("FAIL"),4)
        with self.assertRaises(ValueError):
            self.run_figs([dict(y="z")])

    def test_missing_input(self):
        doc=self.run_figs([dict(y="y")],input=str(self.base/"absent.csv"))
        self.assertEqual(doc["status"],"BLOCKED")
        self.assertIn("FileNotFound",doc["error"])

    def test_insufficient_and_degenerate(self):
        self.data.write_text("id,g,y\n1,A,1\n2,B,2\n3,B,2\n",encoding="utf8")
        doc=self.run_figs([dict(kind="mean",group="g",y="y",error="sd",test="welch",assumptions="Demonstration")])
        self.passed(doc)
        a=read(self.out/"fig01/statistics.json")["A"]
        self.assertIsNone(a["groups"]["A"]["sd"])
        self.assertIsNone(a["comparisons"][0]["p"])

    def test_no_silent_deletion(self):
        self.data.write_text("id,g,y\n1,C,0\n1,C,0\n2,B,broken\n3,A,2\n",encoding="utf8")
        doc=self.run_figs([dict(y="y",group="g"),dict(y="y",group="g",log_y=True)])
        self.assertEqual(doc["status"],"PARTIAL")
        self.assertEqual(doc["figures"]["fig01"]["counts"]["used"],3)
        self.assertEqual(doc["figures"]["fig01"]["counts"]["actions"]["retain"],2)

    def test_direct_sql_and_parity(self):
        db=self.base/"lab.db"
        conn=sqlite3.connect(db)
        self.df.to_sql("lab",conn,index=False)
        conn.close()
        write(self.base/"case.json",{"case_id":"sql","output_contract":["results"]})
        info=inspect_case(self.base/"case.json")
        self.assertEqual(info["input_files"]["lab.db"]["tables"]["lab"]["rows"],8)
        sql="SELECT * FROM lab ORDER BY id"
        doc=self.run_figs([dict(x="x",y="y")],input=str(db),sql=sql,compare={"input":str(self.data)})
        self.passed(doc)
        self.assertTrue(doc["source"]["crosscheck"]["matched"])
        before=sha(db)
        res=execute(db,[dict(id="agg",sql="SELECT AVG(y) AS mu FROM lab WHERE g=?",params=["A"]),
                        dict(id="empty",sql="SELECT * FROM lab WHERE 1=0"),
                        dict(id="err",sql="SELECT unknown FROM lab"),
                        dict(id="blocked",sql="DELETE FROM lab")],self.base/"sql")
        self.assertEqual([v["status"] for v in res["queries"].values()],["OK","EMPTY","FAILED","FAILED"])
        self.assertEqual(res["queries"]["agg"]["records"][0]["mu"],4)
        self.assertEqual(sha(db),before)
        self.assertFalse(parity(self.df,pd.concat([self.df,self.df]),["x","y"])["matched"])

    def test_nested_manifest(self):
        viz = self.out/"viz"
        self.passed(run(dict(self.spec,figures=[{"y":"x"}]),viz))
        case = {"case_id":"local","output_contract":["value"]}
        before=finish(case,self.out,{"value":1})
        self.assertGreater(before["files_hashed"],5)
        self.assertFalse(before["issues"])
        (viz/"fig01/caption.md").write_text("changed",encoding="utf8")
        self.assertIn("viz/fig01/caption.md",finish(case,self.out,{},check=True)["issues"][0])

    def test_contract_issue(self):
        self.out.mkdir()
        case={"case_id":"z","output_contract":{"properties":{"case_id":{"type":"string"},"n":{"type":"integer"}}}}
        self.assertTrue(finish(case,self.out,{"n":None})["issues"])
        self.assertTrue(finish(case,self.out,{"n":"1"})["issues"])
        with self.assertRaises(ValueError):
            finish(case,self.out,{"n":{"$path":"../table.csv"}})
        self.assertFalse(finish(case,self.out,{"n":0})["issues"])

    def test_inline_json_xlsx_tsv(self):
        write(self.base/"records.json",{"nested":{"records":self.df.to_dict(orient="records")}})
        self.df.to_excel(self.base/"records.xlsx",index=False)
        self.df.to_csv(self.base/"records.tsv",sep="\t",index=False)
        for ext in ("json","xlsx","tsv"):
            data,_=obtain(self.base/("records."+ext),{"pointer":"/nested/records"})
            self.assertTrue(parity(data,self.df,list(self.df))["matched"])

    def test_many_groups_and_font(self):
        self.df["g"]=[str(i) for i in range(len(self.df))]
        self.df.loc[8]=[9,"9","Z",3,8,2]
        self.df.to_csv(self.data,index=False)
        doc=self.run_figs([dict(kind="scatter",group="g",x="x",y="y"),
                           dict(y="y",export={"font":"not_a_real_font_996"})])
        self.assertEqual(doc["status"],"FAIL")
        self.assertIn("series",doc["figures"]["fig01"]["error"])
        self.assertIn("Font",doc["figures"]["fig02"]["error"])

    def test_tick_viewport(self):
        self.data.write_text("id,g,x,y\n1,N,2,5\n2,N,3,6\n3,N,3,8\n4,S,4,9\n5,S,5,\n6,S,8,10\n",encoding="utf8")
        doc=self.run_figs([dict(x="x",y="y",group="g"),dict(y="x",group="g")])
        self.passed(doc)
        for k in ("fig01","fig02"):
            self.assertFalse(doc["figures"][k]["alerts"])
            for axis in read(self.out/k/"statistics.json")["A"]["axes"].values():
                lo, hi = axis["limits"]
                self.assertTrue(all(lo<=v<=hi for v in axis["tick_values"]))
        self.assertEqual(doc["figures"]["fig01"]["counts"]["used"],5)
        self.assertEqual(doc["figures"]["fig02"]["counts"]["used"],6)

    def test_large_file(self):
        n=10000
        self.data.write_text("id,x,y\n"+"".join(f"{i},{i%200},{i%57}\n" for i in range(n)),encoding="utf8")
        doc=self.run_figs([dict(x="x",y="y")])
        self.passed(doc)
        self.assertEqual(doc["figures"]["fig01"]["counts"]["used"],n)
