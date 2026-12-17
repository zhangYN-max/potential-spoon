"""Synthetic cross-source and alternative-policy trials, in isolated output folders."""

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import read, sha, write
from robustness import check_extras
from run import pipeline


class Robustness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "input.db"
        rows = [
            ("01", "A", 10), ("01", "A", 10), ("02", "A", 20),
            ("03", "B", 14), ("04", "B", 12), ("05", "B", -99), ("06", "B", 400)
        ]
        self.root.joinpath("data.csv").write_text("id,g,x\n" + "".join(
            f"{i},{g},{x}\n" for i, g, x in rows), encoding="utf-8")
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE t(id TEXT, g TEXT, raw INTEGER)")
            db.executemany("INSERT INTO t VALUES (?,?,?)", reversed(rows))
            db.commit()
        dedup = {"op": "dedup", "keys": ["id"]}
        self.p = {
            "case_id": "policy",
            "sources": [
                {"id": "p", "path": "data.csv"},
                {"id": "m", "path": "input.db", "sql": "SELECT * FROM t WHERE raw > ?",
                 "params": [-100], "rename": {"raw": "x"},
                 "mirror": {"numeric": ["x"]}},
            ],
            "columns": {"x": {"type": "number", "missing": ["-99"], "factor": 0.1}},
            "rules": [dedup],
            "summaries": [{"fields": ["x"], "by": ["g"]}],
            "contrasts": [{"id": "gap", "y": "x", "group": "g", "levels": ["A", "B"]}],
            "tests": [{"id": "diff", "method": "welch", "y": "x", "group": "g",
                       "levels": ["A", "B"], "independent": True, "reason": "synthetic test"}],
            "crosscheck": {"source": "m"},
            "sensitivity": [{"id": "alt", "analysis_id": "diff", "reason": "synthetic cutoff",
                             "rules": [dedup, {"op": "filter", "field": "x", "test": "le",
                                               "value": 10}]}],
        }

    def compute(self, expected=0):
        out = self.root / "result"
        write(self.root / "plan.json", self.p)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            code = pipeline(Namespace(plan=self.root/"plan.json", out=out, resume=None))
        self.assertEqual(code, expected, log.getvalue())
        result = read(out / "run.json")
        if expected == 0:
            self.assertEqual(check_extras(out, result, self.p), [])
        return out, result

    def test_both_paths(self):
        before = sha(self.db)
        out, run = self.compute()
        self.assertEqual(before, sha(self.db))
        c = run["robustness"]["crosscheck"]
        self.assertEqual((c["rows"], c["groups"][1]["n"], c["groups"][1]["missing"]), (6, 3, 1))
        self.assertAlmostEqual(c["groups"][1]["mean"], 42.6 / 3)
        self.assertAlmostEqual(c["effects"][0]["effect"], -12.7)
        self.assertEqual(len(c["effects"]), 2)
        s = run["robustness"]["sensitivity"][0]
        self.assertTrue(s["direction_changed"])
        self.assertEqual((s["baseline"]["n"], s["alternative"]["n"]), (5, 4))
        self.assertEqual(s["removed"], ["p:7"])
        self.assertAlmostEqual(s["alternative"]["effect"], .2)
        self.assertAlmostEqual(s["delta"], 12.9)
        self.assertEqual(len(s["alternative"]["interval"]), 2)
        self.assertEqual(read(out / "robustness.json"), run["robustness"])
        self.assertIn("robustness/aggregate.json", read(out / "manifest.json")["files"])

    def test_same_sum_different_ids(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE t SET id='10' WHERE id='02'")
            db.commit()
        _, run = self.compute(2)
        c = run["robustness"]["crosscheck"]
        self.assertEqual(c["status"], "unresolved")
        self.assertEqual(c["groups"][0]["mean"], run["summaries"][0]["mean"])
        self.assertEqual([d["rows"] for d in c["differences"] if isinstance(d, dict)], [1, 1])
        self.assertEqual(run["robustness"]["sensitivity"][0]["status"], "ok")

    def test_duplicate_hidden_by_dedup(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO t VALUES ('01','A',10)")
            db.commit()
        _, run = self.compute(2)
        c = run["robustness"]["crosscheck"]
        self.assertFalse(c["raw_equal"])
        self.assertEqual(c["rows"], run["clean_n"])
        self.assertEqual(c["status"], "unresolved")

    def test_reject_changed_evidence_and_summary(self):
        out, run = self.compute()
        run["summaries"][0]["mean"] += 5
        self.assertTrue(check_extras(out, run, self.p))
        run["summaries"][0]["mean"] -= 5
        path = out / "robustness/mirror.csv"
        path.write_text("empty\n")
        issues = check_extras(out, run, self.p)
        self.assertTrue(any("mirror.csv" in s for s in issues), issues)

    def test_ratio_neutral_and_imputation(self):
        self.p["contrasts"][0]["metric"] = "ratio"
        spec = self.p["sensitivity"][0]
        spec["analysis_id"] = "gap"
        spec["rules"].insert(1, {"op": "impute", "field": "x", "method": "median",
                                 "reason": "synthetic alternative"})
        _, run = self.compute()
        s = run["robustness"]["sensitivity"][0]
        self.assertEqual(s["added"], ["p:6"])
        self.assertEqual(s["neutral"], 1)
        self.assertTrue(s["direction_changed"])
        self.assertEqual(s["alternative"]["n"], [2, 3])

    def test_failed_branch_keeps_primary_and_other_branch(self):
        s = self.p["sensitivity"][0]
        self.p["sensitivity"].append({**s, "id": "bad", "rules": [
            {"op": "filter", "field": "g", "test": "eq", "value": "C"}]})
        _, run = self.compute(2)
        a, b = run["robustness"]["sensitivity"]
        self.assertEqual((a["status"], b["status"]), ("ok", "unresolved"))
        self.assertIn("all observations", b["error"])
        self.assertAlmostEqual(run["tests"][0]["effect"], -12.7)

    def test_malformed_and_duplicate_id(self):
        self.p["sensitivity"] += [{"id": "../escape"}, {"id": "Alt"}]
        _, run = self.compute(2)
        self.assertEqual([s["status"] for s in run["robustness"]["sensitivity"]],
                         ["ok", "unresolved", "unresolved"])

    def paired_data(self, conflict=False):
        # Reversed SQLite order, two complete pairs, an unpaired visit and one missing reading.
        rows = [("02", "A", 42), ("01", "B", 12), ("03", "A", 70),
                ("01", "A", 20), ("02", "B", 18), ("04", "B", 10), ("04", "A", -99)]
        if conflict:
            rows.append(("01", "A", -99))
        self.root.joinpath("data.csv").write_text("id,g,x\n" + "".join(
            f"{i},{g},{x}\n" for i, g, x in rows), encoding="utf-8")
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("DELETE FROM t")
            db.executemany("INSERT INTO t VALUES (?,?,?)", reversed(rows))
            db.commit()
        for key in ("rules", "summaries", "contrasts", "sensitivity"):
            del self.p[key]
        self.p["tests"][0].update(method="paired", pair="id", levels=["B", "A"])

    def test_sql_complete_pairs_and_edited_membership(self):
        self.paired_data()
        out, run = self.compute()
        item = run["robustness"]["crosscheck"]["effects"][0]
        self.assertEqual((item["pairs"], item["n"], item["incomplete_keys"]), (2, 4, ["03", "04"]))
        self.assertAlmostEqual(item["effect"], -1.6)
        self.assertEqual([m["key"] for m in item["members"]], ["01", "02"])
        self.assertAlmostEqual(item["members"][0]["difference"], -.8)
        self.assertEqual(item["members"][0]["mirror_rows"], ["m:6", "m:4"])
        path = out / "membership.csv"
        path.write_text(path.read_text(encoding="utf-8").replace("diff,p:1,1", "diff,p:3,1"),
                        encoding="utf-8")
        self.assertTrue(any("mismatch" in x for x in check_extras(out, run, self.p)))

    def test_sql_duplicate_pair_with_missing_value(self):
        self.paired_data(conflict=True)
        _, run = self.compute(2)
        c = run["robustness"]["crosscheck"]
        self.assertEqual(c["status"], "unresolved")
        self.assertIn("duplicate pair/level", str(c["differences"]))
        self.assertEqual(c["effects"], [])

    def test_reject_unverified_cleaning(self):
        self.p["rules"].append({"op": "impute", "field": "x", "method": "median",
                                "reason": "synthetic"})
        _, run = self.compute(2)
        c = run["robustness"]["crosscheck"]
        self.assertEqual(c["status"], "unresolved")
        self.assertIn("impute", c["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
