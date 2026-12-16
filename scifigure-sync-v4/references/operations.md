# 一份计划，重复执行

在分开的输入、工作、输出目录使用同一组参数。每次 inspect 写工作区 plan.json、inventory 及 contract.json。增量模式在每条命令中使用相同的 --previous、--prior-map 与 --replace。修改计划后直接 build，然后 verify。重新 inspect 会拒绝覆盖计划，除非明确使用 --force。工作区里旧配置与日志要和新任务分开。

## 输入与素材

优先核对输入给出的对象完整框。自动探测的外接框可能只包围墨迹，不能代替工艺留白或原有画布。`box` 用目标元素施加自身变换前的局部坐标，`screen_box` 记录根坐标下的位置。若案例给的是根坐标框，将祖先与目标自身的变换合成后再逆算。例如总变换为 `translate(30,20) scale(.9)`，根框 `[30,20,108,90]` 对应局部框 `[0,0,120,100]`。有旋转或斜切时，轴对齐包围框无法唯一确定局部框，需回查原图几何。

- 输入可含子目录。`--sources 目录/a.svg 目录/b.svg` 明确给出有序主图，均相对输入根。没有自动排除的素材与风格参照不可当作主图。`--case PATH` 可指定原始 case.json。只读原件，外部引用先在工作副本中转换为独立静态图。
- `plan.assets` 按阶段映射至输入相对路径，工作区使用 `work:相对路径`。检查大小写、缩写和同义词。`use:true` 绑定同一 stage。指定资产和上轮确认的母版优先，若二者冲突需确认替换范围。其余重复对象需明确选择 masters；仅当规定按首次出现确定时才设 master_policy 为 first_approved。切勿把不同状态折成一个阶段。
- `masters` 可写 `{"focus":["series_b","optics"]}`，由图 ID 和目标 ID 指明要提取的原件。工作区核对曲线、剪裁、组内多图形、阴影及画布留白。对无法可靠提取的图标提供独立授权组件。未获准修改的槽位设 `use:false`，图层同时加入 options.locked。
- `figures` 中每项确认 id、source、sha256 与 svg/png 交付路径。无须 PNG 时设 png 为 null。原始摘要由 inspect 自动填入。按需加 direction 与 connections 数组，记录每条有向边的来源、终点和角色。`order` 可指定最终图 ID 全序。每个 slots 元素含 `target` 图标 ID、`stage`、`label` 文字 ID、`box` 本地坐标 [x,y,w,h]、`use`。目标应只含图标。不要误选包着文字的祖先组。无 ID 时沿用自动分配的 ID。screen_box 描述初始变换后位置。相邻线连接、父组和图例含义需看实际原稿。
- `terms` 项为 {"stage":"*","old":"旧表述","new":"新表述"}。限定阶段时填准确阶段。跨 tspan 的同义替换要保留上下标、原单位、字母大小写及首尾空白。禁止循环替换。使用 `options.translations` 指定经核准的单个 text 的完整目标文案。

## 允许变化的属性

`style` 保留原始键，支持 font、text_fill、text_size_px、text_weight、arrow_fill、shaft_width、background、icon_box_px 及常见嵌套别名。`style.roles` 可按 label、annotation、shaft、tip、icon 等视觉角色设置属性，stage_colors 只用于可重新着色的主体。逐项对照未识别的样式值并补 local options。不同实例的特殊状态记入交付配置，切勿把整套图重新套成同一种颜色。

```json
{
  "locked":["scale-bar"],
  "roles":{"panel-title":"annotation","edge-tip":"tip"},
  "attrs":{"heading":{"font-size":24},"label-long":{"x":78,"y":90}},
  "colors":{"#551144":"#007E81"},
  "translations":{"caption":"Approved caption"},
  "normalize_size":false,
  "add_background":true
}
```

以上为每图 options 可选字段。只对存在的真实 ID 指定。只有任务允许改变图标框才能设置 normalize_size，考虑父级缩放。颜色映射作用于整个可改区域，科学色和指定素材需隔离。复杂 CSS、文本沿路径、无明确框的贝塞尔图标、嵌套视口、外链和特殊箭头要逐图确认，必要时用可靠矢量工具对工作副本预处理。

## 只修确实越界的标签

仅在任务允许移位时，给 options 增加 `"fit_labels":{"caption":{"rect":[12,20,602,84],"axis":"x","max_px":36}}`。rect 为原尺寸 PNG 上允许文字墨迹出现的 [左,上,右,下]，选一个不含相邻标注或图标的矩形。axis 可用 x、y 或 xy。引擎在扩展画布测墨迹，用父级逆变换平移整个 text，再复测。原本合规的标签、字号与子段不动。超出授权移动量、框比文字短、不可测或与邻居相撞时需复核。可按明确许可变更换行或个别标签的字号，不能为通过边界检查缩放全图。

## 交付与继续使用

- `figures[i].png_scale` 默认为 1，可选 2 等倍数，重新渲染矢量并按指定尺寸核对预览。保留原 SVG 画布，不放大已有位图。另需导出独立矢量素材时，令 `copy_assets` 为阶段键到相对 .svg 文件路径的映射，例如 `{"focus":"icons/objective.svg"}`。只交付案例规定的文件。

- 计划 `mapping`、`style_file` 是两个最终相对路径。`result` 是结果对象模板，可嵌套。`$case_id`、`$figures`、`$mapping`、`$style`、`$svgs`、`$pngs` 用完整值替换。单个图用 `$svg:图ID`、`$png:图ID`、`$id:图ID`。默认 figures 含 id/svg/png；若结构不同，直接写本例要求的对象、数组或实际值。不能假定必有默认字段。需要其它交付格式时，先在隔离目录生成，另做契约转换并重新验证真实交付目录。
- 下一轮输入只需新增或替换原稿、任务、case.json 与新增素材。`--previous 正式交付目录` 读取上轮 mapping.json，非默认文件名加 `--prior-map 路径`。旧图不动。替换已有 ID 时加 `--replace 图ID`；源文件改名则在计划中把 id 调回待替换图 ID，确认交付文件名。修改共享资产要显式将阶段列入 replace_assets 并重交所有受影响的图。旧配置非本工具格式时先读明白其真实阶段、参数和素材，导入 plan，分清源文件与新原稿，核对每个实例。
- 需要从零画新图或重排时先按任务书在工作输入副本建立可编辑 SVG，原生 text、独立图标组、独立线条、必要时保留原始数据图层。可用 compose.py 处理已明确坐标的矢量计划。对照科学依据后再走公共入口。从工作文件提取矢量不得编造原始科学内容。栅格局部只按授权范围处理，并比对保护区域。
