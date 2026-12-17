# 最小工作表

两份工作表放在工作目录，交付格式由案例规定。文件路径默认相对输入根。`work:` 前缀仅用于工作目录。JSON 不含注释、重复键或绝对路径。无固定 case_id 或图数。逐图配置、原始位置和末次校验请看[交付与续作](delivery.md)。

## fact_sheet.json

下例假设一幅已有图和一幅新增图。依据独立的任务材料写预期，保留来源路径。每个 ID 在所属图内唯一，坐标均为最终像素。素材写几次取决于实例数量。源图可无 data-stage。

~~~json
{
  "case_id":"example",
  "evidence":["task.md","inputs/series/assets_map.json"],
  "figures":[
    {"id":"A","size":[400,220],"source":"inputs/series/series_a.svg","direction":"right",
     "svg":"a.svg","png":"a.png",
     "objects":[{"id":"left","target":"g7","class":"cell","state":"empty","box":[40,40,100,100],"asset":"inputs/series/cell.svg"}],
     "counts":{"cell@empty":1,"cell@full":0},
     "labels":[{"id":"l","target":"lab","role":"label","old":"Sample","text":"Empty cell","box":[15,151,150,34]}]},
    {"id":"B","size":[400,220],"svg":"b.svg","png":"b.png",
     "objects":[{"id":"r","class":"cell","state":"empty","box":[250,40,100,100]}],
     "counts":{"cell@empty":1},
     "labels":[{"id":"r_caption","role":"label","text":"Empty cell","at":[300,174],"box":[225,151,150,34]}]}
  ],
  "required":{"data.figures":"array","style":"path","asset_mapping":"path"},
  "delivery":{
    "mapping":"map.json","style":"style.json",
    "result":{"case_id":"example","data":{"figures":["a.svg","b.svg"]},"asset_mapping":"map.json","style":"style.json"}
  }
}
~~~

- `delivery.result` 按 output_contract 逐字段填写，保留原 case_id 类型、嵌套结构和路径。脚本自动补缺失的顶层 case_id，冲突时中止。`delivery.mapping` 是自包含配置。允许合并时省略 style 或给它同一路径。案例另需文件可用 `extras`，如 `{"notes.md":"work:notes.md"}`。不能用自检报告替代所需文件。
- `required` 补记任务文字中的必需字段，采用点路径，如 `outputs.0.svg`。核对 file/path、array、string、number、integer、object、boolean、null。仅指向输入来源等非交付引用的字段可列于 `nonpaths`。自动检查原契约的 required_fields、required_files、required_paths 及支持的 JSON Schema。未解析部分逐项人工比对，不能宣称完全通过。
- `objects` 与 `counts` 必填。按真实映射把显式零次、各阶段和每图次数写出，禁止由输出统计后填回。没有对象时可用 [] 和 {}。只有源文件不同、状态也不同且证据明确时才引入新键。同类不同用途可分别命名，另写 role、stage 来对应原标识。`asset` 是要求使用的真实原件路径。保留原图形用 preserve，不与 asset 同用。`edges` 示例 `[{"id":"e1","from":"L","to":"R","points":[[125,90],[260,90]]}]`。
- `references` 为原始参考图路径数组。`protect` 是图内需逐像素相同的矩形列表。`forbid` 只放该图所有位置都禁用的完整字符串。角色限定术语只检查对应标签。每个标签应有原文或准确的目标文字。尺寸硬界限从原始完整槽、指定素材的相对留白及任务要求确定，可写 `"limits":{"min_height_px":40}`。未规定统一尺寸时用跨图差异提醒，避免人为发明规范。
- `require_generated:true` 表示任务要求生成物进入成图，不能仅记录调用。如果仅要求进行对照或所有像素锁定，应按实际约束区分。
- 对能直接读到的数量、术语、指定路径等，在事实表顶层加 `bindings`，核对原始值与事实表，避免把抄错的次数画对。例 `"bindings":[{"file":"inputs/series/assets_map.json","source":"/items/0/count","fact":"/figures/0/counts/cell@empty"}]`。两个字段都是 JSON Pointer，数组从 0 开始。只连接等值字段。文字条件、合计或换算另列证据并复核。

## reuse_spec.json

纯栅格图若有确定的纯色空白区，可在对应事实图上写 `"clean":[{"box":[0,0,12,12],"color":"#ffffff","tolerance":0}]`，检查该区域 RGBA 最大通道偏差。容差是 0 至 255 的整数，依题意或压缩情况取值。只给确实要求纯色的区域加硬限制。协议中 `exclusive` 只列外观须有区别的互斥状态。脚本拒绝它们共用相同字节的母版。外观能否正确传达状态仍须读图。

~~~json
{
  "style":{"font":"Arial","sizes":{"label":18},"text":"#162C42","background":"#ffffff","stroke":2,"arrow":"#226A79","palette":["#162C42","#226A79"]},
  "protocol":{"prompt":"以已确认的参考和同状态原件为准。仅生成获准的新组件，不增加文字、孔位或连线。","exclusive":{"cell":["empty","full"]},"terms":[{"class":"cell","state":"empty","old":"Sample","new":"Empty cell"}],"anchor":"cell@empty"},
  "assets":{"cell@empty":{"file":"inputs/series/cell.svg"}},
  "panels":{"A":{"style_edges":true},"B":{}},
  "generation":[]
}
~~~

- `class@state` 必须精确相符，状态不可省略。无状态变化可统一用 `default`。同类同状态只登记一件获准母版，不按文字相似度回退。协议记录参考、术语、方向与互斥状态。`style.thresholds` 放经确认的检查阈值。若只要求更新部分属性，省略其余未指定的样式键。
- 从某个 SVG 提取已核准的小组，可用 `{"file":"a.svg","symbol":"g7","viewBox":[0,0,120,100]}`。仅对已验证独立的组使用，viewBox 是组父坐标系的完整框。先检查继承样式、定义和裁剪，复杂依赖准备为独立组件。源稿无 ID 时取扫描器分配的 ID。
- `panels` 仅填特殊操作，按[绘制说明](draw.md)选择。`generation` 示例空列表仅展示结构，正式执行按[实际生成情况](generation.md)记录。本轮只交指定路径。不能把示例字段、数据和配色当作任务要求。
