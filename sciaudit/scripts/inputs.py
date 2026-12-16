"""Snapshot inputs before using them. Preserve textual identifiers and query evidence."""

import csv
import io
import re
import shutil
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd
from common import database, pointer, quote, read, restrict, schema, sha, write


def check_keys(obj, allowed, what):
    unknown = set(obj) - set(allowed.split())
    if unknown:
        raise ValueError(f"{what} unknown options {sorted(unknown)}")


def check_id(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name):
        raise ValueError(f"use a short ASCII identifier: {name}")
    return name


def require(df, names):
    absent = set(names) - set(df.columns)
    if absent:
        raise KeyError(f"missing {sorted(absent)}; available: {list(df.columns)}")


def save_csv(frame, path):
    buf = io.StringIO()
    frame.to_csv(buf, index=False, lineterminator="\n", na_rep="")
    write(path, buf.getvalue())


def snapshot(src, dest):
    if not src.is_file():
        raise FileNotFoundError(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dest.resolve():
        raise ValueError("input must be outside the output directory")
    with src.open("rb") as f:
        sql = f.read(16) == b"SQLite format 3\0"
    if sql and Path(str(src) + "-wal").exists():
        with database(src) as db, sqlite3.connect(":memory:") as tmp:
            db.backup(tmp)
            with sqlite3.connect(dest) as copy:
                tmp.backup(copy)
        return "logical SQLite backup including WAL"
    sig = sha(src)
    shutil.copyfile(src, dest)
    if sha(dest) != sig:
        raise IOError("source changed during copy")
    return "byte copy"


def sqlite_frame(path, opts, out, meta):
    sql = opts.get("sql")
    if not sql:
        sql = "SELECT * FROM " + quote(opts["table"])
    meta["sql"] = sql
    meta["params"] = opts.get("params", [])
    write(out / "queries" / (opts["id"] + ".sql"), sql + "\n")
    with database(path) as db:
        meta["schema"] = schema(db)
        restrict(db)
        cur = db.execute(sql, meta["params"])
        cols = [x[0] for x in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols, dtype=object)


def table(path, opts, out, meta):
    ext = path.suffix.lower().lstrip(".")
    fmt = opts.get("format", ext)
    header = opts.get("header", 0)
    names = opts.get("names")
    if header is None and not names:
        raise ValueError("header=null requires names")
    if "sql" in opts or "table" in opts or fmt in ("sqlite3", "sqlite", "db"):
        frame = sqlite_frame(path, opts, out, meta)
    elif fmt in ("xlsx", "xlsm"):
        block = pd.read_excel(
            path,
            sheet_name=opts.get("sheet", 0),
            header=None,
            dtype=object,
            keep_default_na=False,
            engine="openpyxl",
        )
        cols = names or block.iloc[header].tolist()
        frame = block.iloc[0 if header is None else header + 1 :].copy().reset_index(drop=True)
        frame.columns = cols
    elif fmt in ("json", "jsonl", "ndjson"):
        if fmt == "json":
            records = pointer(read(path), opts.get("pointer", ""))
            frame = pd.DataFrame(records, dtype=object)
        else:
            import json

            frame = pd.DataFrame(
                [
                    json.loads(x)
                    for x in path.read_text(encoding="utf-8-sig").splitlines()
                    if x.strip()
                ],
                dtype=object,
            )
    else:
        enc = opts.get("encoding", "utf-8-sig")
        sep = opts.get("sep", "\t" if fmt == "tsv" else ",")
        with path.open("r", newline="", encoding=enc, errors="strict") as f:
            rd = csv.reader(f, delimiter=sep, strict=True)
            for _ in range(header or 0):
                next(rd)
            cols = next(rd, []) if header is not None else names
            if names:
                if len(cols) != len(names):
                    raise ValueError("header width and names disagree")
                cols = names
            data, locations = [], []
            for row in rd:
                if not row:
                    meta.setdefault("blank_lines", []).append(rd.line_num)
                    continue
                if len(row) != len(cols):
                    raise ValueError(
                        f"record ending at line {rd.line_num}: {len(row)} cells, need {len(cols)}"
                    )
                data.append(row)
                locations.append(rd.line_num)
        meta.update(encoding=enc, sep=sep, line_ends=locations)
        frame = pd.DataFrame(data, columns=cols, dtype=object)
    frame.columns = [str(c) for c in frame.columns]
    validate_columns(frame)
    meta.update(rows=len(frame), columns=list(frame.columns))
    save_csv(frame, out / "raw" / (opts["id"] + ".csv"))
    mapping = opts.get("rename", {})
    require(frame, mapping)
    frame = frame.rename(columns=mapping)
    validate_columns(frame)
    meta["canonical_names"] = list(frame.columns)
    frame.insert(0, "__rid", [opts["id"] + ":" + str(i + 1) for i in range(len(frame))])
    # Normalize storage, not scientific values. Only an explicit type rule parses a measurement.
    for c in list(frame)[1:]:
        if frame[c].map(lambda x: isinstance(x, (bytes, dict, list))).any():
            raise ValueError(f"non-scalar or BLOB in {c}; select scalar values")
        frame[c] = frame[c].astype("string")
    return frame


def validate_columns(df):
    if not df.columns.is_unique or any(not c.strip() or c.startswith("__") for c in df):
        raise ValueError("duplicate, empty or reserved (__) column name")


def key_value(x, numeric):
    if pd.isna(x):
        return ("missing", "")
    if numeric:
        try:
            v = Decimal(str(x))
            if v.is_finite():
                return ("num", v)
        except InvalidOperation:
            pass
    return ("text", str(x))


def compare(left, right, opt):
    from collections import Counter

    check_keys(opt, "fields numeric", "mirror")
    cols = opt.get("fields", list(left.columns)[1:])
    numeric = opt.get("numeric", [])
    if not cols or set(numeric) - set(cols):
        raise ValueError("specify nonempty mirror fields including numeric names")

    def bag(df):
        require(df, cols)
        return Counter(
            tuple(key_value(v, c in numeric) for c, v in zip(cols, row))
            for row in df[cols].itertuples(index=False, name=None)
        )

    a, b = bag(left), bag(right)
    return {
        "fields": cols,
        "numeric": numeric,
        "left_only": sum((a - b).values()),
        "right_only": sum((b - a).values()),
        "equal": a == b,
        "examples_left": [repr(x) for x in list((a - b).items())[:4]],
        "examples_right": [repr(x) for x in list((b - a).items())[:4]],
    }
