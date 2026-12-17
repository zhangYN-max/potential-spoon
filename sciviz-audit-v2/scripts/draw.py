"""Matplotlib panels with live artist probes. No network, global random state or implicit imputation."""
import math
import re
import numpy as np
import pandas as pd
import matplotlib as mpl
mpl.use("Agg")
from matplotlib import dates as mdates, font_manager, pyplot as plt, ticker
from matplotlib.colors import to_hex
from checks import Audit, layout, palette_check, reference, verify_file, axis_record
from stats import summarize, contrasts
from case import write
from rules import triangulate
from glyphs import register, freeze, verify, previews

PALETTE = ["#006A98", "#B94708", "#00795E", "#884690", "#986400", "#274466", "#A93351", "#414649"]
MARKERS = ["o", "^", "s", "D", "v", "P", "X", "h"]
LINES = ["-", "--", "-.", ":"]
ERROR = {"none": "no error bars", "sd": "±1 sample SD", "sem": "±1 SEM",
         "ci95": "two-sided Student t 95% CI for the mean"}
CHOICE = {
    "box": "Observed values and quartiles preserve spread hidden by a bar of means.",
    "mean": "Points on one scale compare estimates without encoding them by area.",
    "bar": "Bar lengths measured from zero encode group means.",
    "scatter": "Paired numeric coordinates show joint variation without implying order or causality.",
    "line": "Numeric or calendar spacing retains genuine elapsed distance between observations.",
    "correlation": "A fixed diverging scale preserves sign and magnitude across variable pairs.",
    "heatmap": "One common numeric scale compares a rectangular grid of observations.",
    "hist": "Shared bin edges preserve comparable intervals and expose distribution shape."
}


def choose(f):
    if f.get("kind", "auto") == "auto":
        f["kind"] = ("correlation" if f.get("columns") else "heatmap" if f.get("row")
                     else "line" if f.get("date") or f.get("goal") == "trend"
                     else "scatter" if f.get("x") else "mean" if f.get("error", "none") != "none"
                     else "box" if f.get("group") or f.get("wide") else "hist")
    kind = f["kind"]
    if kind not in CHOICE:
        raise ValueError(f"Unknown kind {kind}")
    if f.get("test") and kind not in ("box", "mean", "bar"):
        raise ValueError("Use test only on a group comparison")
    if f.get("error", "none") != "none" and kind not in ("mean", "bar", "line"):
        raise ValueError("This chart does not display error bars")
    if f.get("low") or f.get("high"):
        if not (kind == "line" and f.get("low") and f.get("high") and f.get("interval_label") and f.get("error", "none") == "none"):
            raise ValueError("Supplied intervals need line, low, high, interval_label and no computed error")
    if f.get("pair") and kind != "box":
        raise ValueError("Paired trajectories require box")
    if f.get("group") and kind in ("heatmap", "correlation"):
        raise ValueError("Matrix groups must use facet")
    if f.get("log_y") and kind not in ("line", "scatter", "box", "mean"):
        raise ValueError("Log y is incompatible with this plot")
    if f.get("log_x") and (kind not in ("line", "scatter") or f.get("date")):
        raise ValueError("Log x requires numeric coordinates")
    return kind


def style(requested=None, pt=8):
    fonts = {entry.name: entry.fname for entry in font_manager.fontManager.ttflist}
    candidates = [requested] if requested else ["Noto Sans CJK SC", "Source Han Sans SC",
                  "Microsoft YaHei", "SimHei", "Noto Sans SC", "WenQuanYi Zen Hei", "Arial Unicode MS"]
    if requested and requested not in fonts:
        raise ValueError("Font not installed: " + requested)
    family = next((v for v in candidates if v in fonts), "DejaVu Sans")
    mpl.rcParams.update({"font.family": family, "font.size": pt, "axes.titlesize": pt+1,
        "axes.titleweight": "bold", "axes.titlepad": 9, "axes.labelsize": pt, "xtick.labelsize": pt,
        "ytick.labelsize": pt, "legend.fontsize": pt, "pdf.fonttype": 42, "ps.fonttype": 42,
        "svg.fonttype": "path", "svg.hashsalt": "sciviz", "axes.spines.top": False,
        "axes.spines.right": False, "axes.unicode_minus": False, "axes.linewidth": .75,
        "text.color": "#202B35", "axes.labelcolor": "#202B35", "axes.edgecolor": "#495565",
        "savefig.bbox": None, "text.parse_math": False})
    return family


