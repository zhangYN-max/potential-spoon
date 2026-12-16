"""Render solely from structured results. Intervals are marginal, p-values family-adjusted."""
import json
from pathlib import Path
import numpy as np
import pandas as pd


def normalize(x):
    if isinstance(x,dict):
        return {str(k):normalize(v) for k,v in x.items()}
    if isinstance(x,(list,tuple,np.ndarray)):
        return [normalize(v) for v in x]
    if isinstance(x, np.generic):
        return normalize(x.item())
    if isinstance(x, float) and not np.isfinite(x):
        return None
    return x


def save(path,x):
    Path(path).write_text(json.dumps(normalize(x),ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf8")


def number(x):
    return "不可估计" if x is None else f"{x:.6g}" if isinstance(x,(int,float)) else str(x)


def render(result):
    lines=[f"# {result['case_id']} · {result['status']}", "",
           f"输入摘要 SHA-256 `{result.get('input_sha256','—')}`"]
    q=result.get("quality")
    if q:
        lines += [f"原始 {q['raw']} 行，整行排除 {q['excluded']}，清洗后 {q['retained']}。"
                  f"重复策略 {q['policy']}。详见 data/audit.csv、data/profile.csv 与 source/dictionary.csv。"]
    lines += ["",*["- "+s for s in result["warnings"]]]
    alpha=result.get("alpha",.05)
    for a in result["analyses"]:
        lines += ["", f"## {a['id']} · {a['question']} · {a['status']}",
                  f"终点 {a['y']}（{a.get('unit','—')}），纳入 {a.get('n','—')} 行。"
                  f"来源见 result.json → {a['id']} 的 fields、rows 与 assumptions。"]
        if "n_pairs" in a:
            lines.append(f"完整受试者 {a['n_pairs']}。")
        for g,s in a.get("descriptive",{}).items():
            lines.append(f"- {g} 有效 {s['n']}/{s['total']}，均值 {number(s['mean'])}，"
                         f"SD {number(s.get('sd'))}，中位数 {number(s['median'])}，"
                         f"Q1–Q3 {number(s['q1'])}–{number(s['q3'])}。")
        for f in a.get("frequencies",[]):
            lines.append(f"- {f['group']} 频数 {f['counts']}，比例 {f['proportions']}。")
        for t in a["tests"]:
            unit=a["unit"] if t["effect"]=="mean difference" else ""
            ci=t["ci"]
            bounds=", ".join(map(number,ci)) if ci else "不可估计"
            direction=t["direction"]
            if isinstance(direction,list):
                direction=(" − " if t["effect"] in ("mean difference","risk difference") else " vs ").join(direction)
            conclusion=("计划检验未全部完成，暂缓判断" if t["reject"] is None else
                        "达到预设统计阈值" if t["reject"] else "证据不足以拒绝零假设，不能据此推断等效")
            df=t["df"]
            df_text=", ".join(map(number,df)) if isinstance(df,list) else number(df) if df is not None else "不适用"
            lines += ["",f"**{t['claim']} · {direction}**  {t['method']}，统计量 {number(t['statistic'])}，"
                      f"df {df_text}，双侧或总体 p={number(t['p'])}，"
                      f"{t['correction']}（m={t['family_size']}）校正 p={number(t['p_adjusted'])}。"
                      f"{t['effect']}={number(t['estimate'])} {unit}，{1-alpha:.2%} 区间 [{bounds}]"
                      f"（{t['ci_method']}）。{conclusion}。"]
            if t["effect"] in ("risk difference","mean difference"):
                word="高于" if t["estimate"]>0 else "低于" if t["estimate"]<0 else "等于"
                lines.append(f"点估计中首组{word}次组。")
            if "hedges_g" in t:
                lines.append(f"标准化差 Hedges g={number(t['hedges_g'])}。")
            if "interpretation" in t:
                lines.append(t["interpretation"])
        if "sensitivity" in a:
            s=a["sensitivity"]
            lines.append(f"敏感性分析（排除候选异常，配对时整对排除） {s.get('unavailable','')} "
                         f"估计 {number(s.get('estimate'))}，未校正 p={number(s.get('p'))}。")
            for t in s.get("tests",[]):
                lines.append(f"- {t.get('claim','')} 补充估计 {number(t['estimate'])}，"
                             f"原家族重校正 p={number(t.get('p_adjusted'))}。")
        if "figure" in a:
            lines.append(f"\n![{a['id']}]({a['figure']})")
        lines.extend("- "+w for w in a["warnings"])
    lines += ["","## 解释边界",
              "区间针对总体参数，覆盖率按相同设计下重复抽样理解。各区间为单项区间，不提供家族同步覆盖。"
              "不同算法的区间与检验可能不互为反演。应结合效应大小、事先约定的实际阈值、缺失机制和抽样设计。"
              "无阈值时实际意义待确认，观察到的联系不足以证明因果。"]
    return "\n\n".join(v for v in lines if v)+"\n"


def plot(frame, a, res, path, seed):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from scipy import stats as st
    available={f.name for f in font_manager.fontManager.ttflist}
    for font in ("Noto Sans CJK SC","Microsoft YaHei","SimHei","WenQuanYi Zen Hei"):
        if font in available:
            plt.rcParams["font.family"]=font
            break
    kind, g, y=a["kind"],a.get("group"),a["y"]
    label=f"{y} [{res['unit']}]"
    colors=["#116a71","#ce5b2a","#5362b5","#9d4474"]
    fig, ax=plt.subplots(figsize=(8,4.6),layout="constrained")
    try:
        if "frequencies" in res:
            prop=pd.crosstab(frame[g] if g else pd.Series("all",index=frame.index),frame[y],normalize="index")
            prop.reindex(res["groups"]).plot.bar(stacked=True,ax=ax,color=colors,rot=0)
            ax.set(ylabel="Proportion",ylim=(0,1.02))
            ax.legend(loc="upper left",bbox_to_anchor=(1,1))
            reason="分组比例图，显示构成，分母见频数表。"
        elif kind in ("correlation","ols"):
            x=a["x"] if kind=="correlation" else a["predictors"][0]
            ax.scatter(frame[x],frame[y],s=18,color=colors[0],alpha=.6)
            ax.set(xlabel=f"{x} [{res['fields'][x]['unit']}]",ylabel=label)
            reason="原始散点显示形状和离群点，回归图只显示首个预测变量的未调整关系。"
        elif g:
            names=res["groups"]
            xs=[frame.loc[frame[g]==name,y].to_numpy(float) for name in names]
            if kind=="paired":
                ax.plot(np.arange(1,len(xs)+1),np.array(xs),color="#849aa1",alpha=.28,lw=.7)
            ax.boxplot(xs,showfliers=False,patch_artist=True,boxprops=dict(facecolor="#d4e7e7"),
                       medianprops=dict(color="#25374a",linewidth=2))
            rnd=np.random.default_rng(seed)
            for i,x in enumerate(xs,1):
                jit=0 if kind=="paired" else rnd.uniform(-.15,.15,len(x))
                xpos=np.ones(len(x))*i+jit
                ax.scatter(xpos,x,s=17,alpha=.65,color=colors[(i-1)%4],zorder=4)
                flagged=res["descriptive"][names[i-1]]["flagged"]
                ids=frame.index[frame[g]==names[i-1]]
                if len(flagged)<=3:
                    for key in flagged:
                        j=ids.get_loc(key)
                        ax.annotate(f"row {key}",(xpos[j],x[j]),xytext=(5,4),
                                    textcoords="offset points",fontsize=8,color="#4d4554")
            ax.set_xticks(range(1,len(xs)+1),[f"{n}\n(n={len(x)})" for n,x in zip(names,xs)])
            ax.set(xlabel=g,ylabel=label)
            reason="原始点与箱线图显示偏态、离群和组规模。配对时连线代表同一观察单位。"
        else:
            ax.hist(frame[y],bins="auto",color=colors[0],edgecolor="white")
            ax.set(xlabel=label,ylabel="Count")
            reason="直方图检查分布形状。"
        ax.set_title(y+(" by "+g if g else "")+"   /   "+res["id"],loc="left",fontweight="bold")
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y",alpha=.22)
        fig.savefig(path,dpi=155)
        res.update(figure="figures/"+path.name,figure_reason=reason)
    finally:
        plt.close(fig)
