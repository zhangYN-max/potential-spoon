import numpy as np
import pandas as pd
import warnings

def validate_png(path):
    from matplotlib.image import imread
    if path.stat().st_size<500:raise ValueError("Empty image")
    img=imread(path)
    if min(img.shape[:2])<180 or np.ptp(img[...,:3])<.01:raise ValueError("Blank or tiny image")
    return list(img.shape[:2])

def finish(fig,path,meta):
    import matplotlib.pyplot as plt
    try:
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter('always')
            fig.canvas.draw()
            renderer=fig.canvas.get_renderer()
            if not meta.get('unit') or not meta.get('n'):raise ValueError('Missing scale or n')
            for ax in fig.axes:
                # Tight bbox includes only drawn ticks. AutoLocator also creates off-axis ticks.
                if not all(fig.bbox.padded(4).contains(*p) for p in ax.get_tightbbox(renderer).get_points()):
                    raise ValueError('Check visible label clipping')
                legend=ax.get_legend()
                if legend and legend.get_window_extent(renderer).overlaps(ax.bbox.padded(-1)):
                    raise ValueError('Place legend outside data')
            fig.savefig(path,dpi=145,bbox_inches='tight')
            errors=[str(w.message) for w in seen if 'Glyph' in str(w.message) or 'constrained_layout' in str(w.message)]
            if errors:raise ValueError(errors[0])
        return dict(path='figures/'+path.name,pixels=validate_png(path),**meta)
    finally:plt.close(fig)

def plot(frame, a, res, path, seed):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from scipy import stats as st
    available={f.name for f in font_manager.fontManager.ttflist}
    for font in ("Noto Sans CJK SC","Noto Sans CJK JP","Microsoft YaHei","SimHei","WenQuanYi Zen Hei","SimSun"):
        if font in available:
            plt.rcParams["font.family"]=font
            break
    kind, g, y=a["kind"],a.get("group"),a["y"]
    label=f"{y} [{res['unit']}]"
    aliases={}
    def display(s):
        if str(s).isascii() or font in available:return str(s)
        if s not in aliases:aliases[s]='label_'+str(len(aliases)+1)
        return aliases[s]
    label=f"{display(y)} [{display(res['unit'])}]"
    colors=["#116a71","#ce5b2a","#5362b5","#9d4474"]
    fig, ax=plt.subplots(figsize=(8,4.6),layout="constrained")
    try:
        if "frequencies" in res:
            prop=pd.crosstab(frame[g] if g else pd.Series("all",index=frame.index),frame[y],normalize="index")
            prop=prop.reindex(res["groups"]).rename(index=display,columns=display)
            prop.index.name=display(g or 'group')
            prop.plot.bar(stacked=True,ax=ax,color=colors,rot=0)
            ax.set(ylabel="Proportion",ylim=(0,1.02))
            ax.legend(loc="upper left",bbox_to_anchor=(1,1))
            reason="分组比例图，显示构成，分母见频数表。"
        elif kind in ("correlation","ols"):
            x=a["x"] if kind=="correlation" else a["predictors"][0]
            ax.scatter(frame[x],frame[y],s=18,color=colors[0],alpha=.6)
            ax.set(xlabel=f"{display(x)} [{display(res['fields'][x]['unit'])}]",ylabel=label)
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
            ax.set_xticks(range(1,len(xs)+1),[f"{display(n)}\n(n={len(x)})" for n,x in zip(names,xs)])
            ax.set(xlabel=display(g),ylabel=label)
            reason="原始点与箱线图显示偏态、离群和组规模。配对时连线代表同一观察单位。"
        else:
            ax.hist(frame[y],bins="auto",color=colors[0],edgecolor="white")
            ax.set(xlabel=label,ylabel="Count")
            reason="直方图检查分布形状。"
        ax.set_title(label+(" by "+display(g) if g else "")+"   /   n="+str(len(frame)),loc="left",fontweight="bold")
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y",alpha=.22)
        if aliases:reason+=' '+str(aliases)
        return finish(fig,path,dict(n=len(frame),unit=res['unit'],reason=reason,aliases=aliases))
    finally:
        plt.close(fig)

def diagnostics(r,path):
    import matplotlib.pyplot as plt
    from scipy.stats import probplot
    a=r['assumptions']
    u,v=np.array(a['fitted']),np.array(a['residuals'])
    fig,axes=plt.subplots(1,3,figsize=(12,4),layout='constrained')
    ax,b,c=axes
    ax.scatter(u,v,color='#126960',s=13)
    ax.axhline(0,color='gray',ls='--')
    if len(np.unique(u))>=3:
        grid=np.linspace(min(u),max(u),100)
        ax.plot(grid,np.polyval(np.polyfit(u,v,2),grid),color='#cd5a2b')
    ax.set(xlabel='Fitted',ylabel='Residual',title='Curvature / spread')
    probplot(v,plot=b)
    c.scatter(r['rows'],a['cooks_D'],s=12)
    c.axhline(4/r['n'],ls='--')
    c.set(xlabel='Raw row',title="Cook distance")
    fig.suptitle(f"{r['plan']['y']} [{r['unit']}]   n={r['n']}")
    return finish(fig,path,dict(n=r['n'],unit=r['unit'],reason='Residual, normal quantiles, influence'))

def forest(rows,path,alpha):
    import matplotlib.pyplot as plt
    blocks={}
    for r in rows:
        for t in r['tests']:
            if not t.get('ci') or any(v is None or not np.isfinite(v) for v in [*t['ci'],t['estimate']]):continue
            unit=r['unit'] if t['effect']=='mean difference' else r['unit']+'/'+r['fields'][t['term']]['unit'] if t['effect']=='slope' else '1'
            blocks.setdefault((t['effect'],unit),[]).append((r,t))
    if not blocks:return None
    heights=[1.4+.46*len(v) for v in blocks.values()]
    fig,axs=plt.subplots(len(blocks),1,squeeze=False,figsize=(10,sum(heights)),height_ratios=heights,layout='constrained')
    for ax,((measure,unit),items) in zip(axs[:,0],blocks.items()):
        if 'odds ratio' in measure:ax.axvline(1,ls='--',color='gray')
        elif measure not in ('Cramer V','Kendall W','descriptive eta squared','rank epsilon squared H/(N-1)'):
            ax.axvline(0,ls='--',color='gray')
        labels=[]
        for i,(r,t) in enumerate(items):
            ax.plot(t['ci'],[i,i],lw=2,color='#188477')
            ax.scatter(t['estimate'],i,color='#273858',zorder=3)
            label=t['direction']
            if isinstance(label,list):label=' / '.join(map(str,label))
            n=sum(t['n']) if isinstance(t.get('n'),list) else r['n']
            labels.append(f"{t['claim']} {r['plan']['y']} {label}  n={n}")
        ax.set_yticks(range(len(items)),labels,fontsize=8)
        ax.set_title(f"{measure} [{unit}]    {(1-alpha)*100:g}% CI",loc='left')
        ax.spines[['right','top']].set_visible(False)
    return finish(fig,path,dict(n=[r['n'] for r in rows],unit=[k[1] for k in blocks],reason='Effects faceted by metric and scale'))
