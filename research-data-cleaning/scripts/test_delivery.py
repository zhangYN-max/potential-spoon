"""Cross-format and delivery regressions. All inputs are synthetic and temporary."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from deliver import run,read_exact,write,read_csv,hashes
from case import check
from storage import diagnose

ROOT=Path(__file__).resolve().parents[1]
EX=ROOT/"examples"


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.out=self.root/"out"
        self.case=self.root/"case.json"
        self.planfile=self.root/"plan.json"
        for p in EX.iterdir():
            if p.is_file():
                (self.root/p.name).write_bytes(p.read_bytes())
        self.plan=read_exact(self.planfile)
        self.rules=read_exact(EX/"rules.json")
        self.plan["rules"]=self.rules
        self.mass=self.rules["metrics"]["mass"]

    def go(self):
        write(self.planfile,self.plan)
        status=run(self.case,self.planfile,self.out)
        self.assertEqual(status["errors"],[])
        self.assertEqual(run(self.case,self.planfile,self.out,True)["replay"],"passed")
        self.decisions=read_csv(self.out/"decisions.csv")
        self.report=read_exact(self.out/"quality.json")
        self.result=read_exact(self.out/"result.json")
        return self.result["cleaned_data"]

    def simple(self,records):
        with (self.root/"table.csv").open("w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            w.writerow(["id","table","arm","batch","metric","reported","unit","flag"])
            for i,(arm,x,u,q) in enumerate(records,1):
                w.writerow([str(i),"T2",arm,"01","mass",x,u,q])

    def test_byte_forensics(self):
        raw="列\r\n3Âµg/mL\n".encode("utf-8-sig")
        d=diagnose(raw,"utf-8-sig")
        self.assertTrue(d["mixed_endings"] and d["roundtrip"])
        self.assertEqual(d["bom"],"UTF-8")
        a,b=d["first_100_candidates"][0]["byte_range"]
        self.assertEqual(raw[a:b],"Âµ".encode("utf8"))

    def test_invalid_byte_offset(self):
        d=diagnose(b"hi\xff\n","utf8")
        self.assertFalse(d["decodable"])
        self.assertEqual(d["byte_range"],[2,3])
        self.assertEqual(d["bad_hex"],"ff")

    def test_default_contract_and_ids(self):
        rows=self.go()
        self.assertEqual([x["record"] for x in rows if x["value"] is not None],["01","03","07","11"])
        self.assertEqual(self.result["review"],["09","10","12"])
        self.assertEqual(self.result["excluded"],["02"])
        self.assertEqual(self.report["source_fields"][0]["zero_kept"],[4])
        self.assertEqual(len(self.decisions),14)
        self.assertEqual(self.result["status"],"partial")

    def test_wide_round_trip(self):
        (self.root/"wide.tsv").write_text("id\tarm\tmass_x\tmass_u\tfrac\tmemo\n01\ta\t.002\tg/L\t0.9\tok\n"
                                           "02\tb\tND\tmg/L\t1.2\tretain\n",encoding="utf8")
        self.plan["tables"]=[dict(file="wide.tsv",delimiter="\t",columns={"id":"id","arm":"arm"},
                constants={"batch":"01","table":"T2","flag":"ok"},
                wide=[dict(metric="mass",value="mass_x",unit_column="mass_u"),
                      dict(metric="share",value="frac",unit="fraction")])]
        self.plan["artifacts"]={"wide":"wide_clean.csv"}
        rows=self.go()
        self.assertEqual([x["value"] for x in rows],[2,90,None,None])
        self.assertEqual(self.report["source_row_count"],2)
        self.assertEqual(self.report["totals"]["raw"],4)
        wide=read_csv(self.out/"wide_clean.csv")
        self.assertEqual((wide[0]["mass_u"],wide[1]["memo"],wide[1]["frac"]),("mg/L","retain",""))
        self.assertEqual(rows[-1]["locator"]["column"],"frac")

    def test_cross_file_and_nested_json(self):
        self.simple([("a","2","mg/L","ok")])
        (self.root/"embedded.json").write_text(
          '{"measurements":[{"seq":"02","g":" A ","x":0.002,"u":"g/L"},'
          '{"seq":"03","g":"B","x":null,"u":"mg/L"}]}',encoding="utf8")
        self.plan["tables"].append({"file":"embedded.json","pointer":["measurements"],
            "columns":{"id":"seq","arm":"g","reported":"x","unit":"u"},
            "constants":{"table":"T2","batch":"01","flag":"ok","metric":"mass"}})
        rows=self.go()
        self.assertEqual(self.result["excluded"],["02"])
        self.assertEqual([r["value"] for r in rows],[2,None])
        self.assertEqual(rows[-1]["locator"]["record"],1)
        original=read_exact(self.out/"audit/original_rows.json")
        self.assertEqual(original[-1]["null_keys"],["x"])

    def test_numeric_sentinel_before_scaling_and_real_zero(self):
        self.mass["numeric_markers"]={"-999":"not_measured"}
        self.simple([("a","-9.99E2","g/L","ok"),("b","-999.0","","ok"),("c","0","mg/L","ok")])
        rows=self.go()
        self.assertEqual([r["state"] for r in rows],["not_measured","not_measured","observed"])
        self.assertEqual(self.report["totals"]["eligible"],1)
        self.assertEqual(self.report["issues"]["numeric_marker"],2)

    def test_raw_markers_cannot_be_filled(self):
        self.mass["substitutions"]={"ND":"1","":"3"}
        self.simple([("x","ND","mg/L","ok"),("y","","mg/L","ok")])
        self.assertEqual([r["value"] for r in self.go()],[None,None])

    def test_alias_encoding_and_conversion(self):
        self.mass["unit_aliases"]={"Âµg/mL":"μg/mL"}
        self.mass["literal_repairs"]={"\u200b":""}
        self.simple([("a","2\u200b.50","Âµg/mL","ok"),("b",".0025","g/L","ok")])
        self.assertEqual([r["value"] for r in self.go()],[Decimal("2.50"),Decimal("2.50")])
        self.assertEqual(self.report["issue_records"]["unit_conversion"],[3])
        self.assertEqual(self.report["issue_records"]["unit_alias"],[2])

    def test_tolerance_is_group_diameter_not_chaining(self):
        self.mass.update(duplicate_atol="0.1",duplicate_evidence="synthetic policy")
        self.simple([(g,x,"mg/L","ok") for g,x in [("a","1"),("a","1.09"),("a","1.18"),("b","1"),("b","1.1")]])
        self.go()
        self.assertEqual(self.result["review"],["1","2","3"])
        self.assertEqual(self.result["excluded"],["5"])
        self.assertEqual(self.report["duplicate_groups"][1]["kind"],"within_tolerance")

    def test_qc_conflict(self):
        self.simple([("x","ND","mg/L","bad"),("y","0","mg/L","ok")])
        self.go()
        self.assertEqual(self.result["review"],["1"])
        self.assertIn("qc_disagreement",self.report["issues"])

    def test_no_permission_to_merge_and_sampling(self):
        self.rules["duplicate_mode"]="review_all"
        self.simple([("a","0","mg/L","ok"),("b","1","mg/L","ok"),("B","1","mg/L","ok")])
        rows=self.go()
        self.assertEqual(len(rows),1)
        self.assertEqual(self.result["review"],["2","3"])
        self.assertEqual(self.result["excluded"],[])
        tags={r["stratum"] for r in read_csv(self.out/"samples.csv")}
        self.assertTrue({"value/true_zero","flag/duplicate_equivalent","action/review"}<=tags)

    def test_nested_contract_and_precision(self):
        write(self.case,dict(case_id=self.rules["case_id"],output_contract={
            "properties":{"cleaned_data":{"type":"array","minItems":1,"items":{"required":["value"]}},
                          "audit":{"type":"object","required":["n","source"]},"case_id":{"type":"string"}},
            "additionalProperties":False}))
        self.plan["bindings"]={"audit":{"n":"totals.eligible","source":"sources"}}
        self.simple([("a","1.123456789012345678901234567891","mg/L","ok")])
        rows=self.go()
        self.assertEqual(rows[0]["value"],Decimal("1.123456789012345678901234567891"))
        self.assertEqual(self.result["audit"]["n"],1)

    def test_unmapped_field_prevents_false_completion(self):
        write(self.case,dict(case_id=self.rules["case_id"],output_contract={"status":"text","special_table":"object"}))
        self.plan["bindings"]={}
        self.simple([("x","0","mg/L","ok")])
        write(self.planfile,self.plan)
        res=run(self.case,self.planfile,self.out)
        self.assertEqual(res["status"],"partial")
        self.assertIn("special_table",res["errors"][0])
        self.assertIsNone(read_exact(self.out/"result.json")["special_table"])

    def test_partial_field_override_cannot_hide_other_keys(self):
        obj=dict(case_id="t",output_contract={"x":"integer","y":"required rows"})
        write(self.out,{"case_id":"t","x":1})
        with self.assertRaises(ValueError):
            check(obj,self.out,["x"],[])

    def test_replay_detects_modified_final_json(self):
        self.go()
        bad=self.result
        bad["cleaned_data"][0]["value"]=99
        write(self.out/"result.json",bad)
        with self.assertRaisesRegex(ValueError,"result.json"):
            run(self.case,self.planfile,self.out,True)

    def test_missing_sources_and_no_overwrite(self):
        self.plan["sources"]=["unavailable.md"]
        write(self.planfile,self.plan)
        with self.assertRaises((ValueError,FileNotFoundError)):
            run(self.case,self.planfile,self.out)
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        (self.out/"safe.txt").write_text("keep")
        with self.assertRaises(ValueError):
            run(self.case,self.planfile,self.out)
        self.assertEqual((self.out/"safe.txt").read_text(),"keep")

    def test_isolated_hash_seeds_and_portable_replay(self):
        self.go()
        info=read_exact(self.out/"manifest.json")
        proc=subprocess.run([sys.executable,*info["replay_argv"][1:]],env={**os.environ,"PYTHONHASHSEED":"723"},
                            cwd=self.out,capture_output=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(hashes(self.root/"replay"),hashes(self.out))


if __name__=="__main__":
    unittest.main(verbosity=2)
