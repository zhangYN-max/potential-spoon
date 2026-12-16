# 独立验收依据

先按任务书和原稿逐一登记，再做编辑。验收表属于工作区。表中预期值从原件、术语表与明确指令独立抄录，不能从绘图计划或最终 SVG 自动抄回。参考[可执行双图核对表](../example/facts.json)。下例只演示接口，所有键值按实际材料调整。

```json
{
  "assets":{"optic":{"file":"inputs/lens.svg"}},
  "stage_map":{"capture":"optic"},
  "terms":{"file":"inputs/terms.csv","from":"variant","to":"preferred"},
  "roles":{"label":{"font-family":"Arial","font-size":20,"fill":"#173451"}},
  "figures":{"fig/A.svg":{
    "source":"inputs/A.svg",
    "nodes":{
      "n1":{"id":"stage1","stage":"capture","icon_id":"glyph1","label_id":"label1","label":"Lens"},
      "n2":{"id":"stage2","label_id":"label2","label":"Screen"}
    },
    "edges":[["n1","n2","end"]],
    "order":[["LR","n1","n2"]],
    "attributes":{"arrow1":{"stroke-width":3}}
  }}
}
```

运行 `python "$B/audit.py" "$W/facts.json" --inputs /input --out "$O"`。素材与原稿路径相对 --inputs，图名相对 --out。混合自生成素材时可在工作区建立只含原件副本、冻结组件和术语表的共同输入根。检查下列约定。

- `nodes` 以实例为键，同一素材多次出现须分列。能标记时为每个节点加 `data-node`，值为实例键，节点上加 `data-stage`。对应独立 text 加 `data-label-for`，值为相同实例键。可用 id、label_id 直接选原 XML id（保留原 ID）。双重标识应一致。没有一一对应文字时省略 label，改用整图文字清单核对。未标记额外图形须目视检查。
- 指定原样素材时用 `stage_map` 或逐实例 asset，放在标有 `data-asset` 的图标组。默认节点本身是图标组，也可用 icon_id 指向独立图标组的 XML id。脚本比较内部 SVG 结构（允许定位和 ID 前缀变化）或实际嵌入的 PNG/JPEG 字节。源件可另写 sha256。重绘被明确允许时以获准版本作基准，记录原始来源、允许修改项和关系。仅有同形路径或外部 use 时手工比对原件，不要伪造哈希。
- `edges` 按实例列出全部连接，单个组或线段加 `data-from` 和 `data-to`。最后一项为 end、start、both 或 none，表示末端、起端、双端或无箭头。工具可核对本地 marker 声明和常用末端三角形（polygon、闭合绝对 M/L 路径），不解析任意箭头。非末端自定义形状另行对照。`order` 允许多个 LR/RL/TB/BT 局部链，适合分支及换行。geometry.py 计算常见平移、旋转、缩放及矩阵变换，检查简单轴线首尾与末端箭头。复杂曲线、marker 实际形状、图层是否遮挡仍需目视检查。
- 若要求位置不变，按图填 size=[宽,高]，按节点填 center=[全局中心横坐标,纵坐标] 和 box=[局部左,上,宽,高]。中心取简单图形框并应用父级变换，不是可见像素重心。可通过 icon_id 指定确切图标组。按图用 `"text_by_id":{"wave":"λ = 532 nm"}` 绑定独立参数，必要时用 attributes 核查原坐标，防止标签整行互换。
- 术语表中同一原词可按阶段分别规范化。给 terms 增加 scope 指定列名（如 stage），通过原稿祖先 data-stage、核对表内的 label_id 与 stage 或图级 `"scope_by_id":{"wave":"annotation"}` 确定作用域。若适用范围不清先按原件核实，禁止凭顺序消歧。
- 有 source 时，默认比较 viewBox 及非定义区 text 全集，含嵌入文字。允许画幅变化时设置 keep_viewBox 为 false。terms 指定 CSV 实际列名，可通过 where 字典限定适用行，整段精确匹配一次。内含公式、短语内局部词或允许新增删减标签时，逐字核实后为该图给出 `texts` 字符串数组，含重复项。该数组优先于自动术语替换。文字全集一致仍须按 label 分别核对归属。
- `roles` 作用于标有 `data-role` 的元素及文字内 tspan。`attributes` 可直接按 XML id 逐个检查。只比较显式声明的属性、简单继承和行内值，外部样式、复杂选择器和可用字体以渲染为准。相同画法还要比较实际色块、线宽、可见轮廓和透明留白。保护素材例外单独登记。
- 若原稿没有现成 ID，可用 native.py 按原稿编号添加语义属性。要求保留原始结构且不允许扩充属性时，用现有 id 和原图对照完成可做项。绝不为让检查通过而修改预期事实。
