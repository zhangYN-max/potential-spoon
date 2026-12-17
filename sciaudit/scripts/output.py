"""Publish from the same numerical objects used by the analysis."""

import csv
import warnings

import numpy as np
import pandas as pd
from analysis import numbers, value
from common import sha, write
from inputs import check_id, check_keys, require, save_csv


def fmt(x):
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "是" if x else "否"
    if isinstance(x, (list, tuple)):
        return "[" + ", ".join(map(fmt, x)) + "]"
    if isinstance(x, (int, float)):
        return format(x, ".8g")
    return str(x).replace("|", r"\|").replace("\n", " ")


def label(c, plan):
    rule = plan.get("columns", {}).get(c, {})
    unit = rule.get("unit")
    return rule.get("label", c) + (f" ({unit})" if unit else "")


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def linked_rows(df, opt, plan, out):
    """Join by record ID, never by the position of a test in the results."""
    aid = opt.get("analysis_id")
    if aid is None:
        return df, {}
    check_id(aid)
    ids = [
        r["rid"] for r in read_rows(out / "membership.csv")
        if r["id"] == aid and r["included"] == "1"
    ]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError(f"{aid}: no eligible sample or duplicate members")
    spec = next(
        (a for key in ("tests", "contrasts") for a in plan.get(key, []) if a["id"] == aid),
        None,
    )
    if spec is None:
        row = next(r for r in read_rows(out / "statistics.csv") if r["id"] == aid)
        spec = {"y": row["field"]}
    if opt["y"] != spec["y"]:
        raise ValueError(f"{aid}: plot and analysis outcomes differ")
    if opt["kind"] in ("box", "mean_ci", "paired") and spec.get("group", opt["x"]) != opt["x"]:
        raise ValueError(f"{aid}: plot and analysis groups differ")
    if opt["kind"] == "mean_ci" and spec.get("pair"):
        raise ValueError("paired sample: use paired or box; group CIs do not describe differences")
    return df.set_index("__rid", drop=False).loc[ids], spec


def plot_frame(df, opt, plan, spec=None):
    kind = opt["kind"]
    if kind not in ["line", "scatter", "box", "hist", "mean_ci", "bar", "paired"]:
        raise ValueError("use scatter, box, hist, bar, line, paired or mean_ci")
    x = opt.get("x")
    y = opt["y"]
    cols = list(dict.fromkeys(c for c in [x, y, opt.get("by")] if c))
    if kind == "paired":
        if not spec or spec.get("method") not in ("paired", "wilcoxon") or x != spec["group"]:
            raise ValueError("paired plot requires analysis_id of a paired test and x=group")
        cols.append(spec["pair"])
    require(df, cols)
    numbers(df, [y])
    if kind == "scatter":
        numbers(df, [x])
    if kind in ("line", "bar", "box", "mean_ci") and not x:
        raise ValueError("x required")
    if kind == "hist" and x:
        raise ValueError("hist uses y as measurement, omit x")
    if opt.get("by") and kind not in ("scatter", "line"):
        raise ValueError("by groups only for line and scatter")
    frame = df[["__rid", *cols]].dropna(subset=cols)
    if opt.get("analysis_id") and len(frame) != len(df):
        raise ValueError("plot fields would exclude bound analysis members")
    if frame.empty:
        raise ValueError("no complete rows for plot")
    if kind == "line":
        if frame.duplicated([k for k in [x, opt.get("by")] if k]).any():
            raise ValueError("line has duplicate x; aggregate explicitly or use scatter")
        frame = frame.sort_values(x, kind="stable")
    if kind == "bar" and (frame[x].duplicated().any() or len(frame) > 40):
        raise ValueError("use one value per category, at most 40 bars")
    return frame


