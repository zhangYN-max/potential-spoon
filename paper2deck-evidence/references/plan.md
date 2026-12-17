# 从原件到页面计划

## 写计划前

先绘制一张简短的核对表，保存在工作区。每个必需问题占一行，列为任务原句、可回答的最小判断、支持位置、反证或未说明项、负责页、预计秒数。用它检查最终覆盖率。若几页都只重复摘要，试着从关键结果倒排。哪些前提不说，听众就会误读这个数？哪些细节只在答疑中有用？

|原件类型|优先安排的讲解顺序|最容易越界处|
|---|---|---|
|实验研究|研究缺口、干预或组别、测量、关键对照、例外、范围|组间差异冒充因果，隐藏负结果|
|方法与系统|痛点、核心变化、相同预算下的比较、消融、代价、采用条件|把不同数据集或硬件的数放进同一排名|
|理论或证明|反例或动机、假设与符号、命题、关键一步、失效边界|把数值演示写成证明，丢失量词|
|综述与多文献|选择范围、共同问题、可比证据与分歧、空白|把他人结论写成作者的新实验|
|限时改稿|必须保留项、错处定位、受众所需解释、证据修订、变化记录|重做原稿导致母版和已有批注丢失|

听众熟悉方法时用一页交代关键差异，留时间讨论证据。跨学科听众先定义对象、指标方向与读图顺序。用“谁、在哪些条件下、相较谁、发生了什么”检查标题，去掉空泛赞语。只有相关性时说“相关”，仅有点估计时说“观察到”，未报告检验不能写“显著”。必要时用疑问句或范围明确的描述。英文汇报保留方法原名、符号与图号，译名首次出现给出对照。除非要求，避免逐句双语堆叠。

## plan.json 字段

查看 [示例](../examples/plan.json)。UTF-8 JSON 路径以计划文件所在目录为基准，可使用绝对路径。脚本只读源文件。重复运行时使用相同内容的原始输入及软件版本。

|字段|值与约束|
|---|---|
|case_id，sources|原始标识，短来源 ID 到文件路径的字典。含补充材料、反例和必要的原稿。对于 case.json 内嵌材料，直接将其作为来源，用原文片段和 JSON 路径定位。|
|constraints|按任务设置 exact_slides 或 min_slides、max_slides，整数 max_seconds。可用 required_evidence 列出必须落实到具体字段的证据 ID。audience、language、必须保留内容等语义限制由 Agent 检查。字号和版式见 [layout](layout.md)。|
|template，starter|按任务提供的真实文件填写，未给则省略。|
|summary，changes，uncertainty|主结论与适用范围。修改记录列表须含原页、操作、原因、验证结果。未解决问题列表含位置、影响与可行补救，论文自身已说明的研究边界要讲到页面上。|
|result_fields|以原输出约定要求的准确字段名、类型、内容补充结果。可引用真实生成的相对路径。case_id、status、uncertainty 由系统保留。|
|evidence|记录列表，每条含唯一字符串 id、source、从 1 起的物理 page、locator、quote、kind。可加 condition、owner、variables、unit、denominator、derivation。|
|slides|按讲解顺序排列。每条含唯一字符串 id、role、title、points 字符串数组、evidence 引用数组、notes 字符串、seconds 正数。可选 transition 为字符串，uncertainty 为字符串数组。|

无页码文件以 1 为逻辑页，用章节和行号或表格行列定位。PDF 页码从文件封面算起，印刷页码另写入 locator。quote 用原语种短引文，保持原值、精度和单位。跨页拆为独立证据。图片内文字没有可检索文本时，先目视核对，写入 visual_check 字符串说明哪位核对者查看了哪个框和什么内容。该项记为人工或 Agent 视觉记录，无法确认时保留不确定性。包括致谢或题名在内的非研究页可绑定题头、作者信息或任务要求，勿虚构实验定位。

## 把引用落实到可复查的最小单元

同页两个实验共用一个数字最容易错配。多证据时在 slide.bindings 中明确分配，例如 `{"title":["A","B"],"points.0":["A"],"points.1":["B"],"table.1":["A"],"table.2":["B"],"notes":["A","B","L"]}`。键也可以是 caption、image、image2、flow.0、transition、source_line、chart.unit、chart.categories、chart.0 或 edits.形状名。下标从 0 起，表头也是一行。未指定则继承该页证据。字段继承多个来源文件或有已读文件未映射到任何字段时会有警告，核对实际用途后再决定是否修改。

若任务列明必讲证据，可在 constraints 中填 `"required_evidence":["A","B","L"]`。每项都要关联非空内容。单证据页、图片自带的证据、明确写在 bindings 中的字段、通过核算的操作数均计入。只在多证据页罗列 ID 或只写 source_line 不计入。缺项会阻止构建。查 evidence_map.json 中的 required_evidence，按 ID 查看页和字段，另查引文是否匹配、原结论是否讲清。覆盖记录不判断论证是否充分。

