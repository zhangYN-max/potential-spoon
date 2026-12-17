"""Offline script comparison. Run with python tests/benchmark_v2.py --v1 PATH_TO_V1.

Three synthetic tasks, three permutations each, three conditions. The stdlib
calculation supplies reference numbers and row IDs only. It is neither an Agent
nor a competing report generator. All plans are handwritten. We use built-in
box plots for both versions, without a custom postprocessor for v1.
"""
import argparse
import csv
import json
import math
import random
import statistics as stats
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

V2 = Path(__file__).resolve().parents[1]
TASKS = ("mirror", "paired", "flags")
FILES = ["report.md", "membership.csv", "tests.json", "figures/main.png",
         "figures/main.csv", "figures/main.json", "figures/main.svg"]


def save(path, value):
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def fixture(root, task, seed):
    source = [dict(id="obs", path="obs.csv")]
    columns = {"y": dict(type="number", missing=["NA"])}
    rules = []
    test = dict(id="Y", y="y", independent=True, unit_id="uid",
                reason="Independent synthetic units identified by uid")
    if task == "mirror":
        # Different IDs with identical readings are distinct. Repeat one whole row.
        rows = [(i, "A" if i < 4 else "B", y, "ok")
                for i, y in enumerate([12, 14, 14, 16, 18, 20, 20, 22])]
        rows += [rows[1], (8, "B", 88, "reject")]
        columns["y"].update(factor=0.5, raw_unit="ticks", unit="ms")
        rules = [dict(op="dedup", keys=["uid"], reason="Repeat export of same unit"),
                 dict(op="filter", field="qc", test="eq", value="ok", reason="QC")]
        tests = [dict(test, method="welch", group="g", levels=["B", "A"])]
    elif task == "paired":
        rows = [(i, g, v, "ok") for g, values in [
            ("A", [10, 12, 8, 12, 8, 100]), ("B", [12, 13, 11, 11, 13, "NA", 15])]
                for i, v in enumerate(values)]
        tests = [dict(test, method="paired", group="g", levels=["B", "A"], pair="uid")]
    else:
        columns["z"] = dict(type="number", missing=["NA"])
        rows = [(i, "A" if i < 8 else "B", a, b)
                for i, (a, b) in enumerate(zip("0000000100111111", "0011111-00000011"))]
        rows = [(i, g, a, "NA" if b == "-" else b) for i, g, a, b in rows]
        tests = [dict(test, method="fisher", x="g", y=c, id=c.upper()) for c in "yz"]

    random.Random(seed).shuffle(rows)
    fields = ["uid", "g", "y", "z" if task == "flags" else "qc"]
    with (root / "obs.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(fields)
        writer.writerows(rows)
    if task == "mirror":
        save(root / "copy.json", records(root / "obs.csv")[::-1])
        source.append(dict(id="copy", path="copy.json", mirror=dict(fields=fields)))
    case = f"synthetic-{task}-{seed}"
    answer = {"status": {"$from": "/status"}, "results": {"$from": "/tests"},
              "evidence": FILES}
    save(root / "case.json", dict(case_id=case, output_contract=dict(
        required=["case_id", *answer], required_files=FILES)))
    save(root / "answers.json", answer)
    plot = dict(id="main", x="g", y="y", kind="box", title="Y by group")
    if task == "flags":
        plot = dict(id="main", y="y", kind="hist", bins=[-0.5, 0.5, 1.5], title="Y counts")
    plan = dict(case_id=case, case="case.json", sources=source, columns=columns,
                rules=rules, tests=tests, adjust="holm", plots=[plot])
    save(root / "v1.json", plan)
    plot["analysis_id"] = "Y"
    save(root / "v2.json", dict(plan, delivery=dict(bindings=answer)))


def fisher(rows, key):
    counts = Counter((r["g"], r[key]) for r in rows)
    (a, b), (c, d) = table = [[counts[g, v] for v in "01"] for g in "AB"]
    # Conditional two-sided exact test. Compare integer weights, avoiding rounded ties.
    weights = [math.comb(a+c, j) * math.comb(b+d, a+b-j) for j in range(a+b+1)]
    p = sum(w for w in weights if w <= weights[a]) / sum(weights)
    return dict(effect=a*d/(b*c), observed=table, p=p)


def reference(root, task):
    raw = records(root / "obs.csv")
    rows = {f"obs:{i}": r for i, r in enumerate(raw, 1)}
    result, members = {}, {}
    if task == "mirror":
        def bag(items):
            return Counter(tuple(sorted(r.items())) for r in items)
        if bag(raw) != bag(read(root / "copy.json")):
            raise ValueError("Invalid synthetic mirror")
        first = {}
        for rid, r in rows.items():
            if r["qc"] == "ok":
                first.setdefault(r["uid"], rid)
        members["Y"] = list(first.values())
        a, b = [[int(rows[i]["y"])/2 for i in members["Y"] if rows[i]["g"] == g]
                for g in "AB"]
        effect = stats.mean(b) - stats.mean(a)
        va, vb = (stats.variance(x)/len(x) for x in (a, b))
        se = math.sqrt(va + vb)
        df = (va+vb)**2 / (va**2/(len(a)-1) + vb**2/(len(b)-1))
    elif task == "paired":
        a, b = [{r["uid"]: int(r["y"]) for r in raw if r["g"] == g and r["y"] != "NA"}
                for g in "AB"]
        complete = a.keys() & b.keys()
        members["Y"] = [i for i, r in rows.items() if r["uid"] in complete]
        diff = [b[u]-a[u] for u in complete]
        effect, df = stats.mean(diff), len(diff) - 1
        se = stats.stdev(diff) / math.sqrt(len(diff))
    else:
        for key in "YZ":
            members[key] = [i for i, r in rows.items() if r[key.lower()] != "NA"]
            result[key] = fisher([rows[i] for i in members[key]], key.lower())
        low, high = sorted(result.values(), key=lambda t: t["p"])
        low["p_adjusted"] = min(1, 2*low["p"])
        high["p_adjusted"] = max(low["p_adjusted"], high["p"])
        return result, members
    # For these fixtures df is even. After x=t/sqrt(t^2+df) the t density
    # is proportional to (1-x^2)^(df/2-1). Integrate its polynomial exactly.
    if not math.isclose(df, round(df)) or round(df) % 2:
        raise ValueError("Even df required by this fixture")
    k = round(df)//2 - 1
    def integral(x):
        return sum((-1)**j * math.comb(k, j) * x**(2*j+1)/(2*j+1) for j in range(k+1))
    t = effect / se
    p = 1 - integral(abs(t)/math.sqrt(t*t+df)) / integral(1)
    result["Y"] = dict(effect=effect, statistic=t, df=df, p=p, p_adjusted=p)
    if task == "paired":
        result["Y"]["pairs"] = len(diff)
    return result, members


def execute(root, version, install):
    out = root / version
    commands = [["run.py", "--plan", f"{version}.json"]]
    if version == "v1":
        commands.append(["contract.py", "finish", "--case", "case.json", "--answers", "answers.json"])
    for name, *args in commands:
        cmd = [sys.executable, "-B", "-X", "utf8", install/"scripts"/name, *args, "--out", out]
        proc = subprocess.run(cmd, cwd=root, capture_output=True, encoding="utf-8", timeout=90)
        if proc.returncode:
            raise RuntimeError((proc.stderr or proc.stdout)[-800:])
    return out


def assess(out, task, expected, members):
    run, answer = read(out/"run.json"), read(out/"result.json")
    tests = read(out/"tests.json")
    actual = {t["id"]: t for t in tests}
    used = records(out/"membership.csv")
    plotted = [r["__rid"] for r in records(out/"figures/main.csv")]
    def agrees(x, y):
        return x == y if isinstance(y, list) else math.isclose(x, y, abs_tol=1e-10, rel_tol=1e-10)
    numeric = actual.keys() == expected.keys() and all(
        agrees(actual[key][k], v) for key, target in expected.items() for k, v in target.items())
    sample = all(actual[k]["n"] == len(ids) and Counter(ids) == Counter(
        r["rid"] for r in used if r["id"] == k and r["included"] == "1")
        for k, ids in members.items())
    if task == "mirror":
        sample &= run["sources"][1]["comparison"]["equal"] and run["clean_n"] == 8
    plot = Counter(plotted) == Counter(members["Y"]) and read(out/"figures/main.json")["n"] == len(plotted)
    delivery = (answer["case_id"] == read(out.parent/"case.json")["case_id"]
                and answer["status"] == "ok" and answer["results"] == tests == run["tests"]
                and answer["evidence"] == FILES and not read(out/"delivery_check.json")["issues"]
                and all((out/f).is_file() and (out/f).stat().st_size for f in FILES))
    return dict(numeric=numeric, sample=sample, plot=plot, delivery=delivery,
                plot_n=len(plotted), effect={k: t["effect"] for k, t in actual.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1", type=Path, required=True, help="v1 directory containing scripts/")
    versions = {"v1": parser.parse_args().v1.resolve(), "v2": V2}
    timings = {v: [] for v in ["stdlib", *versions]}
    checks = ("numeric", "sample", "plot", "delivery")
    passed = {v: Counter() for v in versions}
    print("Script runs only. No Agent calls. Reference supplies expected values, no delivery score.")
    print("plot: Y test rows vs built-in plot CSV. delivery: matching answer and nonempty evidence files.")
    for task in TASKS:
        for seed in range(3):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                fixture(root, task, seed)
                outputs, errors = {}, {}
                order = list(timings)
                for v in order[seed:] + order[:seed]:
                    start = time.perf_counter()
                    try:
                        if v == "stdlib":
                            expected, members = reference(root, task)
                        else:
                            outputs[v] = execute(root, v, versions[v])
                    except Exception as exc:
                        if v == "stdlib":
                            raise
                        errors[v] = str(exc)
                    timings[v].append(time.perf_counter()-start)
                for v in order[seed:] + order[:seed]:
                    if v == "stdlib":
                        row = dict(expected=expected, n={k: len(ids) for k, ids in members.items()})
                    elif v in errors:
                        row = dict(error=errors[v])
                    else:
                        try:
                            row = assess(outputs[v], task, expected, members)
                            passed[v].update(k for k in checks if row[k])
                        except Exception as exc:
                            row = dict(error=str(exc))
                    print(task, seed, v, f"{timings[v][-1]:.4f}s", json.dumps(row), flush=True)
    print("Seconds include CLI startup for v1/v2. stdlib is in-process. Fixture and scoring excluded.")
    for v, times in timings.items():
        totals = {k: passed[v][k] for k in checks} if v in versions else {}
        print(v, len(times), "runs, median/min/max", *(round(x, 4) for x in
              [stats.median(times), min(times), max(times)]), totals)
    return int(any(passed["v2"][k] != 9 for k in checks) or passed["v1"]["delivery"] != 9)


if __name__ == "__main__":
    sys.exit(main())
