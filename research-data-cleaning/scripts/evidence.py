"""Create machine-readable findings, readable QC notes, and source-cell decisions."""
from collections import Counter,defaultdict
from decimal import Decimal
from clean import require,rate,warning,MISSING


def summarize_cells(ledger, index, originals, rules, report):
    """Emit a final disposition for every source cell, including excluded candidates."""
    require(len(ledger)==len(index),"projected table length")
    rows=[]
    changes=[]
    reason_ids=defaultdict(list)
    by_field=defaultdict(list)
    checkpoints={}
    value, u=rules["value"],rules.get("unit")
    for r, ref in zip(ledger,index):
        raw=ref["projected"]
        require(raw==r["raw"],"projection failed")
        origin=originals[ref["source_row"]]
        col=ref["source_column"]
        require(origin["raw"][col]==raw[value],"original lexical value")
        keep=r["action"]=="keep"
        allowed=keep and r["value"] is not None
        rid=r["record"]
        loc=ref["location"]
        numeric=Decimal(r["value"]) if allowed else None
        state=r["state"]
        factors=r.get("transform")
        fields={**raw,**r["key"],value:r["value"] if allowed else None}
        if u:
            fields[u]=r["target"] if keep else None
        edits=[]
        for key in [*rules["key"],value]+([u] if u else []):
            before,after=raw[key],fields[key]
            if before!=after or (key==value and (r["reasons"] or not keep)):
                edits.append(dict(field=key,source_field=ref["columns"].get(key),before=before,after=after))
        decision={"record":rid,"id":r["original_id"],"location":loc,"key":r["key"],"metric":r["metric"],
                  "raw_value":raw[value],"raw_unit":raw.get(u),"parsed":r.get("parsed"),
                  "candidate":r.get("converted"),"qualifier":r.get("qualifier"),
                  "value":numeric,"value_text":r["value"] if allowed else None,
                  "unit":r["target"],"state":state,"action":r["action"],"eligible":allowed,
                  "flags":r["reasons"],"changed_keys":r["changed_keys"],"transform":factors,
                  "evidence":r.get("evidence",rules["dictionary"]),"workorder":rules["workorder"],
                  "group":r["group"],"winner":r["parent"] or (rid if r["group"] and keep else None),
                  "edits":edits,"warning":warning(r),"raw":raw,"fields":fields}
        rows.append(decision)
        by_field[(loc["file"],str(loc["pointer"]),col)].append(decision)
        for flag in dict.fromkeys(r["reasons"]):
            reason_ids[flag].append(rid)
        if edits or not keep or r["reasons"]:
            changes.append({k:v for k,v in decision.items() if k not in ("fields","raw")})
        if allowed and factors:
            label=(r["metric"],factors["from"],factors["to"])
            checkpoints.setdefault(label,dict(record=rid,location=loc,input=r["parsed"],**factors,
                                              unrounded=r["converted"],final=r["value"]))
    field_qc=[]
    for (file,pointer,col),block in by_field.items():
        n=len(block)
        kept=[r for r in block if r["action"]=="keep"]
        missing=[r["record"] for r in block if r["state"] in MISSING]
        invalid=[r["record"] for r in block if r["state"]=="invalid"]
        nulls=[r["record"] for r in kept if not r["eligible"]]
        field_qc.append(dict(file=file,pointer=block[0]["location"]["pointer"],field=col,
             n=n,missing_ids=missing,missing_fraction=rate(len(missing),n),invalid_ids=invalid,
             actions=Counter(r["action"] for r in block),states=Counter(r["state"] for r in block),
             numeric_conversions=[r["record"] for r in block if "unit_conversion" in r["flags"]],
             kept=len(kept),null_after_ids=nulls,null_after_fraction=rate(len(nulls),len(kept)),
             zero_kept=[r["record"] for r in kept if r["eligible"] and Decimal(r["candidate"])==0],
             duplicate_groups=sorted({r["group"] for r in block if r["group"]}),
             retained_warnings=[r["record"] for r in kept if r["warning"]]))
    quality={**report,"source_fields":field_qc,"issue_records":dict(reason_ids),
             "changed_or_flagged":len(changes),"unit_checks":list(checkpoints.values())}
    kept=[r for r in rows if r["action"]=="keep"]
    review=[r for r in rows if r["action"]=="review"]
    excluded=[r for r in rows if r["action"]=="exclude_duplicate"]
    eligible=[r for r in kept if r["eligible"]]
    by_id={r["record"]:r for r in rows}
    for group in report["duplicate_groups"]:
        group["source_ids"]=[by_id[i]["id"] for i in group["records"]]
        win=group["winner"]
        group["winner_id"]=by_id[win]["id"] if win else None
        group["candidates"]=[{"record":i,"location":by_id[i]["location"],"value":by_id[i]["candidate"],
                             "state":by_id[i]["state"],"action":by_id[i]["action"]} for i in group["records"]]
    return dict(all_rows=rows,rows=kept,review_rows=review,excluded_rows=excluded,eligible=eligible,
                review_ids=[r["id"] for r in review],excluded_ids=[r["id"] for r in excluded],
                quality=quality,changes=changes,groups=report["duplicate_groups"],totals=report["totals"],
                metrics=report["metrics"],states=report["states"],issue_records=dict(reason_ids),
                uncertainty=report["uncertainty"],source_fields=field_qc,unit_checks=list(checkpoints.values()))


def narrative(parts):
    t=parts["totals"]
    lines=["# 汇总表清洗与质量核对","",
        f"共核对 {t['raw']} 个源单元。保留 {t['kept']} 个，其中可用 {t['eligible']} 个、空值 {t['nulls']} 个。"
        f"排除重复 {t['excluded']} 个，隔离待核 {t['review']} 个。"
        f"共 {t['groups']} 个重复组，{t['conflicts']} 个含冲突。", "",
        "|指标|目标单位|原始|语义缺失|无效|保留|保留空值|可用|可用真零|保留警告|",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    esc=lambda x:str(x or "—").replace("|","\\|").replace("\n"," ")
    for k,v in parts["metrics"].items():
        lines.append(f"|{esc(k)}|{esc(v['target'])}|{v['raw']}|{v['missing']}|{v['states'].get('invalid',0)}|"
                     f"{v['kept']}|{v['final_null']}|{v['eligible']}|{v['observed_zero']}|{v['warnings_kept']}|")
    lines.extend(["","语义缺失和无效按输入单元计算，空值按保留单元计算。未知或冲突项不参与分析。"
        "每个单元只有一种去向，问题标签可以重叠。未插补，未从汇总表推断个体或总体。","",
        "## 换算抽查",""])
    for x in parts["unit_checks"]:
        lines.append(f"- 记录 {x['record']}，{x['input']} {esc(x['from'])} × {x['scale']} + "
                     f"{x['offset']} = {x['unrounded']} {esc(x['to'])}，交付值 {x['final']}。")
    if not parts["unit_checks"]:
        lines.append("无可用的换算实例。")
    lines.extend(["","## 需复核的源单元",""])
    flagged=[r for r in parts["all_rows"] if r["action"]=="review" or r["warning"] or r["state"]=="invalid"]
    for r in flagged:
        loc=r["location"]
        lines.append(f"- {r['record']} · {esc(loc['file'])} / {loc['record']} / {esc(loc['column'])} · "
                     f"{r['action']} · {r['state']} · {', '.join(r['flags'])} · {esc(r['evidence'])}")
    if not flagged:
        lines.append("已映射的单元中未发现隔离、无效或软警告。")
    return "\n".join(lines)+"\n"
