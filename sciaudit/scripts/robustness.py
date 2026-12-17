"""Cross-source checks and prespecified cleaning alternatives. No selection by p-value."""

import csv
import json
import math
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime
from operator import eq, ge, gt, le, lt, ne
from pathlib import Path

from common import database, encode, quote, read, restrict, sha, write
from inputs import check_id, check_keys, save_csv


def _rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _typed(raw, cfg):
    """Parse a second copy without pandas and without SQLite's invalid text -> 0 cast."""
    if raw is None:
        return None
    x = str(raw).strip() if cfg.get("strip") else str(raw)
    if not x or x in map(str, cfg.get("missing", [])):
        return None
    kind = cfg.get("type", "text")
    try:
        if kind in ("number", "integer"):
            x = float(x)
            if not math.isfinite(x) or (kind == "integer" and not x.is_integer()):
                raise ValueError("invalid measurement")
        if kind == "date":
            x = datetime.strptime(x, cfg["format"]).date().isoformat()
    except (ValueError, OverflowError):
        return _bad(cfg.get("invalid", "fail"))
    if kind in ("number", "integer"):
        x = x * float(cfg.get("factor", 1)) + float(cfg.get("offset", 0))
        if not math.isfinite(x):
            raise ValueError("nonfinite conversion")
    if (("allowed" in cfg and x not in cfg["allowed"]) or
            ("min" in cfg and x < cfg["min"]) or ("max" in cfg and x > cfg["max"])):
        if cfg.get("range_action", "flag") != "flag":
            return _bad(cfg["range_action"])
    return x


class _Drop(Exception):
    pass


def _bad(action):
    if action == "drop":
        raise _Drop
    if action != "null":
        raise ValueError("mirror violates dictionary")
    return None


def _mirror(out, run, plan, sid, result):
    """Re-query the snapshot read-only. Never derive membership from the primary sample."""
    if any("join" in s for s in plan["sources"]):
        raise ValueError("joins require an explicitly reconciled source query")
    opt = next((s for s in plan["sources"][1:] if s["id"] == sid), None)
    if not opt or "mirror" not in opt:
        raise ValueError("crosscheck.source must identify a SQLite mirror")
    meta = next(s for s in run["sources"] if s["id"] == sid)
    if meta["status"] != "ok" or not meta.get("sql"):
        raise ValueError("SQLite mirror unavailable: " + meta.get("error", "no SQL"))
    src = (out / meta["snapshot"]).resolve()
    if not src.is_relative_to(out.resolve() / "snapshots") or sha(src) != meta["sha256"]:
        raise ValueError("mirror snapshot changed")
    fields = meta["comparison"]["fields"]
    if len(fields) != len(set(fields)):
        raise ValueError("duplicate mirror fields")
    result.update(source_sha256=meta["sha256"], fields=fields, raw_equal=meta["comparison"]["equal"])
    sql = opt.get("sql") or ("SELECT * FROM " + quote(opt["table"]))
    result.update(sql=sql, params=opt.get("params", []))
    raw = []
    with database(src) as db:
        restrict(db)
        cur = db.execute(sql, result["params"])
        names = [opt.get("rename", {}).get(d[0], d[0]) for d in cur.description]
        if names != meta["canonical_names"]:
            raise ValueError("mirror query schema changed")
        for i, rec in enumerate(cur, 1):
            row = dict(zip(names, rec))
            try:
                for c, cfg in plan.get("columns", {}).items():
                    row[c] = _typed(row[c], cfg)
            except _Drop:
                continue
            raw.append({"__rid": f"{sid}:{i}", **{
                c: row[c] if c in plan.get("columns", {}) else _typed(row[c], {}) for c in fields
            }})
    for rule in plan.get("rules", []):
        op = rule["op"]
        if op == "require":
            raw = [r for r in raw if all(r[c] is not None for c in rule["fields"])]
        elif op == "filter":
            c = rule["field"]
            ok = dict(eq=eq, ne=ne, ge=ge, le=le, gt=gt, lt=lt,
                      isin=lambda v, choices: v in choices)[rule["test"]]
            raw = [r for r in raw if r[c] is not None and ok(r[c], rule["value"])]
        elif op == "dedup":
            keys = rule.get("keys", [c for c in run["sources"][0]["canonical_names"]
                                    if c not in rule.get("ignore", [])])
            seen = set()
            keep = []
            backwards = rule.get("keep") == "last"
            for r in reversed(raw) if backwards else raw:
                k = tuple(r[c] for c in keys)
                if k not in seen:
                    seen.add(k)
                    keep.append(r)
            raw = list(reversed(keep)) if backwards else keep
        elif op != "outlier" or rule.get("action", "flag") != "flag":
            raise ValueError(f"independent mirror replay does not cover {op}; supply separate SQL")
    return raw


