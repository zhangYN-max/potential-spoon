# 接口速查

JSON 统一 UTF-8。优先运行 main.py。见 [一键配置](../examples/plan.json) 和 [演示](../README.md)。main.py 的 input、database、compare.input、resources 都是输入目录内相对路径。下文分步脚本 run.py 的 spec 路径以当前工作目录为基准。

## 2.0 一键入口

~~~bash
python -B "$S/scripts/main.py" --input "$I" --work "$W" --plan "$W/plan.json" --output "$O"
~~~

plan 顶层沿用下文 spec，另可设置以下内容。

- queries 是查询任务数组，格式见下文。数据库文件默认为 input，可用 database 另指定。resources 是需纳入复跑的其他文件路径数组。case.json、task.md 及常用 JSON 字典自动存档。复制仅限任务许可的输入。数据库需为完整静态快照。
- binding 从原合约字段名映射到嵌套值。也可用 --bind 指定单独的 JSON 对象。{"$from":"viz/plot/statistics.json#/A/groups/C/mean"} 取组均值，末段可换 n、sd、sem、lower、upper、median。区间用两个引用组成数组。组名含 / 或 ~ 按 RFC 6901 转义。{"$path":"viz/plot/figure.png"} 返回经检查的相对路径。查询例 {"$from":"sql/queries.json#/queries/counts/records"}。支持常见字段 status、analysis、statistics、figures、caption、sources、changes、uncertainty、quality、queries、code。类型或内容不符要显式覆盖。不要为动态数值填固定常量。
- interpretation 可放含引用的结构化解释或文字。uncertainty 用具体限制字符串数组。requirements 逐条给 {"item":"问题","evidence":["viz/plot/figure.pdf"]}，检查路径存在。case.json 的 output_contract 是依据。keys 仅在特殊格式解析失败时显式给出。嵌套结构按原合约带齐必需项，合法空集说明原因并复核，勿编造数据消除预警。
- 图内 filter 为相等或集合筛选，例如 {"batch":[1,3],"phase":"end"}。where 为对象数组，例如 [{"field":"age","op":"le","value":7}]。条件取交集，eq/ne/in/not_in 使用去外空格文本，gt/ge/lt/le 使用有限数值。先筛选再计算。按实验单位取均值时在 mean、bar 或 box 图内用 experimental_unit 指定独立单位列和 unit_reduce 为 mean。每面每组每单位等权，units.json 可查原始成员。重复配对用 pair。fit 为 ols 可绘制分组描述性直线，限线性数值散点。
- 导出另有 editable_svg（默认 false）和 previews（默认 true）。主图在 viz/图ID/，proof-gray 和 proof-deutan 是低分辨率检查图。SVG 在导出后按数据标记定位，提取点、路径或嵌入矩阵 RGB。运行 python -B "$S/scripts/glyphs.py" "$O/viz/plot/figure.svg" 可复查。独立分组摘要在 recalculation.json，矩阵复核在 audit.json。replay.py 从 inputs 原始文件和 plan 重建。默认入口只接受空输出目录。

## 分步交付

~~~bash
python -B "$S/scripts/run.py" --spec "$W/spec.json" --case "$I/case.json" --out "$O/viz"
python -B "$S/scripts/case.py" finish --case "$I/case.json" --bind "$W/bind.json" --out "$O"
python -B "$S/scripts/case.py" check --case "$I/case.json" --out "$O"
~~~

上述步骤应用于自编代码和多数据源分析。若使用独立脚本生成图表与统计，可跳过 run.py，仍需所有真实文件、保留输入标识及独立的复跑入口。先保存自编代码再 finish。首次绑定会封存文件摘要。check 重新解析 binding.json，核对字段和文件是否发生变化。若仅有一张非分面的分组比较图，系统还能为同名组的 means、medians、intervals（可追加下划线与字典单位）、n_by_组字段 产生引用并校验，特殊舍入请保留全精度证据。变更摘要用于防误改，无法替代外部签名或语义审查。

## 读取与核对

在 spec.json 顶层写 input、dictionary、figures，可选 key（样本列）、missing（全局缺失码列表）、export。字段名保留原始大小写、空格和 Unicode，重复表头先显式改名并记映射。以 __sv 开头的列名留给脚本。