def label(col, f, dictionary, axis):
    if f.get(axis+"label"):
        return f[axis+"label"]
    rule = dictionary.get(col, {})
    name = rule.get("label", f.get("measure", "Value") if col == "__svvalue" else
                    "Series" if col == "__svfield" else "Sample" if col == "__svall" else col)
    unit = f.get(axis+"unit", rule.get("unit"))
    return str(name) + (" ("+str(unit)+")" if unit else "")


def ordered(series, order=None):
    names = list(pd.unique(series))
    if order is not None:
        if set(order) != set(names) or len(order) != len(names):
            raise ValueError(f"Order must include all levels exactly once: {names}")
        names = order
    return names


def dots(ax, a, name, x, y, ids, field, color, marker, text=None, size=15):
    pts = ax.scatter(x, y, s=size, marker=marker, c=color, alpha=.77, edgecolors="white",
                     linewidths=.35, label=text, zorder=3)
    a.add(name+"/coordinates", np.column_stack((x, y)), pts.get_offsets, ids, field)
    register(a,ax,pts,name+"/coordinates",np.column_stack((x,y)),color=color)
    a.add(name+"/color", color.lower(), lambda: to_hex(pts.get_facecolors()[0]))
    return pts


def interval(ax, a, name, xx, center, lo, hi, expected, ids, field):
    if lo > center or center > hi:
        raise ValueError("Interval excludes supplied center; use explicit alternative encoding")
    obj = ax.errorbar(xx, center, yerr=[[center-lo], [hi-center]], fmt="none", capsize=3,
                      color="#202B35", lw=1.05, capthick=1, zorder=4)
    a.add(name+"/interval", [[xx, expected[0]], [xx, expected[1]]],
          lambda: obj.lines[2][0].get_segments()[0], ids, field)
    register(a,ax,obj.lines[2][0],name+"/interval",[[xx,expected[0]],[xx,expected[1]]],"path")


def matrix(ax, data, f, a, prefix, dictionary, shared):
    corr = f["kind"] == "correlation"
    if corr:
        cols = f["columns"]
        if len(cols) < 2 or len(set(cols)) != len(cols):
            raise ValueError("Need at least two distinct numeric columns")
        method = f.get("method", "pearson")
        if method not in ("pearson", "spearman"):
            raise ValueError("Supported correlations: pearson, spearman")
        mat = data[cols].corr(method=method, min_periods=2)
        raw = data[cols].rank() if method == "spearman" else data[cols]
        with np.errstate(all="ignore"):
            ref = np.corrcoef(raw.to_numpy(float).T) if len(raw) > 1 else np.full(mat.shape, np.nan)
        unit = method.title() + (" r" if method == "pearson" else " rank correlation")
        limits = [-1, 1]
    else:
        x, y, row = f["x"], f["y"], f["row"]
        if data.duplicated([x, row]).any():
            raise ValueError("Multiple values for a heatmap cell; pre-aggregate explicitly")
        mat = data.pivot(index=row, columns=x, values=y).reindex(index=ordered(data[row], f.get("row_order")),
                                                                 columns=ordered(data[x], f.get("order")))
        lookup = {(r[row], r[x]): r[y] for _, r in data.iterrows()}
        ref = [[lookup.get((r, c), np.nan) for c in mat.columns] for r in mat.index]
        limits = shared
        unit = label(y, f, dictionary, "color")
        ax.set_xlabel(label(x, f, dictionary, "x"))
        ax.set_ylabel(label(row, f, dictionary, "row"))
    if not np.isfinite(mat.to_numpy()).any():
        raise ValueError("No defined cells; constant columns or insufficient records")
    cmap = mpl.colormaps[f.get("cmap", "RdBu_r" if corr else "viridis")].copy()
    cmap.set_bad("#D3D9DF")
    image = ax.imshow(mat, cmap=cmap, vmin=limits[0], vmax=limits[1], interpolation="nearest", aspect="auto")
    norm=mpl.colors.Normalize(*limits)
    rgb=cmap(norm(np.array(ref)),bytes=True)[:,:,:3]
    register(a,ax,image,prefix+"/cells",rgb,"cells")
    if not corr:
        for _,v in data.iterrows():
            a.mapping.append(dict(element=prefix+"/cell",row=v[row],column=v[x],field=y,
                                  snapshot_records_in_order=[int(v["__svrow"])]))
    cb = ax.figure.colorbar(image, ax=ax, shrink=.87, pad=.04)
    cb.set_label(unit)
    a.add(prefix+"/cells", np.array(ref), lambda: image.get_array().filled(np.nan), data.__svrow, list(mat.columns))
    a.add(prefix+"/limits", limits, image.get_clim)
    a.add(prefix+"/colorbar", unit, cb.ax.get_ylabel)
    a.add(prefix+"/palette", cmap.name, lambda: image.get_cmap().name)
    for axis, names in [("x", mat.columns), ("y", mat.index)]:
        labs = [str(dictionary.get(v, {}).get("label", v)) if corr else str(v) for v in names]
        if axis == "x":
            ax.set_xticks(range(len(names)), labs, rotation=45, ha="right")
        else:
            ax.set_yticks(range(len(names)), labs)
        a.add(prefix+"/"+axis+" categories", tuple(labs),
              lambda axis=axis: tuple(t.get_text() for t in getattr(ax, "get_"+axis+"ticklabels")()))
    cell_pt=ax.figure.get_figwidth()*72/ax.get_subplotspec().get_gridspec().ncols/len(mat.columns)
    cell_ht=ax.figure.get_figheight()*72/ax.get_subplotspec().get_gridspec().nrows/len(mat.index)
    if f.get("annotate", cell_pt>=4.6*mpl.rcParams["font.size"] and cell_ht>=2.2*mpl.rcParams["font.size"]):
        for (r, c), v in np.ndenumerate(mat.values):
            rgb = np.array(image.to_rgba(v)[:3])
            lum = (rgb**2.2) @ np.array([.2126, .7152, .0722])
            txt = f"{v:.2f}" if np.isfinite(v) else "NA"
            t = ax.text(c, r, txt, ha="center", va="center", color="white" if lum < .18 else "#111111")
            a.add(f"{prefix}/{r},{c}/label", txt, t.get_text)
    return {"n": len(data), "matrix": mat.to_dict(orient="split"), "scale": list(limits),
            "color": unit, "undefined_cells": int(mat.isna().sum().sum())}


