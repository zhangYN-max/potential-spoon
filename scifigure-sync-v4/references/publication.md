# 技术图解与刊宽校样

## 先锁定科学含义

读取每个角色的科学功能、重复数量、实际形态、观察方向和状态。相同设备从开盖到合盖，机身、脚座与面板应保留。空管和有液管用同一管形，不能把反光画成第二条液面。滤片和管路滤芯须靠原稿判定。优先保留原始术语，外观无法唯一辨认时保留独立可编辑的准确标签。不得自行添加回路、标尺、测量值或假想结构。

- 需要分开同类对象时，为各自 slots 指定唯一 stage，如 `"pump.open"`、`"pump.closed"`，variant 分别填 open、closed。图中须保留的原 data-stage 写入 semantic。若必须跨状态用同一基础符号，先确认状态由别的保留层表达，再将该 stage 加入计划 shared_variants 数组。
- 只有指定标准图、素材表或明确首例才具有优先权。其余情况在 art-direction.json 中检查候选的实际几何和来源。遮字辨形、按目标栏宽缩印，与其余器件比较。不要按图形数量、排序或大图细节单独选取。
- 未授权改形者保留原路径。若要求保留整个区域，写入 options.locked 并关闭替换，连父组、标记定义和共享资源也要比对。允许改色与线宽但不准改结构时使用 preserve 加 restyle_art。

## 样式应用

用原始 style.json 作为依据，保留所有硬规则。常见的 font_family、font_sizes、stroke_width、corner_radius、arrow_stroke_width、palette 及嵌套 typography、geometry 可自动解析。字号键名按角色匹配，标题、标签、注记分别为 title、label、note。无 data-role 时在 options.roles 逐个指定 ID。矩形容器指定 node、panel 或 frame，避免误改器件轮廓或坐标轴。若实际语义不同，自行明确适配，不可只照字段名生搬。以下为图级 options 示例，ID、色值和宽度必须来自当前案例。

```json
{
  "width_mm":89,
  "roles":{"header":"title","sample_name":"label","housing":"node"},
  "restyle_art":["unit_1"],
  "art_colors":{"#546a7c":"ink","#12728d":"accent","#eef8fa":"tint"},
  "locked":["measurement"],
  "strict_style":true
}
```

- art_colors 是原稿色值到语义的表，只改 restyle_art 列出的对象。按原件颜色与结构定名。不确定的颜色保留并询证。line_ink 为 true 时将未绑定的该区结构线统一成 ink，仅当这些线无分类含义时使用。指定原样素材绝不能加入 restyle_art。不要用整个文件的颜色替换来覆盖科学分组。按组件改变外观后，新图继续复用原母版和相同的改色规则。
- 普通数值为根 viewBox 单位。print.font_pt 各角色和 print.stroke_pt、print.arrow_pt 为目标 pt，有真实 width_mm 时优先。换算为 pt 数 × viewBox 宽 × 25.4 ÷ (72 × 栏宽毫米)。非等比缩放、文字沿路径、固定笔宽和自定义单位需手工核对。未知键列于 style-audit.json。用 roles、attrs、art_colors 等落实映射，并用 options.style_decisions 记录具体字段与处理理由。strict_style 会在 verify 阶段对已计算属性的不符报错。未知键和绘制效果仍需逐项手核。
- 核查实际字形、字体回退、有效线宽、可见颜色与箭头端点。保护上下标和所有单位。若允许重排，优先用已有空白或合理换行，不能用压扁或删限定语掩盖溢出。

## 无卡通化的授权绘制

先给图像模型结构参考和画法参考。稿件已有的精确几何由原矢量保留。外形允许重绘时优先采用经核实的无字组件；若需要原生矢量，可按真实结构重建。可用 technical.py 中非强制的技术线描原型，或自行建立新的组件。禁止根据名称自动套图。示例仅在原稿确认开盖和可见转轴、没有已指定素材且允许重新绘制时有效。

```json
{
  "studies":{
    "spin.open":{
      "approved":true,
      "basis":"原稿 B 左侧，确认开盖、可见转轴和前面板，任务允许重绘",
      "kind":"centrifuge",
      "features":{"open":true,"wells12":false},
      "strict_palette":true,
      "print_detail":true
    }
  }
}
```

以 stage 为键，绑定同一组授权实例。结果是工作区可编辑 SVG，写入交付映射。可选外形为 sample_tube、incubator、plate_reader、microscope、centrifuge、detector、pump、filter。详细开关见 [technical.py](../scripts/technical.py) 的 FEATURES。逐项核实实际轮廓、功能结构和状态。plate_pattern 只能使用资料明确可见的行列数，不能根据设备种类臆测孔数。原件缺失或形式不符时弃用上述原型。可提供 ink、accent、paper、tint 和 width，也可取自样式。strict_palette 限制中间色，print_detail 简化次级线，uniform_stroke 则统一每条线。需要按刊宽换算线宽时同时在图级 restyle_art 指定该实例。

## 校样先于交付

无指定标准时，可按 [Nature 插图规范](https://research-figure-guide.nature.com/figures/preparing-figures-our-specifications/)和[版面指南](https://research-figure-guide.nature.com/figures/building-and-exporting-figure-panels/)试排，单栏 89 mm、双栏 183 mm、普通标注 5–7 pt、分图字母 8 pt 粗体。无指定字体时选清晰的无衬线字体。印刷前复核真实字号与线宽。灰阶打样要能分辨不同状态，必要时在授权范围外保留原稿并说明限制。不可违反案例配置来满足期刊示例。print_proof 以现有预览按每毫米 8 像素出校样，标尺可供 100% 打印核对。局部背景、转曲字、复杂引用和色觉差异必须另查。仅凭屏幕不能称为实际试印。实际投稿还须核对目标期刊的生成式图像政策。
