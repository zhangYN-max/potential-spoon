"""Dictionary-driven cleaning of long-form aggregate tables. Python 3.10+."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

VERSION = "2.0.0"
NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
MISSING = {"missing", "not_measured", "not_detected", "below_lod", "not_applicable", "suppressed"}
STATES = MISSING | {"invalid", "unresolved"}
FIELDS = {"case_id", "dictionary", "workorder", "key", "metric", "value", "unit", "id", "source",
          "normalize", "aliases", "ignore", "markers", "metrics", "encoding", "delimiter", "prefer",
          "quality", "distribution", "key_missing", "duplicate_mode"}
METRIC_FIELDS = {"evidence", "target", "units", "markers", "hard", "warn", "integer",
                 "decimal_comma", "grouping", "substitutions", "embedded", "censor", "valid_set",
                 "open_min", "open_max", "places", "numeric_markers", "unit_aliases",
                 "duplicate_atol", "duplicate_evidence", "literal_repairs"}
OPS = {"strip", "nfkc", "spaces", "casefold", "utc"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique_pairs(items):
    result = {}
    for k, v in items:
        require(k not in result, f"duplicate JSON key: {k}")
        result[k] = v
    return result


def load(text):
    return json.loads(text, object_pairs_hook=unique_pairs, parse_float=str,
                      parse_constant=lambda s: require(False, "nonfinite JSON: " + s))


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def number(x):
    s = str(x)
    require(len(s) <= 160 and NUMBER.fullmatch(s), f"not a decimal: {s[:40]!r}")
    n = Decimal(s)
    require(n.is_finite() and abs(n.as_tuple().exponent) <= 160, "extreme exponent")
    return n


def plain(n):
    return format(n, "f")


def unit(x):
    # Preserve case and powers. No inference from the magnitude of a number.
    return x.strip().replace("µ", "μ").replace("\u00a0", " ")


def bounds(value, interval, spec=None):
    lo, hi = interval
    spec = spec or {}
    return ((lo is not None and (value < number(lo) or (spec.get("open_min") and value == number(lo))))
            or (hi is not None and (value > number(hi) or (spec.get("open_max") and value == number(hi)))))


def validate(c, header):
    require(isinstance(c, dict) and not set(c)-FIELDS, f"unknown config fields: {set(c)-FIELDS}")
    for k in ("case_id", "dictionary", "workorder", "key", "metric", "value", "metrics"):
        require(c.get(k) not in (None, "") if k == "case_id" else c.get(k), f"required: {k}")
    keys, m, v, u = c["key"], c["metric"], c["value"], c.get("unit")
    require(isinstance(keys, list) and len(set(keys)) == len(keys) and m in keys, "key must include metric")
    require(v not in keys and u not in keys and v != u, "measures and units are not entity keys")
    ignore = set(c.get("ignore", []))
    protected = set(keys) | {v} | ({u} if u else set())
    require(not ignore & protected, "cannot ignore a key, unit or value")
    columns = protected | ignore | set(c.get("quality", {}))
    for k in ("id", "source"):
        if c.get(k):
            columns.add(c[k])
    for k, ops in c.get("normalize", {}).items():
        require(k in keys and isinstance(ops, list) and set(ops) <= OPS, "invalid normalization: " + k)
    require(set(c.get("aliases", {})) <= set(keys), "aliases only apply to key fields")
    for k, mapping in c.get("aliases", {}).items():
        require(all(isinstance(s, str) for s in mapping.values()), "non-text alias: " + k)
    require(set(c.get("key_missing", {})) <= set(keys), "key_missing must reference key fields")
    require(c.get("duplicate_mode","resolve") in ("resolve","review_all"),"unknown duplicate mode")
    if c.get("prefer"):
        require(c.get("duplicate_mode")!="review_all","review_all is incompatible with priority selection")
        p = c["prefer"]
        require(set(p) <= {"column", "order", "valid_first", "evidence"} and p.get("evidence"),
                "priority requires workorder evidence")
        if "column" in p:
            columns.add(p["column"])
            require(p["order"] and len(set(p["order"])) == len(p["order"]), "bad priority order")
        require(type(p.get("valid_first", False)) is bool, "valid_first must be boolean")
        require("column" in p or p.get("valid_first") is True, "empty priority")
    if c.get("distribution"):
        d = c["distribution"]
        require(set(d) == {"by", "min_n", "evidence"} and d["evidence"] and d["min_n"] >= 4,
                "distribution needs by/min_n>=4/evidence")
        require(m in d["by"] and set(d["by"]) <= set(keys), "group by comparable keys including metric")
    for k, codes in c.get("quality", {}).items():
        require(set(codes.values()) <= (STATES | {"ok", "warn"}), "unknown QC disposition: " + k)
    require(columns <= set(header), f"missing columns: {columns-set(header)}")
    for name, spec in c["metrics"].items():
        require(not set(spec)-METRIC_FIELDS, f"unsupported rules for {name}: {set(spec)-METRIC_FIELDS}")
        require(spec.get("evidence") and isinstance(spec.get("target"), str), "metric requires evidence and target")
        for flag in ("decimal_comma", "integer", "censor", "open_min", "open_max", "embedded"):
            require(flag not in spec or type(spec[flag]) is bool, "expected boolean for " + flag)
        require(set({**c.get("markers", {}), **spec.get("markers", {})}.values()) <= STATES, "invalid marker")
        numcodes = spec.get("numeric_markers", {})
        require(len(set(map(number,numcodes))) == len(numcodes) and set(numcodes.values()) <= STATES,
                "duplicate or invalid numeric marker")
        if "duplicate_atol" in spec:
            require(number(spec["duplicate_atol"]) >= 0 and spec.get("duplicate_evidence"),
                    "duplicate_atol needs a nonnegative tolerance and evidence")
        for src, dest in spec.get("literal_repairs", {}).items():
            require(src and isinstance(dest,str) and not NUMBER.fullmatch(src),
                    "literal_repairs is for documented encoding fragments")
        for src, dest in spec.get("unit_aliases", {}).items():
            mapping = conversions(spec)
            require(unit(dest) in mapping and mapping.get(unit(src),mapping[unit(dest)])==mapping[unit(dest)],
                    "unit alias missing or contradicts transform")
        for kind in ("hard", "warn"):
            a, b = spec.get(kind, [None, None])
            for x in (a, b):
                if x is not None:
                    number(x)
            require(a is None or b is None or number(a) <= number(b), "inverted interval")
        for x in spec.get("valid_set", []):
            number(x)
        require(not spec.get("grouping") or spec["grouping"] in (",", ".", " "), "bad grouping")
        require(spec.get("grouping") != ("," if spec.get("decimal_comma") else "."), "ambiguous separator")
        if "places" in spec:
            require(isinstance(spec["places"], int) and 0 <= spec["places"] <= 100, "bad places")
        conversions(spec)


def conversions(spec):
    mapping = {unit(spec["target"]): (Decimal(1), Decimal(0))}
    for symbol, transform in spec.get("units", {}).items():
        a, b = transform if isinstance(transform, list) else [transform, "0"]
        pair = number(a), number(b)
        name = unit(symbol)
        require(pair[0] != 0 and mapping.get(name, pair) == pair, f"ambiguous unit {name}")
        mapping[name] = pair
    return mapping


def read_table(raw, c):
    text = raw.decode(c.get("encoding", "utf-8-sig"), errors="strict")
    require("\x00" not in text and "\ufffd" not in text, "NUL or replacement character: check encoding")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=c.get("delimiter", ","), strict=True)
    header = next(reader, [])
    require(header and all(h.strip() for h in header) and len(set(header)) == len(header), "empty or duplicate header")
    validate(c, header)
    rows = []
    for i, row in enumerate(reader, 2):
        require(len(row) == len(header), f"ragged record {i}, ending at line {reader.line_num}")
        rows.append((i, reader.line_num, dict(zip(header, row))))
    require(rows, "no data records")
    return header, rows


def normalize_key(raw, c):
    key, changes, failures = {}, [], []
    for k in c["key"]:
        s = raw[k]
        for op in c.get("normalize", {}).get(k, []):
            if op == "strip":
                s = s.strip()
            elif op == "nfkc":
                s = unicodedata.normalize("NFKC", s)
            elif op == "spaces":
                s = " ".join(s.split())
            elif op == "casefold":
                s = s.casefold()
            elif op == "utc":
                try:
                    dt = datetime.fromisoformat(s.removesuffix("Z") + ("+00:00" if s.endswith("Z") else ""))
                    if dt.tzinfo is None or re.search(r"[.,]\d{7,}", s):
                        raise ValueError
                    s = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                except (ValueError, OverflowError):
                    failures.append("timezone_or_date:" + k)
        s = c.get("aliases", {}).get(k, {}).get(s, s)
        if not s.strip() or s in c.get("key_missing", {}).get(k, []):
            failures.append("incomplete_key:" + k)
        key[k] = s
        if s != raw[k]:
            changes.append(k)
    return key, changes, failures


def parse_decimal(s, spec):
    sep = "," if spec.get("decimal_comma") else "."
    group = spec.get("grouping")
    if group and group in s:
        g, point = re.escape(group), re.escape(sep)
        require(re.fullmatch(rf"[+-]?[0-9]{{1,3}}(?:{g}[0-9]{{3}})+(?:{point}[0-9]+)?(?:[eE][+-]?[0-9]+)?", s),
                "invalid thousands grouping")
        s = s.replace(group, "")
    if sep == ",":
        require("." not in s, "ambiguous decimal point")
        s = s.replace(",", ".")
    return number(s)


def measure(r, c, spec):
    raw = r["raw"]
    initial = raw[c["value"]]
    s = initial.strip()
    markers = {**c.get("markers", {}), **spec.get("markers", {})}
    if not s or s in markers:
        r["lexeme"] = s
        r["state"] = markers.get(s, "missing")
        r["reasons"].append("marker" if s in markers else "blank")
        return
    for broken, replacement in spec.get("literal_repairs", {}).items():
        if broken in s:
            r["reasons"].append("encoding_repair")
            s = s.replace(broken,replacement)
    if s in spec.get("substitutions", {}):
        r["reasons"].append("substitution")
        s = spec["substitutions"][s]
    s = s.translate(str.maketrans("０１２３４５６７８９−－＋．，Ｅｅ", "0123456789--+.,Ee"))
    r["lexeme"] = s
    if not s or s in markers:
        r["state"] = markers.get(s, "missing")
        r["reasons"].append("marker" if s in markers else "blank")
        return
    symbols = conversions(spec)
    supplied = raw[c["unit"]] if c.get("unit") else ""
    symbol = unit(supplied)
    aliases = spec.get("unit_aliases", {})
    if supplied in aliases or symbol in aliases:
        symbol = unit(aliases.get(supplied,aliases.get(symbol)))
        r["reasons"].append("unit_alias")
    for src, dest in aliases.items():
        symbols[unit(src)] = symbols[unit(dest)]
    if spec.get("embedded") and not NUMBER.fullmatch(s):
        matches = [sym for sym in symbols if sym and not sym[0].isdigit() and unit(s).endswith(sym)]
        if matches:
            suffix = max(matches, key=len)
            if symbol and symbols.get(symbol) != symbols[suffix]:
                r["reasons"].append("unit_conflict")
                return
            symbol = suffix
            s = unit(s)[:-len(suffix)].strip()
            r["reasons"].append("embedded_unit")
    if s in markers:
        r["state"] = markers[s]
        r["reasons"].append("marker")
        return
    sign = re.match(r"^(<=|>=|<|≤|>|≥)\s*", s)
    if sign:
        s = s[sign.end():]
    try:
        x = parse_decimal(s, spec)
    except ValueError:
        r["reasons"].append("unparsed_number")
        if symbol not in symbols:
            r["reasons"].append("unknown_unit")
        return
    r["parsed"] = str(x)
    if not sign:
        for token, state in spec.get("numeric_markers", {}).items():
            if number(token) == x:
                r["state"] = state
                r["reasons"].append("numeric_marker")
                return
    if symbol not in symbols:
        r["reasons"].append("unknown_unit")
        return
    a, b = symbols[symbol]
    r["transform"] = {"from": symbol, "scale": str(a), "offset": str(b), "to": spec["target"]}
    if symbol != unit(spec["target"]) or supplied != spec["target"]:
        r["reasons"].append("unit_mapping")
    if (a,b) != (1,0):
        r["reasons"].append("unit_conversion")
    with localcontext() as ctx:
        ctx.prec = 1100
        ctx.traps[Inexact] = True
        y = x*a+b
        r["converted"] = plain(y)
        if sign:
            r["qualifier"] = sign[1]
            if spec.get("censor") and sign[1] in ("<", "<=", "≤") and a > 0:
                r["state"] = "below_lod"
            r["reasons"].append("censored_limit")
            return
        if initial != str(x) or initial != plain(x):
            r["reasons"].append("numeric_format")
        if bounds(y, spec.get("hard", [None, None]), spec):
            r["reasons"].append("hard_range")
        if spec.get("integer") and y != y.to_integral_value():
            r["reasons"].append("non_integer")
        if "valid_set" in spec and y not in map(number, spec["valid_set"]):
            r["reasons"].append("outside_set")
        if {"hard_range", "non_integer", "outside_set"} & set(r["reasons"]):
            r["state"] = "invalid"
            return
        if bounds(y, spec.get("warn", [None, None])):
            r["reasons"].append("soft_range")
        r["state"] = "observed"
        if "places" in spec:
            ctx.traps[Inexact] = False
            y = y.quantize(Decimal(1).scaleb(-spec["places"]))
            r["reasons"].append("round_half_even")
        r["value"] = plain(y)


def interpret(record, c):
    i, line, raw = record
    key, changes, failures = normalize_key(raw, c)
    m = key[c["metric"]]
    spec = c["metrics"].get(m)
    r = dict(record=i, line_end=line, raw=raw, key=key, changed_keys=changes,
             source=raw.get(c.get("source")), original_id=raw.get(c.get("id")),
             metric=m, state="unresolved", value=None, target=None, reasons=list(failures),
             action="review" if failures else "keep", parent=None, group=None)
    if not spec:
        r["reasons"].append("unknown_metric")
        r["action"] = "review"
        return r
    r["target"] = spec["target"]
    r["evidence"] = spec["evidence"]
    measure(r, c, spec)
    dispositions = []
    for field, mapping in c.get("quality", {}).items():
        disposition = mapping.get(raw[field], "unresolved")
        if disposition != "ok":
            r["reasons"].append(f"qc:{field}:{disposition}")
            if disposition != "warn":
                dispositions.append(disposition)
    if dispositions:
        r["pre_qc_state"] = r["state"]
        if r["state"] in MISSING and any(x != r["state"] for x in dispositions):
            r["reasons"].append("qc_disagreement")
            r["state"] = "unresolved"
        else:
            r["state"] = dispositions[0] if len(set(dispositions)) == 1 else "unresolved"
        r["value"] = None
    if r["state"] == "unresolved":
        r["action"] = "review"
    return r


def signature(r, c):
    excluded = set(c["key"]) | set(c.get("ignore", [])) | {c["value"], c.get("unit"), c.get("id")}
    extras = {k: v for k, v in r["raw"].items() if k not in excluded}
    if r["state"] == "observed":
        x = Decimal(r["converted"])  # do not compare rounded display strings
    else:
        x = (r["raw"][c["value"]], r["raw"].get(c.get("unit")))
    return r["state"], x, dumps(extras)


def compare_group(items, c):
    sigs = {signature(r,c) for r in items}
    if len(sigs)==1:
        return "equivalent"
    rule = c["metrics"][items[0]["metric"]]
    if "duplicate_atol" in rule and {s[0] for s in sigs}=={"observed"} and len({s[2] for s in sigs})==1:
        xs = [s[1] for s in sigs]
        with localcontext() as ctx:
            ctx.prec=1100
            if max(xs)-min(xs) <= number(rule["duplicate_atol"]):
                return "within_tolerance"
    return "conflict"


def reconcile(rows, c):
    groups = defaultdict(list)
    for r in rows:
        if not any(x.startswith(("incomplete_key:", "timezone_or_date:", "unknown_metric")) for x in r["reasons"]):
            groups[tuple(r["key"].values())].append(r)
    duplicates = []
    for items in groups.values():
        if len(items) == 1:
            continue
        p = c.get("prefer", {})
        pool = items
        if p.get("valid_first") and any(r["state"] == "observed" for r in pool):
            pool = [r for r in pool if r["state"] == "observed"]
        if "column" in p:
            ranks = {v: i for i, v in enumerate(p["order"])}
            best = min(ranks.get(r["raw"][p["column"]], len(ranks)) for r in pool)
            pool = [r for r in pool if ranks.get(r["raw"][p["column"]], len(ranks)) == best]
        same = compare_group(pool,c) != "conflict"
        exact = len({dumps(r["raw"]) for r in items}) == 1
        kind = "exact" if exact else compare_group(items,c)
        winner = pool[0] if same and all(r["action"] == "keep" for r in pool) else None
        if c.get("duplicate_mode")=="review_all":
            winner=None
        k = len(duplicates)+1
        why = "unresolved" if not winner else "documented_priority" if pool != items else (
            "first_within_tolerance" if kind == "within_tolerance" else "first_equivalent")
        if c.get("duplicate_mode")=="review_all":
            why="workorder_review_all"
        duplicates.append(dict(group=k, key=items[0]["key"], kind=kind, records=[r["record"] for r in items],
                               winner=winner["record"] if winner else None, decision=why))
        for r in items:
            r["group"] = k
            r["reasons"].append("duplicate_" + kind)
            if winner is None:
                r["action"] = "review"
            elif r is not winner:
                r["action"], r["parent"] = "exclude_duplicate", winner["record"]
    return duplicates


def screen(rows, d):
    """Optional descriptive Tukey screen on unrounded comparable values."""
    strata = defaultdict(list)
    for r in rows:
        if r["action"] == "keep" and r["state"] == "observed":
            strata[tuple(r["key"][k] for k in d["by"])].append(r)
    evidence = []
    with localcontext() as ctx:
        ctx.prec = 1100
        for group, items in strata.items():
            xs = sorted(Decimal(r["converted"]) for r in items)
            entry = dict(stratum=dict(zip(d["by"], group)), n=len(xs), status="too_few", flagged=[])
            evidence.append(entry)
            if len(xs) < d["min_n"]:
                continue
            def q(p):
                j, remain = divmod((len(xs)-1)*p, 4)
                return xs[j] + (xs[j+1]-xs[j])*remain/4
            a, b = q(1), q(3)
            if a == b:
                entry["status"] = "zero_iqr"
                continue
            margin = (b-a)*Decimal("1.5")
            lo, hi = a-margin, b+margin
            entry.update(status="screened", lower=plain(lo), upper=plain(hi))
            for r in items:
                if not lo <= Decimal(r["converted"]) <= hi:
                    r["reasons"].append("iqr_review")
                    entry["flagged"].append(r["record"])
    return evidence


def rate(k, n):
    return format(Decimal(k)/n, ".6f") if n else None


def warning(r):
    return any(x in {"soft_range", "iqr_review"} or x.endswith(":warn") for x in r["reasons"])


def field_report(rows, header, c):
    summary = {}
    for f in header:
        blank = sum(not r["raw"][f].strip() for r in rows)
        missing = sum(r["state"] in MISSING for r in rows) if f == c["value"] else sum(
            not r["raw"][f].strip() or "incomplete_key:" + f in r["reasons"] for r in rows)
        changes = [r["record"] for r in rows if f in r["changed_keys"] or
                   (f == c["value"] and (r["value"] != r["raw"][f] or r["state"] != "observed")) or
                   (f == c.get("unit") and "unit_mapping" in r["reasons"])]
        summary[f] = dict(n=len(rows), blank=blank, missing=missing, missing_fraction=rate(missing, len(rows)),
                          distinct_raw=len({r["raw"][f] for r in rows}), affected_records=changes,
                          affected=len(changes))
    return summary


def summarize(rows, header, c, duplicates, screening):
    kept = [r for r in rows if r["action"] == "keep"]
    eligible = [r for r in kept if r["state"] == "observed"]
    by = defaultdict(list)
    for r in rows:
        by[r["metric"]].append(r)
    metrics = {}
    for metric, block in by.items():
        final = [r for r in block if r["action"] == "keep"]
        missing = sum(r["state"] in MISSING for r in block)
        n = sum(r["state"] == "observed" for r in final)
        metrics[metric] = dict(target=c["metrics"].get(metric, {}).get("target"), raw=len(block),
            states=Counter(r["state"] for r in block), missing=missing, missing_fraction=rate(missing, len(block)),
            actions=Counter(r["action"] for r in block), issues=Counter(x for r in block for x in r["reasons"]),
            groups=len({r["group"] for r in block if r["group"]}), kept=len(final),
            retained_states=Counter(r["state"] for r in final), eligible=n, final_null=len(final)-n,
            null_fraction=rate(len(final)-n, len(final)), warnings_kept=sum(map(warning, final)),
            observed_zero=sum(r["state"] == "observed" and Decimal(r["converted"]) == 0 for r in final))
    actions = Counter(r["action"] for r in rows)
    totals = dict(raw=len(rows), kept=len(kept), eligible=len(eligible), nulls=len(kept)-len(eligible),
                  excluded=actions["exclude_duplicate"], review=actions["review"],
                  groups=len(duplicates), conflicts=sum(g["kind"] == "conflict" for g in duplicates),
                  group_members=sum(bool(r["group"]) for r in rows), warnings_kept=sum(map(warning, kept)))
    limitations = []
    if totals["review"]:
        limitations.append("unresolved rows in review.csv")
    if totals["warnings_kept"]:
        limitations.append("flagged values retained; inspect ledger")
    if not eligible:
        limitations.append("no eligible values")
    if any(x["status"] != "screened" for x in screening):
        limitations.append("some strata could not be screened")
    return dict(case_id=c["case_id"], totals=totals, metrics=metrics, field_input=field_report(rows, header, c),
                states=Counter(r["state"] for r in rows), issues=Counter(x for r in rows for x in r["reasons"]),
                duplicate_groups=duplicates, screening=screening, uncertainty=limitations,
                status="partial" if totals["review"] or not eligible else "processed")


def csv_out(path, columns, data):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(columns)
        w.writerows(data)


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n",
                    encoding="utf-8", newline="\n")


def execute(data, rules, out):
    require(not out.exists(), f"output already exists: {out}")
    raw, policy = data.read_bytes(), rules.read_bytes()
    c = load(policy.decode("utf-8-sig"))
    header, records = read_table(raw, c)
    rows = [interpret(rec, c) for rec in records]
    groups = reconcile(rows, c)
    screen_log = screen(rows, c["distribution"]) if c.get("distribution") else []
    report = summarize(rows, header, c, groups, screen_log)
    cols = ["_record", *c["key"], "_value", "_unit", "_state", "_source", "_id", "_flags"]
    require(len(set(cols)) == len(cols), "reserved output name in key; rename during staging")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        stage = Path(td)/"run"
        stage.mkdir()
        (stage/"input.csv").write_bytes(raw)
        (stage/"rules.json").write_bytes(policy)
        (stage/"clean.py").write_bytes(Path(__file__).read_bytes())
        save(stage/"report.json", report)
        with (stage/"ledger.jsonl").open("w", encoding="utf-8", newline="\n") as log:
            for r in rows:
                log.write(dumps(r)+"\n")
        for filename, included in (("clean.csv", lambda r: r["action"] == "keep"),
                                   ("eligible.csv", lambda r: r["action"] == "keep" and r["state"] == "observed"),
                                   ("review.csv", lambda r: r["action"] == "review")):
            csv_out(stage/filename, cols, ([r["record"], *r["key"].values(),
                r["value"] if r["action"] == "keep" else None, r["target"], r["state"], r["source"],
                r["original_id"], "|".join(r["reasons"])] for r in rows if included(r)))
        csv_out(stage/"actions.csv", ["record", "metric", "raw_value", "raw_unit", "converted_candidate",
                "final_value", "target", "state", "action", "winner", "group", "changed_keys", "reasons", "rule"],
                ([r["record"], r["metric"], r["raw"][c["value"]], r["raw"].get(c.get("unit")),
                  r.get("converted"), r["value"] if r["action"] == "keep" else None, r["target"], r["state"],
                  r["action"], r["parent"], r["group"], "|".join(r["changed_keys"]), "|".join(r["reasons"]),
                  r.get("evidence")] for r in rows))
        manifest = dict(version=VERSION, python=sys.version.split()[0], case_id=c["case_id"],
                        input_name=data.name, encoding=c.get("encoding","utf-8-sig"),
                        delimiter=c.get("delimiter",","), seed=None,
                        replay="python clean.py input.csv rules.json replay",
                        sha256={p.name:digest(p.read_bytes()) for p in stage.iterdir()})
        save(stage/"manifest.json", manifest)
        require(not out.exists(), "output path changed")
        os.rename(stage, out)
    return {k:report[k] for k in ("case_id", "status", "totals", "uncertainty")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "rules", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    try:
        result = execute(args.data, args.rules, args.out)
    except Exception as e:
        status = "missing_material" if isinstance(e, FileNotFoundError) else "failed"
        print(dumps(dict(status=status, error=type(e).__name__, detail=str(e))), file=sys.stderr)
        return 2
    print(dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