def draw(df, opt, plan, out, note):
    check_keys(opt, "id kind x y by title bins analysis_id order", "plot")
    if "order" in opt and opt["kind"] != "paired":
        raise ValueError("order applies to paired plots only")
    if "bins" in opt and opt["kind"] != "hist":
        raise ValueError("bins applies to histograms only")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager as fm
    from matplotlib import pyplot as plt
    from scipy import stats

    pid = check_id(opt["id"])
    selected, spec = linked_rows(df, opt, plan, out)
    frame = plot_frame(selected, opt, plan, spec)
    directory = out / "figures"
    directory.mkdir(exist_ok=True)
    save_csv(frame, directory / (pid + ".csv"))
    colors = ["#007970", "#B04710", "#405FB0", "#893A80", "#725E10", "#424F5B"]
    fonts = {f.name for f in fm.fontManager.ttflist}
    font = next(
        (
            f
            for f in [
                "Noto Sans CJK SC",
                "Microsoft YaHei",
                "WenQuanYi Zen Hei",
                "SimHei",
                "Arial Unicode MS",
            ]
            if f in fonts
        ),
        "DejaVu Sans",
    )
    x, y, by, kind = opt.get("x"), opt["y"], opt.get("by"), opt["kind"]
    xlabel = label(x, plan) if x else label(y, plan)
    ylabel = "Count" if kind == "hist" else label(y, plan)
    title = opt.get("title", f"Distribution of {xlabel}" if kind == "hist" else f"{ylabel} by {xlabel}")
    detail = {
        "id": pid,
        "kind": kind,
        "title": title,
        "source": "figures/" + pid + ".csv",
        "n": len(frame),
        "analysis_id": opt.get("analysis_id"),
        "excluded": len(df) - len(frame),
        "x_label": xlabel,
        "y_label": ylabel,
        "request": opt,
    }
    with plt.rc_context(
        {
            "font.family": font,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.unicode_minus": False,
            "svg.hashsalt": "sciaudit2",
            "text.parse_math": False,
        }
    ):
        fig, ax = plt.subplots(figsize=(8.4, 5.2), layout="constrained")
        fig.get_layout_engine().set(w_pad=0.22, h_pad=0.20)
        try:
            with warnings.catch_warnings(record=True) as ws:
                warnings.simplefilter("always")
                ax.set_axisbelow(True)
                ax.grid(axis="y", color="#DBE4E7", lw=0.7)
                ax.set_title(
                    title,
                    loc="left",
                    pad=18,
                    fontweight="bold",
                    fontsize=14,
                    color="#18313C",
                    wrap=True,
                )
                ax.set_xlabel(xlabel, labelpad=9)
                ax.set_ylabel(ylabel, labelpad=9)
                if kind in ("line", "scatter"):
                    parts = list(frame.groupby(by, sort=True)) if by else [("", frame)]
                    if len(parts) > 12:
                        raise ValueError("too many series; facet or filter")
                    for i, (name, g) in enumerate(parts):
                        kwargs = {
                            "color": colors[i % len(colors)],
                            "label": str(name),
                            "marker": ["o", "^", "s", "D", "v", "P", "X"][i % 7],
                        }
                        if kind == "scatter":
                            ax.scatter(
                                g[x].to_numpy(),
                                g[y],
                                alpha=0.65,
                                s=26,
                                edgecolors="white",
                                linewidths=0.35,
                                **kwargs,
                            )
                        else:
                            ax.plot(g[x].to_numpy(), g[y], lw=1.8, ms=4, **kwargs)
                    if by:
                        ax.legend(title=by, frameon=False, bbox_to_anchor=(1, 1), loc="upper left")
                    if not pd.api.types.is_numeric_dtype(frame[x]) and frame[x].nunique() > 6:
                        ax.set_xticks(ax.get_xticks()[:: max(1, (frame[x].nunique() + 7) // 8)])
                        ax.tick_params(axis="x", labelrotation=30)
                elif kind == "paired":
                    levels = opt.get("order", spec["levels"])
                    if levels not in (spec["levels"], spec["levels"][::-1]):
                        raise ValueError("order must contain the two matched levels")
                    mat = frame.pivot(index=spec["pair"], columns=x, values=y)[levels]
                    if mat.isna().any().any() or 2 * len(mat) != len(frame):
                        raise ValueError("paired plot requires complete pairs")
                    ax.plot([0, 1], mat.to_numpy(float).T, "o-", color=colors[0], alpha=0.45, lw=1.1, ms=4)
                    ax.set_xticks([0, 1], [str(v) for v in levels])
                    ax.set_xlim(-0.25, 1.25)
                    ax.set_xlabel(f"{xlabel} ({len(mat)} pairs)")
                    detail.update(pairs=len(mat), pair_key=spec["pair"], levels=levels)
                elif kind == "hist":
                    values = frame[y].to_numpy(float)
                    bins = opt.get("bins", "auto")
                    if isinstance(bins, int) and not 0 < bins <= 512:
                        raise ValueError("select between 1 and 512 bins")
                    if bins in ("auto", "fd"):
                        width = 2 * np.diff(np.percentile(values, [25, 75]))[0] / np.cbrt(len(values))
                        if width > 0 and np.ptp(values) / width > 512:
                            raise ValueError("extreme automatic bin count; specify bounded bins")
                    edges = np.histogram_bin_edges(values, bins=bins)
                    if not 2 <= len(edges) <= 513 or not np.isfinite(edges).all() or not (np.diff(edges) > 0).all():
                        raise ValueError("need 1–512 strictly increasing finite bins")
                    if min(values) < edges[0] or max(values) > edges[-1]:
                        raise ValueError("bin edges do not cover all members")
                    counts = np.histogram(values, bins=edges)[0]
                    widths = np.diff(edges)
                    # For unequal bins, preserve counts as *area* instead of bar height.
                    density = not np.allclose(widths, widths[0], rtol=1e-10, atol=0)
                    if density:
                        unit = plan["columns"][y].get("unit") or "unit"
                        detail["y_label"] = f"Count per {unit}"
                        ax.set_ylabel(detail["y_label"], labelpad=9)
                    else:
                        from matplotlib.ticker import MaxNLocator

                        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
                    heights = counts / widths if density else counts
                    ax.bar(edges[:-1], heights, width=widths, align="edge",
                           color=colors[0], edgecolor="white", linewidth=0.8)
                    slots = np.searchsorted(edges[1:-1], values, side="right")
                    members = [[] for _ in counts]
                    for slot, rid in zip(slots, frame["__rid"]):
                        members[slot].append(rid)
                    detail.update(counts=counts.astype(int).tolist(), edges=edges.tolist(),
                                  bin_members=members, bins_closed="left; last includes right",
                                  heights=heights.tolist(), height_stat="count/width" if density else "count")
                elif kind == "bar":
                    ax.bar(frame[x].astype(str), frame[y], color=colors[0], width=0.67)
                    ax.axhline(0, lw=0.8, color="#35464C")
                    ax.tick_params(axis="x", labelrotation=30)
                else:
                    groups = list(frame.groupby(x, sort=True))
                    if len(groups) > 24:
                        raise ValueError("too many categories; facet or subset explicitly")
                    labels = [f"{key}\n(n={len(g)})" for key, g in groups]
                    series = [g[y].to_numpy(float) for key, g in groups]
                    detail["groups"] = [
                        {"level": value(key), "n": len(g), "members": g["__rid"].tolist()}
                        for key, g in groups
                    ]
                    indices = np.arange(1, len(groups) + 1)
                    if kind == "mean_ci":
                        if plan.get("independent_rows") is not True or min(map(len, series)) < 2:
                            raise ValueError("CI requires independent rows and n>=2 per group")
                        half = [stats.sem(v) * stats.t.ppf(0.975, len(v) - 1) for v in series]
                        if min(half) <= 0:
                            raise ValueError("zero spread; show raw observations")
                        means = list(map(np.mean, series))
                        ax.errorbar(
                            indices, means, yerr=half, fmt="o", color=colors[0], capsize=5, lw=1.6
                        )
                        detail.update(
                            means=means, half_widths=half, interval="95% Student t CI of mean"
                        )
                        ax.set_ylabel(ylabel + " · mean (95% t CI)")
                    else:
                        res = ax.boxplot(
                            series,
                            patch_artist=True,
                            showfliers=True,
                            whis=1.5,
                            medianprops={"color": "#132E3D", "linewidth": 2},
                            flierprops={
                                "marker": "o",
                                "markersize": 3,
                                "markeredgecolor": colors[1],
                            },
                        )
                        for i, box in enumerate(res["boxes"]):
                            box.set(facecolor=colors[i % len(colors)], alpha=0.48)
                        detail.update(
                            whiskers="within 1.5 x IQR, fliers shown",
                            quartiles=[np.quantile(v, [0.25, 0.5, 0.75]).tolist() for v in series],
                        )
                    ax.set_xlim(0.4, len(groups) + 0.6)
                    ax.set_xticks(indices, labels, rotation=25 if len(labels) > 5 else 0)
                description = (
                    f"{pid} | {detail['source']} | n={len(frame)} | "
                    f"{opt.get('analysis_id') or 'descriptive'} | {sha(out / detail['source'])}"
                )
                fig.savefig(directory / (pid + ".png"), dpi=180, metadata={"Description": description})
                fig.savefig(directory / (pid + ".svg"), metadata={"Date": None, "Description": description})
                missing = any("Glyph" in str(w.message) for w in ws)
                if missing:
                    note(
                        "unresolved",
                        f"{pid}: missing glyphs; use supported font or documented aliases",
                    )
                if any("layout" in str(w.message).lower() for w in ws):
                    note("unresolved", f"{pid}: check layout")
        finally:
            plt.close(fig)
    write(directory / (pid + ".json"), detail)
    return detail


def headline(run, plan):
    """State the designated estimand first, including an unsuccessful primary."""
    options = [
        item for field in ("tests", "contrasts", "summaries") for item in run.get(field, [])
    ]
    target = plan.get("primary_id")
    r = next((item for item in options if target is None or item["id"] == target), None)
    if r is None:
        if target is not None:
            return [f"**主结果** {fmt(target)} 未找到，请核对分析编号。"]
        return [f"**数据核对** 从 {run['raw_n']} 行得到 {run['clean_n']} 行，详见处理步骤和来源。"]
    heading = "**主结果** " + r["id"] + " · "
    if "error" in r:
        return [heading + "无法估计，" + fmt(r["error"])]
    if "field" in r:
        group = ", ".join(f"{k}={fmt(v)}" for k, v in r["group"].items()) or "全体"
        heading += f"{fmt(label(r['field'], plan))} · {group} · 均值"
        n, total, effect, ci = r["n"], r["total"], r["mean"], r["mean_ci95"]
        unit = r["unit"]
    else:
        spec = r["request"]
        levels, method = spec.get("levels"), r.get("method")
        heading += fmt(label(spec["y"], plan)) + " · "
        unit = plan.get("columns", {}).get(spec["y"], {}).get("unit", "")
        total = run["clean_n"]
        if method is None:
            n, effect, ci = sum(r["n"]), r["value"], None
            if r["metric"] == "ratio":
                heading += f"{fmt(levels[0])} 除以 {fmt(levels[1])} 的均值比"
                unit = ""
            else:
                heading += f"{fmt(levels[0])} 减 {fmt(levels[1])} 的均值差"
        else:
            n, effect, ci = r["n"], r["effect"], r["interval"]
            if method in ("paired", "welch", "wilcoxon"):
                title = {"paired": "配对均差", "welch": "均值差", "wilcoxon": "配对差中位数"}
                heading += f"{fmt(levels[0])} 减 {fmt(levels[1])} 的{title[method]}"
            else:
                heading += f"{fmt(levels or label(spec['x'], plan))} · {fmt(r['effect_name'])}"
                unit = ""
            heading += f"（{fmt(method)}）"
    suffix = " " + fmt(unit) if unit and effect is not None else ""
    result = f"**估计值** {fmt(effect)}{suffix}，有效记录 {n}/{total} 行"
    if "pairs" in r:
        result += f"，其中完整配对 {r['pairs']} 对"
    if ci is not None:
        result += f"，95% 区间 {fmt(ci)}{suffix}"
    if "p" in r:
        result += f"，p = {fmt(r['p'])}"
        if r["adjustment"] != "none":
            result += f"，{r['adjustment']} 校正 p = {fmt(r['p_adjusted'])}"
    limits = plan.get("limitations")
    if not limits:
        limits = "按本批有效样本和已声明的设计解释。观察性关联不能推出因果。"
    if isinstance(limits, list):
        limits = "。".join(map(fmt, limits))
    lines = [heading, "", result + "。"]
    if r.get("group_diagnostics") or "metric" in r:
        if "metric" in r:
            sizes, means = r["n"], r["means"]
        else:
            sizes = [g["n"] for g in r["group_diagnostics"]]
            means = [g["mean"] for g in r["group_diagnostics"]]
        parts = [f"{fmt(level)} 组 n = {n}，均值 {fmt(mean)}"
                 for level, n, mean in zip(r["request"]["levels"], sizes, means)]
        lines.extend(["", "。".join(parts) + "。"])
    return lines + ["", "**解释范围** " + fmt(limits)]


def robustness_lines(run):
    checks = run.get("robustness") or {}
    if not checks:
        return []
    lines = ["", "## 稳健性与复查", "", "[完整核对记录](robustness.json)", ""]
    cross = checks.get("crosscheck")
    if cross:
        lines.append(
            f"- 数据库复查 {fmt(cross.get('source'))} · {fmt(cross.get('status'))} · "
            f"核对 {fmt(cross.get('rows'))} 行。{fmt(cross.get('error', ''))}"
        )
    for item in checks.get("sensitivity", []):
        title = f"- 备选口径 {fmt(item.get('id'))} · {fmt(item.get('analysis_id'))} · {fmt(item.get('reason'))}"
        if item.get("status") != "ok":
            lines.append(title + "。无法比较，" + fmt(item.get("error")))
            continue
        lines.append(title)
        for key, name in (("baseline", "主分析"), ("alternative", "备选分析")):
            d = item.get(key) or {}
            lines.append(
                f"  - {name} n = {fmt(d.get('n'))}，效应 {fmt(d.get('effect'))}，区间 {fmt(d.get('interval'))}"
            )
        lines.append(f"  - 效应改变量 {fmt(item.get('delta'))}，方向变化 {fmt(item.get('direction_changed'))}")
        lines.append(
            f"  - 与主分析相比，新增 {len(item.get('added', []))} 行，"
            f"未纳入 {len(item.get('removed', []))} 行，内容改变 {len(item.get('modified', []))} 行"
        )
    return lines


def report(run, plan):
    lines = [
        "# " + fmt(plan.get("question", run["case_id"])),
        "",
        f"案例 {fmt(run['case_id'])} · 执行状态 **{run['status']}** · SciAudit {run['version']}",
        "",
        *headline(run, plan),
        "",
        f"主表 {run['raw_n']} 行，清洗后 {run['clean_n']} 行。原始整行相同的额外记录有 {run['identical_raw_excess']} 行。",
        "空白或缺测按指标单独计数。样本标准差使用 n−1，四分位数采用线性插值。显示值保留至多 8 位有效数字，复算请用 run.json。",
        "",
        "## 数据与口径",
        "",
    ]
    decisions = plan.get("decisions", [])
    for decision in decisions if isinstance(decisions, list) else [decisions]:
        lines.append("- " + fmt(decision))
    for src in run["sources"]:
        lines.append(
            f"- {fmt(src['id'])} · {fmt(src['path'])} · {src['status']} · {fmt(src.get('rows'))} 行"
        )
        if "comparison" in src:
            cmp = src["comparison"]
            lines.append(
                f"  - 按多重集核对，仅左侧 {cmp['left_only']} 行，仅右侧 {cmp['right_only']} 行。"
            )
        if "keys" in src:
            lines.append(f"  - 左表未匹配 {src['unmatched_rows']} 行。键覆盖情况见 sources.json。")
        if "sql" in src:
            lines.append(
                f"  - [查询](queries/{src['id']}.sql) · 结果与错误见 raw 目录和 sources.json。"
            )
    for key, n in run["missing_after_parse"].items():
        if n:
            lines.append(f"- 解析后 {fmt(key)} 缺失 {n} 行。")
    lines += ["", "|步骤|字段|动作|输入|涉及|输出|", "|---|---|---|---:|---:|---:|"]
    for s in run["steps"]:
        action = "通过" if s["action"] == "fail" and s["affected"] == 0 else s["action"]
        lines.append(
            f"|{s['step']} {s['rule']}|{fmt(s['column'])}|{action}|{s['before']}|{s['affected']}|{s['after']}|"
        )
    if run["summaries"]:
        lines += [
            "",
            "## 描述结果",
            "",
            "|编号|指标|组别|有效/总数|均值|标准差|中位数|Q1 至 Q3|均值 95% t 区间|",
            "|---|---|---|---:|---:|---:|---:|---|---|",
        ]
    for r in run["summaries"]:
        group = ", ".join(f"{k}={fmt(v)}" for k, v in r["group"].items()) or "全部"
        lines.append(
            f"|{r['id']}|{fmt(label(r['field'], plan))}|{fmt(group)}|{r['n']}/{r['total']}|{fmt(r['mean'])}|{fmt(r['sd'])}|{fmt(r['median'])}|{fmt([r['q1'], r['q3']])}|{fmt(r['mean_ci95'])}|"
        )
    if run.get("contrasts"):
        lines += ["", "## 描述性比较", ""]
    for d in run.get("contrasts", []):
        if "error" in d:
            lines.append(f"- {d['id']} 无法计算，{fmt(d['error'])}")
            continue
        opt = d["request"]
        a, b = map(fmt, opt["levels"])
        unit = plan["columns"][opt["y"]].get("unit", "")
        expression = (
            f"{a} 减 {b} 的均值差" if d["metric"] == "difference" else f"{a} 除以 {b} 的均值比"
        )
        suffix = unit if d["metric"] == "difference" else ""
        lines.append(
            f"- {d['id']} · {fmt(opt['y'])} · {expression}为 **{fmt(d['value'])} {fmt(suffix)}**。按上述顺序，有效 n 为 {fmt(d['n'])}，均值为 {fmt(d['means'])}。"
        )
    if run["tests"]:
        lines += [
            "",
            "## 推断结果",
            "",
            "两组效应按所列第一组相对第二组计算。区间如有均为未作多重性校正的 95% 区间。",
        ]
    for t in run["tests"]:
        spec = t["request"]
        if "error" in t:
            lines.append(f"- {t['id']} 无法估计，{fmt(t['error'])}")
            continue
        comparison = spec.get("levels", spec.get("x"))
        lines += [
            "",
            f"### {t['id']} · {t['method']} · {fmt(spec['y'])} · {fmt(comparison)}",
            "",
            f"{fmt(spec['reason'])}。纳入 {t['n']} 行，排除 {t['excluded']} 行。"
            + (f"完整配对 {t['pairs']} 对。" if "pairs" in t else ""),
            f"{t['effect_name']} = {fmt(t['effect'])}，区间 {fmt(t['interval'])}。"
            f"统计量 {fmt(t['statistic'])}，p = {fmt(t['p'])}"
            + ("（未校正）。" if t["adjustment"] == "none" else
               f"，{t['adjustment']} 后 p = {fmt(t['p_adjusted'])}。"),
        ]
        if t["excluded"]:
            lines.append("清洗后未纳入本次检验的记录与原因见[排除表](exclusions.csv)。")
        if t.get("note"):
            lines.append(t["note"])
        if "diagnostics" in t and t["method"] == "linear":
            dg = t["diagnostics"]
            lines.append(
                f"残差标准差 {fmt(dg.get('residual_sd'))}，最大杠杆值 {fmt(dg.get('max_leverage'))}，"
                f"最大 Cook 距离 {fmt(dg.get('max_cooks_d'))}。复核记录见 tests.json。"
            )
    lines += robustness_lines(run)
    for f in run["figures"]:
        scope = (
            f"沿用 {f['analysis_id']} 样本" if f.get("analysis_id")
            else "描述图，按绘图列完整性选取"
        )
        if "pairs" in f:
            scope += f"，每条线为一对，共 {f['pairs']} 对"
        if f["kind"] == "mean_ci":
            scope += "，误差线为各组均值的 95% t 区间"
        if f["kind"] == "hist":
            scope += "，分箱左闭右开，末箱含右端点"
            if f["height_stat"] == "count/width":
                scope += "。箱宽不同，柱高为频数除以箱宽，柱面积为频数"
        lines += [
            "",
            f"![{fmt(f['title'])}](figures/{f['id']}.png)",
            "",
            f"{f['kind']} · {scope}。绘制 {f['n']} 行，另 {f['excluded']} 行未纳入。[数据]({f['source']}) · [矢量图](figures/{f['id']}.svg)",
        ]
    lines += [
        "",
        "## 限制和复核",
        "",
        "— 表示无法估计或未申请。独立性来自设计说明，关联不能推出因果。对照原任务核对分析单位、阈值、假设与实际含义。",
    ]
    for n in run["notes"]:
        lines.append(f"- {n['level']} · {fmt(n['message'])}")
    lines += [
        "",
        "按编号在 membership.csv 找到行标识，再查 cleaned.csv、changes.csv 和 raw/。字段映射、参数与版本见 plan.json、sources.json、run.json。",
    ]
    return "\n".join(lines) + "\n"
