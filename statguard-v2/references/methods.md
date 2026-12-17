# 核算与结果映射

## 从证据组装结果

- calculation.json 顶层含 case_id、status、source、flow、overview、databases、analyses、figures、risks、clarification_questions 和 requires_human_confirmation。后两项表示即使计算成功仍可能需要确认科学口径。raw.csv 是读入值，source 目录才是字节副本。__row 是一开始计的数据行号，不含表头。analysis/A*.csv 精确标明每次使用的行。changes.csv 的 row、field、raw、rule、action 保留原始单元及动作。
- 每项 analyses 含 plan、status、n、rows、excluded_rows、descriptive 或 frequencies、assumptions、tests、sensitivity。分母看 group_denominators。配对 n 是长表行数，独立对数看 pairs 或 n_pairs。描述统计用样本 SD、线性插值分位数、偏度，均值 t 区间只在独立假设成立时解释。陡偏与小样本同时存在时显式警告，报告中位数和 IQR。序数量表数字仅表示次序，不解释间距。
- tests 中 claim 是证据号。读 method、direction、statistic、df、p、p_adjusted、correction、family_size、effect、estimate、ci、ci_method、reject。均值差另有 hedges_g、hedges_ci，配对有 cohen_dz。多组先取 role=omnibus，再按 direction 选择 contrast。OLS 的 unadjusted 是同样本首个预测量的简单模型，未做家族调整。若契约明确无校正时两列相同，未校正模型可复制其 p。敏感性各场景单独比对 changed、sign_flip 和 n，不以敏感性替换主分析。
- 按题意保留全部正式字段及其原始类型。不要把内部字段强行当作契约。JSON 用全精度，叙述优先引用证据号。图表同时交数据和代码。日期、字段单位、比较方向、置信水平和结论适用人群不可省略。质控发现要写具体后果和处理，说明缺失机制无法从现有材料验证。无预设重要性阈值时避免替读者判定实际收益。
- audit 检查哈希、样本流、均值差方向、标准化量、部分统计量与对应区间、家族及文件。自动报告原句逐行回放，对新增文本扫描数值与禁用推断。JSON 数值按字段、数值和同一估计量兄弟字段对齐。重名歧义可在 output/bindings.json 明确 JSON Pointer，如 {"/effects/0/estimate":"/analyses/0/tests/0/estimate"}。报告扩写用 report:行号#行内第几个数字（从零开始）。误差容忍相对 2e-6。保留生成的数值行，追加定性解释最稳妥。不要用任意相同数值替代语义核查。新增独立推算需单独交代码和原始证据，无法自动链接须公开审计限制。
- 支持常规 properties、required、type、items、minItems、枚举、数值界、部分组合约束和字段列表，可空数组按约束判断。非标准自然语言、引用及复杂条件需 Agent 手工确认。严格审计有未支持项时保留警告和单独核对清单。程序不能证明自由文本含义、观察独立性、字典正确性或图面美观。

## 方法依据与边界

|问题|选择、区间、限制|
|---|---|
|独立均值|两组 Welch t，Satterthwaite 自由度。多组异方差 Welch ANOVA，描述性 η² 与组内重抽样区间，事后 Games–Howell 用学生化极差同时区间与调整 p，原始 p 为成对双侧 t。等方差依据充分才用经典 ANOVA、ω² 和 Tukey–Kramer。标准化 Hedges g 用合并 SD 及 Gamma 小样本修正，原始差仍为主解释|
|分布与配对|组内或配对差做 Shapiro–Wilk，超过 300 结合偏度、峰度、规模，超过 5000 仅形状诊断。中位数中心 Levene 检验，不能凭不拒绝宣布方差相等。始终保持预先声明目标。配对 t 依赖差值，连续重复多条件均值模型需另行拟合|
|秩目标|两组 Mann–Whitney U 及 Cliff δ，多组 Kruskal–Wallis 及 H/(N−1) 和并列校正 Dunn–Holm。配对 Wilcoxon 符号秩与配对秩二列相关，多条件 Friedman 与 Kendall W。两独立样本差中位数、配对 Walsh 均值中位数作 Hodges–Lehmann 位移，量级过大或纯有序时不算。分布不同形时不能简单解释为中位数差|
|分类与有序|按给定事件和组序。Pearson 卡方、Cramér V，二乘二条件 OR 和精确区间，任一期望数低于五切 Fisher，稀疏大表固定边际模拟加一法，非穷举。配对二元用精确 McNemar 与不一致对 OR。零格上界可能无界，以 null 并标注。V 区间用多项重抽样，边界处谨慎解释|
|回归与相关|OLS 含截距，默认 HC3，簇内相关改用按簇小样本校正及簇数减一 t 自由度。报告残差、BP、RESET、VIF 和 Cook D 大于 4/n 的行。小簇数、形状诊断、影响点仅供警示。形状异常时检查曲线，预先指定变换后另比模型，勿把直线斜率当恒定机制。Pearson 用 Fisher z 区间，Spearman/Kendall 按行重抽样。二元 Logit 给 Wald OR，分离或稀疏时停止。单变量差异不能衡量预测性能|
|不确定性|Bootstrap 百分位区间按组或配对块重抽样，不足 95% 有效或退化返回缺失。单项区间与 Holm、BH 调整后的判定可能不同。秩效应、条件 OR 和不同检验并非总互逆。区间覆盖的是参数，不能用作个体范围。主终点控制家族错误，探索层明示 FDR。成对家族与全局家族分别控制，不宣称跨所有终点同时覆盖|

方法参考 [SciPy 统计接口](https://docs.scipy.org/doc/scipy/reference/stats.html) 与 [statsmodels 稳健协方差](https://www.statsmodels.org/stable/generated/statsmodels.regression.linear_model.RegressionResults.get_robustcov_results.html)。具体实现和版本以 scripts 与 environment.json 为准。
