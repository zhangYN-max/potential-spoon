"""Local, synthetic, never an official evaluation. Run with python -B scripts/selftest.py."""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch
from clean import execute, load, read_table, digest
from verify import check
from case import check as check_case

EX = Path(__file__).resolve().parents[1]/"examples"


class Tests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        p = Path(t.name)
        self.src, self.conf, self.out = p/"source.csv", p/"rules.json", p/"run"
        self.c = load((EX/"rules.json").read_text(encoding="utf8"))
        self.mass = self.c["metrics"]["mass"]

    def run_table(self, records=None):
        if records is None:
            data = (EX/"table.csv").read_bytes()
        else:
            s = io.StringIO(newline="")
            w = csv.writer(s, delimiter=self.c.get("delimiter",","))
            w.writerow(["id","table","arm","batch","metric","reported","unit","flag"])
            for i, (k,x,u) in enumerate(records):
                w.writerow([str(i),"T2",k,"01","mass",x,u,"ok"])
            data = s.getvalue().encode(self.c.get("encoding","utf8"))
        self.src.write_bytes(data)
        self.conf.write_text(json.dumps(self.c),encoding="utf8")
        execute(self.src, self.conf, self.out)
        self.assertEqual(self.src.read_bytes(),data)
        check(self.out, True)
        self.report = load((self.out/"report.json").read_text(encoding="utf8"))
        return [load(s) for s in (self.out/"ledger.jsonl").read_text(encoding="utf8").splitlines()]

    def test_manual_oracle_and_comparison(self):
        rows = self.run_table()
        kept = [r for r in rows if r["action"]=="keep"]
        values = {r["original_id"]:Decimal(r["value"]) for r in kept if r["value"] is not None}
        self.assertEqual(values, {"01":Decimal("2"),"03":Decimal(0),"07":Decimal("4.5"),"11":Decimal(92)})
        self.assertEqual([r["state"] for r in kept if r["value"] is None],
                         ["not_detected","below_lod","missing","invalid","invalid","missing"])
        self.assertEqual([r["original_id"] for r in rows if r["action"]=="review"], ["09","10","12"])
        self.assertEqual([g["kind"] for g in self.report["duplicate_groups"]],["equivalent","conflict"])
        self.assertEqual(rows[1]["parent"], 2)
        self.assertEqual(self.report["metrics"]["mass"]["observed_zero"], 1)
        # Compare only duplicate discovery against the explicit full-row equality baseline.
        _, raw = read_table(self.src.read_bytes(), self.c)
        repeats = len(raw)-len({tuple(r.values()) for _,_,r in raw})
        self.assertEqual(repeats,0)
        print(json.dumps(dict(synthetic=True, exact_row_repeats=repeats, totals=self.report["totals"])))

    def test_invalid_does_not_replace_true_zero(self):
        a = self.run_table([("x","0","mg/L"),("y","-0.001","g/L"),("z","-999","g/L")])
        self.assertEqual([r["state"] for r in a],["observed","invalid","missing"])
        self.assertIsNone(a[2].get("converted"))

    def test_all_null(self):
        self.mass["markers"]["NA"]="not_measured"
        a = self.run_table([("x","NA","mg/L"),("y","","mg/L")])
        self.assertEqual([r["state"] for r in a], ["not_measured","missing"])
        self.assertEqual(self.report["totals"]["eligible"],0)
        self.assertEqual(self.report["status"], "partial")

    def test_gb18030_tsv_and_decimal_comma(self):
        self.c.update(encoding="gb18030",delimiter="\t")
        self.mass.update(decimal_comma=True,grouping=".")
        a = self.run_table([("组甲","1.234,50","mg/L"),("组乙","12.34,5","mg/L")])
        self.assertEqual(a[0]["value"],"1234.50")
        self.assertEqual(a[1]["action"],"review")

    def test_embedded_marker_and_inconsistent_unit(self):
        self.mass.update(embedded=True)
        a = self.run_table([("A","-999 g/L",""),("B","5 g/L","mg/L"),("C","4µg/mL","")])
        self.assertEqual([r["state"] for r in a],["missing","unresolved","observed"])
        self.assertEqual(a[2]["value"],"4")

    def test_documented_priority(self):
        self.c["prefer"] = {"valid_first":True, "column":"id","order":["2","1","0"], "evidence":"test order"}
        a = self.run_table([("A","1","mg/L"),("a","2","mg/L"),("a","NA","mg/L")])
        self.assertEqual([r["action"] for r in a],["exclude_duplicate","keep","exclude_duplicate"])
        self.assertEqual(a[0]["parent"],3)

    def test_display_rounding_cannot_merge_conflict(self):
        self.mass.update(places=1)
        a = self.run_table([("x","1.041","mg/L"),("x","1.044","mg/L")])
        self.assertEqual([r["action"] for r in a],["review","review"])
        self.assertIsNone(self.report["metrics"]["mass"]["null_fraction"])

    def test_timezone_and_incomplete_keys(self):
        self.c["normalize"]["arm"]=["strip","utc"]
        a = self.run_table([(s,"1","mg/L") for s in
                            ["2022-01-01T00:00:00Z","2022-01-01T01:00:00+01:00","2022-01-01","",""]])
        self.assertEqual([r["action"] for r in a],["keep","exclude_duplicate","review","review","review"])

    def test_offset_and_precision(self):
        self.mass["units"]["offset"]=["1","0.123456789012345678901234567891"]
        a = self.run_table([("x","1","offset")])
        self.assertEqual(a[0]["value"],"1.123456789012345678901234567891")

    def test_distribution_only_flags(self):
        self.c["distribution"]={"by":["metric"],"min_n":8,"evidence":"test"}
        a=self.run_table([(str(i),str(v),"mg/L") for i,v in enumerate([1,2,2,2,3,3,4,100])])
        self.assertIn("iqr_review",a[-1]["reasons"])
        self.assertEqual(self.report["totals"]["eligible"],8)

    def test_bad_files(self):
        for raw in (b"",b"x,x\n1,1\n",b"\xff\xff",b"a,b\n",b"a,\x00\n",
                    (EX/"table.csv").read_bytes()+b"1,2\n"):
            with self.subTest(raw=raw[:10]),self.assertRaises((ValueError,UnicodeError)):
                read_table(raw,self.c)
        with self.assertRaises(ValueError):
            load('{"x":1,"x":2}')

    def test_output_protection_and_permissions(self):
        self.run_table()
        before = digest((self.out/"report.json").read_bytes())
        with self.assertRaises(ValueError):
            execute(self.src,self.conf,self.out)
        self.assertEqual(before, digest((self.out/"report.json").read_bytes()))
        new = self.out.parent/"other"
        with patch.object(Path,"write_bytes",side_effect=PermissionError),self.assertRaises(PermissionError):
            execute(self.src,self.conf,new)
        self.assertFalse(new.exists())

    def test_tamper_detection(self):
        self.run_table()
        for name, old, new in [("report.json",'"raw": 14','"raw": 15'),("clean.csv","2.00000","3.00000")]:
            f = self.out/name
            original = f.read_bytes()
            self.assertIn(old.encode(),original)
            f.write_bytes(original.replace(old.encode(),new.encode()))
            with self.assertRaises(ValueError):
                check(self.out)
            f.write_bytes(original)

    def test_contract_types(self):
        case = {"case_id":"t","output_contract":{"properties":{"rows":{"type":"array"}}}}
        for data in ({"case_id":"other","rows":[]},{"case_id":"t"},{"case_id":"t","rows":"[]"}):
            self.src.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                check_case(case,self.src,None,[])
        self.src.write_text(json.dumps({"case_id":"t","rows":[]}))
        check_case(case,self.src,None,[])


if __name__ == "__main__":
    unittest.main(verbosity=2)
