"""Construction-time faults, readback failures and accepted alternative presentations."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from common import read, write, sha
from contract import finalize, review, scan
from delivery import check_target, file_hash, resolve
from output import report
from run import pipeline
from verify import verify


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.temp = Path(tmp.name)
        cls.base = cls.temp / "complete"
        cls.case = ROOT / "examples/case.json"
        cls.plan = ROOT / "examples/plan.json"
        with contextlib.redirect_stdout(io.StringIO()) as log:
            rc = pipeline(Namespace(plan=cls.plan, out=cls.base, resume=None))
        if rc:
            raise RuntimeError(log.getvalue())

    def setUp(self):
        self.folder = self.temp / self._testMethodName
        shutil.copytree(self.base, self.folder)
        self.answers = read(self.folder / "bindings.json")
        self.run = read(self.folder / "run.json")
        self.cfg = read(self.plan)

    def fail_binding(self, field, value, reason):
        prior = sha(self.folder / "result.json")
        self.answers[field] = value
        out = finalize(self.case, self.folder, answers=self.answers)
        self.assertIn(reason, " ".join(out["issues"]))
        self.assertEqual(sha(self.folder / "result.json"), prior)

    def test_correct(self):
        self.assertEqual(finalize(self.case, self.folder, check=True)["issues"], [])
        self.assertAlmostEqual(read(self.folder / "result.json")["difference_cm"], .7)

    def test_permuted(self):
        self.answers["groups"] = self.run["summaries"][::-1]
        self.assertFalse(finalize(self.case, self.folder, answers=self.answers)["issues"])

    def test_wrong_metric(self):
        self.fail_binding("difference_cm", {"$from": "/summaries/0/mean"}, "target difference_cm")

    def test_missing_evidence(self):
        self.fail_binding("evidence", ["nonexisting.csv"], "file nonexisting.csv")

    def test_missing_groups(self):
        self.fail_binding("groups", [], "target groups")

    def test_missing_file(self):
        case = read(self.case)
        case["output_contract"] = {
            "required_fields": list(case["output_contract"]["properties"]),
            "required_files": ["missing-figure.png"]}
        fake = self.temp / "more.json"
        write(fake, case)
        out = finalize(fake, self.folder, answers=self.answers)
        self.assertIn("file missing-figure.png", " ".join(out["issues"]))

    def reject_before_hash(self):
        result = verify(self.folder, manifest=False)
        self.assertFalse(result["ok"], result)
        self.assertTrue(finalize(self.case, self.folder, check=True)["issues"])

    def test_wrong_probability(self):
        self.run["tests"][0].update(p=.72, p_adjusted=.72)
        write(self.folder / "tests.json", self.run["tests"])
        write(self.folder / "run.json", self.run)
        write(self.folder / "report.md", report(self.run, self.cfg))
        self.reject_before_hash()

    def test_wrong_interval(self):
        fig = self.run["figures"][0]
        fig["half_widths"][0] = 25.
        write(self.folder / "figures/lengths.json", fig)
        write(self.folder / "run.json", self.run)
        self.reject_before_hash()

    def test_broken_image(self):
        img = self.folder / "figures/lengths.png"
        img.write_bytes(img.read_bytes()[:8])
        self.reject_before_hash()

    def test_nested_null_and_empty(self):
        case = {"case_id": "Z", "output_contract": {"schema": {
            "properties": {"stats": {"type": "object", "required": ["mean"],
                "properties": {"mean": {"type": ["number", "null"]}}}, "errors": {"type": "array"}}}}}
        good = {"case_id": "Z", "stats": {"mean": None}, "errors": []}
        self.assertFalse(review(good, case, ["stats", "errors"]))
        good["stats"] = {}
        self.assertTrue(review(good, case, ["stats", "errors"]))

    def test_direction_unit_and_denominator(self):
        spec = self.cfg["delivery"]["targets"]["difference_cm"]
        for wrong in ({"levels": ["East", "West"]}, {"unit": "mm"}, {"n": [4, 5]}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                check_target({**spec, **wrong}, .7, self.cfg, self.run, self.folder)

    def test_named_group_and_rounding(self):
        val = resolve({"$summary": {"field": "length", "stat": "mean",
                                    "group": {"zone": "West"}}}, self.run)
        self.assertAlmostEqual(val, 2.2)
        self.assertEqual(resolve({"$round": [{"$metric": "D1.effect"}, 3]}, self.run), .7)

    def test_stale_scan_and_escape(self):
        with self.assertRaises(ValueError):
            scan(self.case, self.folder, ["case_id"])
        with self.assertRaises(ValueError):
            file_hash(self.folder, "../complete/report.md")
        self.fail_binding("difference_cm", {"$metric": "bogus.effect"}, "binding")

    def test_hidden_cleaning_change(self):
        p = self.folder / "cleaned.csv"
        write(p, p.read_text(encoding="utf-8").replace("001,East", "101,East", 1))
        result = verify(self.folder, manifest=False)
        self.assertIn("audit log", " ".join(result["issues"]))

    def test_partial_submission_no_fabrication(self):
        p = self.temp / "subset.json"
        case = self.temp / "subset-case.json"
        write(case, {"case_id": "partial-study", "output_contract": ["status", "estimate", "limits"]})
        write(p, {"case_id": "partial-study", "case": case.name,
                  "sources": [{"id": "main", "path": str(self.plan.parent / "measurements.csv")},
                              {"id": "absent", "path": "absent.csv", "optional": True}],
                  "columns": {"reading_mm": {"type": "number", "missing": ["NA"]}},
                  "summaries": [{"fields": ["reading_mm"]}],
                  "delivery": {"bindings": {"status": {"$from": "/status"},
                    "estimate": {"$summary": {"field": "reading_mm", "stat": "mean"}},
                    "limits": "Raw mean only. Second source unavailable."}}})
        out = self.temp / "subset"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pipeline(Namespace(plan=p, out=out, resume=None)), 2)
        self.assertEqual(read(out / "result.json")["status"], "partial")
        self.assertIsInstance(read(out / "result.json")["estimate"], float)
        bad = read(out / "bindings.json")
        bad["status"] = "ok"
        self.assertTrue(finalize(case, out, answers=bad)["issues"])

    def test_multiple_raw_issues(self):
        raw = self.temp / "mixed.csv"
        write(raw, "id,g,x\n01,A,1\n01,B,bad\n")
        p = self.temp / "pre.json"
        write(p, {"case_id": "synthetic", "sources": [{"id": "m", "path": raw.name}],
                  "columns": {"x": {"type": "number"}, "z": {"type": "text"}},
                  "rules": [{"op": "dedup", "keys": ["id"]}]})
        d = self.temp / "problem"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pipeline(Namespace(plan=p, out=d, resume=None)), 1)
        counts = read(d / "preflight.json")["counts"]
        self.assertEqual(counts, {"missing_column": 1, "key_conflict": 1, "invalid": 1})

    def test_generated_file_map_and_replacement(self):
        p = self.temp / "file_map.json"
        for name in ("case", "dictionary"):
            self.cfg[name] = str(self.plan.parent / self.cfg[name])
        self.cfg["sources"][0]["path"] = str(self.plan.parent / "measurements.csv")
        self.cfg["delivery"]["file_map"] = {"final/summary.md": "report.md"}
        write(p, self.cfg)
        d = self.temp / "fresh"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pipeline(Namespace(plan=p, out=d, resume=None)), 0)
        self.assertEqual(sha(d / "final/summary.md"), sha(d / "report.md"))
        write(d / "final/summary.md", "earlier result")
        self.assertTrue(finalize(self.case, d, check=True)["issues"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
