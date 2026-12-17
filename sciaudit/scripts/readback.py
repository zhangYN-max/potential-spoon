"""Read back published tables and graphics without using the renderer."""
import bisect
import math
import statistics
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET

from common import read, sha
from inputs import check_id


def check_images(base, caption):
    from PIL import Image

    where = base.with_suffix(".png")
    with Image.open(where, formats=["PNG"]) as image:
        image.verify()
    with Image.open(where) as image:
        image.load()
        if image.info.get("Description") != caption:
            raise ValueError("wrong PNG identity")
        if all(a == b for a, b in image.convert("RGB").getextrema()):
            raise ValueError("blank PNG")
    root = ET.parse(base.with_suffix(".svg")).getroot()
    bounds = list(map(float, root.get("viewBox", "").split()))
    if (root.tag != "{http://www.w3.org/2000/svg}svg" or len(bounds) != 4
            or not all(math.isfinite(x) and x > 0 for x in bounds[2:])
            or root.find(".//{*}g[@id='axes_1']") is None
            or root.find(".//{*}path[@d]") is None):
        raise ValueError("incomplete SVG")
    if root.findtext(".//{http://purl.org/dc/elements/1.1/}description") != caption:
        raise ValueError("wrong SVG identity")


def check_figure(out, f, plan, df, members, records, close, equal):
    import numpy as np

    name = check_id(f["id"])
    base = out / "figures" / name
    issues = []

    def require(ok, msg):
        if not ok:
            issues.append(name + " " + msg)

    def vector(got, expected):
        return len(got) == len(expected) and all(close(a, b) for a, b in zip(got, expected))

    opt = next(p for p in plan["plots"] if p["id"] == name)
    kind, aid = opt["kind"], opt.get("analysis_id")
    x, y = opt.get("x"), opt["y"]
    cols = {opt[k] for k in ("x", "y", "by") if opt.get(k)}
    data = records(base.with_suffix(".csv"))
    require(read(base.with_suffix(".json")) == f, "metadata")
    require(f["request"] == opt and kind == f["kind"] and aid == f["analysis_id"]
            and f["source"] == f"figures/{name}.csv", "specification")
    def column_label(column):
        spec = plan["columns"].get(column, {})
        unit = spec.get("unit")
        return spec.get("label", column) + (f" ({unit})" if unit else "")

    x_label = column_label(x or y)
    y_label = column_label(y)
    default_title = f"Distribution of {x_label}" if kind == "hist" else f"{y_label} by {x_label}"
    rows = {r["__rid"]: r for r in df}
    numeric = {k for k, v in plan.get("columns", {}).items() if v.get("type") in ("number", "integer")}

    if aid:
        spec = next((s for key in ("tests", "contrasts") for s in plan.get(key, [])
                     if s["id"] == aid), None)
        if spec is None:
            spec = {"y": next(r["field"] for r in records(out / "statistics.csv") if r["id"] == aid)}
        require(spec["y"] == y, "wrong bound outcome")
        if kind in ("box", "mean_ci", "paired"):
            require(spec.get("group", x) == x, "wrong bound groups")
        if kind == "paired":
            cols.add(spec["pair"])
        valid = [m["rid"] for m in members if m["id"] == aid and m["included"] == "1"]
    else:
        valid = [r["__rid"] for r in df if all(r[c] != "" for c in cols)]
    if kind == "line":
        valid.sort(key=lambda rid: float(rows[rid][x]) if x in numeric else rows[rid][x])
    require(valid and valid == [r["__rid"] for r in data]
            and len(set(valid)) == len(valid) == f["n"]
            and f["excluded"] == len(df) - len(valid), "sample")
    require(all(set(r) == cols | {"__rid"} and
                all(r[c] != "" and equal(c, r[c], rows[r["__rid"]][c]) for c in cols)
                for r in data), "plotted cells")
    if kind == "hist":
        values = [float(rows[r][y]) for r in valid]
        edges = np.histogram_bin_edges(values, bins=opt.get("bins", "auto")).tolist()
        buckets = [[] for _ in range(len(edges)-1)]
        for rid, number in zip(valid, values):
            require(edges[0] <= number <= edges[-1], "histogram range")
            index = min(bisect.bisect_right(edges, number) - 1, len(buckets)-1)
            buckets[index].append(rid)
        require(vector(f["edges"], edges) and f["counts"] == list(map(len, buckets))
                and buckets == f["bin_members"] and f["bins_closed"] == "left; last includes right",
                "bin edges/counts/members")
        widths = [b - a for a, b in zip(edges, edges[1:])]
        uneven = any(not math.isclose(w, widths[0], rel_tol=1e-10) for w in widths)
        heights = [len(bucket) / w if uneven else len(bucket) for bucket, w in zip(buckets, widths)]
        y_label = "Count per " + (plan["columns"][y].get("unit") or "unit") if uneven else "Count"
        require(vector(f["heights"], heights)
                and f["height_stat"] == ("count/width" if uneven else "count"), "bin heights")
    elif kind == "paired":
        pair = spec["pair"]
        counts = Counter((rows[r][pair], rows[r][x]) for r in valid)
        levels = f["levels"]
        require(f["pair_key"] == pair and levels == opt.get("order", spec["levels"])
                and levels in (spec["levels"], spec["levels"][::-1]) and len(levels) == 2
                and f["pairs"] * 2 == len(valid)
                and all(c == 1 and subject for (subject, _), c in counts.items())
                and len({subject for subject, _ in counts}) == f["pairs"]
                and all(any(equal(x, level, g) for level in levels) for _, g in counts),
                "complete paired profiles")
    elif kind in ("mean_ci", "box"):
        blocks = defaultdict(list)
        for rid in valid:
            key = rows[rid][x]
            blocks[float(key) if x in numeric else key].append(rid)
        groups = sorted(blocks.items())
        require(len(groups) == len(f["groups"]) and all(
            block["level"] == key and block["members"] == ids and block["n"] == len(ids)
            for block, (key, ids) in zip(f["groups"], groups)), "group members")
        series = [sorted(float(rows[r][y]) for r in ids) for _, ids in groups]
        if kind == "mean_ci":
            from scipy.stats import t

            means = [statistics.mean(s) for s in series]
            widths = [statistics.stdev(s) / math.sqrt(len(s)) * t.isf(0.025, len(s)-1)
                      for s in series]
            require(plan.get("independent_rows") is True and min(widths) > 0
                    and vector(f["means"], means) and vector(f["half_widths"], widths)
                    and f["interval"] == "95% Student t CI of mean", "mean or 95% CI")
        else:
            qs = [statistics.quantiles(s, n=4, method="inclusive") if len(s) > 1 else s * 3
                  for s in series]
            require(len(qs) == len(f["quartiles"]) and all(
                vector(a, b) for a, b in zip(qs, f["quartiles"])), "box quartiles")
    require(f["x_label"] == x_label and f["y_label"] == y_label
            and f["title"] == opt.get("title", default_title), "title/axis labels")
    check_images(base, f"{name} | {f['source']} | n={len(valid)} | "
                 f"{aid or 'descriptive'} | {sha(base.with_suffix('.csv'))}")
    return issues


