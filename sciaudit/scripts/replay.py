"""Replay only local, trusted snapshots through this installed engine."""

import argparse
import sys
import tempfile
from pathlib import Path

from common import encode, read, sha, write
from run import pipeline


def replay(source, target):
    source = source.resolve()
    run = read(source / "run.json")
    plan = read(source / "plan.json")
    if sha(source / "plan.json") != read(source / "manifest.json")["files"]["plan.json"]:
        raise ValueError("plan has changed")

    def snapshot_path(meta):
        path = (source / meta["snapshot"]).resolve()
        if not path.is_relative_to(source / "snapshots") or sha(path) != meta["sha256"]:
            raise ValueError("source snapshot missing or changed")
        return str(path)

    for k, doc in run["documents"].items():
        plan[k] = snapshot_path(doc)
    for s, meta in zip(plan["sources"], run["sources"], strict=True):
        s["path"] = snapshot_path(meta)
    with tempfile.TemporaryDirectory() as td:
        new = Path(td) / "replay.json"
        write(new, plan)
        code = pipeline(argparse.Namespace(plan=new, out=target, resume=None))
    if code == 1:
        return code
    rerun = read(target / "run.json")
    same = {
        k: run[k] == rerun[k]
        for k in ("raw_n", "clean_n", "steps", "summaries", "contrasts", "tests", "figures")
    }
    same["robustness"] = run.get("robustness") == rerun.get("robustness")
    if "delivery" in plan and (target / "result.json").is_file():
        same["result.json"] = read(source / "result.json") == read(target / "result.json")
    for name in ("cleaned.csv", "membership.csv", "changes.csv"):
        same[name] = sha(source / name) == sha(target / name)
    info = {
        "identical": all(same.values()),
        "checks": same,
        "same_environment": run["environment"] == rerun["environment"],
        "same_code": run["code"] == rerun["code"],
        "scope": "pipeline calculations, row sets, plot metadata and plan-bound result; excludes external supplements",
    }
    print(encode(info))
    write(target / "replay_check.json", info)
    return code if info["identical"] else 2


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--from-run", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    sys.exit(replay(a.from_run, a.out))