def _paired_sql(conn, names, queries, req, rows, result, run, out, signature):
    """Validate identity before excluding missing outcomes or forming paired differences."""
    tid = req["id"]
    pair, g, y = (names[req[k]] for k in ("pair", "group", "y"))
    first, second = req["levels"]
    if first is None or second is None or first == second or len({pair, g, y}) != 3:
        raise ValueError(f"{tid}: paired check needs separate fields and two distinct levels")
    # Rowids point to the 1-based positions in the stored mirror.csv, not the source DB.
    stmt = f"""WITH slots AS (
        SELECT {pair} AS k,
          COUNT(CASE WHEN {g} IS :first THEN 1 END) AS na,
          COUNT(CASE WHEN {g} IS :second THEN 1 END) AS nb,
          MAX(CASE WHEN {g} IS :first THEN rowid END) AS ia,
          MAX(CASE WHEN {g} IS :second THEN rowid END) AS ib,
          MAX(CASE WHEN {g} IS :first THEN {y} END) AS a,
          MAX(CASE WHEN {g} IS :second THEN {y} END) AS b
        FROM obs WHERE {g} IS :first OR {g} IS :second GROUP BY {pair}
    ) SELECT k,na,nb,ia,ib,a,b,a-b,COUNT(a-b) OVER (),AVG(a-b) OVER () FROM slots ORDER BY k"""
    params = {"first": first, "second": second}
    queries.append({"id": tid, "sql": stmt, "params": params})
    records = list(conn.execute(stmt, params))
    diffs = result["differences"]
    if any(k is None or na > 1 or nb > 1 for k, na, nb, *_ in records):
        diffs.append(tid + ": missing or duplicate pair/level key, including missing outcomes")
        return
    if not records or records[0][-2] < 2:
        diffs.append(tid + ": insufficient complete pairs in mirror")
        return
    pairs, mean = records[0][-2:]
    details, excluded, used = [], [], []
    for k, _, _, ia, ib, a, b, delta, *_ in records:
        if delta is None:
            excluded.append(k)
            continue
        left, right = rows[ia-1], rows[ib-1]
        used.extend([left, right])
        details.append(dict(key=k, mirror_rows=[left["__rid"], right["__rid"]],
                            values=[a, b], difference=delta))
    if not math.isfinite(mean) or not all(math.isfinite(d["difference"]) for d in details):
        diffs.append(tid + ": nonfinite paired result")
        return
    result["effects"].append(dict(id=tid, method="paired", pair=req["pair"], levels=req["levels"],
                                  pairs=pairs, n=len(used), effect=mean, members=details,
                                  incomplete_pairs=len(excluded), incomplete_keys=excluded))
    item = next((x for x in run["tests"] if x["id"] == tid), {})
    if (item.get("method") != "paired" or item.get("request") != req or
            item.get("pairs") != pairs or item.get("n") != len(used) or
            item.get("incomplete_pairs") != len(excluded) or not _equal(item.get("effect"), mean)):
        diffs.append(tid + ": complete or incomplete pair count, sample size or mean difference")
    by_id = {r["__rid"]: r for r in _rows(out / "cleaned.csv")}
    ids = [m["rid"] for m in _rows(out / "membership.csv")
           if m["id"] == tid and m["included"] == "1"]
    if (len(set(ids)) != len(ids) or any(i not in by_id for i in ids) or
            Counter(signature(by_id[i]) for i in ids) != Counter(signature(r) for r in used)):
        diffs.append(tid + ": paired membership disagreement")


