"""Synthetic plot cohort and report readback tests, including pre-manifest faults."""
import contextlib
import io
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import read, write
from output import report
from readback import check_report
from run import pipeline
from verify import records, verify


@contextlib.contextmanager
def preserve(*files):
    copies = {f: f.read_bytes() for f in files}
    try:
        yield
    finally:
        for file, content in copies.items():
            file.write_bytes(content)


class Publication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)

        def run_case(name, text, **opts):
            raw = root / f"{name}.csv"
            write(raw, text)
            plan = root / f"{name}.json"
            write(plan, dict(case_id=name, sources=[dict(id="obs", path=raw.name)],
                             columns={"y": {"type": "number", "unit": "cm"}}, **opts))
            out = root / name
            with contextlib.redirect_stdout(io.StringIO()) as log:
                code = pipeline(Namespace(plan=plan, out=out, resume=None))
            if code != 0:
                raise RuntimeError(log.getvalue())
            return out

        cls.paired = run_case(
            "profiles",
            "id,g,y\n01,before,1\n02,after,6\n03,before,4\n02,before,3\n"
            "01,after,3\n04,before,2\n03,after,8\n",
            tests=[dict(id="change", method="paired", pair="id", group="g", y="y",
                        levels=["after", "before"], independent=True, reason="matched subjects")],
            plots=[dict(id="pair", kind="paired", x="g", y="y", analysis_id="change", order=["before", "after"]),
                   dict(id="matched", kind="box", x="g", y="y", analysis_id="change"),
                   dict(id="all", kind="box", x="g", y="y"),
                   dict(id="bins", kind="hist", y="y", analysis_id="change", bins=[1, 3, 6, 8])],
            primary_id="change", limitations=["合成样例", "仅对完整配对解释"]
        )
        cls.independent = run_case(
            "independent", "g,y\nb,11\na,2\na,4\nb,7\na,6\nb,15\n",
            summaries=[dict(by=["g"], fields=["y"])], independent_rows=True,
            plots=[dict(id="errors", kind="mean_ci", x="g", y="y")],
        )

    def assert_issue(self, out, text):
        check = verify(out, manifest=False)
        self.assertFalse(check["ok"], check)
        self.assertIn(text, "\n".join(check["issues"]))

    def test_unmatched_member_and_bound_histogram(self):
        out = self.paired
        self.assertTrue(verify(out)["ok"])
        expected = {f"obs:{i}" for i in (1, 2, 3, 4, 5, 7)}
        for name in ("pair", "matched", "bins"):
            self.assertEqual({r["__rid"] for r in records(out / f"figures/{name}.csv")}, expected)
        self.assertEqual(len(records(out / "figures/all.csv")), 7)
        hist = read(out / "figures/bins.json")
        self.assertEqual(hist["counts"], [1, 3, 2])
        self.assertEqual(hist["heights"], [0.5, 1, 1])
        self.assertEqual(hist["y_label"], "Count per cm")
        self.assertEqual(read(out / "figures/pair.json")["levels"], ["before", "after"])
        text = (out / "report.md").read_text(encoding="utf-8")
        for phrase in ("after 减 before", "3 cm", "6/7 行", "完整配对 3 对", "仅对完整配对解释"):
            self.assertIn(phrase, text)

    def test_summary_and_plot_widths(self):
        out = self.independent
        f = read(out / "figures/errors.json")
        self.assertEqual(f["means"], [4.0, 11.0])
        self.assertAlmostEqual(f["half_widths"][0], 4.30265272975 * 2 / 3**0.5)
        with preserve(out / "statistics.csv", out / "run.json", out / "report.md"):
            run = read(out / "run.json")
            run["summaries"][0]["mean_ci95"] = [3, 5]
            write(out / "run.json", run)
            write(out / "report.md", report(run, read(out / "plan.json")))
            self.assert_issue(out, "S001.mean_ci95")

    def test_altered_aggregates_before_manifest(self):
        for out, name, key, value, issue in [
            (self.independent, "errors", "half_widths", [25, 25], "95% CI"),
            (self.independent, "errors", "means", [0, 11], "mean"),
            (self.paired, "matched", "quartiles", [[0, 0, 0]] * 2, "quartiles"),
            (self.paired, "bins", "counts", [2, 3, 1], "bin edges/counts/members"),
            (self.paired, "bins", "heights", [1, 3, 2], "bin heights"),
            (self.paired, "bins", "bin_members", [[], [], []], "bin edges/counts/members"),
            (self.paired, "pair", "pairs", 4, "complete paired profiles"),
            (self.paired, "matched", "y_label", "y (mm)", "axis labels"),
        ]:
            meta = out / f"figures/{name}.json"
            with self.subTest(key=key), preserve(out / "run.json", meta):
                r = read(out / "run.json")
                f = next(d for d in r["figures"] if d["id"] == name)
                f[key] = value
                write(meta, f)
                write(out / "run.json", r)
                self.assert_issue(out, issue)

    def test_truncated_and_swapped_graphics(self):
        out = self.paired
        for ext, payload in (("png", b"\x89PNG\r\n\x1a\n"), ("svg", b"<svg>"),
                             ("png", (out / "figures/all.png").read_bytes()),
                             ("svg", (out / "figures/all.svg").read_bytes())):
            f = out / f"figures/pair.{ext}"
            with self.subTest(ext=ext), preserve(f):
                f.write_bytes(payload)
                self.assert_issue(out, "pair figure")

    def test_readback_independent_of_report_renderer(self):
        out = self.paired
        body = (out / "report.md").read_text(encoding="utf-8")
        r, plan = read(out / "run.json"), read(out / "plan.json")
        for a, b in [("3 cm", "3 mm"), ("6/7 行", "7/7 行"), ("完整配对 3 对", "完整配对 6 对"),
                     ("after 减 before", "before 减 after")]:
            with self.subTest(a=a):
                self.assertTrue(check_report(body.replace(a, b), r, plan))
        out = self.independent
        body = (out / "report.md").read_text(encoding="utf-8")
        altered = body.replace("|4|", "|14|", 1)
        self.assertIn("report summary S001", check_report(
            altered, read(out / "run.json"), read(out / "plan.json")))

    def test_missing_group_even_if_outputs_agree(self):
        out = self.independent
        with preserve(*(out / name for name in ("statistics.csv", "membership.csv", "run.json", "report.md"))):
            r = read(out / "run.json")
            r["summaries"].pop()
            for f in (out / "statistics.csv", out / "membership.csv"):
                write(f, "".join(l for l in f.read_text(encoding="utf-8").splitlines(True)
                                 if not l.startswith("S002,")))
            write(out / "run.json", r)
            write(out / "report.md", report(r, read(out / "plan.json")))
            self.assert_issue(out, "missing or extra summary")


if __name__ == "__main__":
    unittest.main(verbosity=2)