def horizontal_groups(ax, groups, f, a, prefix, alerts, colors):
    y, kind, error = f["y"], f["kind"], f.get("error", "none")
    summary = {}
    paired = f.get("pair")
    ticks = []
    if paired:
        combined = pd.concat(groups.values())
        if combined.duplicated([f["group"], paired]).any():
            raise ValueError("Nonunique pair ID per condition")
        for pid, sub in combined.groupby(paired, sort=False):
            sub = sub.set_index(f["group"]).reindex(groups)
            if sub[y].isna().any():
                alerts.append(f"Unmatched {pid}; isolated points retained, no connecting path")
                continue
            xx = np.arange(len(groups))
            ln, = ax.plot(xx, sub[y], lw=.65, color="#88939B", alpha=.6)
            a.add(prefix+"/pair "+str(pid), np.column_stack([xx, sub[y]]), ln.get_xydata, sub.__svrow, y)
            register(a,ax,ln,prefix+"/pair "+str(pid),np.column_stack([xx,sub[y]]),"path")
    for i, (g, sub) in enumerate(groups.items()):
        values, ids = sub[y].to_numpy(), sub.__svrow
        s = summary[g] = summarize(values, error)
        if "__svmembers" in sub:
            s["observations"]=int(sub["__svreplicates"].sum())
            s["unit"]=f["experimental_unit"]
        mean, endpoints = reference(values, error)
        name, color = prefix+"/"+g, colors[g]
        ticks.append(f"{g}\n(n={len(sub)})")
        if kind == "box":
            obj = ax.boxplot(values, positions=[i], widths=.54, whis=1.5, showfliers=False,
                             patch_artist=True, manage_ticks=False, zorder=2,
                             boxprops={"facecolor": color+"26", "edgecolor": color, "linewidth": 1},
                             medianprops={"color": "#1D242A", "linewidth": 1.3})
            a.add(name+"/median", float(np.median(values)), lambda o=obj: o["medians"][0].get_ydata()[0], ids, y)
            a.add(name+"/quartiles", np.quantile(values, [.25, .75]),
                  lambda o=obj: np.unique(o["boxes"][0].get_path().vertices[:, 1])[[0, -1]], ids, y)
            span = 1.5*(s["q3"]-s["q1"])
            expected = [min(s["q1"], min(values[values >= s["q1"]-span])),
                        max(s["q3"], max(values[values <= s["q3"]+span]))]
            a.add(name+"/whiskers", expected, lambda o=obj: [w.get_ydata()[-1] for w in o["whiskers"]], ids, y)
            register(a,ax,obj["medians"][0],name+"/median",[[i-.27,s["median"]],[i+.27,s["median"]]],"path")
            register(a,ax,obj["boxes"][0],name+"/quartiles",[[i-.27,s["q1"]],[i+.27,s["q1"]],
                     [i+.27,s["q3"]],[i-.27,s["q3"]]],"closed")
            for j,line in enumerate(obj["whiskers"]):
                register(a,ax,line,name+"/whisker"+str(j),[[i,s[("q1","q3")[j]]],[i,expected[j]]],"path")
            jitter = np.zeros(len(sub)) if paired or len(sub) == 1 else np.random.default_rng(i+7).uniform(-.19,.19,len(sub))
            dots(ax, a, name, i+jitter, values, ids, y, color, "o", size=max(5, 18-len(sub)/8))
        else:
            if kind == "bar":
                rect = ax.bar(i, s["mean"], width=.6, color=color, zorder=2)[0]
                a.add(name+"/bar", [i, 0, mean], lambda r=rect: [r.get_x()+r.get_width()/2, r.get_y(), r.get_height()], ids, y)
                a.add(name+"/color", color.lower(), lambda r=rect: to_hex(r.get_facecolor()))
                register(a,ax,rect,name+"/bar",[[i-.3,0],[i+.3,0],[i+.3,mean],[i-.3,mean]],"closed",color)
            else:
                dot = ax.scatter(i, s["mean"], color=color, s=32, zorder=5)
                a.add(name+"/mean", [[i, mean]], dot.get_offsets, ids, y)
                register(a,ax,dot,name+"/mean",[[i,mean]],color=color)
            if endpoints:
                interval(ax, a, name, i, s["mean"], s["lower"], s["upper"], endpoints, ids, y)
            elif error != "none":
                alerts.append(name+": n < 2, interval omitted")
    ax.set_xticks(range(len(groups)), ticks)
    ax.set_xlim(-.55, len(groups)-.45)
    a.add(prefix+"/groups and n", tuple(ticks), lambda: tuple(t.get_text() for t in ax.get_xticklabels()))
    tests = contrasts(groups, f)
    if f.get("test") and not tests:
        alerts.append("No group contrasts available")
    if any(v.get("reason") for v in tests):
        alerts.append("Undefined comparisons; inspect statistics")
    if f.get("show_p") and tests:
        if len(tests) > 3:
            alerts.append("More than three comparisons; see table instead of overlapping labels")
        else:
            for j, t in enumerate(tests):
                if t["holm_p"] is None:
                    continue
                x1, x2 = list(groups).index(t["left"]), list(groups).index(t["right"])
                y0 = .92-.12*j
                tr = ax.get_xaxis_transform()
                if j==0:
                    low,high=ax.get_ylim()
                    frac=.18+.12*(len(tests)-1)
                    if f.get("log_y"):
                        ax.set_ylim(low,low*(high/low)**(1/(1-frac)))
                    else:
                        ax.set_ylim(low,low+(high-low)/(1-frac))
                ax.plot([x1,x1,x2,x2], [y0-.02,y0,y0,y0-.02], color="#404040", lw=.7, transform=tr)
                text = "Holm p = %.3g" % t["holm_p"]
                obj = ax.text((x1+x2)/2, y0+.01, text, ha="center", transform=tr)
                a.add(prefix+"/p "+str(j), text, obj.get_text)
    return {"groups": summary, "comparisons": tests}


