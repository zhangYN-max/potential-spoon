# 计划接口 2.0

入口相对本包根目录 scripts/statguard.py。inspect 支持 --input、--case、--source 相对文件名、--work 和 --auto-plan。默认 input/case.json、work、output。run 支持 --work 或 --plan 和可选 --seed。audit 支持 --case、--output、--strict。所有命令本地离线。脚本自动从自身目录导入。中文路径加引号。每次新建空输出，切勿把输入目录当输出。

最小结构见 ../examples/plan.json。下列 JSON 片段供组合，字段名全部应替换为实际列名。

|键|含义与要求|
|---|---|
|case_id，plan_status|从原件复制标识，人工复核后将 DRAFT 改为 CONFIRMED|
|root，source|root 相对计划文件所在目录。source.path 相对 root，不越界。指定 header 布尔、sep、encoding，可用 names 显式命名无表头列。纯值工作簿选 sheet，检查日期序号及隐藏行。SQLite 用 table 或显式只读 SELECT query。连接主表还需 grain_basis 及验证后的 key|
|documents|输入中需要随包快照的相对文件名列表，如字典和说明。case.json 与 task.md 存在时自动保留|
|key|仅按字典指定唯一键列列表，可复合。无键填 []。字符串 ID 保留前导零。不要把所有测量字段当作键。重复测量用读数键或个体加条件复合键|
|fields|列名到元数据。type 取 id、numeric、category、ordinal、date、text、review。date 需 format 如 %Y-%m-%d。levels 按字符串列出，ordinal 必填。review 字段保留待确认。整数编码若为测量值务必提供 basis|
|databases|辅助核对数组。每项含 path、table 或 query、可选 mapping 主列到查询列映射、joins 四元组数组。自动检查声明的单列外键。例 {"path":"ref.db","table":"reads","mapping":{"id":"key","y":"value"},"joins":[["reads","notes","key","ref"]]}。不可把同源副本纵向拼接|
|seed，reps，alpha，plots|默认 42、1000、0.05、true。重抽样 200 到 20000，按精度需求事先决定。正式任务要求图时不得关闭|
|analyses|每个终点一个对象。kind、y、basis 必填。basis 写数据字典定位、独立单位、设计和目的。group 为分类字段，order 为完整有向组序字符串数组，第一减第二。unit_id 表示独立单位列，cluster 表示簇，conditions 是需检查同值的条件列数组。stop_missing 默认 0.5，超过则暂停该终点推断。outliers 默认 iqr，或 mad、none|

数值字段示例

~~~json
{"type":"numeric","unit":"mm","basis":"dictionary line A, measured length","missing":["NA","-999"],"scale":{"cm":10},"thousands":",","min":0}
~~~

scale 给到目标单位的乘数，只在来源明确时填写。独立单位列可设 unit_field。不要给普通缺测之外的删失值随意赋值。valid_tokens 显式列出碰巧像缺测码的合法字符串。complete_case_basis 仅在有依据时允许对未定码按缺失排除并披露偏倚。min/max 是硬物理边界，统计离群值不能当作物理错误。无单位量填 1 字符串。未知单位不换算，须说明能否在同源原量表比较。

## analyses 条目示意

~~~json
[
 {"kind":"describe","y":"t","group":"g","basis":"dictionary, secondary"},
 {"kind":"independent","y":"y","group":"g","order":["A","B","C"],"estimand":"mean","method":"welch","pairwise":true,"family":"primary","adjust":"holm","basis":"independent observations"},
 {"kind":"paired","y":"y","id":"id","group":"visit","order":["post","pre"],"estimand":"rank","basis":"within subject"},
 {"kind":"categorical","y":"binary","group":"g","event":"yes","basis":"independent"},
 {"kind":"mcnemar","y":"binary","group":"visit","event":"yes","id":"id","basis":"paired"},
 {"kind":"ols","y":"y","predictors":["x","z"],"cluster":"site","conditions":["x","z"],"basis":"dependent within site","adjust":"none"},
 {"kind":"correlation","x":"x","y":"y","method":"spearman","family":"exploratory","adjust":"bh","basis":"independent, monotonic"},
 {"kind":"logit","y":"binary","event":"yes","predictors":["x"],"basis":"independent"}
]
~~~

按问题选取，禁止一次照抄。OLS 会为首个预测量在同一完整样本附算 unadjusted。要解释多个调整前后对比，应预先确定首列、模型与检验家族，避免重复计入同一模型。分类预测量先按已知参考水平显式编码，附转换脚本与字典。方法 auto 保留 estimand，mean 默认 Welch 或配对 t，rank 路由秩方法。等方差 pooled 须额外写 equal_variance_basis。组数大于二且要求事后比较设置 pairwise 为 true。同一家族共享一种 adjust，可用 holm、bh、bonferroni、none。只有题意明确无需校正或单独一次预定检验时使用 none。
