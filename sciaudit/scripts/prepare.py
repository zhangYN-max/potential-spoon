"""Alignment and audited changes. Row identity survives each exclusion and join."""

import numpy as np
import pandas as pd
from common import sha, write
from inputs import check_id, check_keys, compare, require, save_csv, snapshot, table


def merge(left, right, opt, meta):
    check_keys(opt, "on validate", "join")
    keys = opt["on"]
    if not isinstance(keys, list) or not keys:
        raise ValueError("join.on must be a list of keys")
    mode = opt.get("validate", "many_to_one")
    if mode not in ("one_to_one", "many_to_one"):
        raise ValueError("pre-aggregate repeated keys with a justified rule before joining")
    for df in (left, right):
        require(df, keys)
        if df[keys].fillna("").apply(lambda x: x.str.strip().eq("")).any().any():
            raise ValueError("empty join key; resolve separately")
    overlap = set(left).intersection(right) - set(keys) - {"__rid"}
    if overlap:
        raise ValueError(f"rename overlapping columns {overlap}")
    probe = (
        left[keys]
        .drop_duplicates()
        .merge(right[keys].drop_duplicates(), on=keys, how="outer", indicator=True)
    )
    meta["keys"] = probe["_merge"].value_counts().to_dict()
    frame = left.merge(
        right.rename(columns={"__rid": "__other"}), on=keys, how="left", validate=mode, sort=False
    )
    frame["__rid"] = [
        a if pd.isna(b) else a + "+" + b for a, b in zip(frame["__rid"], frame.pop("__other"))
    ]
    meta["unmatched_rows"] = int(
        (~frame["__rid"].str.contains("+" + meta["id"] + ":", regex=False)).sum()
    )
    return frame


def load_sources(plan, root, out, run, note):
    base = None
    used = set()

    for i, spec in enumerate(plan["sources"]):
        check_keys(
            spec,
            "id path format header names rename encoding sep pointer table sql params sheet join mirror optional",
            "source",
        )
        sid = check_id(spec["id"])
        if (
            sid.lower() in used
            or sid.lower() in ("ref-task", "ref-dictionary", "ref-case")
            or (not i and any(k in spec for k in ("join", "mirror", "optional")))
        ):
            raise ValueError("unique sources required; first is mandatory primary")
        if "join" in spec and "mirror" in spec:
            raise ValueError("choose join or mirror per source")
        used.add(sid.lower())
        src = root / spec["path"]
        target = out / "snapshots" / (sid + src.suffix)
        meta = {"id": sid, "path": spec["path"], "snapshot": target.relative_to(out).as_posix()}
        run["sources"].append(meta)
        try:
            meta["copy"] = snapshot(src, target)
            meta["sha256"] = sha(target)
            df = table(target, spec, out, meta)
            if i == 0:
                if df.empty:
                    raise ValueError("empty primary input")
                base = df
            elif "mirror" in spec:
                meta["comparison"] = compare(base, df, spec["mirror"])
                if not meta["comparison"]["equal"]:
                    note(
                        "unresolved",
                        f"{sid}: mirror mismatch; primary retained pending reconciliation",
                    )
            elif "join" in spec:
                base = merge(base, df, spec["join"], meta)
                if meta["unmatched_rows"] or meta["keys"]["right_only"]:
                    note("warning", f"{sid}: unmatched keys; left rows retained, see sources")
            meta["status"] = "ok"
        except Exception as exc:
            meta.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            if not spec.get("optional"):
                raise
            note("unresolved", f"{sid} optional source failed: {exc}")
        finally:
            write(out / "sources.json", run["sources"])
    if base is None:
        raise ValueError("no primary source")
    save_csv(base, out / "aligned.csv")
    return base


def profile(df, columns):
    result = {}
    for c in columns:
        x = pd.to_numeric(df[c], errors="coerce")
        x = x[np.isfinite(x.fillna(np.nan).astype(float))]
        result[c] = {
            "finite": len(x),
            "mean": float(x.mean()) if len(x) else None,
            "median": float(x.median()) if len(x) else None,
        }
    return result