def coordinates(ax, groups, f, a, prefix, alerts, colors, markers, edges):
    kind, y = f["kind"], f["y"]
    result, handles, labels = {}, [], []
    for g, sub in groups.items():
        name, color, marker = prefix+"/"+g, colors[g], markers[g]
        lab = f"{g} (n={len(sub)})"
        labels.append(lab)
        if kind == "hist":
            count, b, rects = ax.hist(sub[y], bins=edges, histtype="step", linewidth=1.35, color=color,
                                      ls=LINES[list(colors).index(g)%4], label=lab)
            expected = pd.cut(sub[y], b, right=False, labels=False)
            expected = expected.mask(sub[y] == b[-1], len(b)-2)
            freq = np.bincount(expected.dropna().astype(int), minlength=len(b)-1)
            a.add(name+"/bin counts", freq, lambda r=rects[0], n=len(freq): r.get_xy()[1:2*n:2, 1], sub.__svrow, y)
            a.add(name+"/edges", b, lambda r=rects[0], n=len(freq): r.get_xy()[0:2*n+1:2, 0])
            vertices=np.column_stack([np.repeat(b,2), np.r_[0,np.repeat(freq,2),0]])
            register(a,ax,rects[0],name+"/bins",vertices,"closed")
            result[g] = dict(n=len(sub), edges=b.tolist(), counts=count.tolist())
            handles.append(rects[0])
            continue
        x = f["x"]
        if kind == "line":
            sub = sub.sort_values(x, kind="stable")
        def as_x(xs):
            return mdates.date2num(xs.to_list()) if f.get("date") else xs.to_numpy(float)
        if kind == "scatter":
            xv, yv = as_x(sub[x]), sub[y].to_numpy()
            handles.append(dots(ax, a, name, xv, yv, sub.__svrow, [x,y], color, marker, lab, 18))
            r = sub[x].corr(sub[y], method=f.get("method","pearson")) if not f.get("date") and sub[x].nunique()>1 and sub[y].nunique()>1 else None
            result[g] = {"n": len(sub), "method": f.get("method", "pearson"), "correlation": r, "y": summarize(yv)}
            if not f.get("date"):
                result[g]["x"]=summarize(xv)
            if f.get("fit"):
                if len(sub)<3 or np.ptp(xv)==0:
                    raise ValueError("OLS requires at least three records and nonconstant x")
                from scipy.stats import linregress
                fit=linregress(xv,yv)
                xp=np.array([min(xv),max(xv)])
                line,=ax.plot(xp,fit.intercept+fit.slope*xp,color=color,lw=1.15,ls=LINES[list(colors).index(g)%4])
                slope,intercept=np.polyfit(xv,yv,1)
                expected=np.column_stack([xp,intercept+slope*xp])
                a.add(name+"/OLS",expected,line.get_xydata,sub.__svrow,[x,y])
                register(a,ax,line,name+"/OLS",expected,"path")
                result[g]["ols"]=dict(slope=fit.slope,intercept=fit.intercept,r2=fit.rvalue**2 if np.ptp(yv) else None)
            if r is None and not f.get("date"):
                alerts.append(name+": correlation undefined")
        else:
            err = f.get("error", "none")
            if sub[x].duplicated().any() and f.get("aggregate") != "mean":
                raise ValueError("Repeated x: specify aggregate=mean with justification or separate trajectories")
            if f.get("low") and sub[x].duplicated().any():
                raise ValueError("Supplied intervals need a unique x")
            centers, expected, points = [], [], []
            xv = as_x(sub[x].drop_duplicates())
            for i, (v, chunk) in enumerate(sub.groupby(x, sort=False)):
                s = summarize(chunk[y], err)
                mu, bounds = reference(chunk[y], err)
                if f.get("low"):
                    s.update(lower=float(chunk[f["low"]].iloc[0]), upper=float(chunk[f["high"]].iloc[0]), error=f["interval_label"])
                    bounds = [s["lower"], s["upper"]]
                points.append(dict(x=str(v), **s))
                centers.append(s["mean"])
                expected.append(mu)
                if bounds:
                    interval(ax, a, name+"/"+str(v), xv[i], s["mean"], s["lower"], s["upper"], bounds, chunk.__svrow, y)
                elif err != "none":
                    alerts.append(name+"/"+str(v)+": n < 2, interval omitted")
            ln, = ax.plot(xv, centers, color=color, marker=marker, markersize=4,
                          ls=LINES[list(colors).index(g)%4], lw=1.35, label=lab)
            handles.append(ln)
            a.add(name+"/line", np.column_stack((xv, expected)), ln.get_xydata, sub.__svrow, [x,y])
            register(a,ax,ln,name+"/line",np.column_stack((xv,expected)))
            a.add(name+"/line color", color.lower(), lambda l=ln: to_hex(l.get_color()))
            a.add(name+"/marker", marker, ln.get_marker)
            result[g] = points
    if f.get("date"):
        loc = mdates.AutoDateLocator(minticks=3, maxticks=6)
        ax.xaxis.set_major_locator(loc)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    if f["group"] != "__svall":
        width_pt=ax.figure.get_figwidth()*72/ax.get_subplotspec().get_gridspec().ncols
        col_pt=mpl.rcParams["legend.fontsize"]*(4.5+.61*max(map(len,labels)))
        ncol=max(1,min(3,len(labels),int((width_pt-40)/col_pt)))
        legend = ax.legend(handles=handles, labels=labels, title=f.get("legend", f["group"]),
                           loc="lower left", bbox_to_anchor=(0,1.01,1,.1), ncol=ncol,
                           borderaxespad=0, frameon=False, columnspacing=1)
        a.add(prefix+"/legend", tuple(labels), lambda: tuple(t.get_text() for t in legend.get_texts()))
    return {"groups": result}


