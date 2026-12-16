# 统计选择与解释

## 决策顺序

先确定来源与独立观察单位、抽样设计、估计目标和对比方向，再查看样本量、原始点图、极端值、偏态、方差与适用假设。把任务规定、诊断结果、首选方法、未选方案和理由写进交付物。独立性来自设计与键审计，不能用正态性检验推断。无明确总体或随机抽样依据时，仅就当前样本描述，模型推断须标出条件。

1. 描述统计按终点可用值。报告原始、清洗后、组内总量、有效量、排除原因与分母。均值、样本 SD（n−1）、SE、线性插值分位数、中位数、IQR、极值及校正偏度分开。均值区间基于 t 近似。比例同时报告分子与分母。没有缺失或异常也要报零和规则。
2. 默认组内 Tukey 围栏 Q1−1.5 IQR 到 Q3+1.5 IQR，或中位数 ±3.5 倍正态标化 MAD。少于四个值不做此筛查，MAD 为零须另审。IQR 为零时重复值较多，候选标记须逐条复核。主分析保留候选点，补充比较可去候选重算，配对按整块删除。不得为取得更小的 p 值而删点。对其他策略如重复身份存疑，可平行运行两个明示的方案并逐项比较样本量、估计、区间及方向。
3. 连续量按组检查分布，配对关注差值，回归关注残差。Shapiro–Wilk 在 3 至 5000 个非恒定值时报告 W 与 p，辅以图形，不能从 p≥α 推断已证正态。独立组采用以中位数为中心的 Levene 检查方差差异。极小样本、偏态、离群或聚类下，补做适合目标量和抽样单位的重采样或稳健分析，未解决假设问题则限制推断。
4. 独立均值默认 Welch t 或 Welch ANOVA。前者 SE²=s₁²/n₁+s₂²/n₂，自由度按 Welch–Satterthwaite，区间为差 ± t 临界值乘 SE。合并方差仅在有依据时显式选 pooled。附加 Cohen d 采用合并样本 SD，Hedges g 使用精确 Gamma 比校正，异方差下优先解释原尺度差值与区间。多组同时给描述性 η²=组间平方和/总平方和，不能把它解读为因果解释率。总体显著不能定位具体组别。
5. 独立秩目标用双侧 Mann–Whitney U 与 Cliff δ=2U/(n₁n₂)−1，正值表示首组取大值的倾向。多组用 Kruskal–Wallis 和秩 ε²=H/(N−1)。秩检验通常不能直接回答均值差问题。小样本有并列值时检查精确性，必要时在可交换条件下用置换复核。
6. 配对必须用 ID 对齐，报告未匹配与有效对数。配对 t 使用差的 SD，dz 是平均差除以差值 SD。Wilcoxon 符号秩需审查差的对称性，效应用非零差的正负秩和之差除以总和。多时点 Friedman 仅用完整区组，给 Kendall W。若要求连续均值的重复测量模型，另建满足设计的模型并核查协方差假设。
7. 独立二分类列为事件、非事件。期望格数小于 5 时选双侧 Fisher，否则 Pearson χ²。主要效应是绝对风险差与 Newcombe 区间，风险比、优势比与 Cramér V 作辅助，分母为零不强行计算比值。配对二分类按一致与不一致格分开，精确 McNemar 检验对应不一致对中首条件发生事件的比例，零假设为 0.5。
8. Pearson 用于线性关联，报告 r 与 Fisher z 区间。Spearman、Kendall 面向秩关联。检查散点图、聚类、并列与非线性。OLS 附 HC3 稳健标准误、调整 R²、残差、异方差、条件数与 Cook 距离诊断。Logit 报告事件编码、OR 与 Wald 区间，检查分离和收敛。回归控制变量须先给选择依据。不能以模型关联替代因果结论。

## 区间、多重性与复核

未指定时使用双侧或总体检验及 95% 单项区间。百分位 bootstrap 按组独立抽样，配对和关联按完整单位重抽，多组保留各组规模。可用重抽不足 95% 或退化则不报告该区间。小样本、边界和重尾条件下覆盖率不保证。主效应有区间，附加标准化效应等仅作点估计，如任务指定该效应为主要估计，应另算匹配区间。检验与区间若目标不同或非同一方法反演，须解释差别。

默认把同一计划内所有主要检验（含指定的事后对比）用 Holm 控制家族错误率。仅在预先指定不同问题时拆分 family。探索性可用 BH 控制 FDR 并说明依赖假设。保留原始和调整 p 以及比较总数。计划家族有失败项则暂缓确认。未调整区间不能解释为多重校正后的显著性证据。任务要求同时覆盖时另算兼容的同步区间。极小 p 因浮点下溢为零时用上界或对数尾概率复核，报告勿写 p=0。

主观结论附来源定位、判断依据、可接受替代解释及待确认点。统计显著性与实际阈值分开，区间宽时说明剩余不确定性。无阈值时不自创临床或工艺意义。阈值比较是描述性辅助，不能替代预设等效或非劣效检验。

## 实现依据与交叉检查入口

- [SciPy 独立样本检验](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ttest_ind.html) 和 [Shapiro–Wilk](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.shapiro.html)
- [SciPy Mann–Whitney U](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.mannwhitneyu.html)
- [statsmodels 单因素比较](https://www.statsmodels.org/stable/generated/statsmodels.stats.oneway.anova_oneway.html) 与 [多重校正](https://www.statsmodels.org/stable/generated/statsmodels.stats.multitest.multipletests.html)
- 数值复核见 tests/test_statguard.py。Welch t 对照 SciPy，Welch ANOVA 与 Holm 对照 statsmodels。版本以运行清单为准。
