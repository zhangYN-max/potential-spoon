"""Read-only acquisition, cell provenance and analysis-specific complete cases."""
from collections import Counter
import csv
import json
import sqlite3
from pathlib import Path
import numpy as np
import pandas as pd

from case import quote, pointer, read, sha, connect, write
from rules import validate, selection, reduce_units


def query(path, sql, params=()):
    db = connect(path)
    try:
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
        db.set_authorizer(lambda op, a, b, *_: sqlite3.SQLITE_OK if op in allowed and
                          str(b).lower() not in ("load_extension", "writefile", "readfile") else sqlite3.SQLITE_DENY)
        cur = db.execute(sql, params)
        cols = [v[0] for v in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols, dtype=object)
    finally:
        db.close()


def obtain(path, spec):
    path = Path(path)
    ext = path.suffix.lower()
    meta = {"file": path.name, "sha256": sha(path), "locator": "logical data record, one-based after header"}
    if ext in (".db", ".sqlite", ".sqlite3", ".db3") or "sql" in spec or "table" in spec:
        sql = spec.get("sql")
        if not sql:
            sql = "SELECT * FROM " + quote(spec["table"])
        meta.update(sql=sql, params=spec.get("params", []), locator="one-based query row; use stable source keys and ORDER BY")
        df = query(path, sql, meta["params"])
    elif ext in (".xlsx", ".xlsm", ".xls"):
        sheet = spec.get("sheet", 0)
        meta["sheet"] = sheet
        df = pd.read_excel(path, sheet_name=sheet, header=None, dtype=object, keep_default_na=False)
        if spec.get("header"):
            df.columns = spec["header"]
        else:
            df.columns = df.iloc[0].map(str)
            df = df.iloc[1:].reset_index(drop=True)
    elif ext in (".json", ".jsonl"):
        key = spec.get("pointer", "")
        meta["pointer"] = key
        obj = pointer(read(path), key) if ext == ".json" else [json.loads(x) for x in path.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
        df = pd.DataFrame(obj, columns=spec.get("header") if obj and isinstance(obj, list) and isinstance(obj[0], list) else None)
    else:
        with path.open(encoding=spec.get("encoding", "utf-8-sig"), newline="") as fp:
            rows = csv.reader(fp, delimiter=spec.get("sep", "\t" if ext == ".tsv" else ","), strict=True)
            data, blanks = [], []
            for j,row in enumerate(rows,1):
                if row:
                    data.append(row)
                else:
                    blanks.append(j)
            if not data:
                raise ValueError("No data rows")
            first=data[0]
            numeric=pd.to_numeric(pd.Series(first),errors="coerce").notna().mean()
            has=spec.get("has_header", not spec.get("header") and numeric<.6)
            if has:
                actual=data.pop(0)
                if spec.get("header") and spec["header"]!=actual:
                    raise ValueError("Source header differs from declared header")
                cols=actual
            else:
                cols=spec.get("header") or ["column_"+str(i+1) for i in range(len(first))]
            meta.update(blank_logical_records_skipped=blanks,has_header=has,
                        inferred_headerless=not has and not spec.get("header") and "has_header" not in spec,
                        locator="1-based nonblank data record after optional header, see blank_logical_records_skipped")
            for i, row in enumerate(data, 1):
                if len(row) != len(cols):
                    raise ValueError(f"Record {i}: expected {len(cols)} cells, got {len(row)}")
        df = pd.DataFrame(data, columns=cols)
    df.columns = list(map(str, df.columns))
    if any(not x.strip() or x.startswith("__sv") for x in df.columns) or not df.columns.is_unique:
        raise ValueError("Blank, duplicate or reserved (__sv*) column; use unique source aliases")
    if df.empty:
        raise ValueError("No source records")
    meta.update(rows=len(df), columns=list(df), key=spec.get("key"))
    for k,actual in (("sha256",meta["sha256"]),("expected_rows",len(df))):
        if k in spec and spec[k]!=actual:
            raise ValueError(f"Input {k} mismatch: observed {actual}")
    if spec.get("key"):
        ids = df[spec["key"]]
        meta["nonunique_key_rows"] = int(ids.duplicated(keep=False).sum())
        meta["blank_key_rows"] = int((ids.isna() | ids.astype(str).str.strip().eq("")).sum())
    return df, meta


def parity(df, other, columns):
    """Multiset comparison. Duplicates retained; no hidden tolerance or sorting assumption."""
    def counts(data):
        return Counter(tuple(None if pd.isna(v) else str(v) for v in row)
                       for row in data[columns].itertuples(index=False, name=None))
    a, b = counts(df), counts(other)
    return {"columns": columns, "matched": a == b, "only_primary": sum((a-b).values()),
            "only_secondary": sum((b-a).values()), "example_difference": list((a-b) or (b-a))[:3]}


def acquire(spec, out):
    df, meta = obtain(spec["input"], spec)
    df.to_csv(out / "snapshot.csv", index=False)
    profiles = []
    for col in df:
        rules = spec.get("dictionary", {}).get(col,{})
        txt = df[col].astype(str).str.strip()
        na = df[col].isna() | txt.isin([""] + list(map(str, spec.get("missing", []))) +
                                      list(map(str, rules.get("missing", []))))
        seen = txt[~na]
        nums = pd.to_numeric(seen, errors="coerce").astype(float)
        nums = nums[np.isfinite(nums)]
        profiles.append(dict(field=col, rows=len(df), missing=int(na.sum()), present=len(seen),
                             distinct_text=int(seen.nunique()), finite_numeric=len(nums),
                             numeric_min=nums.min() if len(nums) else None,
                             numeric_max=nums.max() if len(nums) else None,
                             unit=rules.get("unit"), label=rules.get("label")))
    pd.DataFrame(profiles).to_csv(out / "profile.csv",index=False)
    meta["duplicate_full_rows_including_first"] = int(df.duplicated(keep=False).sum())
    if spec.get("compare"):
        cmp = spec["compare"]
        other, origin = obtain(cmp["input"], cmp)
        meta["crosscheck"] = {"second": origin, **parity(df, other, cmp.get("columns", list(df)))}
    write(out / "source.json", meta)
    return df, meta


def clean(df, spec, fig):
    """Keep the unmodified frame for lookups. Every conversion/exclusion is localized."""
    validate(spec,fig,df)
    d = df.copy()
    d["__svrow"] = np.arange(1, len(d)+1)
    d["__svfield"] = fig.get("y", "")
    if fig.get("wide"):
        wide = fig["wide"]
        if len(set(wide)) != len(wide) or set(wide) - set(df.columns):
            raise ValueError("wide requires distinct existing column names")
        d = d.melt(id_vars=[c for c in d if c not in wide + ["__svfield"]], value_vars=wide,
                   var_name="__svfield", value_name="__svvalue")
        fig.update(group="__svfield", y="__svvalue")
    kind = fig["kind"]
    dims = ["y", "group", "facet", "pair", "low", "high", "experimental_unit"]
    if kind in ("line", "scatter", "heatmap"):
        dims += ["x"]
    if kind == "heatmap":
        dims += ["row"]
    if kind == "correlation":
        dims.remove("y")
    numeric = set(fig.get("columns", [])) if kind == "correlation" else {fig["y"]}
    numeric.update(fig[k] for k in ("low", "high") if fig.get(k))
    if kind in ("line", "scatter") and not fig.get("date"):
        numeric.add(fig["x"])
    columns = list(dict.fromkeys([fig[k] for k in dims if fig.get(k)] + sorted(numeric)))
    missing = set(columns) - set(d.columns)
    if missing:
        raise ValueError(f"Required columns absent: {sorted(missing)}")
    events = []
    keep = pd.Series(True, index=d.index)
    dictionary = spec.get("dictionary", {})

    def note(mask, col, reason, action, raw):
        for i in d.index[mask]:
            events.append({"record": int(d.at[i, "__svrow"]), "field": d.at[i, "__svfield"] if col == "__svvalue" else col,
                           "raw": str(raw.at[i]), "reason": reason, "action": action})
        if action == "exclude_this_panel":
            keep.loc[mask] = False

    selection(d,fig,note,spec)
    duplicate = df.duplicated(keep=False)
    if duplicate.any():
        note(d["__svrow"].isin(df.index[duplicate]+1), "*", "same full row; independence unresolved", "retain", d["__svrow"])
    for col in columns:
        raw = d[col].copy()
        txt = raw.astype(str).str.strip()
        rules = dictionary.get(col, {})
        na = raw.isna() | txt.isin([""] + list(map(str, spec.get("missing", []))) + list(map(str, rules.get("missing", []))))
        if col=="__svvalue":
            for field in fig["wide"]:
                na |= d["__svfield"].eq(field) & txt.isin(list(map(str,dictionary.get(field,{}).get("missing",[]))))
        note(na, col, "missing or declared sentinel", "exclude_this_panel", raw)
        if col in numeric:
            values = pd.to_numeric(txt.mask(na), errors="coerce").astype(float)
            bad = ~np.isfinite(values)
            note(bad & ~na, col, "invalid or nonfinite numeric", "exclude_this_panel", raw)
            d[col] = values
            for field in (fig["wide"] if col=="__svvalue" else [col]):
                bound=dictionary.get(field,{})
                if "range" in bound:
                    lo, hi = bound["range"]
                    affected=d["__svfield"].eq(field) if col=="__svvalue" else True
                    note(affected & ~bad & ~values.between(lo, hi), col, "outside dictionary range",
                         "exclude_this_panel" if bound.get("exclude_outside") is True else "flag_keep", raw)
            if fig.get("flag_iqr") and (~bad).sum() >= 4:
                q1, q3 = values[~bad].quantile([.25, .75])
                note(~bad & ~values.between(q1-1.5*(q3-q1), q3+1.5*(q3-q1)), col, "pooled IQR screen", "flag_keep", raw)
        elif col == fig.get("x") and fig.get("date"):
            dates = pd.to_datetime(txt.mask(na), format=fig["date"], errors="coerce", utc=True)
            note(dates.isna() & ~na, col, "invalid date", "exclude_this_panel", raw)
            d[col] = dates
        else:
            note(~na & (raw.astype(str) != txt), col, "outer whitespace", "trim", raw)
            d[col] = txt
            if rules.get("levels"):
                note(~na & ~txt.isin(list(map(str, rules["levels"]))), col, "unknown category", "flag_keep", raw)
    d = d[keep].copy()
    log = pd.DataFrame(events, columns=["record", "field", "raw", "reason", "action"])
    if not fig.get("group"):
        d["__svall"] = "All"
        fig["group"] = "__svall"
    unique=int(d["__svrow"].nunique())
    valid=len(d)
    d=reduce_units(d,fig)
    return d, log, {"input_cells_or_rows": len(keep), "used": len(d), "excluded": int((~keep).sum()),
                    "valid_observations":valid, "experimental_unit":fig.get("experimental_unit"),
                    "unique_source_records":unique, "collapsed_replicates":valid-len(d),
                    "actions": dict(Counter(log.action)), "rule": "panel-wise complete cases; no implicit deduplication"}
