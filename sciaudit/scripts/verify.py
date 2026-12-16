"""Recompute descriptive results from CSV with the Python standard library."""

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

from common import encode, read, sha


def records(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def close(a, b):
    if a is None or b is None:
        return a is b
    return math.isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-12)


def quantile(values, p):
    h = (len(values) - 1) * p
    lo, hi = math.floor(h), math.ceil(h)
    return values[lo] + (values[hi] - values[lo]) * (h - lo)


def check(out, manifest=True):
    problems = []

    def expect(ok, msg):
        if not ok:
            problems.append(msg)

    if manifest:
        for name, digest in read(out / "manifest.json")["files"].items():
            path = out / name
            expect(path.is_file() and sha(path) == digest, "hash: " + name)
    run, plan = read(out / "run.json"), read(out / "plan.json")
    source = run["sources"][0]
    raw = records(out / "raw" / (source["id"] + ".csv"))
    expect(len(raw) == run["raw_n"], "raw count")
    aligned = records(out / "aligned.csv")
    df = records(out / "cleaned.csv")
    ids = [r["__rid"] for r in df]
    original = [r["__rid"] for r in aligned]
    expect(
        [x.split("+")[0] for x in original] == [f"{source['id']}:{i + 1}" for i in range(len(raw))],
        "raw lineage/order",
    )
    expect(len(set(ids)) == len(ids) == run["clean_n"], "clean count or duplicate lineage")
    changes = records(out / "changes.csv")
    remains = set(original)
    expect(read(out / "steps.json") == run["steps"], "stage log mismatch")
    expect(read(out / "sources.json") == run["sources"], "sources mismatch")
    for step in run["steps"]:
        edits = [r for r in changes if int(r["step"]) == step["step"]]
        touched = {r["rid"] for r in edits}
        expect(
            len(remains) == step["before"]
            and len(touched) == len(edits) == step["affected"]
            and touched <= remains,
            f"stage {step['step']} input",
        )
        expect(
            all(r["action"] == step["action"] and r["rule"] == step["rule"] for r in edits),
            "change rule mismatch",
        )
        if step["action"] == "drop":
            remains -= touched
        expect(len(remains) == step["after"], f"stage {step['step']} output")
    expect(remains == set(ids), "lost or resurrected rows")
    numeric = {
        k for k, v in plan.get("columns", {}).items() if v.get("type") in ("number", "integer")
    }

    def equal(c, a, b):
        if a == "" or a is None or b == "" or b is None:
            return a in ("", None) and b in ("", None)
        return close(a, b) if c in numeric else str(a) == str(b)

    members = records(out / "membership.csv")
    stats = records(out / "statistics.csv") if run["summaries"] else []
    expect(len(stats) == len(run["summaries"]), "statistics table length")
    for s, row in zip(run["summaries"], stats):
        key, field = s["id"], s["field"]
        block = [r for r in df if all(equal(k, r[k], v) for k, v in s["group"].items())]
        vals = sorted(float(r[field]) for r in block if r[field] != "")
        n = len(vals)
        expected = {"n": n, "total": len(block), "missing": len(block) - n}
        for k in ["sum", "mean", "min", "max", "median", "q1", "q3", "iqr", "sd", "se"]:
            expected[k] = None
        if n:
            q1, q3 = quantile(vals, 0.25), quantile(vals, 0.75)
            expected.update(
                sum=math.fsum(vals),
                mean=statistics.mean(vals),
                min=vals[0],
                max=vals[-1],
                median=statistics.median(vals),
                q1=q1,
                q3=q3,
                iqr=q3 - q1,
            )
        if n > 1:
            sd = statistics.stdev(vals)
            expected.update(sd=sd, se=sd / math.sqrt(n))
        expect(
            key == row["id"] and field == row["field"] and json.loads(row["group"]) == s["group"],
            key + " labels",
        )
        for k, v in expected.items():
            expect(close(s[k], v) and close(row[k] or None, v), f"{key}.{k}")
        got = [(m["rid"], int(m["included"])) for m in members if m["id"] == key]
        expect(got == [(r["__rid"], int(r[field] != "")) for r in block], key + " membership")
    for d in run.get("contrasts", []):
        if "error" in d:
            continue
        spec = d["request"]
        y, g = spec["y"], spec["group"]
        samples = [
            [r for r in df if equal(g, r[g], level) and r[y] != ""] for level in spec["levels"]
        ]
        a, b = [statistics.mean(float(r[y]) for r in sample) for sample in samples]
        expect(
            [len(x) for x in samples] == d["n"]
            and close(a, d["means"][0])
            and close(b, d["means"][1]),
            d["id"] + " group means",
        )
        expect(
            close(a - b if d["metric"] == "difference" else a / b, d["value"]),
            d["id"] + " contrast",
        )
        expect(
            [r["__rid"] for sample in samples for r in sample]
            == [m["rid"] for m in members if m["id"] == d["id"]],
            d["id"] + " sample",
        )
    expect(read(out / "tests.json") == run["tests"], "test log mismatch")
    for t in run["tests"]:
        if "error" in t:
            continue
        group = [m["rid"] for m in members if m["id"] == t["id"]]
        expect(
            len(set(group)) == len(group) == t["n"] and set(group) <= remains,
            t["id"] + " test sample",
        )
        expect(
            0 <= t["p"] <= t["p_adjusted"] + 1e-15 and t["p_adjusted"] <= 1,
            t["id"] + " probability",
        )
        if "pairs" in t:
            expect(len(group) == 2 * t["pairs"], t["id"] + " pairs")
    rows = {r["__rid"]: r for r in df}
    for f in run["figures"]:
        name = f["id"]
        base = out / "figures" / name
        data = records(base.with_suffix(".csv"))
        opt = f["request"]
        cols = {opt[k] for k in ("x", "y", "by") if opt.get(k)}
        valid = [r["__rid"] for r in df if all(r[c] != "" for c in cols)]
        expect(
            Counter(valid) == Counter(r["__rid"] for r in data) and len(data) == f["n"],
            name + " sample",
        )
        expect(
            all(
                set(r) == cols | {"__rid"}
                and all(equal(c, r[c], rows[r["__rid"]][c]) for c in cols)
                for r in data
            ),
            name + " plotted cells",
        )
        expect(read(base.with_suffix(".json")) == f, name + " metadata")
        expect(
            base.with_suffix(".png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            and "<svg" in base.with_suffix(".svg").read_text(encoding="utf-8"),
            name + " image",
        )
        if "counts" in f:
            expect(sum(f["counts"]) == len(data), name + " histogram coverage")
    from output import report

    expect((out / "report.md").read_text(encoding="utf-8") == report(run, plan), "report drift")
    return {
        "ok": not problems,
        "issues": problems,
        "recomputed_summaries": len(stats),
        "clean_rows": len(df),
        "verified_plot_tables": len(run["figures"]),
        "scope": "hashes where present; row accounting, sample membership, descriptive statistics, plot data and rendered report text. Review design, inference, image legibility and contract separately.",
    }


def verify(folder, manifest=True):
    try:
        return check(folder, manifest)
    except Exception as exc:
        return {"ok": False, "issues": [f"{type(exc).__name__}: {exc}"]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    result = verify(args.out)
    print(encode(result))
    sys.exit(0 if result["ok"] else 2)
