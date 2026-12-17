"""Factual draft. Interpret the estimand and the scientific implications separately."""
def fmt(v):
    if v is None:return 'NA'
    if isinstance(v,list):return '['+', '.join(map(fmt,v))+']'
    if isinstance(v,dict):return ', '.join(str(k)+'='+fmt(z) for k,z in v.items())
    if isinstance(v,float):return format(v,'.7g')
    return str(v)

def line(t):
    return (f"{t.get('method')} {fmt(t.get('direction'))} · {t['effect']} {fmt(t['estimate'])} "
        f"CI {fmt(t.get('ci'))} ({t['ci_method']}) · statistic {fmt(t['statistic'])} "
        f"df {fmt(t['df'])} · p {fmt(t['p'])}")

def report(c):
    f=c['flow']
    out=[f"# {c['case_id']} · {c['status']}",'',
         f"来源 {c['source']['path']}。原始 {f['raw']} 行，排除 {f['excluded']} 行，保留 {f['kept']} 行。缺失数 {fmt(f['missing'])}。",
         f"双侧 α={fmt(c['alpha'])}，区间水平 {fmt(100*(1-c['alpha']))}%。按声明家族判定，单项区间未作家族校正，极差法另列同时区间。零概率输出需核查数值下溢。",
         "原始记录按数据行从一开始编号。原始副本见 source/，清洗见 changes.csv，逐项样本见 analysis/，数值原精度见 calculation.json。"]
    for db in c['databases']+([c['primary_database']] if 'primary_database' in c else []):
        out+=['',f"数据库 {db.get('path','')} · {db.get('sql','')} · 核对 {fmt({k:db[k] for k in ['matches','primary_only','reference_only','failed'] if k in db})}"]
        for j in db.get('joins',[]):out.append('- '+fmt(j))
    for r in c['analyses']:
        a=r['plan']
        out+=['',f"## {r['id']} · {a.get('y')} [{r.get('unit','unknown')}] · {r['status']}",'']
        out.extend('- '+msg for msg in r['messages'])
        if 'n' not in r:continue
        out.append(f"有效 n={r['n']} 行，配对数 {fmt(r.get('pairs'))}，排除 {len(r['excluded_rows'])} 行。{a.get('basis','')}")
        if r.get('group_denominators'):out.append('分组分母 '+fmt(r['group_denominators']))
        for g,s in r.get('descriptive',{}).items():
            out.append(f"- {g} · "+fmt({k:v for k,v in s.items() if k not in ['total','unavailable','mean_ci']}))
        if r.get('frequencies'):out.append('频数 '+fmt(r['frequencies']))
        diag=r['assumptions']
        out+=['','诊断 '+fmt({k:v for k,v in diag.items() if k not in ('basis','residuals','cooks_D','fitted')}),'']
        if diag.get('sensitive_shape'):out.append('分布形状提示偏态或重尾，小样本均值推断可能不稳，核查原始点与敏感性。')
        if diag.get('clusters'):out.append('按簇计算标准误。簇数有限，模型形状与异方差诊断仅供探索。')
        if 'unadjusted' in r:out.append('- 同一批记录的未调整关联 · '+line(r['unadjusted']))
        for t in r['tests']:
            verdict={True:'达到预设阈值',False:'证据不足，不能推断等效',None:'家族未完整，暂缓判定'}[t['reject']]
            out.append(f"- {t['claim']} · "+line(t)+f" · {t['family']} ({t['correction']}) 调整后 p {fmt(t['p_adjusted'])} · "+verdict)
            aux={k:t[k] for k in ('hedges_g','hedges_ci','cohen_dz','hl','hl_ci','hl_unavailable','cramers_v','cramers_ci','levels','table','expected') if k in t}
            if aux:out.append('  - '+fmt(aux))
        for name,x in r.get('sensitivity',{}).items():
            out+=['',f"敏感性 {name} · n={fmt(x.get('n'))} · {x.get('unavailable','')}"]
            for t in x.get('tests',[]):
                out.append(f"- {t['claim']} · {fmt(t['estimate'])} CI {fmt(t['ci'])} · 调整后 p {fmt(t['p_adjusted'])} · 判定改变 {t['changed']}，符号改变 {t['sign_flip']}")
    out+=['','## Data Traps & Guardrails Summary','']
    out.extend(f"- {e['code']} · {e['action']} · {fmt(e['detail'])}" for e in c['risks'])
    if not c['risks']:out.append('已配置规则未触发警报。')
    out+=['','### 待确认与限制','']
    out.extend('- '+v for v in c['clarification_questions'])
    out+=['','区间描述估计的不确定性。实际重要性需结合单位和领域阈值。观察关联无法单独建立因果或预测性能。完整案例分析可能有选择偏倚。','']
    out.extend(f"![{v['reason']}]({v['path']})" for v in c['figures'])
    return '\n'.join(out)+'\n'
