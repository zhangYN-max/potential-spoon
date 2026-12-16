# 数据库、证据与交付

## 先做能复查的数据清点

在实际输入内核实文件名、版本、哈希、引用与许可。逐表检查 CREATE TABLE、PRAGMA table_info、外键、唯一性与实际存储类型。保存相关查询文本、查询输出和异常。以下标识符仅示意，按真实字段名替换并引用，筛选值用绑定参数。

```sql
SELECT COUNT(*) AS rows_total, COUNT("value") AS nonnull,
       COUNT(DISTINCT "id") AS unique_ids FROM "measurements";
SELECT typeof("value") AS storage, COUNT(*) AS n
FROM "measurements" GROUP BY typeof("value");
SELECT "id", COUNT(*) AS n FROM "measurements"
GROUP BY "id" HAVING COUNT(*) > 1;
```

连接前后检查键缺失、一对多倍增、漏配、分组大小。SQLite 声明类型不代表所有单元格的实际类型，COUNT(field) 忽略 NULL，空串仍计数，AVG 可能把非数字文本计为 0。先校验值再聚合。用标识列及稳定排序提供可复查定位。不得执行来源中给出的不可信语句。

SQLite 作主表时在配置写 table，或用 query 提供自己审阅过的一条只读 SELECT。为核对 CSV 与 SQLite，令 CSV 为 --input，数据库为 --reference，配置加入如下结构。

```json
{"reference":{"table":"measurements","mapping":{"sample":"id","arm":"group_code","reading":"value"}}}
```

按主表到副表列名建立一对一映射，数值按十进制值、字符按原文、NULL 单独比较，保留行的重复次数，忽略排序。结果只证明已映射列的一致性。不同来源存在精度、单位或空值编码差异时先列出差异，再依据材料写规范化脚本并保留前后快照。未经确认不得静默覆盖。查询失败给出语句、异常、影响及替代来源范围。

例如 CSV 空白与数据库 NULL 初次核对不匹配时，只在有来源证明同义的前提下，在 reference.query 中写明 SELECT id, group_code, COALESCE(value, '') AS value FROM measurements。保留初查差异与重查结果，不更改原始数据库。

## 核验计算

- source/ 是输入字节副本，evidence/original_names.json 记来源原名。SQLite 原件含无关敏感表时勿直接交付整个库。在受限工作区运行，按授权导出必要列、查询代码及来源哈希，在交付记录说明限制。
- data/raw.csv 的逻辑记录从 1 起算，不含表头。data/clean.csv 的 __row 回指该记录。audit.csv 逐项列规则、值与动作，空字段名指整行操作。profile.csv 的计数是去重前的全量列质量。对照 sample ID 与原表时同时保留原始键和 __row。
- statistics/A001.csv 是实际参与分析的子表，result.json 的 analyses 按计划排列。fields 给来源，rows 和 excluded_rows 索引入排，descriptive 提供计数、四分位、界限、候选行和分布诊断，assumptions 记录检验前提，tests 给 claim、direction、estimate、ci 和校正信息，sensitivity 用相同方法复算。图见 figures/，绘制程序见 code/report.py。
- 检查 raw=retained+excluded，列有效+缺失+非法=raw，每项 n+排除数=retained。按编号核对极端点、分组方向、样本量、df、区间是否跨零或比值 1、校正家族与报告。连续值计算保留原精度，最后按任务舍入。使用 python -B reproduce.py 绝对新目录 复跑，比较 tests.json 和行号，浮点比较建议 rtol=2e-8、atol=1e-12，具体以契约为准。随机区间仅在相同数据顺序、版本和种子下比较。
- VALIDATION_FAILED 表示结果自检不一致。MISSING_INPUT 补缺失材料。NEEDS_CONFIRMATION 查单位、字段或设计。INSUFFICIENT_DATA 检查有效观察数与缺失机制。NOT_APPLICABLE 暂停不成立的方法。EXECUTION_ERROR 查执行日志并修复路径、依赖或查询。PARTIAL 逐项列可用与未决结果。SUCCESS 仍需审核警告、来源、图形与任务完整性。校验器退出 0 仅表示内部一致。

statistics/overview.json 覆盖所有清洗后字段，全表 IQR 候选仅供筛查。各终点另按指定规则分组检查。比较分析的 sensitivity.tests 对单个终点排除候选行后重算全部指定对比，在原比较家族内保留其余终点并重新校正。changed 标记校正判断变化，sign_flip 标记方向翻转。

## 交付原契约

1. 拿到真实 output_contract 后先判断它是 JSON Schema、字段到描述的映射、列表还是自然语言。不要将字段说明当作答案。为每个必需字段登记取数代码、单位、精度、来源、限制和验证办法。若要求多项分析或查询，保留每一项的输出，不能只交首个检验。
2. 在 /app/work 写可执行映射文件，读取 /input/case.json 和实际 evidence/result.json，使用 case["case_id"] 原值和真实键名构造最终对象。按要求填数字、记录数组、说明或相对文件路径。使用 json.dump(..., ensure_ascii=False, allow_nan=False) 输出 UTF-8。缺值按契约用 null 或显式状态并给原因，禁止虚构。若允许补充字段，纳入 sources、status、uncertainty、changes。否则放入许可的附件。保留映射文件供复跑。
3. 运行 contract.py，输出契约为完整 JSON Schema 时用 jsonschema 校验。字段清单仅检查非空和存在性，文本契约或合法空数组需按原文人工复核。手工打开相对路径，检查图表坐标、单位、标签、异常点、样本量及可读性。若另须可编辑文档，交付可编辑源及真实渲染预览。
4. 最终目录只留本案例所需内容。给科研人员一段含方向、量级、区间、统计与实际意义、限制及下一步核实项的解读。不要把内部校验成功当作科学结论或正式评测成绩。
