"""Compare an approved target inventory to a separate reading of the final image."""
import argparse
import difflib
import json
import sys
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate key in JSON")
    return obj


def reject(value):
    raise ValueError("Not a JSON number: " + value)


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=unique, parse_constant=reject)
    require(isinstance(data, dict), "Expected JSON object")
    return data


def nonempty(value):
    return isinstance(value, str) and value.strip()


def index(records):
    require(isinstance(records, list) and records, "Need nonempty labels list")
    by_id = {}
    for item in records:
        require(isinstance(item, dict) and nonempty(item.get("id")), "Missing label id")
        key = item["id"]
        require(key not in by_id, "Duplicate occurrence: " + key)
        by_id[key] = item
    return by_id


def chars(s):
    return [f"{c} U+{ord(c):04X}" for c in s]


def diff(want, got):
    seq = difflib.SequenceMatcher(None, want, got, autojunk=False)
    return [dict(offset=i, expected=chars(want[i:j]), observed=chars(got[k:l]))
            for op, i, j, k, l in seq.get_opcodes() if op != "equal"]


def audit(plan, seen):
    for field in ("case_id", "version"):
        require(nonempty(plan.get(field)) and plan[field] == seen.get(field),
                f"Missing or inconsistent {field}")
    targets = index(plan.get("labels"))
    actual = index(seen.get("labels"))
    require(targets.keys() == actual.keys(),
            f"Missing {sorted(targets.keys()-actual.keys())}, extra {sorted(actual.keys()-targets.keys())}")
    rows = []
    for key, t in targets.items():
        a = actual[key]
        before, expected, action = t.get("before"), t.get("expected"), t.get("action")
        require(nonempty(t.get("where")) and isinstance(before, str)
                and isinstance(expected, str), f"{key}: need where, before and expected")
        require(action in ("replace", "delete", "keep", "insert"), f"{key}: unknown action")
        require((before == "" if action == "insert" else nonempty(before))
                and (expected == "" if action == "delete" else nonempty(expected))
                and ((action == "keep") == (before == expected)), f"{key}: inconsistent action")
        method = a.get("method")
        require(method in ("visual", "ocr+visual", "ocr", "unverified"), f"{key}: method")
        require("observed" in a and nonempty(a.get("note")), f"{key}: need reading and note")
        got = a["observed"]
        require(got is None or isinstance(got, str), f"{key}: observed must be string or null")
        checks = {k: a.get(k) for k in ("legible", "anchored", "clean")}
        require(all(v is None or type(v) is bool for v in checks.values()), f"{key}: check types")
        differences = diff(expected, got) if got is not None else None
        if differences or False in checks.values():
            status = "mismatch"
        elif got is None or None in checks.values() or method not in ("visual", "ocr+visual"):
            status = "review"
        else:
            status = "match"
        rows.append(dict(id=key, where=t["where"], action=action, before=before,
                         expected=expected, observed=got, method=method, **checks,
                         status=status, differences=differences, note=a["note"]))
    overall = seen.get("overall")
    require(isinstance(overall, dict) and nonempty(overall.get("note")), "Need overall.note")
    flags = {k: overall.get(k) for k in ("language", "layout", "preservation")}
    require(all(v is None or type(v) is bool for v in flags.values()), "Invalid overall flag")
    counts = {s: sum(r["status"] == s for r in rows) for s in ("match", "review", "mismatch")}
    ready = counts["match"] == len(rows) and all(flags.values())
    return dict(case_id=plan["case_id"], version=plan["version"], labels=rows,
                counts=counts, overall=dict(**flags, note=overall["note"]), ready=ready)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("plan", type=Path)
    cli.add_argument("seen", type=Path)
    cli.add_argument("report", type=Path, help="New file in the work directory")
    args = cli.parse_args()
    try:
        result = audit(read(args.plan), read(args.seen))
        with args.report.open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        print(json.dumps(dict(ready=result["ready"], counts=result["counts"])))
        sys.exit(0 if result["ready"] else 2)
    except (OSError, ValueError, TypeError) as error:
        print(json.dumps(dict(error=str(error))))
        sys.exit(1)
