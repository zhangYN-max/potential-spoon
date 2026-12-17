# 局部编辑和新图排版

在 `fact_sheet.json` 的每个图条目写清图上应有什么。在 `reuse_spec.json` 的 `panels` 下按图 ID 记录获准的操作。下例仅为一图的编辑片段。把原来两处同词中的一处改为指定术语，同时保留仪器本体。

```json
{
  "id":"B", "source":"series/b.svg", "size":[800,480],
  "objects":[{"id":"meter","target":"b7","class":"meter","state":"off","box":[90,60,180,144],"preserve":true}],
  "counts":{"meter@off":1},
  "labels":[{"id":"caption","target":"t7","role":"label","old":"Meter","text":"Flow meter","box":[104,212,152,36]}],
  "edges":[], "svg":"b.svg", "png":"b.png"
}
```

- `target` 是原 SVG 元素 ID，省略时用事实 ID。无 ID 时从 scan 的 inventory 复制临时 ID，如 `v5-text-12`。它按源文档顺序生成，换底稿要重新核对。选择可见实例，避开 defs、背景、包含文字或连线的整组。替换图标前检查是否另有 use 引用同一个节点。需要局部改动时先在工作副本隔离共享定义。
- 所有 `box` 使用成图像素 `[左,上,宽,高]`。对象填含指定留白的完整槽位，标签填含真实字形与余量的复核区。嵌入时反算祖先、目标的平移和缩放，含数值型嵌套视口和 viewBox。旋转、斜切时在对象上补 `local_box`，给出目标 transform 生效前的槽位。嵌入保留素材自身比例规则，仍须查看渲染后的墨迹范围。原图无 viewBox 时按原像素单位编辑。
- `preserve:true` 只锁定图标替换。文字独立绑定到完整 text。先按角色、阶段和状态确定最终全文，`old` 可断言原文，含各段文字及尾部空白。改词会尽量保留匹配字符所在的 tspan。字形必须在成图核对，尤其是定位分段、多行、上下标和复杂公式。全新标签用 `at:[x,y]` 指定基线，`anchor` 默认 middle，也可用 start、end。既有标签保留原坐标。
- 原连线保留路径、方向、箭头。新连线用 `{"id":"e","from":"a","to":"b","points":[[80,90],[210,90]]}`，坐标为绝对像素，末端为箭尖，无自动寻路。既有线只在两端原始元数据相符或人工核准后写入 data-from、data-to。仍需核对实际起止方向和箭尖位置。

## 每图可选操作

```json
{"panels":{"B":{"keep_style":["caption"],"paint":{"rim":{"stroke":"#32485c"}}}}}
```

| 字段 | 使用条件及作用 |
|---|---|
| `paint` | 按原 SVG ID 精确指定 fill、stroke、stroke-width、marker-start、marker-end 等。值用原局部单位，标记引用用 `url(#原ID)`，撤掉标记用 `none`。先应用，后续替换与统一样式可覆盖它。不要改共用定义或会影响受保护子项的父级。 |
| `keep_style` | 事实 ID 列表。跳过相应标签、既有连线的样式统一，仍按事实改字。 |
| `style_edges` | 默认关闭。开启后统一已列连线的颜色和粗细，复制直接绑定的简单箭头定义单独改色。渐变、异色双头、组合路径或继承的箭头须单独处理。 |
| `verify_edges` | 已核对几何方向的既有连线事实 ID 列表，适用于原端点标记不齐全时。 |
| `resolve` | 仅在权威证据支持纠正旧元数据时填，如 `{"meter":{"data-state":"idle"}}`。值必须是冲突的原值。记录判定依据，检查图形本身与新状态一致。data-role 和 data-stage 默认按 class 比较，原角色或阶段另有名称则在对象上明确填 role、stage。 |
| `add` | 在既有底稿上新增的对象事实 ID 列表。新空图无需填写。新增标签有 at、新连线有 points 时直接创建。 |
| `clear` | 如 `[{"box":[50,30,90,24],"fill":"#fff"}]`。仅用于获准覆盖的纯色底区。旧底图仍在，避免覆盖结构、连线、需删除的旧 SVG 文字或保护区。 |
| `embed`、`mirror` | 分别为原字节内嵌的矢量、获准水平翻转的图标事实 ID 列表。默认把 SVG 展开为可编辑子树并隔离 ID，位图原字节内嵌。需逐字节保留 SVG 或避免继承父级样式时用 embed。 |

## 接口和核查边界

`draw(fig, ops, style, assets, base)` 由 series.py 调用，返回 UTF-8 SVG 字节。base 为现有 SVG 字节或 None。assets 以 `class@state` 索引，内容为 data 原始字节、mime 和 sha256。新增图层依次为覆盖区、连线、对象和文字。style 的 font、sizes（按标签角色给出最终像素字号）、text 统一普通文字及 tspan。带 baseline-shift 或 dy 的分段保留原字号，须核实是否确为上下标。arrow、stroke 用于新箭头或显式统一的连线。background 用于空图。palette 只表达约定，不自动替换全图颜色。

`parse(raw, flatten=False, auto=False)` 读取静态 UTF-8 SVG，支持内部引用及内嵌 PNG、JPEG、静态 SVG，拒绝外链、脚本和 DTD。编辑时展开简单元素、类、ID 和组合选择器及内联样式。复杂 CSS、外部字体、百分比视口、路径文字、旋转文字字号和非均匀缩放的线宽，先在工作副本明确展开，逐项对照原渲染。成图 data-v5-id 表示事实绑定，data-v5-key 表示类和状态，data-v5-sha 记录替换素材的原字节摘要。这些属性不能证明实际可见、放置正确或文字未被裁切。
