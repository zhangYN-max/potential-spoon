"""Independently check tabular data, inferential results, report text and figures."""

import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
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
            expect(path.resolve().is_relative_to(out.resolve()) and path.is_file() and sha(path) == digest, "hash: " + name)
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
        # Identity in exported cells and group keys must survive a CSV round trip.
        # Only derived statistics may differ by numerical tolerance.
        return float(a) == float(b) if c in numeric else str(a) == str(b)

    # Replay cell edits independently, including strings and unanalysed columns.
    # A correct row count alone does not prove that values survived cleaning.
    state = {row["__rid"]: row.copy() for row in aligned}
    for left, merged in zip(raw, aligned, strict=True):
        expect(all(merged[plan["sources"][0].get("rename", {}).get(c, c)] == v
                   for c, v in left.items()), "alignment " + merged["__rid"])
    step_numbers = {s["step"] for s in run["steps"]}
    for edit in changes:
        rid, col, rule = edit["rid"], edit["field"], edit["rule"]
        row = state[rid]
        expect(int(edit["step"]) in step_numbers, f"unregistered edit {rid}")
        if col:
            expect(row[col] == edit["old"], f"old value {rid}.{col}")
        if edit["action"] == "drop":
            del state[rid]
        elif edit["action"] in ("replace", "null"):
            if edit["action"] == "null":
                expect(edit["new"] == "", f"null edit {rid}.{col}")
            elif rule in ("parse_number", "parse_integer"):
                opt = plan["columns"][col]
                converted = float(row[col])*float(opt.get("factor", 1)) + float(opt.get("offset", 0))
                expect(close(converted, edit["new"]), f"unit conversion {rid}.{col}")
            row[col] = edit["new"]
        elif edit["action"] == "flag":
            expect(edit["new"] == edit["old"], "flag changed data " + rid)
    expect(list(state) == ids, "edited row order differs")
    for row in df:
        rid = row["__rid"]
        expect(state[rid] == row, "value not justified by audit log " + rid)
    members = records(out / "membership.csv")
    per_result = defaultdict(list)
    for m in members:
        per_result[m["id"]].append((m["rid"], m["included"]))
    all_ids = [v["id"] for key in ("summaries", "tests", "contrasts") for v in run.get(key, [])]
    expect(len(all_ids) == len(set(all_ids)) and set(per_result) <= set(all_ids), "analysis IDs")
    # Derive the entire requested set of field/group combinations from the cleaned records.
    blocks = {}
    requested = Counter()
    for task in plan.get("summaries", []):
        by = task.get("by", [])
        if isinstance(by, str):
            by = [by]
        grouped = defaultdict(list) if by else {(): df}
        if by:
            for r in df:
                labels = tuple((c, None if r[c] == "" else float(r[c]) if c in numeric else r[c]) for c in by)
                grouped[labels].append(r)
        blocks.update(grouped)
        requested.update((field, labels) for labels in grouped for field in task["fields"])
    supplied = Counter((r["field"], tuple(r["group"].items())) for r in run["summaries"])
    expect(requested == supplied, "missing or extra summary field/group")
    stats = records(out / "statistics.csv") if run["summaries"] else []
    expect(len(stats) == len(run["summaries"]), "statistics table length")
    for s, row in zip(run["summaries"], stats):
        key, field = s["id"], s["field"]
        block = blocks.get(tuple(s["group"].items()), [])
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
            key == row["id"] and field == row["field"] and json.loads(row["group"]) == s["group"]
            and row["unit"] == s["unit"] == plan["columns"][field].get("unit", ""),
            key + " labels",
        )
        for k, v in expected.items():
            expect(close(s[k], v) and close(row[k] or None, v), f"{key}.{k}")
        targets = None
        if n > 1 and plan.get("independent_rows") is True and expected["se"] > 0:
            from scipy.stats import t

            width = t.isf(0.025, n - 1) * expected["se"]
            targets = [expected["mean"] - width, expected["mean"] + width]
        # v1 sometimes wrote numpy's scalar wrapper in this one CSV column.
        text = re.sub(r"np\.float64\(([-+.0-9eE]+)\)", r"\1", row["mean_ci95"])
        for ci in (s["mean_ci95"], json.loads(text) if text else None):
            expect(
                ci is None if targets is None else
                isinstance(ci, list) and len(ci) == 2 and all(close(x, y) for x, y in zip(ci, targets)),
                key + ".mean_ci95",
            )
        got = per_result[key]
        expect(got == [(r["__rid"], "1" if r[field] else "0") for r in block], key + " membership")
    expect([c["request"] for c in run.get("contrasts", [])] == plan.get("contrasts", []),
           "contrasts differ from plan")
    for d in run.get("contrasts", []):
        if "error" in d:
            continue
        spec = d["request"]
        expect(d["id"] == spec["id"] and d["metric"] == spec.get("metric", "difference"),
               d["id"] + " comparison definition")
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
            [(r["__rid"], "1") for sample in samples for r in sample] == per_result[d["id"]],
            d["id"] + " sample",
        )
    expect(read(out / "tests.json") == run["tests"], "test log mismatch")
    excluded = records(out / "exclusions.csv")
    expect(all(r["reason"] for r in excluded), "missing exclusion reason")
    requested_exclusions = Counter()
    for t in run["tests"]:
        if "error" in t:
            continue
        group = [m["rid"] for m in members if m["id"] == t["id"] and m["included"] == "1"]
        requested_exclusions.update((t["id"], key) for key in remains.difference(group))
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
    expect(Counter((r["id"], r["rid"]) for r in excluded) == requested_exclusions,
           "exclusion ledger and analysis cohorts differ")
    from readback import check_figure, check_report
    from recompute import check_inference
    from robustness import check_extras

    problems.extend(check_inference(out, run, plan))
    problems.extend(check_extras(out, run, plan))
    planned = [p["id"] for p in plan.get("plots", [])]
    rendered = [f["id"] for f in run["figures"]]
    if run["status"] == "ok":
        expect(planned == rendered, "missing or unexpected plots")
    for f in run["figures"]:
        try:
            problems.extend(check_figure(out, f, plan, df, members, records, close, equal))
        except Exception as exc:
            problems.append(f"{f['id']} figure: {type(exc).__name__}: {exc}")
    body = (out / "report.md").read_text(encoding="utf-8")
    problems.extend(check_report(body, run, plan))
    # Extra drift guard for narrative not covered by numerical readback.
    from output import report

    expect(body == report(run, plan), "report drift")
    return {
        "ok": not problems,
        "issues": problems,
        "recomputed_summaries": len(stats),
        "clean_rows": len(df),
        "verified_plot_tables": len(run["figures"]),
        "scope": "Row accounting, descriptive statistics, inference checks, plot samples and aggregates, PNG/SVG decoding, report values and optional hashes. Inspect design, scientific interpretation, visual legibility and delivery separately.",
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