def _crosscheck(out, run, plan, dest, result):
    import pandas as pd

    spec = plan["crosscheck"]
    check_keys(spec, "source", "crosscheck")
    sid = result["source"] = check_id(spec["source"])
    rows = _mirror(out, run, plan, sid, result)
    result.update(rows=len(rows), groups=[], effects=[], differences=[])
    fields = result["fields"]
    save_csv(pd.DataFrame(rows, columns=["__rid", *fields]), dest / "mirror.csv")
    diffs = result["differences"]

    def signature(row):
        values = []
        for c in fields:
            v = row[c]
            if v is None or v == "":
                v = None
            elif plan.get("columns", {}).get(c, {}).get("type") in ("integer", "number"):
                v = float(format(float(v), ".14g"))
            values.append(v)
        return tuple(values)

    primary = Counter(signature(r) for r in _rows(out / "cleaned.csv"))
    mirror = Counter(signature(r) for r in rows)
    for label, counts in (("primary_only", primary - mirror), ("mirror_only", mirror - primary)):
        if counts:
            diffs.append({"side": label, "rows": sum(counts.values()),
                          "examples": list(counts.items())[:5]})
    if not result["raw_equal"]:
        diffs.append("raw multisets disagree; see sources.json")
    queries = []
    # Work on a private in-memory table. User-provided names never enter this SQL.
    with closing(sqlite3.connect(":memory:")) as conn:
        names = {c: f"c{i}" for i, c in enumerate(fields)}
        conn.execute("CREATE TABLE obs(" + ",".join(names.values()) + ")")
        conn.executemany("INSERT INTO obs VALUES (" + ",".join("?" * len(fields)) + ")",
                         (tuple(r[c] for c in fields) for r in rows))

        def aggregate(field, labels):
            name = names[field]
            stmt = f"SELECT COUNT(*),COUNT({name}),SUM({name}),AVG({name}) FROM obs"
            if labels:
                stmt += " WHERE " + " AND ".join(f"{names[c]} IS ?" for c in labels)
            params = list(labels.values())
            queries.append({"sql": stmt, "params": params})
            total, n, s, mean = conn.execute(stmt, params).fetchone()
            return dict(field=field, group=labels, total=total, n=n, missing=total-n, sum=s, mean=mean)

        for item in run["summaries"]:
            g = aggregate(item["field"], item["group"])
            result["groups"].append(dict(id=item["id"], **g))
            if not all(_equal(item[k], g[k]) for k in ("total", "n", "missing", "sum", "mean")):
                diffs.append(item["id"] + ": denominators or moments")
        for item in run["contrasts"] + [t for t in run["tests"] if t.get("method") == "welch"]:
            req = item["request"]
            groups = [aggregate(req["y"], {req["group"]: k}) for k in req["levels"]]
            a, b = [g["mean"] for g in groups]
            ratio = req.get("metric") == "ratio"
            if a is None or b is None or (ratio and b == 0) or "error" in item:
                diffs.append(item["id"] + ": unavailable comparison")
                continue
            effect = a / b if ratio else a - b
            if not math.isfinite(effect):
                diffs.append(item["id"] + ": non-finite effect")
                continue
            result["effects"].append(dict(id=item["id"], groups=groups, effect=effect))
            ns = [g["n"] for g in groups]
            if item.get("method") == "welch":
                diags = item["group_diagnostics"]
                actual_ns = [d["n"] for d in diags]
                means = [d["mean"] for d in diags]
                if sum(ns) != item["n"]:
                    diffs.append(item["id"] + ": total n")
            else:
                actual_ns, means = item["n"], item["means"]
            if (ns != actual_ns or not _equal(item.get("value", item.get("effect")), effect)
                    or len(means) != 2 or not all(_equal(x, y) for x, y in zip(means, (a, b)))):
                diffs.append(item["id"] + ": effect, group means or n")
        for req in plan.get("tests", []):
            if req.get("method") == "paired":
                _paired_sql(conn, names, queries, req, rows, result, run, out, signature)
    write(dest / "aggregate.json", {"columns": names, "queries": queries})
    if not queries:
        raise ValueError("crosscheck requires summaries, contrasts, Welch or paired t-tests")
    if diffs:
        raise ValueError("source or calculation mismatch; inspect differences")


def _equal(a, b):
    return a is b if a is None or b is None else math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12)


def _effect(run, tid):
    item = next((x for x in run["contrasts"] + run["tests"] if x["id"] == tid), None)
    if not item or "error" in item:
        raise ValueError(f"no estimable test or contrast {tid}: {(item or {}).get('error')}")
    effect = item.get("value", item.get("effect"))
    if effect is None or not math.isfinite(effect):
        raise ValueError(f"undefined effect {tid}")
    return {"n": item["n"], "pairs": item.get("pairs"), "effect": effect,
            "interval": item.get("interval"), "name": item.get("effect_name", item.get("metric"))}


