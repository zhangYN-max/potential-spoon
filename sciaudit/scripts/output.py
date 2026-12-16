"""Publish from the same numerical objects used by the analysis."""

import warnings

import numpy as np
import pandas as pd
from analysis import numbers
from common import write
from inputs import check_id, check_keys, require, save_csv


def fmt(x):
    if x is None:
        return "—"
    if isinstance(x, (list, tuple)):
        return "[" + ", ".join(map(fmt, x)) + "]"
    if isinstance(x, (int, float)):
        return format(x, ".8g")
    return str(x).replace("|", r"\|").replace("\n", " ")


def label(c, plan):
    rule = plan.get("columns", {}).get(c, {})
    unit = rule.get("unit")
    return rule.get("label", c) + (f" ({unit})" if unit else "")


def plot_frame(df, opt, plan):
    kind = opt["kind"]
    if kind not in ["line", "scatter", "box", "hist", "mean_ci", "bar"]:
        raise ValueError("use scatter, box, hist, bar, line or mean_ci")
    x = opt.get("x")
    y = opt["y"]
    cols = list(dict.fromkeys(c for c in [x, y, opt.get("by")] if c))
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
    check_keys(opt, "id kind x y by title bins", "plot")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager as fm
    from matplotlib import pyplot as plt
    from scipy import stats

    pid = check_id(opt["id"])
    frame = plot_frame(df, opt, plan)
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
    title = opt.get("title", f"{ylabel} by {xlabel}")
    detail = {
        "id": pid,
        "kind": kind,
        "title": title,
        "source": "figures/" + pid + ".csv",
        "n": len(frame),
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
            "svg.hashsalt": "sciaudit1",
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
                elif kind == "hist":
                    counts, edges, _ = ax.hist(
                        frame[y],
                        bins=opt.get("bins", "auto"),
                        color=colors[0],
                        edgecolor="white",
                        linewidth=0.8,
                    )
                    detail.update(counts=counts.astype(int).tolist(), edges=edges.tolist())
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
                        detail.update(whiskers="within 1.5 x IQR, fliers shown")
                    ax.set_xlim(0.4, len(groups) + 0.6)
                    ax.set_xticks(indices, labels, rotation=25 if len(labels) > 5 else 0)
                fig.savefig(directory / (pid + ".png"), dpi=160)
                fig.savefig(directory / (pid + ".svg"), metadata={"Date": None})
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


def report(run, plan):
    lines = [
        "# " + fmt(plan.get("question", run["case_id"])),
        "",
        f"案例 {fmt(run['case_id'])} · 执行状态 **{run['status']}** · SciAudit {run['version']}",
        "",
        f"主表 {run['raw_n']} 行，清洗后 {run['clean_n']} 行。原始整行相同的额外记录有 {run['identical_raw_excess']} 行。",
        "空白或缺测按指标单独计数。样本标准差使用 n−1，四分位数采用线性插值。显示值保留至多 8 位有效数字，复算请用 run.json。",
        "",
        "## 数据与口径",
        "",
    ]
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
            f"统计量 {fmt(t['statistic'])}，p = {fmt(t['p'])}，{t['adjustment']} 后 p = {fmt(t['p_adjusted'])}。",
        ]
        if t.get("note"):
            lines.append(t["note"])
    for f in run["figures"]:
        lines += [
            "",
            f"![{fmt(f['title'])}](figures/{f['id']}.png)",
            "",
            f"{f['kind']} · {f['n']} 行，缺项未绘制 {f['excluded']} 行。[数据]({f['source']}) · [矢量图](figures/{f['id']}.svg)",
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
