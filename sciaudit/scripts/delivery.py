"""Declarative answer references, independent target definitions and artifact checks."""
import csv
import math
import re
from collections import Counter
from pathlib import Path, PureWindowsPath
from statistics import mean
from xml.etree import ElementTree

from common import pointer, read, sha


def one(rows, name):
    rows = list(rows)
    if len(rows) != 1:
        raise ValueError(f"{name}: expected a unique result, found {len(rows)}")
    row = rows[0]
    if "error" in row:
        raise ValueError(f"{name}: {row['error']}")
    return row


def named(run, name):
    return one((r for section in ("tests", "contrasts", "summaries", "figures")
                for r in run.get(section, []) if r["id"] == name), name)


def group_rows(run, spec):
    return [s for s in run["summaries"] if s["field"] == spec["field"]
            and set(s["group"]) == set(spec.get("by", []))]


def local(out, rel):
    if not isinstance(rel, str) or not rel.strip():
        raise ValueError("empty artifact reference")
    path = Path(rel)
    if path.is_absolute() or PureWindowsPath(rel).drive or ".." in PureWindowsPath(rel).parts:
        raise ValueError(f"expected path relative to output: {rel}")
    target = out / path
    if not target.resolve().is_relative_to(out.resolve()) or target.is_symlink():
        raise ValueError(f"external path: {rel}")
    return target


