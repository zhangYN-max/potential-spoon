"""Run a reproducible plan with atomic early results and a validated cleaning checkpoint."""

import argparse
import hashlib
import importlib.metadata
import platform
import shutil
import sqlite3
import sys
import time
from pathlib import Path

from common import VERSION, encode, read, sha, write


def hashed(out, names):
    return {k: sha(out / k) for k in sorted(names)}


def paths(out, dirs):
    return [
        p.relative_to(out).as_posix() for d in dirs for p in (out / d).rglob("*") if p.is_file()
    ]


def checkpoint_key(plan, root, run):
    essential = {
        k: v
        for k, v in plan.items()
        if k
        not in (
            "plots",
            "tests",
            "summaries",
            "contrasts",
            "adjust",
            "question",
            "independent_rows",
            "delivery", "primary_id", "limitations", "crosscheck", "sensitivity",
        )
    }
    files = [root / s["path"] for s in plan["sources"]]
    files += [root / plan[k] for k in ("case", "dictionary", "task") if k in plan]
    if any(Path(str(p) + "-wal").is_file() for p in files):
        return None
    signature = [
        essential,
        [sha(p) if p.is_file() else None for p in files],
        run["environment"],
        run["code"],
    ]
    return hashlib.sha256(encode(signature).encode()).hexdigest()


def restore(src, out, key, plan, run):
    import pandas as pd

    cp = read(src / "checkpoint.json")
    if key is None or cp["key"] != key or not cp["reusable"]:
        raise ValueError("checkpoint incompatible: inputs, preparation, software or code changed")
    names = list(cp["files"])
    if any(
        not (src / n).resolve().is_relative_to(src.resolve())
        or not (out / n).resolve().is_relative_to(out.resolve())
        for n in names
    ):
        raise ValueError("invalid checkpoint paths")
    if hashed(src, names) != cp["files"]:
        raise ValueError("checkpoint contents changed")
    for n in names + ["checkpoint.json"]:
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / n, out / n)
    run.update(cp["state"])
    df = pd.read_csv(out / "cleaned.csv", dtype="string", keep_default_na=False, na_values=[""])
    for c, opt in plan.get("columns", {}).items():
        if opt.get("type") in ("number", "integer"):
            df[c] = df[c].astype(float)
    run["resumed"] = True
    return df


