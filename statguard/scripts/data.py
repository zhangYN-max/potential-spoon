"""Input adapters and row-level audit. A row locator is a logical record after header."""
import csv
import hashlib
from collections import Counter
from pathlib import Path
import numpy as np
import pandas as pd
from contract import connect, quote, tables


class Stop(Exception):
    def __init__(self, message, status="NEEDS_CONFIRMATION"):
        super().__init__(message)
        self.status = status


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path, spec, evidence):
    path = Path(path)
    suffix = path.suffix.lower()
    if not path.is_file():
        raise Stop(f"File unavailable: {path.name}", "MISSING_INPUT")
    if suffix in (".sqlite", ".db", ".sqlite3"):
        db = connect(path)
        try:
            evidence["schema"] = tables(db)
            name = spec.get("table")
            sql = spec.get("query")
            if not sql:
                if name not in evidence["schema"]:
                    raise Stop(f"Select a table from {list(evidence['schema'])}")
                sql = f"SELECT * FROM {quote(name)}"
            evidence["sql"] = sql
            if sql.lstrip().split(None, 1)[0].upper() not in {"SELECT", "WITH"}:
                raise Stop("Only a read-only SELECT is supported")
            cur = db.execute(sql)
            cols = [d[0] for d in cur.description]
            frame = pd.DataFrame(cur.fetchall(), columns=cols, dtype=object)
        finally:
            db.close()
    elif suffix == ".xlsx":
        sheet = spec.get("sheet", 0)
        evidence["sheet"] = sheet
        raw = pd.read_excel(path, sheet_name=sheet, dtype=str, keep_default_na=False, header=None)
        frame = raw.iloc[1:].copy().reset_index(drop=True)
        frame.columns = raw.iloc[0]
    elif suffix in (".json", ".jsonl"):
        frame = pd.read_json(path, lines=suffix == ".jsonl", dtype=False, convert_dates=False)
    else:
        encoding = spec.get("encoding", "utf-8-sig")
        sep = spec.get("sep", "\t" if suffix == ".tsv" else ",")
        with path.open(encoding=encoding, newline="") as f:
            rows = csv.reader(f, delimiter=sep, strict=True)
            headers = next(rows, [])
            records = []
            for i, row in enumerate(rows, 1):
                if len(row) != len(headers):
                    raise Stop(f"Ragged record #{i}: expected {len(headers)}, got {len(row)}")
                records.append(row)
        frame = pd.DataFrame(records, columns=headers)
    if frame.empty:
        raise Stop("No records", "INSUFFICIENT_DATA")
    if not frame.columns.is_unique or any(not str(c).strip() or str(c).startswith("__") for c in frame):
        raise Stop("Duplicate, empty or reserved (__) column names")
    evidence.update(rows=len(frame), fields=list(frame))
    return frame


def compare(a, b, mapping, numeric):
    # Multisets preserve multiplicities. Decimal avoids rounding together unequal values.
    from decimal import Decimal, InvalidOperation

    def norm(v, k):
        if pd.isna(v):
            return ("null", "")
        if k in numeric:
            try:
                n = Decimal(str(v))
                if n.is_finite():
                    return ("number", n)
            except InvalidOperation:
                pass
        return ("text", str(v))

    def records(frame, cols):
        return Counter(tuple(norm(x, k) for k, x in zip(mapping, row))
                       for row in frame[list(cols)].itertuples(index=False, name=None))

    if not mapping or len(set(mapping.values())) != len(mapping):
        raise Stop("Supply a non-empty one-to-one comparison field map")
    x, y = records(a, mapping), records(b, mapping.values())
    return dict(primary_only=sum((x-y).values()), reference_only=sum((y-x).values()),
                matches=x == y, mapping=mapping, rows=[len(a), len(b)])


