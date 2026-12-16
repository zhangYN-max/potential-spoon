"""Local paired timings. Report machine-specific times, never a model speedup."""

import contextlib
import io
import sys
import tempfile
from argparse import Namespace
from pathlib import Path
from statistics import median
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import encode, read, sha, write
from run import pipeline


def experiment():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(
            root / "data.csv",
            "id,batch,x,y\n" + "".join(f"{i:05d},{i % 4},{i % 17},{i % 71}\n" for i in range(1200)),
        )
        plan = root / "plan.json"
        write(
            plan,
            {
                "case_id": "synthetic-timing",
                "sources": [{"id": "s", "path": "data.csv"}],
                "columns": {"x": {"type": "number"}, "y": {"type": "number"}},
                "rules": [
                    {"op": "dedup", "keys": ["id"]},
                    {"op": "outlier", "field": "x", "by": ["batch"]},
                ],
                "summaries": [{"fields": ["x", "y"], "by": ["batch"]}],
            },
        )

        def run(index, resume):
            out = root / f"run{index}"
            start = perf_counter()
            with contextlib.redirect_stdout(io.StringIO()):
                status = pipeline(Namespace(plan=plan, out=out, resume=resume))
            elapsed = perf_counter() - start
            if status:
                raise ValueError(read(out / "run.json")["notes"])
            return out, elapsed

        reference, _ = run("warm", None)
        elapsed = {"full": [], "resume": []}
        fields = ["statistics.csv", "changes.csv", "cleaned.csv", "membership.csv", "report.md"]
        for i in range(6):
            for mode in ["full", "resume"] if i % 2 == 0 else ["resume", "full"]:
                out, sec = run(str(i) + mode, reference if mode == "resume" else None)
                if any(sha(out / n) != sha(reference / n) for n in fields):
                    raise AssertionError("output drift")
                elapsed[mode].append(round(sec, 6))
        print(
            encode(
                {
                    "seconds": elapsed,
                    "median_seconds": {k: median(v) for k, v in elapsed.items()},
                    "compared": fields,
                    "identical": True,
                }
            )
        )


if __name__ == "__main__":
    experiment()