def pipeline(args):
    started = time.perf_counter()
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    reserved = {
        "run.json",
        "manifest.json",
        "plan.json",
        "snapshots",
        "code",
        "cleaned.csv",
        "changes.csv",
        "report.md",
        "figures",
        "raw",
        "queries",
        "steps.json",
        "validation.json",
        "sources.json",
        "aligned.csv",
        "membership.csv",
        "exclusions.csv",
        "statistics.csv",
        "tests.json",
        "checkpoint.json",
        "rules.json",
        "robustness.json",
        "robustness",
        "preflight.json",
    }
    if any((out / n).exists() for n in reserved):
        raise FileExistsError(
            "use a fresh output directory; --resume points to a separate previous run"
        )
    run = {
        "version": VERSION,
        "status": "partial",
        "stage": "input",
        "steps": [],
        "sources": [],
        "figures": [],
        "tests": [],
        "summaries": [],
        "notes": [],
        "resumed": False,
        "events": [],
    }

    def note(level, msg):
        run["notes"].append({"level": level, "message": msg})

    def publish():
        write(out / "run.json", run)

    def stage(name):
        run["stage"] = name
        run["events"].append({"stage": name, "seconds": round(time.perf_counter() - started, 6)})
        publish()

    try:
        plan = read(args.plan)
        root = args.plan.resolve().parent
        run["case_id"] = plan["case_id"]
        write(out / "plan.json", plan)
        if "case" in plan:
            case = read(root / plan["case"])
            if case["case_id"] != run["case_id"]:
                raise ValueError("case_id does not match input case")
            if "delivery" in plan:
                from contract import initialize

                initialize(case, out)
        elif "delivery" in plan:
            raise ValueError("delivery requires a case path")
        elif (out / "result.json").is_file() and read(out / "result.json").get("case_id") != run[
            "case_id"
        ]:
            raise ValueError("result belongs to a different case")
        stage("environment")
        env = run["environment"] = {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        }
        for dep in ("numpy", "pandas", "scipy", "matplotlib", "Pillow", "openpyxl", "jsonschema"):
            try:
                env[dep] = importlib.metadata.version(dep)
            except importlib.metadata.PackageNotFoundError:
                env[dep] = "unavailable"
        for f in Path(__file__).parent.glob("*.py"):
            (out / "code").mkdir(exist_ok=True)
            shutil.copyfile(f, out / "code" / f.name)
        run["code"] = hashed(out, paths(out, ["code"]))
        from analysis import analyze
        from inputs import check_keys, save_csv
        from output import draw, report
        from prepare import clean, load_sources
        from verify import verify

        check_keys(
            plan,
            "case_id case dictionary task question sources columns rules summaries contrasts tests adjust plots independent_rows decisions delivery primary_id limitations crosscheck sensitivity",
            "plan",
        )
        write(out / "rules.json", {k: plan.get(k) for k in ("columns", "rules", "decisions")})
        stage("snapshot")
        key = checkpoint_key(plan, root, run)
        if args.resume:
            df = restore(args.resume.resolve(), out, key, plan, run)
        else:
            run["documents"] = {}
            for k in ("case", "dictionary", "task"):
                if k in plan:
                    src = root / plan[k]
                    dest = out / "snapshots" / ("ref-" + k + src.suffix)
                    dest.parent.mkdir(exist_ok=True)
                    shutil.copyfile(src, dest)
                    run["documents"][k] = {
                        "path": plan[k],
                        "sha256": sha(dest),
                        "snapshot": dest.relative_to(out).as_posix(),
                    }
            stage("read")
            df = load_sources(plan, root, out, run, note)
            run["raw_n"] = len(df)
            from preflight import inspect_table

            write(out / "preflight.json", inspect_table(df, plan))
            stage("clean")
            df = clean(df, plan, run, out, note)
            run["clean_n"] = len(df)
            save_csv(df, out / "cleaned.csv")
            keep = (
                "documents",
                "sources",
                "raw_n",
                "clean_n",
                "raw_profile",
                "identical_raw_excess",
                "missing_after_parse",
                "steps",
                "notes",
            )
            files = ["aligned.csv", "steps.json", "sources.json", "cleaned.csv", "changes.csv", "preflight.json"]
            files += paths(out, ["snapshots", "raw", "queries"])
            reusable = bool(key) and all(s["status"] == "ok" for s in run["sources"])
            write(
                out / "checkpoint.json",
                {
                    "key": key,
                    "reusable": reusable,
                    "files": hashed(out, files),
                    "state": {k: run[k] for k in keep},
                },
            )
        stage("analysis")
        analyze(df, plan, out, run, note)
        if "crosscheck" in plan or "sensitivity" in plan:
            stage("robustness")
            from robustness import run_extras

            run_extras(out, run, plan, note)
        stage("plots")
        write(out / "report.md", report(run, plan))
        seen = set()
        for opt in plan.get("plots", []):
            try:
                if opt["id"].lower() in seen:
                    raise ValueError("duplicate plot name")
                seen.add(opt["id"].lower())
                run["figures"].append(draw(df, opt, plan, out, note))
            except Exception as exc:
                note("unresolved", f"plot {opt.get('id')}: {type(exc).__name__}: {exc}")
            publish()
        run["status"] = "partial" if any(n["level"] == "unresolved" for n in run["notes"]) else "ok"
        stage("verification")
        write(out / "report.md", report(run, plan))
        report_check = verify(out, False)
        write(out / "validation.json", report_check)
        if not report_check["ok"]:
            note("unresolved", f"verification failed: {report_check['issues'][:5]}")
            run["status"] = "partial"
            write(out / "report.md", report(run, plan))
        stage("done")
        files = paths(out, ["figures", "raw", "snapshots", "queries", "code", "robustness"]) + [
            n for n in reserved if (out / n).is_file()
        ]
        write(
            out / "manifest.json",
            {
                "files": hashed(out, files),
                "algorithm": "SHA-256",
                "scope": "pipeline artifacts; final contract checked separately",
            },
        )
        if "case" not in plan and not (out / "result.json").exists():
            write(out / "result.json", run)
        if "delivery" in plan:
            from contract import finalize

            try:
                summary = finalize(root / plan["case"], out)
            except Exception as exc:
                summary = {"stage": "needs_review", "issues": [f"{type(exc).__name__}: {exc}"]}
                write(out / "delivery_check.json", summary)
            print(encode(summary))
            if summary["issues"]:
                return 2
    except Exception as exc:
        run["status"] = "failed"
        run["error"] = f"{type(exc).__name__}: {exc}"
        note("failure", run["error"])
        publish()
    print(
        encode(
            {
                k: run[k]
                for k in ("case_id", "status", "stage", "resumed", "clean_n", "notes", "error")
                if k in run
            }
        )
    )
    return {"ok": 0, "partial": 2, "failed": 1}[run["status"]]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--plan", type=Path, required=True)
    cli.add_argument("--out", type=Path, default=Path("/app/output"))
    cli.add_argument("--resume", type=Path)
    sys.exit(pipeline(cli.parse_args()))