- 双图页同时写 image 和 image2，每项含 path、caption 和 evidence。引用编号分别按各自证据校验，脚本优先看 locator，避免把引文里顺带提到的另一张图当作当前图。组图须在 locator 中填足子图编号。流程页填 `"flow":["建立队列","分组测量","比较差异"]`，每个节点可单独绑定。流程为 2–6 个非空字符串，与图片、表、图表互斥。版式见 [layout](layout.md)。
- 整张主表保留单位、缺失值、分母和必要的脚注。裸数继承表头或图表 unit 中明确写出的单位，如 `ms` 或 `耗时 (ms)`。同一行或序列的值交换位置时，只有原文存在明确的同名标签紧接数值、且数值集合一致，脚本才会提示可能错位。原表按列拆开、图像转录、单位仅写在另一个表头、量纲转换、图表百分数显示格式、重复类别和复杂区间仍需逐格复核。source_line 只查图表和公式编号，页码、年份和 DOI 另查。

- 记录干预、对照、数据分割、样本量、误差定义、统计口径和作者归属。缺什么写“未报告”，不要用常见做法补齐。b 与 B、m 与 M、负号、区间端点、相对百分比和百分点要分别查。
- 图中曲线没有精确数值时描述趋势，不从像素反推精确值。有原始数据才能做原生图表。任务允许新计算时，明确标明推算，并在备注写明口径、原始值、精度和理由。证据中的 derivation 是说明文字，自动核算使用下文的页级 derivations。
- 引用冲突时并列给出来源、差异及可确认的交集。若结论依赖冲突，降为待确认。只把方法示意作为方法解释。同页有示意与数据时要写清两者各自作用。
- 编辑原页还要核对未改动的主张。把留存内容写到 points，来源用实际论文。将起始稿错处写入 changes，保留旧值、原材料和新值的关系。复查原备注、隐藏页和保留图表，不让旧误差留在讲稿中。

## 固定任务要求和关键数值的位置

在 constraints 中可用 required_sources 列出必用来源 ID，required_roles 列出必须出现的页角色，exact_seconds 指定讲解总秒数。顶层 source_review 按来源 ID 记录实际查看的范围及未覆盖原因。顶层 requirements 可写 `[{"need":"预排序耗时","slide":"s3","field":"table.1","evidence":["A"]}]`，检查指定页的对应字段是否有内容并关联所列证据。主张是否回答了任务仍需人工判断。

需要逐格锁定的数字，在对应页写 marks，例如 `[{"cell":[1,1],"value":"18 ms","fragment":"扫描 18 ms","evidence":"A"}]`。表格用 cell 指定行和列，图表用 series_point 指定系列和类别位置，均从 0 起。value 按实际计划填写，fragment 从该证据引文中连同指标、值和单位一起截取。审计核对位置、值、行或系列的来源绑定和原文片段。查 evidence_map.json 的 value_anchors 以及 validation.json 的 mark_count 和 verified_marks。未指定坐标时只有常规数量检查与标签错位提示。

## 核算从两条证据得到的数值

以下是虚构的页面字段片段。A 引文含“基线命中率 40%”，B 引文含“比较组命中率 50%”。先核对分母、指标方向、统计条件和样本可比性。数值上升不一定意味着效果改善。

```json
{
  "evidence":["A","B"],
  "points":["推算差值为 +10 个百分点","推算相对变化为 +25%"],
  "bindings":{"points.0":["A","B"],"points.1":["A","B"]},
  "derivations":[
    {"field":"points.0","op":"percentage_points",
     "baseline":{"evidence":"A","value":"40%"},
     "comparison":{"evidence":"B","value":"50%"},"result":"+10 个百分点"},
    {"field":"points.1","op":"relative_percent",
     "baseline":{"evidence":"A","value":"40%"},
     "comparison":{"evidence":"B","value":"50%"},"result":"+25%"}
  ]
}
```

|op|计算和单位|
|---|---|
|difference|比较值减基线值，保留共同单位。百分数相减用下一行。|
|percentage_points|两个百分数的数值相减，结果用“个百分点”、pp 或 percentage points。|
|relative_percent|差值除以正基线再乘 100，结果用 %。基线为零或负数时请重新选择比较方式。|

两个操作数必须分别取自目标字段所绑定的不同证据 ID，保留原引文中的符号、有效位和相同单位。用字符串写出数值和单位。核算使用 Decimal，按 result 的末位四舍五入，负值恰逢半数时远离零。result 含符号和精度，必须出现在指定字段。若在备注等别处重复推算值，给每个字段各写一条。未支持的推算应另附可复查过程，保留待核项。

检查 validation.json 的 derivation_count 和 verified_derivations。evidence_map.json 中 pages[].derivations 记录输入、公式、计算值、舍入值、单位及状态。invalid 阻止构建，unconfirmed_inputs 表示操作数引文未能自动确认（包括视觉转录），verified 仅说明引文和该字段的数值核算通过。仍需核对具体组别、对照条件和解读。

## 输出字段适配

probe 列出原始 output_contract。字典、字段数组和简单 JSON Schema 可以辅助检查顶层键。专有键请直接写入 result_fields，文件名与路径以原题为准。自由文本、嵌套规则、枚举、严禁扩展的 schema 要逐项复查。遇到不兼容的约定，保留内部 run_report.json，按约定另组装 result.json 并核验，禁止用空字段掩盖缺失。在最终目录重建文件摘要可用以下命令。

```sh
cd /app/output
python -c "import json,hashlib,pathlib as p; print(json.dumps({str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.Path('.').rglob('*')) if f.is_file() and f.name!='manifest.json'},indent=2))" > manifest.json
```