def render(data, f, spec, out, counts):
    kind = f["kind"]
    y, x, group, facet = (f.get(k) for k in ("y", "x", "group", "facet"))
    matrix_mode = kind in ("correlation", "heatmap")
    names = ordered(data[group], f.get("order") if not matrix_mode else None)
    facets = ordered(data[facet], f.get("facet_order")) if facet else [None]
    if len(names) > 8 and kind in ("line", "scatter") or len(names)>4 and kind=="hist":
        raise ValueError("Too many overlapping series; facet or split before rendering")
    if f.get("log_y") and (data[y] <= 0).any() or f.get("log_x") and (data[x] <= 0).any():
        raise ValueError("Nonpositive values on requested log scale; do not silently clip")
    if f.get("low") and f.get("log_y") and (data[f["low"]]<=0).any():
        raise ValueError("Supplied intervals include nonpositive values")
    if f.get("log_y") and f.get("error","none") != "none":
        raise ValueError("Precompute and check all lower limits before using a log scale")
    alerts = []
    if counts["excluded"] and kind == "line":
        alerts.append("Lines join retained observations across gaps; inspect missing dates and split if needed")
    shared, edges = None, None
    if kind == "heatmap":
        shared = f.get("limits", [data[y].min(), data[y].max()])
        if shared[0] >= shared[1] or shared[0] > data[y].min() or shared[1] < data[y].max():
            raise ValueError("Need increasing limits covering observed values")
    if kind == "hist":
        edges = np.histogram_bin_edges(data[y], bins=f.get("bins", "auto"))
        if len(edges)<2 or np.any(np.diff(edges)<=0) or edges[0]>data[y].min() or edges[-1]<data[y].max():
            raise ValueError("Bins must increase and cover all values")
    dic = spec.get("dictionary", {})
    if group != "__svall":
        f.setdefault("legend", dic.get(group, {}).get("label", "Series" if group=="__svfield" else group))
    palette = f.get("palette", PALETTE)
    colors = {g: to_hex(palette[i%len(palette)]) for i,g in enumerate(names)}
    markers = {g: MARKERS[i%len(MARKERS)] for i,g in enumerate(names)}
    opt = {**spec.get("export", {}), **f.get("export", {})}
    pt = opt.get("min_pt", 8)
    has_cjk = re.search(r"[\u3000-\u9fff]", str([f,dic,names,facets]+
                   ([list(data[x]),list(data[f["row"]])] if kind=="heatmap" else [])))
    family = style(opt.get("font") or (None if has_cjk else "DejaVu Sans"), pt)
    if opt.get("editable_svg"):
        mpl.rcParams["svg.fonttype"]="none"
    nc = min(f.get("ncols", 2), len(facets))
    nr = math.ceil(len(facets)/nc)
    width = opt.get("width_mm", 180 if nc>1 or matrix_mode or len(names)>3 else 100)
    height = opt.get("height_mm", nr*(100 if matrix_mode else 83))
    dpi = opt.get("dpi", 600)
    if not (0 < dpi <= 2400 and 0 < width and 0 < height and width*height*(dpi/25.4)**2 < 100_000_000):
        raise ValueError("Check image dimensions or split into separate figures")
    if dpi < 300:
        alerts.append("Below 300 dpi; verify explicit target")
    if pt < 7:
        alerts.append("Small text; check final physical size")
    fig, axs = plt.subplots(nr, nc, squeeze=False, figsize=(width/25.4, height/25.4),
                           dpi=110, layout="constrained", sharey=len(facets)>1 and not matrix_mode)
    axes = list(axs.flat)
    for ax in axes[len(facets):]:
        ax.remove()
    axes = axes[:len(facets)]
    audit = Audit()
    summaries, labels = {}, []
    if f.get("title"):
        fig.suptitle(f["title"], fontsize=pt+1.6, fontweight="bold")
    for i,(ax, level) in enumerate(zip(axes, facets)):
        prefix = (chr(65+i) if i<26 else str(i+1))
        part = data[data[facet]==level] if facet else data
        groups = {g:part[part[group]==g] for g in names if (part[group]==g).any()}
        if facet:
            title = prefix+"   "+str(facet)+" = "+str(level)
            if group != "__svall" and kind in ("scatter","line","hist"):
                title += "\n" * (1+len(groups))
            ax.set_title(title, loc="left", fontsize=pt+.5)
        if matrix_mode:
            summary = matrix(ax, part, f, audit, prefix, dic, shared)
            if summary["undefined_cells"]:
                alerts.append(prefix+": undefined cells in gray")
        else:
            ax.set_axisbelow(True)
            ax.grid(axis="y", color="#DCE1E6", lw=.55)
            if kind in ("box", "bar", "mean"):
                summary = horizontal_groups(ax, groups, f, audit, prefix, alerts, colors)
                xlabel = label(group, f, dic, "x")
            else:
                summary = coordinates(ax, groups, f, audit, prefix, alerts, colors, markers, edges)
                xlabel = label(y if kind=="hist" else x, f, dic, "x")
            ylabel = "Count" if kind=="hist" else label(y, f, dic, "y")
            ax.set(xlabel=xlabel, ylabel=ylabel)
            labels = [xlabel, ylabel]
            audit.add(prefix+"/x label", xlabel, ax.get_xlabel)
            audit.add(prefix+"/y label", ylabel, ax.get_ylabel)
            if f.get("log_x"):
                ax.set_xscale("log")
            if f.get("log_y"):
                ax.set_yscale("log")
            for axis in ("x","y"):
                scale = "log" if f.get("log_"+axis) else "linear"
                audit.add(prefix+"/"+axis+" scale", scale, getattr(ax,"get_"+axis+"scale"))
            if kind in ("bar", "hist"):
                audit.add(prefix+"/zero baseline", True, lambda ax=ax: bool(ax.get_ylim()[0]<=0<=ax.get_ylim()[1]))
            if kind == "hist":
                ax.yaxis.set_major_locator(ticker.MaxNLocator(integer=True))
        summaries[prefix] = dict(facet=level, **summary)
    first = layout(fig, axes, pt)
    repairs = []
    if "tick overlap" in first["issues"]:
        for ax in axes:
            for t in ax.get_xticklabels():
                t.set_rotation(90 if matrix_mode else 45)
                t.set_ha("center" if matrix_mode else "right")
        repairs.append("rotate horizontal labels 90 degrees" if matrix_mode else "rotate horizontal labels 45 degrees")
        if not matrix_mode and "tick overlap" in layout(fig,axes,pt)["issues"]:
            for ax in axes:
                for t in ax.get_xticklabels():
                    t.set_rotation(90)
                    t.set_ha("center")
            repairs.append("rotate horizontal labels 90 degrees")
    final = layout(fig, axes, pt)
    if any(issue.startswith("missing glyphs") for issue in final["issues"]):
        alerts.append("Missing glyphs: supply installed font or documented label translations")
    if final["issues"]:
        alerts += final["issues"]
    fig.set_layout_engine("none")
    checks = audit.check()
    if "__svmembers" in data:
        members={(int(v["__svrow"]),v["__svfield"]):list(map(int,v["__svmembers"].split(","))) for _,v in data.iterrows()}
        for probe in audit.mapping:
            probe["source_members_per_unit"]=[members.get((k,probe["field"]),[k]) for k in probe["snapshot_records_in_order"]]
        write(out/"units.json",data.to_dict(orient="records"))
    parity=triangulate(data,f,summaries)
    write(out/"recalculation.json",parity)
    frozen=freeze(audit,fig)
    svg=None
    if opt.get("previews",True):
        previews(fig,out)
    for ax, s in zip(axes, summaries.values()):
        s["axes"] = {k:axis_record(ax,k) for k in ("x","y")}
    files = []
    for fmt in opt.get("formats", ["png", "svg", "pdf"]):
        if fmt not in ("png", "svg", "pdf", "tiff"):
            raise ValueError(f"Unsupported export: {fmt}")
        path = out / ("figure."+fmt)
        kw = {"metadata":{"Date":None}} if fmt=="svg" else {"metadata":{"CreationDate":None}} if fmt=="pdf" else {}
        fig.savefig(path, dpi=dpi, facecolor="white", **kw)
        files.append(verify_file(path,[width, height],dpi))
        if fmt=="svg":
            svg=verify(path,frozen)
            write(out/"svg_checks.json",svg)
    if not files:
        raise ValueError("Select at least one export format")
    plt.close(fig)
    n = len(data)
    err = f.get("interval_label") or ERROR[f.get("error", "none")]
    excluded_kind="source cells" if f.get("wide") else "source records"
    caption = [f.get("title") or kind.title(), " vs ".join(labels[::-1]) if labels else summaries["A"]["color"],
               f"Analysis used {n} observations from {counts['unique_source_records']} retained source records. Excluded {counts['excluded']} {excluded_kind} for this analysis."]
    if kind in ("mean","bar"):
        caption.append(f"Each {'point' if kind=='mean' else 'bar'} represents one group mean. The reported n counts contributing observations.")
    if f.get("experimental_unit"):
        caption.append(f"Equal weight per {f['experimental_unit']} within group. {counts['valid_observations']} valid readings before within-unit averaging.")
    if f.get("fit"):
        caption.append("Straight lines are separate descriptive ordinary least squares fits. No causal inference.")
    if f.get("error")=="ci95":
        caption.append("Pointwise intervals assume independent sampling and approximately normal values, with n − 1 degrees of freedom.")
    for panel,summary in summaries.items():
        parts=[]
        for g,s in summary.get("groups",{}).items():
            if isinstance(s,list):
                parts.append(f"{g} n={sum(t['n'] for t in s)} over {len(s)} x values")
                continue
            text=f"{g} n={s['n']}"
            if kind=="box":
                text+=f", median {s['median']:.5g} (Q1 {s['q1']:.5g}, Q3 {s['q3']:.5g})"
            if kind in ("bar","mean"):
                text+=f", mean {s['mean']:.5g}"
                if s["lower"] is not None:
                    text+=f" [{s['lower']:.5g}, {s['upper']:.5g}]"
            if s.get("correlation") is not None:
                text+=f", {s['method']} coefficient {s['correlation']:.4g}"
            parts.append(text)
        if parts:
            caption.append(("Panel "+panel+". " if facet else "")+". ".join(parts)+".")
        for t in summary.get("comparisons",[]):
            if t.get("holm_p") is not None:
                caption.append(f"{t['left']} vs {t['right']}, Holm p = {t['holm_p']:.4g}.")
    if facet:
        caption.append("Panels by "+facet+": "+", ".join(str(v) for v in facets)+".")
    if group != "__svall":
        caption.append("Groups by "+f["legend"]+".")
    if kind == "box":
        caption.append("Points show observations. Box: Q1 to Q3, median line, whiskers to the last observations within 1.5 IQR.")
        if f.get("pair"):
            caption.append("Lines link matched "+f["pair"]+" values.")
    elif kind in ("bar","mean","line"):
        caption.append(("Means" if kind!="line" or f.get("aggregate")=="mean" else "Observed values")+", "+err+".")
    elif matrix_mode:
        caption.append(f"Scale {summaries['A']['scale']}. Gray denotes undefined cells. "+("Complete cases across all shown variables." if kind=="correlation" else ""))
    elif kind=="hist":
        caption.append("Shared intervals are left-closed and right-open except the last, which includes its right endpoint.")
    if f.get("test"):
        caption.append("Two-sided "+f["test"]+" test, Holm correction within each panel. "+f["assumptions"])
    for k in ("x", "y"):
        if f.get("log_"+k):
            caption.append(k+" axis on log10 scale.")
    if f.get("note"):
        caption.append(f["note"])
    from pathlib import Path
    caption.append("Source "+Path(spec["input"]).name+". Snapshot rows and fields in mapping.json. Exclusion log in changes.csv.")
    if alerts:
        caption.append("Cautions: "+" | ".join(dict.fromkeys(alerts)))
    (out/"caption.md").write_text("\n\n".join(caption)+"\n", encoding="utf8")
    write(out/"mapping.json", audit.mapping)
    write(out/"statistics.json", summaries)
    write(out/"audit.json", {"probes": checks, "layout_before":first, "layout_after":final, "repairs":repairs,
                             "svg_readback":svg["status"] if svg else "not exported","independent_groups":len(parity),
                             "font":family, "palette_risks":palette_check(list(colors.values())[:8]) if not matrix_mode else [],
                             "redundant_encoding": "marker/line or position" if not matrix_mode else "ordered scale + colorbar",
                             "exports":files, "mm":[width,height]})
    bad = [r["check"] for r in checks if r["status"]=="FAIL"] + [r["file"] for r in files if r["issues"]]
    if svg and svg["status"]!="PASS":
        bad.extend("SVG "+s["element"] for s in svg["marks"] if s["status"]!="PASS")
    if any(r["status"]!="PASS" for r in parity):
        bad.append("independent aggregates")
    bad.extend(final["issues"])
    if any(i.startswith("missing glyphs") for i in final["issues"]):
        bad.append("glyph coverage")
    return dict(kind=kind, rationale=f.get("rationale", CHOICE[kind]), checks=len(checks), failed=bad,
                alerts=alerts, repairs=repairs, files=[v["file"] for v in files],
                status="FAIL" if bad else "WARN" if alerts or counts["actions"] else "PASS")