def check_report(body, run, plan):
    """Validate printed numbers against checked data, independently of Markdown generation."""
    def num(x):
        if x is None:
            return "—"
        if isinstance(x, list):
            return "[" + ", ".join(map(num, x)) + "]"
        return format(x, ".8g")

    issues = []
    lines = body.splitlines()
    printed = {l.split("|", 2)[1]: l for l in lines if l.startswith("|") and l.count("|") >= 9}
    for s in run["summaries"]:
        cells = printed.get(s["id"], "").rsplit("|", 7)[1:-1]
        expected = [f"{s['n']}/{s['total']}", num(s["mean"]), num(s["sd"]), num(s["median"]),
                    num([s["q1"], s["q3"]]), num(s["mean_ci95"])]
        if cells != expected:
            issues.append("report summary " + s["id"])
    records = {v["id"]: v for key in ("tests", "contrasts", "summaries") for v in run.get(key, [])}
    target = plan.get("primary_id", next(iter(records), None))
    if target is None:
        return issues
    if target not in records:
        return issues + ["unknown primary_id " + str(target)]
    r = records[target]
    primary = next((l for l in lines if l.startswith("**主结果** " + target + " · ")), "")
    if not primary:
        issues.append("primary result ID")
    if "error" in r:
        if "无法估计" not in body or "**估计值**" in body:
            issues.append("unavailable primary estimate")
        return issues
    method = r.get("method")
    if method in ("paired", "wilcoxon", "welch") or "metric" in r:
        operator = " 除以 " if r.get("metric") == "ratio" else " 减 "
        direction = operator.join(
            v.replace("|", r"\|").replace("\n", " ") if isinstance(v, str) else num(v)
            for v in r["request"]["levels"]
        )
        if direction not in primary:
            issues.append("direction of primary comparison")
    n = sum(r["n"]) if isinstance(r["n"], list) else r["n"]
    total = r.get("total", run["clean_n"])
    value = r.get("effect", r.get("value", r.get("mean")))
    interval = r.get("interval", r.get("mean_ci95"))
    unit = ""
    if method in ("paired", "welch", "wilcoxon") or r.get("metric") == "difference" or "field" in r:
        field = r["field"] if "field" in r else r["request"]["y"]
        unit = (plan["columns"][field].get("unit") or "").replace("|", r"\|").replace("\n", " ")
    suffix = " " + unit if unit and value is not None else ""
    tokens = [f"**估计值** {num(value)}{suffix}", f"有效记录 {n}/{total} 行"]
    if "pairs" in r:
        tokens.append(f"其中完整配对 {r['pairs']} 对")
    if interval is not None:
        tokens.append("95% 区间 " + num(interval) + suffix)
    if method:
        tokens.append("p = " + num(r["p"]))
        if r["adjustment"] != "none":
            tokens.append(r["adjustment"] + " 校正 p = " + num(r["p_adjusted"]))
    observed = [l for l in lines if l.startswith("**估计值** ")]
    if observed != ["，".join(tokens) + "。"]:
        issues.append("primary estimate, n, interval or p in report")
    return issues