| 数据源 | 选项 |
|---|---|
| CSV、TSV、无表头文本 | sep 单个分隔字符，encoding 默认 utf-8-sig。仅无表头时给 header 列名数组。结构错误先定位源行 |
| XLS/XLSX/XLSM | 旧 XLS 需 xlrd，其他需 openpyxl。sheet 为名称或从 0 开始的索引，第一行为标题。核查公式缓存、合并单元格、隐藏行和精度 |
| JSON、JSONL | JSON 对象给 pointer，如 /materials/0/rows，指向记录数组。二维数组可给 header。JSONL 每行一条对象 |
| SQLite | sql 为带稳定 ORDER BY 的只读 SELECT，params 为参数数组。仅查看全表时可给 table。不要将用户文本直接拼成 SQL |

dictionary 按列名给 label、unit、missing 数组、range 闭区间、exclude_outside 布尔值、levels 字符串列表。例 {"mass":{"label":"Mass","unit":"g","range":[0,200],"missing":["ND"]}}。范围外默认保留并标记。仅在明确规则下排除。空白和真实空值按缺失处理，分类外侧空格会去除并记录。数字解析不擅自修复逗号、小于号、百分号或错单位。先处理这类转换并保存原值。每张图只排除该图不可用的记录。flag_iqr:true 标记整体 1.5 IQR 之外的数，不作删除依据。全行相同只记录并保留。

用 compare 对第二来源核对字符值多重集合。例如以下为假设字段的接口片段。

~~~json
{"input":"readings.csv","key":"run",
 "compare":{"input":"records.db","sql":"SELECT id AS run, setting, signal FROM samples ORDER BY id","columns":["run","setting","signal"]},
 "figures":[{"id":"spread","kind":"box","group":"setting","y":"signal"}]}
~~~

精确比较会区分 1 和 1.0、空字符串与 NULL。差异时检查类型、缺失编码、精度与来源，必要时用按键 join、显式数值容差和双向差集补查。核对原始版本，记录取舍。不得用均值相同替代逐行核对。

expected_rows、sha256 可锁定行数与文件字节。无表头须给 header（按物理顺序列名数组）或 has_header 为 false。数值首行占比高时仅推测无表头，需复核后显式指定。dictionary 的 role 可标为 id、nominal、measure 或 continuous。不要把类别码放入相关矩阵。数据库查询可独立调用。此时查询计划为数组，例中表和列须换成本案真实名称。

~~~json
[{"id":"counts","sql":"SELECT setting, COUNT(*) AS n, COUNT(signal) AS observed FROM samples GROUP BY setting ORDER BY setting"},
 {"id":"threshold","sql":"SELECT id, signal FROM samples WHERE signal > ? ORDER BY signal DESC, id","params":[5]}]
~~~

~~~bash
python "$S/scripts/queries.py" --db /input/records.db --plan plan.json --out "$O/sql"
~~~

保存每条 CSV、queries.json、数据库与结果哈希，最多 100 行的查询还写 records。EMPTY 和 FAILED 需审阅，检查空查询与 NULL 聚合值、文本转数值、连接膨胀、分组缺值、COUNT(*) 与 COUNT(col) 差异。保留原始失败及修正记录。查询不代替图表分析。若先写了 sql 目录，将 run.py 输出放在 O/viz。

## 每幅图的 figures 条目

公共项为 id（字母数字、下划线、短横线）、kind、title、note、rationale、group、order（完整字符串顺序）、facet、facet_order、ncols。xlabel 和 ylabel 覆盖整个轴名，包含单位。自定义 xunit、yunit 或 dictionary 单位。palette 为十六进制颜色列表。按真实问题写 rationale，说明候选图、取舍和被拒方案。note 补充来源、样本定义、预处理、区间假设和局限。

