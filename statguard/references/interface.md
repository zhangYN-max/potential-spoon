# 输入与运行 · v1.0.0

Python 3.10+，路径均相对 Skill 根目录。示例使用 UTF-8。脚本不会联网。先读任务，再在独立工作目录准备两份文件。处理多个表时先分别质检，根据有依据的键与基数合并，保存行号映射与合并脚本。

## 字典 dictionary.csv

每列一行，字段集合应精确等于导入列集合。标识符按字符串读取以保留前导零。字段原名不要意译。

|列|填写方法|
|---|---|
|field、meaning、source|原字段、定义和证据位置。写出字典行号、原表列名或任务条款|
|type|id、category、numeric、date、text。数字类别仍填 category|
|unit|数值填经确认的单位。无量纲有据才写 1。非数值可空|
|missing|空白和 SQL NULL 自动标缺。额外编码逐列以竖线分隔，如 NA\|-999，大小写敏感|
|min、max|有来源的硬性范围，含端点。范围外设缺并保留原值。经验异常阈值另行处理|
|levels|以竖线分隔允许的类别，越界标缺。无明确类别集合时留空|
|format|日期必填，如 %Y-%m-%d。跨地区歧义先查字典|
|unit_field|若每行另有单位列，填写列名。一致性检查失败则暂停，按有出处的换算重新生成分析列|

空值与文字缺失码的区别可从 source 的字节快照复原。脚本自动去除两端空白并留痕。空白有语义、删失值如 <LOD、多重插补、权重和检测限问题须专门处理。不得把带单位的文本直接强转，或把未知量纲标成无量纲。对无法确认但不参与计算的列保留为 text 并记录原因。

## 计划 plan.json

从 [最小示例](../examples/config.json) 复制接口并替换全部业务字段。case_id 使用实际输入的标识。--case-id 与 --seed 可覆盖配置中的字符串标识与随机种子。--output 指定新的空目录。输出状态非 SUCCESS 返回码 2，读取诊断后决定如何继续。

- 输入支持 CSV、TSV、扁平记录 JSON/JSONL、XLSX、SQLite。按需填 encoding、sep、sheet（默认首表）、table 或 query。XLSX 先检查单元格存储类型、公式缓存、合并表头及格式化编号。公式或显示格式决定含义时应补充检查。JSON 保留字符串 ID。SQLite 要求静态完整快照，活动 WAL 数据库先做有授权的一致性备份。
- duplicates 默认 retain。drop_exact 仅去原始全行相同的后续副本。unique_key 还按 key 数组隔离缺失键或冲突键的所有剩余行。后二者必须填 duplicate_basis 的来源。纵向数据常需主体与访视的组合键。不允许根据数值相同就擅自定义记录重复。
- warn_missing 默认 0.2，按列提示。stop_missing 默认 0.5，单项推断排除比例超过该值则暂停。这两个是可调的工程保护值，不是通用统计标准。需要时依据任务调整并写出理由。描述性汇总仍可单独运行。
- alpha 默认 0.05，reps 默认 2000（200–50000），seed 默认 42，各分析按次序加序号派生。plots 默认 true。adjust 选 holm（默认）、bonferroni、bh 或 none。none 需注明无校正理由。
- analyses 每项填写 kind、y、question 与 basis（设计、观察单位、独立性及来源）。family 默认 primary，同名检验一起校正。outliers 默认 iqr，可选 mad、none。group 需是 category。order 用字符串按第一组减第二组列全所有水平，省略时按字符串升序，检查实际顺序。先按任务过滤目标人群，再分析。

|kind|附加字段与限制|
|---|---|
|describe|连续或分类 y，可选 group。连续变量输出分布，分类变量输出频数与比例|
|independent|group、estimand 选 mean 或 rank。method 默认 auto，或明确 welch、pooled、rank。多组需要两两比较时设 pairwise 为 true。min_effect 可指定有来源的正数实际差值阈值|
|paired|group、id，长表。两时点使用 mean 或 rank，多时点内置 rank。重复键先解决。配对的差按 order 定义|
|binary|group、二分类 y、event（目标类别），独立两组|
|mcnemar|同 binary 加 id，两个时点|
|correlation|连续 x 与 y，method 选 pearson、spearman、kendall|
|ols / logit|predictors 为已确认数值字段的数组，logit 还需二分类 y 与 event。类别编码、交互、非线性与混杂控制须另存有依据的构造代码|

关联与回归不接受隐式分组，分层时显式保存分层脚本，跨层比较需重新界定检验家族。探索多变量时先列出全部主要终点，不得只挑最显著的配对。样本不足或复杂设计优先报告描述与局限。