def _sensitivity(out, run, plan, dest, spec, result, used):
    import pandas as pd
    from analysis import analyze
    from prepare import clean

    check_keys(spec, "id reason analysis_id rules", "sensitivity")
    sid = result["id"] = check_id(spec["id"])
    if sid.lower() in used:
        raise ValueError("duplicate sensitivity id")
    used.add(sid.lower())
    tid = result["analysis_id"] = check_id(spec["analysis_id"])
    if not isinstance(spec.get("reason"), str) or not spec["reason"].strip():
        raise ValueError("state why this alternative is plausible")
    if not isinstance(spec.get("rules"), list) or spec["rules"] == plan.get("rules", []):
        raise ValueError("provide a different complete rules list")
    result.update(reason=spec["reason"], rules=spec["rules"], notes=[])
    base = result["baseline"] = _effect(run, tid)
    config = {**plan, "rules": spec["rules"], "summaries": []}
    for key in ("tests", "contrasts"):
        config[key] = [x for x in plan.get(key, []) if x["id"] == tid]
    # Hold the estimand and source fixed. Rerun cleaning before selecting the analysis population.
    dest = dest / ("branch-" + sid)
    dest.mkdir(parents=True)
    state = {"steps": []}

    def log(level, msg):
        result["notes"].append({"level": level, "message": msg})

    df = pd.read_csv(out / "aligned.csv", dtype="string", keep_default_na=False)
    df = clean(df, config, state, dest, log)
    save_csv(df, dest / "cleaned.csv")
    analyze(df, config, dest, state, log)
    alt = result["alternative"] = _effect(state, tid)
    delta = float(alt["effect"]) - float(base["effect"])
    if not math.isfinite(delta):
        raise ValueError("nonfinite effect change")
    result["delta"] = delta
    typ = (config["contrasts"] + config["tests"])[0]
    if typ.get("method") not in ("anova", "welch_anova", "kruskal", "chi2"):
        neutral = 1 if typ.get("method") == "fisher" or typ.get("metric") == "ratio" else 0
        result["neutral"] = neutral
        result["direction_changed"] = ((base["effect"] - neutral) *
                                       (alt["effect"] - neutral) < 0)

    def population(folder):
        ids = {x["rid"] for x in _rows(folder / "membership.csv")
               if x["id"] == tid and x["included"] == "1"}
        return {r["__rid"]: r for r in _rows(folder / "cleaned.csv") if r["__rid"] in ids}

    a, b = population(out), population(dest)
    result.update(added=sorted(b.keys()-a.keys()), removed=sorted(a.keys()-b.keys()),
                  modified=sorted(k for k in a.keys() & b.keys() if a[k] != b[k]))
    if any(n["level"] == "unresolved" for n in result["notes"]):
        raise ValueError("alternate rule unresolved; see notes")


def _evaluate(out, run, plan, dest):
    results = {}
    dest.mkdir(exist_ok=True, parents=True)

    def attempt(result, fn, *args):
        try:
            fn(*args)
            result["status"] = "ok"
        except Exception as exc:
            result.update(status="unresolved", error=f"{type(exc).__name__}: {exc}")

    if "crosscheck" in plan:
        result = results["crosscheck"] = {}
        attempt(result, _crosscheck, out, run, plan, dest, result)
    if "sensitivity" in plan:
        items = results["sensitivity"] = []
        used = set()
        specs = plan["sensitivity"]
        if not isinstance(specs, list):
            items.append(dict(status="unresolved", error="sensitivity must be an array"))
        else:
            for spec in specs:
                item = {}
                items.append(item)
                attempt(item, _sensitivity, out, run, plan, dest, spec, item, used)
    return json.loads(encode(results))


def _failures(results):
    for item in [results.get("crosscheck", {})] + results.get("sensitivity", []):
        if item.get("status") == "unresolved":
            yield f"robustness {item.get('id', item.get('source', 'check'))}: {item['error']}"


def run_extras(out, run, plan, note):
    if "crosscheck" not in plan and "sensitivity" not in plan:
        return
    result = run["robustness"] = _evaluate(out, run, plan, out / "robustness")
    write(out / "robustness.json", result)
    for message in _failures(result):
        note("unresolved", message)


def check_extras(out, run, plan):
    if "crosscheck" not in plan and "sensitivity" not in plan:
        return ["unexpected robustness results"] if "robustness" in run else []
    errors = []
    try:
        saved = read(out / "robustness.json")
        if saved != run.get("robustness"):
            errors.append("robustness result mismatch")
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root)
            replayed = _evaluate(out, run, plan, dest)
            errors.extend(_failures(replayed))
            if replayed != saved:
                errors.append("robustness replay mismatch")
            for file in dest.rglob("*"):
                if file.is_file():
                    rel = file.relative_to(dest)
                    if sha(file) != sha(out / "robustness" / rel):
                        errors.append("robustness evidence mismatch: " + rel.as_posix())
    except Exception as exc:
        errors.append(f"robustness: {type(exc).__name__}: {exc}")
    return errors