| 目标 | kind 与参数 | 行为 |
|---|---|---|
| 连续分布 | hist，y，bins 可为正整数或边界列表 | 各组共享边界，纵轴为计数 |
| 分组分布 | box，y，group，可选 pair 指配对 ID 列 | 原始点加四分位与 1.5 IQR 须。配对连线要求每条件每 ID 唯一 |
| 均值与误差 | mean 或 bar，y，group，error 为 none、sd、sem、ci95 | 默认无区间。bar 核对零基线。n 小于 2 不画误差线 |
| 宽表 | box 或 mean，wide 给同量纲多列，measure、yunit 给共享含义 | 列名作组别。原宽表先统一单位和各列特殊缺失规则。配对宽表可指定 pair |
| 关系 | scatter，x、y、可选 group | 同时提供各组描述性相关。method 取 pearson 或 spearman。常量无定义 |
| 时间或有序趋势 | line，x、y，可选 date 如 %Y-%m-%d | 数值间距或 UTC 日历间距。重复 x 必须拆轨迹或给 aggregate 为 mean。区间用 error，或 low、high 指定列并提供 interval_label |
| 数值矩阵 | heatmap，row 为行类目列、x 为列类目列、y 为值 | 每格唯一，limits 可指定共同色域，缺格灰色。row_order 和 order 调整顺序，colorlabel 含单位 |
| 相关矩阵 | correlation，columns 为字段数组，method 同上 | 完整案例，固定 [-1,1]。有缺失且需要逐对计算时另写脚本并同时给每对 n |

kind 省略时优先由 columns、row、date 或 goal=trend、x、error、group 或 wide 依次选型，最后为 hist。显式指定最可靠。矩阵可用 cmap 和 annotate。log_x、log_y 仅适用具有相应连续正值的坐标。曲线有缺失时检查是否必须断开。多条趋势线请按实验单位或条件分组。分面时留意各面的组别是否完整。

比较检验只在案例需要且前提可解释时开启。test 可为 welch、paired、mannwhitney，必须给 assumptions 说明抽样单位及适用性。paired 需 box 与 pair。comparisons 可为 [["A","B"]]，默认所有两两比较。双侧，Holm 校正在各面板的计划比较族内，show_p:true 可显示不超过三条。跨面板校正、其他检验或重复测量模型另行执行。推断前先复核独立性、样本量和分布。

export 可在顶层或单图覆盖。width_mm、height_mm、dpi、min_pt、font（实际安装字体族）、formats（png、pdf、svg、tiff 的非空数组）。默认 600 dpi、8 pt、PNG + PDF + SVG，宽度自动 100 或 180 mm，单栏请按要求显式设 85 等。图形大小受像素总量保护。多面板支持同类分面，复杂拼版用自编代码。

## 证据与交付

- source.json 存源文件哈希、列名、查询与定位规则。snapshot.csv 是读取后的表快照，不替代原文件字节。cleaned.csv 中 __svrow 是从 1 开始的数据记录序号，不等于带换行 CSV 的物理行号。__svfield 追溯宽表来源。changes.csv 按记录留痕。按原数据权限保留快照，禁止对外泄露受限材料。
- 各图 statistics.json 按 A、B 等面板存分组数值、区间、轴和检验。mapping.json 把元素关联到 snapshot 记录，散点按绘制次序对应。矩阵另用行列标签和 cleaned.csv 逐格定位。audit.json 存预期、实际、差值摘要、字体与尺寸检查。analysis.json 给阶段状态和文件 SHA-256。PASS 只覆盖已执行的检查。WARN 需解释，PARTIAL 有部分图失败，FAIL 执行或校验失败，BLOCKED 缺依赖、文件或字段。命令返回 2 时阅读错误并保留可用材料。
- 绑定取值见 [bind.json](../examples/bind.json)。{"$from":"viz/f/statistics.json#/A/groups/G/mean"} 是相对于输出根的 JSON Pointer，路径段中的 / 和 ~ 分别用 ~1、~0。{"$from":"f/caption.md"} 读取全文。{"$path":"f/figure.png"} 核对非空文件并返回相对路径。普通值可写本案事实、解释和证据。不要把需要数值、表格或对象的字段只填成文件路径。
- 若输出合约是描述性文本或带元数据的包装对象，按原文整理完整顶层字段名数组 keys.json，给 finish、check 加 --keys keys.json。实际嵌套结构、单位、枚举、题目额外文件和科学结论始终人工逐项核对。标准 properties 形式可额外检查 JSON Schema。check 不会改写 result.json。另存 binding 与自编代码，使结论可复核。