def clean(df, plan, run, out, note):
    cols = plan.get("columns", {})
    require(df, cols)
    numeric = [c for c, r in cols.items() if r.get("type") in ("number", "integer")]
    changes = []
    steps = run["steps"]
    for c in list(df)[1:]:
        df[c] = df[c].mask(df[c].eq(""))
    run["raw_profile"] = {
        c: {"blank_or_null": int(df[c].isna().sum()), "distinct": int(df[c].nunique())}
        for c in list(df)[1:]
    }
    run["identical_raw_excess"] = int(df.drop(columns="__rid").duplicated().sum())
    if run["identical_raw_excess"]:
        note("info", "Repeated raw values detected. No exclusion without an explicit rule.")

    def stage(rule, mask, action, col=None, new=None, detail=None):
        nonlocal df
        mask = mask.fillna(False).astype(bool)
        affected = df.index[mask]
        before = len(df)
        step = {
            "step": len(steps) + 1,
            "rule": rule,
            "action": action,
            "column": col,
            "before": before,
            "affected": len(affected),
            "detail": detail or {},
            "distribution_before": profile(df, numeric),
        }
        if action not in ("flag", "drop", "null", "replace", "fail"):
            raise ValueError("unknown action: " + action)
        if action == "replace":
            past = df[col].copy()
            df[col] = new
        for i in affected:
            value = past.at[i] if action == "replace" else df.at[i, col] if col else None
            changes.append(
                [
                    step["step"],
                    df.at[i, "__rid"],
                    rule,
                    action,
                    col,
                    value,
                    df.at[i, col] if action == "replace" else value if action == "flag" else None,
                ]
            )
        if action == "null":
            df.loc[mask, col] = pd.NA
        if action == "drop":
            df = df.loc[~mask].copy()
        step.update(after=len(df), distribution_after=profile(df, numeric))
        steps.append(step)
        if action == "fail" and len(affected):
            raise ValueError(
                f"{rule} {col or ''}: {len(affected)} conflicts, manual resolution required"
            )
        if df.empty:
            raise ValueError("all observations excluded by " + rule)

    def validate_action(x, allowed):
        if x not in allowed:
            raise ValueError(f"{x} not allowed; choose {allowed}")
        return x

    try:
        for c, opt in cols.items():
            check_keys(
                opt,
                "type strip missing invalid min max allowed range_action unit raw_unit factor offset format label",
                c,
            )
            kind = opt.get("type", "text")
            if kind not in ("text", "number", "integer", "date"):
                raise ValueError("unsupported type " + kind)
            if opt.get("strip"):
                v = df[c].str.strip()
                stage("strip", df[c].ne(v), "replace", c, v.mask(v.eq("")))
            sentinel = [str(v) for v in opt.get("missing", [])]
            if sentinel:
                stage("sentinel", df[c].isin(sentinel), "null", c, detail={"tokens": sentinel})
            if kind != "text":
                if kind == "date":
                    v = (
                        pd.to_datetime(df[c], format=opt["format"], errors="coerce")
                        .dt.strftime("%Y-%m-%d")
                        .astype("string")
                    )
                    bad = df[c].notna() & v.isna()
                else:
                    v = pd.to_numeric(df[c], errors="coerce").astype(float)
                    bad = df[c].notna() & ~np.isfinite(v)
                    if kind == "integer":
                        bad |= v.notna() & v.mod(1).ne(0)
                action = validate_action(opt.get("invalid", "fail"), ("drop", "null", "fail"))
                stage("invalid_" + kind, bad, action, c)
                if bad.any():
                    note("warning", f"{c}: {int(bad.sum())} conversion failures, action={action}")
                v = v.loc[df.index].mask(df[c].isna())
                if kind != "date":
                    v = v * float(opt.get("factor", 1)) + float(opt.get("offset", 0))
                    if np.isinf(v).any():
                        raise ValueError("nonfinite conversion " + c)
                stage("parse_" + kind, df[c].notna(), "replace", c, v, opt)
            bad = pd.Series(False, index=df.index)
            if "min" in opt:
                bad |= df[c].lt(opt["min"])
            if "max" in opt:
                bad |= df[c].gt(opt["max"])
            if "allowed" in opt:
                bad |= ~df[c].isin(opt["allowed"])
            if any(k in opt for k in ("min", "max", "allowed")):
                action = validate_action(
                    opt.get("range_action", "flag"), ("flag", "drop", "null", "fail")
                )
                bad &= df[c].notna()
                stage("outside_dictionary", bad, action, c, detail=opt)
                if bad.any():
                    note(
                        "unresolved" if action == "flag" else "warning",
                        f"{c}: {int(bad.sum())} outside domain ({action})",
                    )
        run["missing_after_parse"] = {c: int(df[c].isna().sum()) for c in df if c != "__rid"}
        for r in plan.get("rules", []):
            op = r["op"]
            if op == "dedup":
                check_keys(r, "op keys keep conflicts ignore reason", op)
                cols0 = [c for c in df if c not in ["__rid", *r.get("ignore", [])]]
                keys = r.get("keys", cols0)
                require(df, keys)
                if not keys or set(keys) - set(cols0):
                    raise ValueError("invalid dedup keys")
                if "keys" in r and df[keys].isna().any().any():
                    raise ValueError("missing dedup keys; resolve first")
                conflicts = df.drop_duplicates(cols0).duplicated(keys, keep=False)
                if conflicts.any() and r.get("conflicts") != "ordered":
                    stage("key_conflict", df.duplicated(keys, keep=False), "fail", detail=r)
                if conflicts.any() and not r.get("reason"):
                    raise ValueError("ordered conflict resolution requires a reason")
                keep = validate_action(r.get("keep", "first"), ("first", "last"))
                stage(op, df.duplicated(keys, keep=keep), "drop", detail=r)
            elif op == "require":
                check_keys(r, "op fields reason", op)
                stage(op, df[r["fields"]].isna().any(axis=1), "drop", detail=r)
            elif op == "filter":
                check_keys(r, "op field test value reason", op)
                x = df[r["field"]]
                test = validate_action(r["test"], ("eq", "ne", "lt", "le", "gt", "ge", "isin"))
                good = getattr(x, test)(r["value"]).fillna(False) & x.notna()
                stage(op, ~good, "drop", r["field"], detail=r)
            elif op == "impute":
                check_keys(r, "op field method by reason", op)
                c, method = r["field"], validate_action(r["method"], ("mean", "median"))
                if c not in numeric or not r.get("reason"):
                    raise ValueError("numeric imputation requires a reason")
                x = df[c]
                ref = (
                    df.groupby(r["by"], dropna=False)[c].transform(method)
                    if r.get("by")
                    else getattr(x, method)()
                )
                filled = x.fillna(ref)
                if filled.isna().any():
                    raise ValueError("imputation undefined for empty stratum")
                stage(op, x.isna(), "replace", c, filled, r)
                note("warning", f"{c}: single imputation does not propagate uncertainty")
            elif op == "outlier":
                check_keys(r, "op field method by k action reason", op)
                c = r["field"]
                if c not in numeric:
                    raise ValueError("outlier field must be numeric")
                method = validate_action(r.get("method", "iqr"), ("iqr", "mad"))
                action = validate_action(r.get("action", "flag"), ("flag", "drop", "null"))
                if action != "flag" and not r.get("reason"):
                    raise ValueError("outlier modification requires a reason")
                k = float(r.get("k", 1.5 if method == "iqr" else 3.5))
                if k <= 0:
                    raise ValueError("outlier multiplier must be positive")
                by = r.get("by")
                groups = df.groupby(by, dropna=False) if by else [("all", df)]
                mask = pd.Series(False, index=df.index)
                bounds = []
                for group, block in groups:
                    v = block[c].dropna()
                    if method == "iqr":
                        a, b = v.quantile([0.25, 0.75])
                        width = b - a
                    else:
                        a = b = v.median()
                        width = 1.4826 * (v - a).abs().median()
                    if len(v) < 4 or width <= 0:
                        note(
                            "unresolved",
                            f"{group}/{c}: insufficient observations or zero {method}; no flags inferred",
                        )
                        continue
                    low, high = a - k * width, b + k * width
                    bounds.append({"group": str(group), "n": len(v), "lower": low, "upper": high})
                    mask.loc[v.index] = (v < low) | (v > high)
                stage(op, mask, action, c, detail={**r, "bounds": bounds})
            else:
                raise ValueError("unknown cleaning op " + op)
    finally:
        save_csv(
            pd.DataFrame(changes, columns=["step", "rid", "rule", "action", "field", "old", "new"]),
            out / "changes.csv",
        )
        write(out / "steps.json", steps)
    return df.reset_index(drop=True)
