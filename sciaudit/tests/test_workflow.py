"""Synthetic behavioral checks. Never reads an official case or the network."""

import contextlib
import io
import math
import shutil
import sqlite3
import statistics
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analysis import adjust
from common import read, sha, write
from contract import contract, main, review
from replay import replay
from run import pipeline
from verify import records, verify

SKILL = Path(__file__).resolve().parents[1]


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "source.csv"
        self.data.write_text("id,g,x\n01,A,1\n02,A,3\n03,B,4\n04,B,8\n", encoding="utf-8")
        self.p = {
            "case_id": "lab",
            "sources": [{"id": "obs", "path": "source.csv"}],
            "columns": {"x": {"type": "number"}},
            "summaries": [{"fields": ["x"], "by": ["g"]}],
        }
        self.n = 0

    def execute(self, expected=0, resume=None):
        self.n += 1
        out = self.root / str(self.n)
        plan = self.root / "plan.json"
        write(plan, self.p)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            code = pipeline(Namespace(plan=plan, out=out, resume=resume))
        self.assertEqual(code, expected, log.getvalue())
        state = read(out / "run.json")
        if expected != 1:
            check = verify(out)
            self.assertTrue(check["ok"], check)
        return out, state

    def contract_cli(self, mode, case, out, answers=None):
        args = ["contract.py", mode, "--case", str(case), "--out", str(out)]
        if answers:
            args += ["--answers", str(answers)]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
            return main()

    def test_demo_with_contract(self):
        shutil.copytree(SKILL / "examples", self.root, dirs_exist_ok=True)
        self.p = read(self.root / "plan.json")
        out, r = self.execute()
        self.assertEqual((r["raw_n"], r["clean_n"]), (11, 9))
        self.assertEqual([m["n"] for m in r["summaries"]], [4, 4])
        self.assertAlmostEqual(r["tests"][0]["effect"], 0.7)
        self.assertAlmostEqual(r["tests"][0]["statistic"], 0.7 / math.sqrt((0.2 / 3 + 0.1) / 4))
        self.assertEqual(records(out / "cleaned.csv")[0]["sample"], "001")
        self.assertEqual(
            self.contract_cli("finish", self.root / "case.json", out, self.root / "answers.json"), 0
        )
        prior = sha(out / "result.json")
        write(self.root / "bad.json", {"case_id": "wrong"})
        self.assertEqual(
            self.contract_cli("finish", self.root / "case.json", out, self.root / "bad.json"), 2
        )
        self.assertEqual(prior, sha(out / "result.json"))

    def test_dirty_numeric_does_not_silently_disappear(self):
        self.data.write_text("id,g,x\n01,A,2\n02,A,oops\n03,A,-99\n04,A,9\n05,A,13\n")
        self.p["columns"]["x"].update(missing=["-99"], max=10, range_action="drop")
        out, r = self.execute(1)
        self.assertIn("invalid_number", r["error"])
        self.assertTrue((out / "changes.csv").exists())
        self.p["columns"]["x"]["invalid"] = "null"
        out, r = self.execute()
        self.assertEqual((r["clean_n"], r["summaries"][0]["missing"]), (4, 2))
        self.assertEqual(r["summaries"][0]["mean"], 5.5)

    def test_impute_and_audit(self):
        self.data.write_text("id,g,x\n01,A,2\n02,A,\n03,A,10\n04,A,100\n05,A,4\n06,A,5\n")
        self.p["rules"] = [
            {"op": "outlier", "field": "x"},
            {
                "op": "impute",
                "field": "x",
                "method": "median",
                "reason": "synthetic protocol",
                "by": ["g"],
            },
        ]
        out, r = self.execute()
        self.assertEqual([x["affected"] for x in r["steps"][-2:]], [1, 1])
        self.assertEqual(float(records(out / "cleaned.csv")[1]["x"]), 5)
        self.assertEqual(r["clean_n"], 6)

    def test_sql_and_mirror(self):
        db = self.root / "m.db"
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("create table data(k text,y real)")
            conn.executemany(
                "insert into data values(?,?)", [("04", 8.0), ("03", 4.0), ("02", 3.0), ("01", 1.0)]
            )
            conn.commit()
        old = sha(db)
        self.p["sources"].extend(
            [
                {
                    "path": "m.db",
                    "id": "side",
                    "sql": "SELECT k AS id,y AS x FROM data",
                    "mirror": {"fields": ["id", "x"], "numeric": ["x"]},
                },
                {
                    "path": "m.db",
                    "id": "q",
                    "sql": "SELECT sum(y) AS s FROM data WHERE y>?",
                    "params": [1],
                },
            ]
        )
        out, r = self.execute()
        self.assertTrue(r["sources"][1]["comparison"]["equal"])
        self.assertEqual(float(records(out / "raw/q.csv")[0]["s"]), 15.0)
        self.p["sources"][1]["sql"] += " UNION ALL SELECT '01',1"
        out, r = self.execute(2)
        self.assertEqual(r["sources"][1]["comparison"]["right_only"], 1)
        self.p["sources"] = [{"id": "s", "path": "m.db", "sql": "DELETE FROM data"}]
        out, r = self.execute(1)
        self.assertEqual(r["sources"][0]["status"], "failed")
        self.assertEqual(old, sha(db))
        self.assertTrue((out / "queries/s.sql").exists())

    def test_no_accidental_database(self):
        self.p["sources"] = [{"id": "db", "path": "absent.sqlite", "table": "obs"}]
        out, r = self.execute(1)
        self.assertFalse((self.root / "absent.sqlite").exists())
        self.assertIn("FileNotFoundError", r["error"])

    def test_join_cardinality_and_coverage(self):
        aux = self.root / "extra.tsv"
        aux.write_text("grp\tcode\nA\tab\nB\tbb\nC\tcc\n")
        self.p["sources"].append(
            {"id": "aux", "path": "extra.tsv", "rename": {"grp": "g"}, "join": {"on": ["g"]}}
        )
        out, r = self.execute()
        self.assertEqual(r["sources"][1]["keys"]["right_only"], 1)
        self.assertEqual(records(out / "cleaned.csv")[1]["__rid"], "obs:2+aux:1")
        aux.write_text("grp\tcode\nA\tab\nA\tbb\n")
        out, r = self.execute(1)
        self.assertEqual(r["stage"], "read")

    def test_duplicate_key_conflict(self):
        self.data.write_text("id,g,x\n01,A,1\n01,A,11\n")
        self.p["rules"] = [{"op": "dedup", "keys": ["id"]}]
        out, r = self.execute(1)
        self.assertIn("key_conflict", r["error"])
        self.assertEqual(r["steps"][-1]["affected"], 2)

    def test_invalid_inputs(self):
        for raw in (
            b"",
            b"g,x\n",
            b"g,x\nA,2,3\n",
            b"g,x,x\nA,2,3\n",
            b"h,y\nA,2\n",
            b"g,x\n\xff,2\n",
        ):
            with self.subTest(data=raw):
                self.data.write_bytes(raw)
                out, r = self.execute(1)
                self.assertIn(r["stage"], ("read", "clean"))
                self.assertTrue(r["error"])

    def test_other_formats(self):
        import pandas as pd

        rows = [{"g": "A", "x": 0}, {"g": "A", "x": 1}]
        write(self.root / "rows.json", {"obs": rows})
        pd.DataFrame(rows).to_excel(self.root / "rows.xlsx", index=False)
        (self.root / "nohead.data").write_text("A,0\nA,1\n")
        for path, kw in [
            ("rows.json", {"pointer": "/obs"}),
            ("rows.xlsx", {}),
            ("nohead.data", {"header": None, "names": ["g", "x"]}),
        ]:
            with self.subTest(path=path):
                self.p["sources"] = [{"id": "m", "path": path, **kw}]
                out, r = self.execute()
                self.assertEqual(r["summaries"][0]["mean"], 0.5)

    def test_resume_or_reject(self):
        out, r = self.execute()
        out2, r2 = self.execute(resume=out)
        self.assertTrue(r2["resumed"])
        self.assertEqual(r2["summaries"], r["summaries"])
        self.p["columns"]["x"]["factor"] = 2
        _, bad = self.execute(1, resume=out)
        self.assertIn("incompatible", bad["error"])
        self.p["columns"]["x"].pop("factor")
        (out / "cleaned.csv").write_text("bad\n")
        _, bad = self.execute(1, resume=out)
        self.assertIn("changed", bad["error"])

    def test_unavailable_and_small(self):
        self.data.write_text("id,g,x\n01,A,2\n02,A,2\n03,B,\n")
        self.p["tests"] = [
            {
                "id": "tiny",
                "method": "welch",
                "y": "x",
                "group": "g",
                "levels": ["A", "B"],
                "independent": True,
                "reason": "test",
            },
            {"id": "unknown", "method": "linear", "y": "x", "x": "id"},
        ]
        out, r = self.execute(2)
        self.assertTrue(all("error" in t for t in r["tests"]))
        self.assertIsNone(r["summaries"][1]["mean"])

    def test_pair_alignment(self):
        self.data.write_text("id,g,x\n01,A,10\n02,A,11\n01,B,7\n03,A,20\n02,B,10\n")
        self.p["tests"] = [
            {
                "id": "pt",
                "method": "paired",
                "pair": "id",
                "y": "x",
                "group": "g",
                "levels": ["A", "B"],
                "independent": True,
                "reason": "matched test",
            }
        ]
        out, r = self.execute()
        t = r["tests"][0]
        self.assertEqual((t["pairs"], t["excluded"], t["effect"]), (2, 1, 2.0))
        self.assertEqual(records(out / "exclusions.csv"),
                         [dict(id="pt", rid="obs:4", pair="03", reason="no complete partner")])
        self.assertAlmostEqual(t["statistic"], 2.0)

    def test_regression_and_chart_families(self):
        self.data.write_text("g,x,y\nA,1,1\nA,2,3\nA,3,2\nB,4,6\nB,5,7\nB,6,8\n")
        self.p["columns"]["y"] = {"type": "number"}
        self.p["tests"] = [
            {"id": m, "x": "x", "y": "y", "method": m, "independent": True, "reason": "synthetic"}
            for m in ("linear", "pearson", "spearman")
        ]
        self.p["plots"] = [
            {"id": k, "kind": k, "y": "y", **extra}
            for k, extra in [
                ("scatter", {"x": "x", "by": "g"}),
                ("line", {"x": "x"}),
                ("hist", {}),
                ("bar", {"x": "x"}),
                ("box", {"x": "g"}),
            ]
        ]
        out, r = self.execute()
        self.assertEqual(len(r["figures"]), 5)
        self.assertAlmostEqual(
            r["tests"][0]["effect"],
            statistics.linear_regression(list(range(1, 7)), [1, 3, 2, 6, 7, 8]).slope,
        )

    def test_family_adjustment(self):
        rows = [{"request": {}, "p": p} for p in [0.05, 0.001, 0.03]]
        adjust(rows, "holm")
        self.assertEqual([t["p_adjusted"] for t in rows], [0.06, 0.003, 0.06])
        adjust(rows, "bh")
        self.assertAlmostEqual(rows[-1]["p_adjusted"], 0.045)

    def test_contract_variants(self):
        self.assertEqual(contract(["x", "y"]), ["x", "y"])
        self.assertEqual(
            contract({"required_fields": [{"name": "x"}], "fields": {"z": "count"}}), ["x", "z"]
        )
        self.assertEqual(contract({"schema": {"properties": {"a": {}, "b": {}}}}), ["a", "b"])
        self.assertTrue(review({"case_id": "q"}, {"case_id": "p", "output_contract": ["x"]}, ["x"]))

    def test_replay_snapshot(self):
        out, _ = self.execute()
        self.data.write_text("changed input")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(replay(out, self.root / "second"), 0)
        self.assertTrue(read(self.root / "second" / "replay_check.json")["identical"])
        (out / "snapshots/obs.csv").write_text("tampered")
        with self.assertRaises(ValueError):
            replay(out, self.root / "invalid")

    def test_contrasts_and_zero_denominator(self):
        self.data.write_text("id,g,x\n01,A,-1\n02,A,1\n03,B,4\n04,B,8\n")
        self.p["contrasts"] = [
            {"id": k, "y": "x", "group": "g", "levels": ["B", "A"], "metric": k}
            for k in ("difference", "ratio")
        ]
        out, r = self.execute(2)
        self.assertEqual(r["contrasts"][0]["value"], 6)
        self.assertIn("zero denominator", r["contrasts"][1]["error"])

    def test_categorical_and_multiarm(self):
        self.data.write_text(
            "g,x,h\n"
            + "".join(f"{g},{i + j},{i % 2}\n" for j, g in enumerate("AB") for i in range(14))
        )
        self.p["tests"] = [
            {"id": k, "method": k, "x": "g", "y": "h", "independent": True, "reason": "test"}
            for k in ("fisher", "chi2")
        ]
        self.p["tests"] += [
            {
                "id": k,
                "method": k,
                "group": "g",
                "levels": ["A", "B"],
                "y": "x",
                "independent": True,
                "reason": "test",
            }
            for k in ("anova", "kruskal", "mannwhitney")
        ]
        out, r = self.execute()
        self.assertEqual(r["tests"][1]["min_expected"], 7)
        self.assertEqual(r["tests"][0]["effect"], 1.0)
        self.assertEqual(r["tests"][3]["n"], 28)
        self.assertGreater(r["tests"][3]["statistic"], 0)
        self.assertLess(r["tests"][-1]["effect"], 0)

    def test_missing_permissions_are_reported(self):
        with patch("prepare.snapshot", side_effect=PermissionError("simulated unreadable source")):
            _, r = self.execute(1)
        self.assertIn("PermissionError", r["sources"][0]["error"])

    def test_repeated_numeric_and_zero_groups(self):
        self.data.write_text("g,x\n" + "".join(f"{i % 4},{i % 11}\n" for i in range(1200)))
        self.p["columns"]["g"] = {"type": "integer"}
        out, r = self.execute()
        out2, r2 = self.execute()
        self.assertEqual(r["summaries"], r2["summaries"])
        self.assertEqual(r["clean_n"], 1200)
        self.assertEqual(sha(out / "cleaned.csv"), sha(out2 / "cleaned.csv"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
