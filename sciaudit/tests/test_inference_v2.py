"""Inference checks from synthetic records and analytical reference values."""
import math
import sys
import tempfile
import unittest
import warnings
from collections import Counter
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analysis import analyze, inference
from common import read, write
from inputs import save_csv
from recompute import _same, _target, check_inference


def spec(method, **kwargs):
    return dict(id=method, method=method, y="y", independent=True,
                reason="independent synthetic units", **kwargs)


class TestInference(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def execute(self, data, specs, mode="holm"):
        frame = pd.DataFrame(data)
        frame.insert(0, "__rid", [f"z:{i}" for i in range(len(frame))])
        self.plan = {"columns": {k: {"type": "number"} for k in frame.select_dtypes("number")},
                     "tests": specs, "adjust": mode}
        save_csv(frame, self.out / "cleaned.csv")
        state = {"status": "ok"}

        def note(kind, message):
            if kind == "unresolved":
                state["status"] = "partial"

        analyze(frame, self.plan, self.out, state, note)
        write(self.out / "state.json", state)
        self.state = read(self.out / "state.json")
        self.assertEqual([], check_inference(self.out, self.state, self.plan))
        return self.state["tests"]

    def detect(self, index, key, value):
        bad = deepcopy(self.state)
        bad["tests"][index][key] = value
        issues = check_inference(self.out, bad, self.plan)
        self.assertTrue(any("." + key in item for item in issues), issues)

    def test_welch_direction_and_ci(self):
        data = {"g": list("AAABBB"), "y": [1, 2, 3, 2, 4, 6]}
        a, b = self.execute(data, [
            dict(spec("welch", group="g", levels=list(order)), id=order) for order in ("AB", "BA")])
        self.assertEqual(a["effect"], -2)
        self.assertAlmostEqual(a["df"], 50 / 17)
        self.assertAlmostEqual(a["statistic"], -2 / math.sqrt(5/3))
        self.assertAlmostEqual(a["p"], b["p"])
        self.assertAlmostEqual(a["interval"][0], -b["interval"][1])
        for key in ("effect", "interval", "statistic", "request"):
            self.detect(0, key, b[key])
        self.detect(0, "p", .72)
        self.detect(0, "df", 4)
        self.detect(0, "p_adjusted", .72)

    def test_pair_keys_complete_only(self):
        data = {"subject": ["03","02","01","04","03","01","02"],
                "visit": ["A","B","A","A","B","B","A"], "y": [7,5,3,99,4,2,7]}
        req = [spec(m, group="visit", levels=["A","B"], pair="subject", unit_id="subject")
               for m in ("paired","wilcoxon")]
        a, b = self.execute(data, req)
        self.assertEqual((a["pairs"], a["incomplete_pairs"], a["n"]), (3,1,6))
        self.assertEqual(a["group_diagnostics"][0]["n"], 3)
        self.assertAlmostEqual(a["statistic"], math.sqrt(12))
        self.assertAlmostEqual(a["p"], 1-math.sqrt(6/7))
        self.assertEqual(b["statistic"], 0)
        self.assertEqual(b["effect"], 2)
        self.detect(0, "p", .45)
        self.detect(0, "interval", [-2, 2])
        self.detect(0, "pairs", 2)
        self.detect(1, "statistic", 2)
        path = self.out / "membership.csv"
        text = path.read_text(encoding="utf-8").replace("paired,z:0,", "paired,z:3,")
        path.write_text(text, encoding="utf-8")
        self.assertIn("paired.membership", str(check_inference(self.out, self.state, self.plan)))

    def test_pair_duplicates_even_when_missing(self):
        data = {"k":["1","1","2","2","1"], "g":list("ABABA"), "y":[2,1,4,2,None]}
        t, = self.execute(data, [spec("paired", pair="k", group="g", levels=["A","B"])])
        self.assertIn("ambiguous pair", t["error"])

    def test_three_groups_known_f(self):
        # All three variances are one. Classical F(2,6) = 27; Welch F(2,4) = 162/7.
        specs = [spec(m, group="g", levels=[1,2,3])
                 for m in ("anova","welch_anova","kruskal")]
        a, w, k = self.execute({"g":[1,2,3]*3,"y":[1,4,7,2,5,8,3,6,9]}, specs)
        self.assertAlmostEqual(a["p"], .001)
        self.assertAlmostEqual(w["statistic"], 162/7)
        self.assertAlmostEqual(w["p"], (7/88)**2)
        self.assertAlmostEqual(w["effect"], .9)
        self.assertAlmostEqual(w["df"][1], 4)
        self.assertAlmostEqual(k["statistic"], 7.2)
        self.detect(1, "p", a["p"])
        self.detect(1, "df", a["df"])
        self.detect(2, "statistic", 0)

    def test_family_unavailable_and_separate(self):
        data = {"g": list("AAABBBCCC"), "y": [1,2,3,4,5,6,8,8,8]}
        req = [spec(m, group="g", levels=list("ABC")) for m in ("anova","welch_anova")]
        req += [spec("welch", group="g", levels=["A","B"], family="other")]
        for mode in ("none","holm","bh"):
            a,w,b = self.execute(data, req, mode)
            self.assertIn("variance", w["error"])
            self.assertNotIn("p", w)
            self.assertEqual(a["family_size"], 2)
            self.assertAlmostEqual(a["p_adjusted"], a["p"]*(1 if mode=="none" else 2))
            self.assertEqual(b["p"], b["p_adjusted"])
            self.detect(0, "family_size", 1)
            self.detect(0, "p_adjusted", 1)

    def test_linear_diagnostics_and_rank_ties(self):
        data = {"x":[0,1,2,3,4,10,None], "y":[1,2,3,3,4,24,10]}
        for mode in ("holm", "bh"):
            lin, pear, spe = self.execute(data, [spec(m,x="x")
                                                for m in ("linear","pearson","spearman")], mode)
            self.assertIn("z:5", lin["diagnostics"]["review_rows"])
            self.assertAlmostEqual(lin["r2"], pear["effect"]**2)
            self.assertEqual(spe["n"], 6)
            self.detect(0, "diagnostics", {})
            self.detect(0, "effect", -lin["effect"])
            self.detect(1, "interval", [0., .5])
            self.detect(2, "p", .9)

    def test_perfect_correlation(self):
        a,b,c = self.execute({"x":[1,2,3], "y":[3,2,1]}, [
            spec(m,x="x") for m in ("pearson","spearman","linear")])
        self.assertAlmostEqual(a["effect"], -1)
        self.assertAlmostEqual(b["effect"], -1)
        self.assertIn("error", c)

    def test_nearly_exact_slope_and_offset(self):
        # Alternating errors are orthogonal to both intercept and centered x.
        x = [-3, -1, 1, 3]
        y = [1000 + 2*v + e*1e-6 for v,e in zip(x,[1,-1,-1,1])]
        lin, = self.execute({"x":x, "y":y}, [spec("linear", x="x")])
        self.assertAlmostEqual(lin["effect"], 2)
        self.assertAlmostEqual(lin["stderr"], 1e-6/math.sqrt(10), places=13)

    def test_tables_and_ties(self):
        data = {"x":["001"]*12+["002"]*12, "y": list("AAAAABBBBBBB"*2)}
        a,b = self.execute(data, [spec(m, x="x") for m in ("chi2","fisher")])
        self.assertEqual(a["expected"], [[5,7],[5,7]])
        self.assertAlmostEqual(b["effect"], 1)
        self.detect(1, "row_labels", ["1","2"])
        self.detect(0, "expected", [[6,6],[6,6]])
        u,k = self.execute({"g":list("AAAAABBBBB"), "y":[1,2,2,4,7,3,2,2,8,9]},
                           [spec(m,group="g",levels=["A","B"]) for m in ("mannwhitney","kruskal")])
        self.assertLess(u["effect"], 0)
        self.assertGreater(k["statistic"], 0)
        self.detect(0, "statistic", 12)


def stress():
    """Seeded numerical stress test only, not a substitute for an end-to-end run."""
    rng = np.random.default_rng(241615)
    skipped = Counter()
    verified = 0
    methods = ("pearson", "spearman", "linear", "welch", "anova", "welch_anova",
               "kruskal", "paired", "mannwhitney", "wilcoxon", "chi2", "fisher")
    for i in range(90):
        n = int(rng.integers(3, 30))
        a = rng.normal(0, 1, (n * 2, 2)).round(i % 6)
        if i % 10 == 0:
            a[:, 1] = a[:, 0]
        if i % 11 == 0:
            a[:, 1] = np.round(a[:, 0] * 4.6 + rng.normal(0, .001, n*2), 5)
        if i % 13 == 0:
            a[:, 1] = np.round(a[:, 0] * 2 + 1000., 3)
        if i % 15 == 0:
            a[:, 1] += 1e6
        df = pd.DataFrame({"x": a[:, 0], "y": a[:, 1], "g": list("AB") * n,
                           "p": [str(j // 2) for j in range(n*2)],
                           "h": rng.choice(list("CD"), n * 2), "__rid": list(map(str,range(n*2)))})
        records = df.to_dict("records")
        for method in methods:
            req = spec(method)
            if method in ("linear", "pearson", "spearman"):
                req.update(x="x")
            elif method in ("chi2", "fisher"):
                req.update(x="g", y="h")
            else:
                req.update(group="g", levels=["A","B"])
                if method in ("paired", "wilcoxon"):
                    req.update(pair="p")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    actual, ids = inference(df, req)
            except ValueError as exc:
                expected = {"linear": "residual variance", "welch_anova": "positive finite variance",
                            "chi2": "sparse expected cells"}
                if method not in expected or expected[method] not in str(exc):
                    raise
                skipped[method] += 1
                continue
            target, members = _target(req, records)
            if not _same(actual, target) or Counter((rid, "1") for rid in ids) != members:
                raise AssertionError(f"round {i}, {method}: {actual} vs {target}")
            verified += 1
    print("seed 241615, 90 rounds x 12 methods; verified", verified,
          "not estimable or sparse", dict(skipped))


if __name__ == "__main__":
    if "--stress" in sys.argv:
        sys.argv.remove("--stress")
        stress()
    unittest.main(verbosity=2)