def clean(raw, dictionary, conf, warnings):
    required = {"field", "type", "unit", "meaning", "source"}
    if not required <= set(dictionary) or dictionary.field.duplicated().any():
        raise Stop("Dictionary needs unique field,type,unit,meaning,source")
    if set(dictionary.field) != set(raw):
        raise Stop(f"Dictionary mismatch: {sorted(set(dictionary.field)^set(raw))}")
    meta = dictionary.set_index("field").to_dict("index")
    d = raw.copy()
    d.index = pd.RangeIndex(1, len(raw)+1, name="__row")
    audit, profile = [], []

    def record(mask, col, rule, action):
        for i in d.index[mask]:
            audit.append(dict(row=int(i), field=col, raw=raw.iloc[i-1][col] if col else None,
                              rule=rule, action=action))

    for col, m in meta.items():
        kind = m["type"]
        if not m["source"].strip() or not m["meaning"].strip():
            raise Stop(f"{col}: missing meaning/source")
        s = d[col].astype("string")
        stripped = s.str.strip()
        record(s.ne(stripped).fillna(False), col, "trim whitespace", "normalize")
        missing = stripped.isna() | stripped.isin([""] + m.get("missing", "").split("|"))
        record(missing, col, "missing code / SQL NULL", "NA")
        val = stripped.mask(missing)
        if kind == "numeric":
            if m["unit"].strip().lower() in {"", "?", "unknown", "未知", "待确认"}:
                raise Stop(f"{col}: confirm unit; use 1 only for a documented dimensionless field")
            v = pd.to_numeric(val, errors="coerce").astype(float)
            v = v.where(np.isfinite(v))
            unit_field = m.get("unit_field")
            if unit_field:
                labels = raw[unit_field].astype("string").str.strip()
                labels.index = d.index
                mismatch = ~missing & (labels.isna() | labels.ne(m["unit"]))
                if mismatch.any():
                    raise Stop(f"{col}: inconsistent units at rows {list(d.index[mismatch][:10])}. Supply documented conversion.")
            if m.get("min") and m.get("max") and float(m["min"]) > float(m["max"]):
                raise Stop(f"{col}: reversed bounds")
            outside = pd.Series(False, index=d.index)
            if m.get("min"):
                outside |= v.lt(float(m["min"]))
            if m.get("max"):
                outside |= v.gt(float(m["max"]))
            record(outside, col, "outside dictionary hard bounds", "NA")
            v = v.mask(outside)
        elif kind == "date":
            if not m.get("format"):
                raise Stop(f"{col}: specify date format")
            v = pd.to_datetime(val, format=m["format"], errors="coerce")
        elif kind in ("id", "category", "text"):
            v = val
            if m.get("levels"):
                v = val.where(val.isin(m["levels"].split("|")))
        else:
            raise Stop(f"{col}: unknown type {kind}")
        bad = v.isna() & ~missing
        if kind == "numeric":
            bad &= ~outside
        record(bad, col, "invalid type / level / date or nonfinite", "NA")
        d[col] = v
        rate = float(v.isna().mean())
        profile.append(dict(field=col, type=kind, unit=m["unit"], n_raw=len(v), valid=int(v.count()),
                            missing=int(missing.sum()), invalid=int(v.isna().sum()-missing.sum()), unavailable_fraction=rate,
                            unique=int(v.nunique())))
        if v.isna().sum() > missing.sum():
            warnings.append(f"{col} 有 {v.isna().sum()-missing.sum()} 个无效值，已标缺，复核原始记录。")
        if rate >= conf.get("warn_missing", .2):
            warnings.append(f"{col} 不可用比例 {rate:.1%}，核查缺失机制与选择偏倚。")

    # Identical measurements alone do not establish subject identity.
    same = d.duplicated(keep=False)
    record(same, "", "same normalized values", "candidate only")
    policy = conf.get("duplicates", "retain")
    key = conf.get("key", [])
    drop = pd.Series(False, index=d.index)
    if policy not in ("retain", "drop_exact", "unique_key"):
        raise Stop("Unknown duplicates policy")
    if policy in ("drop_exact", "unique_key"):
        if not conf.get("duplicate_basis"):
            raise Stop("Need source for duplicate rule")
        exact = raw.duplicated().to_numpy()
        drop |= exact
        record(drop, "", "exact repeat; first retained", "exclude")
    if policy == "unique_key" and not key:
        raise Stop("unique_key needs key")
    if key:
        unresolved = ~drop & (d[key].isna().any(axis=1) | d.loc[~drop].duplicated(key, keep=False).reindex(d.index, fill_value=False))
        record(unresolved, "", "missing/repeated specified key", "quarantine" if policy == "unique_key" else "review")
        if unresolved.any():
            warnings.append(f"指定键缺失或重叠 {unresolved.sum()} 行，需复核观察单位。")
            if policy == "unique_key":
                drop |= unresolved
    if same.any() and policy == "retain":
        warnings.append(f"{same.sum()} 行标准化后取值相同，未推定为重复观察，保留并待核查。")
    out = d.loc[~drop].copy()
    qc = dict(raw=len(raw), identical_candidates=int(same.sum()), excluded=int(drop.sum()), retained=len(out),
              policy=policy, key=key, profile=profile)
    return out, meta, audit, qc