def resolve(value, run, out=None):
    if isinstance(value, list):
        return [resolve(v, run, out) for v in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1:
        key, ref = next(iter(value.items()))
        if key == "$from":
            return pointer(run, ref)
        if key == "$metric":
            name, sep, field = ref.partition(".")
            row = named(run, name)
            return pointer(row, "/" + field.replace(".", "/")) if sep else row
        if key == "$summary":
            row = one((s for s in run["summaries"] if s["field"] == ref["field"]
                       and s["group"] == ref.get("group", {})), ref)
            return row[ref["stat"]]
        if key == "$groups":
            return group_rows(run, ref)
        if key == "$json":
            return pointer(read(local(out, ref["file"])), ref.get("pointer", ""))
        if key == "$round":
            return round(resolve(ref[0], run, out), int(ref[1]))
        if key.startswith("$") and key != "$schema":
            raise ValueError(f"unknown binding {key}")
    return {k: resolve(v, run, out) for k, v in value.items()}


def required_files(spec):
    result = []
    if not isinstance(spec, dict):
        return result
    for key in ("required_files", "required_artifacts", "output_files", "required_outputs_files"):
        vals = spec.get(key, [])
        if isinstance(vals, str):
            vals = [vals]
        for entry in vals:
            if isinstance(entry, dict):
                if entry.get("required") is False:
                    continue
                entry = entry.get("path") or entry.get("filename") or entry.get("name")
            if not isinstance(entry, str):
                raise ValueError(f"inspect {key} manually: missing file path")
            result.append(entry)
    for key in ("result.json", "json_schema", "schema", "result_json"):
        result += required_files(spec.get(key))
    return list(dict.fromkeys(result))


def file_hash(out, rel):
    p = local(out, rel)
    if not p.is_file() or not p.stat().st_size:
        raise ValueError(f"missing or empty file {rel}")
    ext = p.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg"):
        from PIL import Image

        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im:
            im.load()
            if ext == ".png" and im.format != "PNG":
                raise ValueError("not a PNG")
    elif ext == ".svg":
        root = ElementTree.parse(p).getroot()
        if root.tag.split("}")[-1] != "svg" or not len(root):
            raise ValueError("empty or invalid SVG")
    elif ext == ".json":
        read(p)
    elif ext in (".md", ".txt", ".sql", ".csv", ".tsv", ".py"):
        with p.open(encoding="utf-8-sig") as f:
            if not any(line.strip() for line in f):
                raise ValueError("blank file")
    return sha(p)


def as_pointer(path):
    return path if path.startswith("/") else "/" + path.replace("~", "~0").replace("/", "~1")


def numeric_equal(a, b):
    return type(a) in (int, float) and type(b) in (int, float) and math.isclose(
        a, b, rel_tol=1e-10, abs_tol=1e-12)


def check_target(spec, value, plan, run, out):
    """An expectation is defined separately from the pointer used to fill the answer."""
    kind = spec["kind"]
    if kind == "groups":
        rows = group_rows(run, spec)
        if not rows or not isinstance(value, list):
            raise ValueError("expected nonempty grouped summaries")
        from json import dumps
        def packed(items):
            return Counter(dumps(row, sort_keys=True, ensure_ascii=False) for row in items)
        if packed(value) != packed(rows):
            raise ValueError("wrong group coverage or statistics")
        if "levels" in spec:
            by, = spec["by"]
            if Counter(s["group"][by] for s in rows) != Counter(spec["levels"]):
                raise ValueError("missing or extra group levels")
        return
    if kind == "nonempty":
        if value is None or value == [] or value == {} or (isinstance(value, str) and not value.strip()):
            raise ValueError("required content is empty")
        return
    if kind == "summary":
        y = spec["field"]
        expected = resolve({"$summary": spec}, run)
    else:
        row = named(run, spec["id"])
        cfg = row.get("request", {})
        y = cfg.get("y", row.get("field"))
        for k in ("y", "group", "levels", "pair", "method", "x", "family"):
            if k in spec and cfg.get(k) != spec[k]:
                raise ValueError(f"{k} mismatch: computed {cfg.get(k)}, expected {spec[k]}")
        if kind in ("difference", "ratio"):
            metric = row.get("metric") or (
                "difference" if row.get("method") in ("welch", "paired") else None)
            if metric != kind:
                raise ValueError(f"wrong estimand for {spec['id']}")
            first, second = spec["levels"]
            col, g = spec["y"], spec["group"]
            with (out / "cleaned.csv").open(encoding="utf-8", newline="") as f:
                data = list(csv.DictReader(f))
            def matches(r, level):
                if plan.get("columns", {}).get(g, {}).get("type") in ("integer", "number"):
                    return r[g] != "" and float(r[g]) == float(level)
                return r[g] == str(level)
            samples = [[r for r in data if matches(r, level) and r[col] != ""]
                       for level in (first, second)]
            if cfg.get("pair"):
                groups = [{r[cfg["pair"]]: float(r[col]) for r in s if r[cfg["pair"]]}
                          for s in samples]
                common = groups[0].keys() & groups[1].keys()
                expected = mean(groups[0][k] - groups[1][k] for k in common)
                sizes = [len(common)] * 2
            else:
                a, b = [mean(float(r[col]) for r in s) for s in samples]
                expected = a - b if kind == "difference" else a / b
                sizes = list(map(len, samples))
            if "n" in spec and spec["n"] != sizes:
                raise ValueError("denominator mismatch")
            if not numeric_equal(expected, row.get("effect", row.get("value"))):
                raise ValueError("recomputed outcome differs from analysis")
        elif kind == "metric":
            expected = row[spec["stat"]]
        else:
            raise ValueError(f"unknown target {kind}")
    if "unit" in spec:
        actual = "" if kind == "ratio" else plan["columns"][y].get("unit", "")
        if actual != spec["unit"]:
            raise ValueError(f"unit mismatch: {actual}")
    if "digits" in spec:
        expected = round(expected, spec["digits"])
    if not (numeric_equal(expected, value) or type(expected) == type(value) and expected == value):
        raise ValueError(f"expected {expected!r}, found {value!r}")


def evidence_paths(answer, settings):
    refs = []
    fields = settings.get("evidence_fields")
    if fields is None:
        fields = []
        for k in ("evidence", "files", "artifacts"):
            v = answer.get(k)
            if isinstance(v, list) and v and all(isinstance(x, str) and
                    re.fullmatch(r"[^\n]+\.[A-Za-z0-9]{1,10}", x) for x in v):
                fields.append(k)
    for path in fields:
        v = pointer(answer, as_pointer(path))
        if not v:
            raise ValueError(f"{path}: no evidence")
        refs.extend(v if isinstance(v, list) else [v])
    return refs
