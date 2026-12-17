"""Collect multiple independent raw input diagnostics before rule execution."""
import math
from datetime import datetime


def inspect_table(df, plan, limit=300):
    problems, counts = [], {}

    def add(reason, field, rid, observed, expected, action="fail"):
        counts[reason] = counts.get(reason, 0) + 1
        if len(problems) < limit:
            problems.append(dict(reason=reason, field=field, rid=rid, observed=observed,
                                 expected=expected, action=action))

    for col, rule in plan.get("columns", {}).items():
        kind = rule.get("type", "text")
        if col not in df:
            add("missing_column", col, None, None, kind)
            continue
        missing = {str(x) for x in rule.get("missing", [])}
        for rid, raw in zip(df["__rid"], df[col].fillna("")):
            val = str(raw).strip() if rule.get("strip") else str(raw)
            if not val or val in missing:
                add("missing_value", col, rid, raw, kind, "inspect missing policy")
                continue
            try:
                if kind in ("number", "integer"):
                    val = float(val)
                    if not math.isfinite(val) or kind == "integer" and not val.is_integer():
                        raise ValueError
                    val = val * float(rule.get("factor", 1)) + float(rule.get("offset", 0))
                elif kind == "date" and "format" in rule:
                    val = datetime.strptime(val, rule["format"]).date().isoformat()
                if ("min" in rule and val < rule["min"] or "max" in rule and val > rule["max"]
                        or "allowed" in rule and val not in rule["allowed"]):
                    add("domain", col, rid, raw, rule, rule.get("range_action", "flag"))
            except (TypeError, OverflowError, ValueError):
                add("invalid", col, rid, raw, kind, rule.get("invalid", "fail"))
    for rule in plan.get("rules", []):
        keys = rule.get("keys")
        if rule.get("op") != "dedup" or not keys or not set(keys) <= set(df):
            continue
        cols = [c for c in df if c not in ["__rid", *rule.get("ignore", [])]]
        first = {}
        for row in df.fillna("").to_dict("records"):
            key = tuple(row[k] for k in keys)
            original = first.setdefault(key, row)
            if original is not row:
                delta = [k for k in cols if row[k] != original[k]]
                add("key_conflict" if delta else "identical_key", keys, row["__rid"],
                    list(key), {"first": original["__rid"], "different": delta}, "inspect dedup")
    return {"scope": "Raw, before ordered exclusions. Advisory only. See changes.csv for execution.",
            "counts": counts, "examples": problems, "omitted": sum(counts.values()) - len(problems)}
