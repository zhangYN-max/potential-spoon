"""Paired fault-injection experiment on a synthetic output. No agent scores."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import read, write
from contract import main
from run import pipeline
from verify import records, verify

SKILL = Path(__file__).resolve().parents[1]


def delivery(mode, folder):
    args = ["contract.py", mode, "--out", str(folder), "--case", str(SKILL / "examples/case.json")]
    if mode == "finish":
        args.extend(["--answers", str(SKILL / "examples/answers.json")])
    with contextlib.redirect_stdout(io.StringIO()), patch.object(sys, "argv", args):
        return main() == 0


def basic(folder):
    """Readable files, row counts, fields, summary denominators and ranges."""
    try:
        r = read(folder / "run.json")
        answer = read(folder / "result.json")
        required = read(SKILL / "examples/case.json")["output_contract"]["properties"]
        return (
            set(required) <= answer.keys()
            and answer["case_id"] == r["case_id"]
            and (folder / "figures/lengths.png").stat().st_size > 0
            and (folder / "report.md").stat().st_size > 0
            and r["clean_n"] == len(records(folder / "cleaned.csv"))
            and all(s["total"] == s["missing"] + s["n"] for s in r["summaries"])
            and all(0 <= t["p"] <= 1 for t in r["tests"])
        )
    except (KeyError, ValueError, OSError):
        return False


def damage(folder, case):
    if case == "untouched":
        return
    if case in ("remove field", "final value"):
        p = folder / "result.json"
        a = read(p)
        if case == "remove field":
            del a["groups"]
        else:
            a["difference_cm"] += 0.1
        write(p, a)
        return
    name, old, new = {
        "drop clean row": ("cleaned.csv", "m:1,001,East,1.2000000000000002,pass\n", ""),
        "change measurement": ("cleaned.csv", "001,East,1.2", "001,East,2.2"),
        "change group": ("cleaned.csv", "001,East", "001,West"),
        "wrong membership": ("membership.csv", "S001,m:1,1", "S001,m:1,0"),
        "plot mismatch": ("figures/lengths.csv", "m:1,East,1.2", "m:1,East,3.2"),
        "report mismatch": ("report.md", "|1.5|", "|9.5|"),
    }[case]
    p = folder / name
    s = p.read_text(encoding="utf-8")
    if case == "drop clean row":
        old = s.splitlines(keepends=True)[1]
    if old not in s:
        raise AssertionError(f"fault not injected: {case}")
    write(p, s.replace(old, new, 1))


def experiment():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base"
        with contextlib.redirect_stdout(io.StringIO()):
            code = pipeline(Namespace(plan=SKILL / "examples/plan.json", out=base, resume=None))
        if code or not delivery("finish", base):
            raise RuntimeError("control failed")
        data = []
        for i, case in enumerate(
            [
                "untouched",
                "remove field",
                "drop clean row",
                "change measurement",
                "change group",
                "wrong membership",
                "plot mismatch",
                "report mismatch",
                "final value",
            ]
        ):
            folder = Path(tmp) / str(i)
            shutil.copytree(base, folder)
            damage(folder, case)
            baseline = basic(folder)
            enhanced = (
                baseline and verify(folder, manifest=False)["ok"] and delivery("check", folder)
            )
            data.append({"case": case, "basic_accepts": baseline, "enhanced_accepts": enhanced})
        print(json.dumps(data, indent=2))
        print(
            "faults caught out of",
            len(data) - 1,
            {k: sum(not r[k] for r in data[1:]) for k in data[0] if k != "case"},
        )
        if not data[0]["enhanced_accepts"] or any(r["enhanced_accepts"] for r in data[1:]):
            raise AssertionError(data)


if __name__ == "__main__":
    experiment()
