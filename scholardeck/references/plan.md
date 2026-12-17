# 计划接口与验收记录

计划为 UTF-8 JSON。相对路径以计划所在目录为准。先参考完整的 [虚构示例](../examples/plan.json) 和 [结构定义](../schemas/plan.schema.json)。

|字段|填写方法|
|---|---|
|case_id、case_file|按原类型复制 ID。平台保留原 case.json 路径以核对结果约定。|
|template、starter|目标 PPTX/POTX 路径，按需附原稿 PPTX。纯 edit 二者指向同一原稿。|
|sources、source_review|对象。短 ID 映射到实际文件路径，另用相同 ID 记录实际阅读范围与矛盾。例 `{"P":"/input/paper.pdf"}`。|
|constraints|按题给出 audience、language、exact_slides 或 min_slides/max_slides、max_seconds/min_seconds、required_kinds。数值范围含边界。先依据计数口径决定是否含封面、附录。复杂约束另记 requirements。|
|summary、uncertainty、changes|有条件的结论、局限列表、从原稿或上次版本到本稿的变化列表。|
|requirements、review|前者为 [{requirement,pages,refs}]，pages 是交付页码的数组。后者记录每项主观取舍的 question、reference、refs、acceptable、uncertainty 和真实核验方式。|
|evidence|数组，每条 id、source（短 ID）、page（物理页，从 1 起）、locator、quote、可选 uncertainty。|
|slides|数组，严格按播放顺序。每页含 kind、title、refs、notes、seconds。另可填 claim、body（每条一段）、transition、uncertainty。引用是证据 ID 数组。|
|bindings、calculations|页内字段。bindings 用 `{"body.0":["P1"],"table.2":["P2"]}` 细化。数组下标从 0 起，表头为第 0 行。calculations 详见取证规则。|
|result_fields|原始输出约定的额外键及真实值。自动识别只作提示，逐项读约定，不能以 null 占位交付。case_id、status、output_contract、issues、files 由程序管理。|
|style|覆盖 [默认配置](../config/defaults.json) 中同名字段。字号与尺寸均为 pt，safe_area 是横纵位置与宽高占页面比例。|

**最小单页示意**（还需计划顶层的真实来源与证据）。不用在标题里重复写“结果”“结论”等标题标签。

```json
{"kind":"method","title":"同一组志愿者试用两种标记","body":["随机安排两种条件的试用顺序。"],"refs":["D"],"notes":"顺序随机化旨在减少先后次序对比较的影响。","seconds":25,"layout":1}
```

**图像**。figures 是对象数组，每个对象含 ref、caption、alt，以及下列一种来源。ref 指向图的原始语境。只有实际查看并核对原图与裁剪框后才可写 verified_visual 为 true。

- 独立文件用 path。PNG、JPEG 等直接等比适配。SVG 需要 CairoSVG，保留原图哈希，标记转换，不能保证所有特殊滤镜。
- PDF 用 path、page、crop。省略 path 与 page 时取 ref 所指文件和页。crop 为从左上角起算的 [x0,y0,x1,y1]，坐标除以整页宽高。用整图的最小包围框，保留刻度、单位、色条、图注语境。
- PPTX 图片用 path、slide（1 起）、id（原始数值形状 ID），取嵌入原图。原稿裁切另用 crop 说明。

**输出**。见 [result 结构](../schemas/result.schema.json)。result.json 的 slides、files、sources、changes、metrics、uncertainty 对应逐页结果、路径、来源哈希、修改、实测和边界。shape_spec.json 为测量记录，template_report.json 读回继承链，evidence_map.json 保留证据行、绑定和重算。render_report.json 含引擎、版本、实际导出及 PDF 复检记录。quality_report.json 汇总问题，repair_log.jsonl 记二次排版，run_log.jsonl 记时间，manifest.json 留存输入、代码和产物哈希。需要定制结果时尽量在 result_fields 填入再重新运行。若要求封闭的 JSON Schema 或特殊状态枚举，按原题投影最终结果，保留原运行记录为独立审计附件，重算变更文件哈希并记原因。禁止用改状态绕过失败。
