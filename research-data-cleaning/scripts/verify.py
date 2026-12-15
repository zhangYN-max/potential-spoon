"""Read-only reconciliation from source bytes, ledger, output tables and report."""
import argparse
import csv
import hashlib
import io
import json
import sys
import tempfile
from collections import Counter
from decimal import Decimal, localcontext
from pathlib import Path

from clean import execute, load, require, rate, MISSING, warning


def read_table(p):
    with p.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def check(out, replay=False):
    report = load((out/"report.json").read_text(encoding="utf8"))
    man = load((out/"manifest.json").read_text(encoding="utf8"))
    rules = load((out/"rules.json").read_text(encoding="utf-8-sig"))
    require(report["case_id"] == man["case_id"] == rules["case_id"], "case id")
    lines = (out/"ledger.jsonl").read_text(encoding="utf8").split("\n")
    ledger = [load(s) for s in lines if s]
    raw = (out/"input.csv").read_bytes().decode(man["encoding"])
    source = list(csv.DictReader(io.StringIO(raw, newline=""), delimiter=man["delimiter"], strict=True))
    actions = read_table(out/"actions.csv")
    require(len(source) == len(actions) == len(ledger) > 0, "source/ledger/action cardinality")
    index = {}
    for i, (row, item, action) in enumerate(zip(source, ledger, actions), 2):
        require(item["record"] == i == int(action["record"]) and row == item["raw"], f"lineage {i}")
        require(row[rules["value"]] == action["raw_value"] and item["action"] == action["action"], f"action {i}")
        require((item["state"] == "observed") == (item["value"] is not None), f"null/status {i}")
        final = item["value"] if item["action"] == "keep" else None
        require((final or "") == action["final_value"], f"excluded or missing value leaked {i}")
        if item["state"] == "observed":
            t = item["transform"]
            with localcontext() as ctx:
                ctx.prec = 1100
                y = Decimal(item["parsed"])*Decimal(t["scale"])+Decimal(t["offset"])
                require(y == Decimal(item["converted"]), f"affine map {i}")
                rule = rules["metrics"][item["metric"]]
                if "places" in rule:
                    y = y.quantize(Decimal(1).scaleb(-rule["places"]))
                require(y == Decimal(item["value"]) and rule["target"] == item["target"], f"output scale {i}")
        index[i] = item
    retained = [r["record"] for r in ledger if r["action"] == "keep"]
    review = [r["record"] for r in ledger if r["action"] == "review"]
    eligible = [i for i in retained if index[i]["value"] is not None]
    excluded = [r for r in ledger if r["action"] == "exclude_duplicate"]
    key = lambda r: tuple(r["key"][k] for k in rules["key"])
    require(len(retained) == len({key(index[i]) for i in retained}), "duplicate survived")
    for r in excluded:
        win = index[r["parent"]]
        require(win["action"] == "keep" and key(win) == key(r) and win["group"] == r["group"], "orphan exclusion")
    tables = {}
    for name, ids in [("clean", retained), ("review", review), ("eligible", eligible)]:
        data = read_table(out/(name+".csv"))
        tables[name] = data
        require([int(d["_record"]) for d in data] == ids, f"{name} set/order")
        for d in data:
            i = int(d["_record"])
            item = index[i]
            expected = (item["value"] or "") if name != "review" else ""
            require(d["_value"] == expected and d["_unit"] == (item["target"] or "")
                    and d["_state"] == item["state"] and d["_flags"] == "|".join(item["reasons"])
                    and all(d[k] == v for k,v in item["key"].items()), f"{name} values {i}")
    groups = report["duplicate_groups"]
    group_records = [i for g in groups for i in g["records"]]
    require(sorted(group_records) == [i for i,r in index.items() if r["group"]], "group coverage")
    for g in groups:
        members = [index[i] for i in g["records"]]
        winners = [r["record"] for r in members if r["action"] == "keep"]
        require(winners == ([g["winner"]] if g["winner"] else []) and len(members) > 1
                and all(r["group"] == g["group"] and r["key"] == g["key"] for r in members), "group decision")
    t = dict(raw=len(source), kept=len(retained), eligible=len(eligible), nulls=len(retained)-len(eligible),
             excluded=len(excluded), review=len(review), groups=len(groups), group_members=len(group_records),
             conflicts=sum(g["kind"] == "conflict" for g in groups), warnings_kept=sum(warning(index[i]) for i in retained))
    require(t == report["totals"] and t["raw"] == t["kept"]+t["excluded"]+t["review"], "report totals")
    require(report["states"] == dict(Counter(r["state"] for r in ledger)), "report states")
    require(report["issues"] == dict(Counter(x for r in ledger for x in r["reasons"])), "report issues")
    require(set(report["metrics"]) == {r["metric"] for r in ledger}, "metrics")
    for name, block in report["metrics"].items():
        raw_block = [r for r in ledger if r["metric"] == name]
        final = [r for r in tables["clean"] if r[rules["metric"]] == name]
        nulls = sum(r["_value"] == "" for r in final)
        missing = sum(r["state"] in MISSING for r in raw_block)
        require((block["raw"], block["kept"], block["eligible"], block["final_null"], block["null_fraction"],
                 block["missing"], block["missing_fraction"]) ==
                (len(raw_block),len(final),len(final)-nulls,nulls,rate(nulls,len(final)),missing,rate(missing,len(raw_block))),
                f"metric counts: {name}")
        require(dict(Counter(r["_state"] for r in final)) == block["retained_states"], f"metric states: {name}")
    require(set(report["field_input"]) == set(source[0]), "field coverage")
    for field, b in report["field_input"].items():
        require(b["blank"] == sum(not r[field].strip() for r in source) and b["n"] == len(source)
                and b["missing_fraction"] == rate(b["missing"], len(source))
                and b["affected"] == len(b["affected_records"]), "field counts: " + field)
    files = {"input.csv","rules.json","clean.py","ledger.jsonl","clean.csv","eligible.csv","actions.csv",
             "review.csv","report.json"}
    require(set(man["sha256"]) == files, "manifest file set")
    for name in files:
        require(man["sha256"][name] == hashlib.sha256((out/name).read_bytes()).hexdigest(), "digest: "+name)
    if replay:
        with tempfile.TemporaryDirectory() as temp:
            new = Path(temp)/"rerun"
            execute(out/"input.csv", out/"rules.json", new)
            for name in files:
                require((out/name).read_bytes() == (new/name).read_bytes(), "replay difference: " + name)
    return dict(check="passed", replay=replay, totals=t, case_id=man["case_id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.out, args.replay), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(check="failed", reason=str(exc)), ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
