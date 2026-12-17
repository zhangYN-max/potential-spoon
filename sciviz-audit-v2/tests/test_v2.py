"""Regression, negative controls, adversarial file changes and replay. All data synthetic."""
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from case import read,write,finish,sha,fields
from source import clean,obtain
from main import deliver
from run import run
from planner import propose
from queries import execute
from glyphs import verify

class Added(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.out=self.base/"out"
        self.work=self.base/"work"
        self.i=self.base/"input"
        self.i.mkdir()
        self.src=self.i/"measure.csv"
        self.src.write_text("device,g,c,x,y\n01,A,1,1,10\n01,A,1,2,10\n01,A,1,3,10\n02,A,1,5,30\n03,B,2,4,9\n04,B,2,3,ND\n",encoding="utf8")
        self.df=obtain(self.src,{})[0]
        self.dic={"c":{"role":"nominal"},"y":{"unit":"mV","missing":["ND"]}}
        self.fig=dict(id="panel",kind="mean",group="g",y="y",error="ci95",experimental_unit="device",unit_reduce="mean")
        self.plan=dict(input=self.src.name,dictionary=self.dic,figures=[self.fig],
                       export=dict(formats=["png","svg","pdf"],dpi=300,width_mm=85,height_mm=78))
        self.case={"case_id":"local","output_contract":["case_id","status","n","means_mV","figure","caption","sources","uncertainty","changes"]}
        write(self.i/"case.json",self.case)
        self.binding={"n":{"$from":"viz/panel/statistics.json#/A/groups/A/n"},
                              "means_mV":{"A":{"$from":"viz/panel/statistics.json#/A/groups/A/mean"}}}

    def test_units_and_members(self):
        data,log,c=clean(self.df,self.plan,self.fig.copy())
        self.assertEqual(data.y.tolist(),[10,30,9])
        self.assertEqual(data["__svmembers"].tolist(),["1,2,3","4","5"])
        self.assertEqual((c["valid_observations"],c["used"],c["collapsed_replicates"]),(5,3,2))
        self.assertEqual(log.iloc[0].raw,"ND")
        f=self.fig.copy()
        del f["unit_reduce"]
        with self.assertRaisesRegex(ValueError,"Repeated unit"):
            clean(self.df,self.plan,f)

    def test_reject_semantics(self):
        for bad in (dict(yunit="V"),dict(ylabel="Potential (V)"),dict(filters={"g":"A"}),
                    dict(kind="correlation",columns=["x","c"]),dict(kind="correlation",columns=["device","x"])):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                clean(self.df,dict(self.plan,key="device"),dict(self.fig,**bad))

    def test_filter_conjunction(self):
        f=dict(self.fig,filter={"g":"A"},where=[{"field":"x","op":"gt","value":1}])
        d,log,c=clean(self.df,self.plan,f)
        self.assertEqual(d["__svmembers"].tolist(),["2,3","4"])
        self.assertEqual(c["excluded"],3)
        self.assertIn("selection",str(log.reason.iloc[0]))

    def test_wide_sentinels(self):
        wide=pd.DataFrame({"a":["0","-1","2"],"b":["0","-1","4"]})
        plan={"dictionary":{"a":{"missing":["-1"]},"b":{"range":[-1,1],"exclude_outside":True}}}
        d,log,c=clean(wide,plan,dict(kind="box",wide=["a","b"]))
        self.assertEqual(c["used"],4)
        self.assertEqual(set(log.field),{"a","b"})
        self.assertEqual(d["__svvalue"].tolist(),[0,2,0,-1])

    def test_header_and_identity(self):
        self.src.write_text("001,2,3,X\n002,4,5,X\n\n",encoding="utf8")
        data,info=obtain(self.src,{"expected_rows":2})
        self.assertTrue(info["inferred_headerless"])
        self.assertEqual(info["blank_logical_records_skipped"],[3])
        self.assertEqual(data.iloc[0,0],"001")
        for bad in ({"sha256":"0000"},{"expected_rows":1}):
            with self.assertRaises(ValueError):
                obtain(self.src,bad)

    def test_storage_and_null(self):
        db=self.i/"v.db"
        con=sqlite3.connect(db)
        con.execute("create table t(y)")
        con.executemany("insert into t values(?)",[(2,),(4,),("ND",),("bad",)])
        con.commit()
        con.close()
        job=lambda k,stmt:dict(id=k,sql=stmt)
        res=execute(db,[job("mixed","select avg(y) as mu from t"),
                        job("null","select max(y) as mu from t where 1=0"),
                        job("valid","select y from t where typeof(y)='integer'")],self.out)
        q=res["queries"]
        self.assertEqual([q[k]["status"] for k in q],["REVIEW","REVIEW","OK"])
        self.assertEqual(q["mixed"]["records"][0]["mu"],1.5)
        self.assertEqual(sum(t["y"] for t in q["valid"]["records"])/q["valid"]["rows"],3)

    def test_contract_and_replay(self):
        check=deliver(self.i,self.work,self.out,dict(self.plan,binding=self.binding))
        self.assertFalse(check["issues"],check)
        result=read(self.out/"result.json")
        self.assertEqual((result["means_mV"]["A"],result["n"]),(20,2))
        panel=self.out/"viz/panel"
        self.assertEqual(read(panel/"recalculation.json")[0]["sqlite_mean"],20)
        self.assertEqual(read(panel/"mapping.json")[0]["source_members_per_unit"],[[1,2,3],[4]])
        for k,v in (("means_mV",{"A":6000}),("n",999),("figure","gone.pdf"),("status","PASS"),("sources",[])):
            write(self.out/"result.json",dict(result,**{k:v}))
            r=finish(self.case,self.out,{},check=True)
            self.assertTrue(any("Field differs" in m for m in r["issues"]),k)
        write(self.out/"result.json",result)
        dest=self.base/"replay"
        self.src.unlink()
        subprocess.run([sys.executable,"-B",str(self.out/"replay.py"),str(dest)],check=True,capture_output=True)
        for p in ("result.json","viz/panel/statistics.json","viz/panel/figure.png"):
            self.assertEqual(sha(self.out/p),sha(dest/p))
        (self.out/"inputs"/self.src.name).write_text("bad",encoding="utf8")
        check=subprocess.run([sys.executable,"-B",str(self.out/"replay.py"),str(self.base/"tamper")],capture_output=True)
        self.assertNotEqual(check.returncode,0)

    def test_svg_serialized_change(self):
        plan=dict(self.plan,input=str(self.src),figures=[{"kind":"scatter","x":"x","y":"y","fit":"ols"}])
        result=run(plan,self.out)
        self.assertIn(result["status"],("PASS","WARN"),result)
        folder=self.out/"fig01"
        svg=folder/"figure.svg"
        marks=read(folder/"svg_checks.json")["marks"]
        self.assertEqual(verify(svg,marks)["status"],"PASS")
        data=svg.read_text(encoding="utf8")
        before,after=data.split('id="sv_mark_1"',1)
        import re
        changed=re.sub(r' x="[0-9.]+"',' x="12345"',after,count=1)
        svg.write_text(before+'id="sv_mark_1"'+changed,encoding="utf8")
        self.assertEqual(verify(svg,marks)["status"],"FAIL")

    def test_all_svg_kinds(self):
        figs=[dict(kind=k,group="g",y="y",x="x") for k in ("box","mean","bar","hist","scatter","line")]
        figs[-1].update(log_y=True)
        figs+=[dict(kind="correlation",columns=["x","y"]),dict(kind="heatmap",row="g",x="x",y="y")]
        doc=run(dict(input=str(self.src),figures=figs,export={"dpi":300,"formats":["svg"],"editable_svg":True}),self.out)
        for name,item in doc["figures"].items():
            self.assertIn(item["status"],("PASS","WARN"),item)
            self.assertEqual(read(self.out/name/"svg_checks.json")["status"],"PASS")
            self.assertEqual(read(self.out/name/"audit.json")["exports"][0]["text_mode"],"editable")

    def test_schema_required_subset(self):
        contract={"required":["case_id","n"],"properties":{"n":{"type":"integer"},"optional":{"type":"string"}}}
        self.assertEqual(fields(contract),["case_id","n"])
        case={"case_id":"c","output_contract":contract}
        self.assertFalse(finish(case,self.out,{"n":0})["issues"])
        self.assertTrue(finish(case,self.out,{"n":[]})["issues"])

    def test_auto_summary_and_false_first_binding(self):
        c=dict(self.case,output_contract=["case_id","means_mV","n_by_g","figure","status"])
        write(self.i/"case.json",c)
        check=deliver(self.i,self.work,self.out,self.plan)
        self.assertFalse(check["issues"],check)
        r=read(self.out/"result.json")
        self.assertEqual(r["n_by_g"],{"A":2,"B":1})
        self.assertEqual(r["means_mV"],{"A":20,"B":9})
        r["means_mV"]["A"]=20000
        self.assertTrue(any("Group values" in x for x in finish(c,self.out,r)["issues"]))

    def test_draft_unknowns(self):
        proposed,notes,inv=propose(self.i,self.case)
        self.assertTrue(notes)
        self.assertEqual(proposed["input"],"measure.csv")
        check=deliver(self.i,self.work,self.out)
        self.assertTrue(check["issues"])
        self.assertEqual(read(self.out/"result.json")["status"],"PARTIAL")
        self.assertTrue((self.work/"proposed.json").is_file())

    def test_inline_auto(self):
        self.src.unlink()
        case=dict(case_id="inline",records=[{"x":1,"y":4},{"x":2,"y":9}],
                  figures=[dict(kind="scatter",x="x",y="y")],output_contract=["case_id","status","statistics","figure"],
                  export={"formats":["svg"],"dpi":300})
        write(self.i/"case.json",case)
        r=deliver(self.i,self.work,self.out)
        self.assertFalse(r["issues"],r)
        self.assertEqual(read(self.out/"result.json")["statistics"]["fig01"]["A"]["groups"]["All"]["n"],2)


if __name__=="__main__":
    unittest.main()
