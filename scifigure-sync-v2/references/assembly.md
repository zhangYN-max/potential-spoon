# 合成、复用与交付

## 选择实现方式

已有结构完整的 SVG 时优先改副本。解析 viewBox、各组 transform、样式继承、文字和引用，记录节点坐标与连接。只替换对应组，保持父级变换和绘制顺序。引用同一符号可用 defs/use，若需要逐节点编辑则复制独立组并给内部 ID 加实例前缀，重写其引用。用本地字体检查全部符号。**不要把原图缩成背景再在上面重复覆盖节点**。有旧图标时先清除旧实例或局部干净重建。

普通节点图可用下列脚本。若原稿为非规则复杂场景、必须保留的特殊滤镜、公式排版或含语义的渐变，请保留原结构，用可用编辑工具补足，避免强行套入此格式。脚本不负责调用模型或理解 case。

## 计划文件与可执行示例

看 [双图计划](../example/plan.json)。这是一对自备教学示意，仅用于理解接口，不用作测试案例的素材。`S` 指向技能根目录，Python 3.9+。可在独立工作目录运行以下示例。

```sh
python "$S/scripts/compose.py" "$S/example/plan.json" --out demo --png
```

实际使用时在工作区建 `assets/`，只复制选定的原件、获准的派生部件和模型组件，保留来源。在 `plan.json` 另写本例各字段。统一坐标为左上原点、右下为正，尺寸按画布单位，文本坐标是基线。

| 字段 | 意义和操作 |
|---|---|
| assets | 键为稳定素材 ID。file 为素材根目录下的相对路径。可记录 source、allowed、版本及生成过程。首次计算 sha256，给出哈希时强制核对 |
| stage_map | 语义阶段到素材 ID。允许多阶段共用同一文件。一个阶段多个对象可用不同子键，另存原阶段名和子对象关系 |
| style | font、background（可为 none）、label_offset。type 按角色记录 size/weight/color 和可选 font，lines 按角色记录 width/color/gap/head 和可选 dash 字符串。附加参数原样保留，需自行应用未被脚本读取的规则 |
| figures | 每项 id 是输出文件主名，size 为 [宽,高]。title 是辅助描述，屏幕可见标题写入 texts。可选 layers 是背景或保护片段的 asset 与 box 数组，先于连线和节点绘制，不计入节点 |
| nodes | 按实例给 id、stage、box=[左,上,宽,高]。等比居中放入。可选 label 默认在框下方，用 at=[x,y] 改位置。不需要自动文字就省略 label |
| edges | 每条给 from、to 两个实例 ID。可选 role（默认 main）、via（中间折点坐标对列表）、arrow（false 表无箭头）。自动与框留 gap。检查折点与其他节点/文字是否相交，复杂回路另作路径 |
| texts | 单行 text、role、at 和可选 anchor（start/middle/end，默认 middle），多行按基线分开。复杂上下标用原生 tspan 等补充并重新渲染 |
| expect | 先从原件记录阶段计数字典 counts。用 bindings 指定每个实例 ID 对应的阶段，防止总数对但身份互换。单调排列用 direction=LR/RL/TB/BT 与逻辑顺序 order。分支、环路及换行用 free 并单独核对各支方向。可加 links 有向实例对列表、texts 全部可见字串列表（含重复和自动标签）。仅按声明检查，不分析图片内的物体和文字 |

可在 expect 下进一步提供 labels（实例键到原文或获准的规范词）、assets（实例键到指定素材 ID）和 arrows（带末端箭头的实例对列表）。这三项均按全量比较。额外标签可在 texts 中用 for 指向实例。独立事实检查详见 [audit.py](audit.md)。

```sh
python "$S/scripts/compose.py" plan.json --assets assets --out build --png --portable
python "$S/scripts/compose.py" revised.json --assets build --previous build/series.json \
  --only new_id --out delta --png --portable
```

- 每次指定新的构建目录。输出每图 SVG、可选同名 PNG 和补入哈希的完整 series.json。默认素材根为计划所在目录。重用时把先前的 series.json 复制为新版计划，再追加或按 ID 改一项；保留原先素材库。`--only` 只限制出图范围，完整计划仍会写入。`--previous` 比较整个 style 与旧阶段映射及素材内容；明确获准的规则变化应另存带变更理由的新版本，对照未改部分后建立新基准。
- 同时使用 `--only` 和 `--previous` 时，旧计划中未选中的图稿记录必须原样保留。增量重绘若拿不到旧图使用的某个文件，可以仅保留已记录的 sha256，脚本会提示该文件未重验。当前图所用素材必须在场。若旧资源已经失效，交付配置中须写明如何重新获得它，不能声称已验证整套可重建。
- SVG 生成仅需标准库，支持有 xmlns 和 viewBox 的简单静态 SVG（内联表现属性，无样式表、脚本和外部引用）、PNG/JPEG。PNG 导出依次寻找 Inkscape、rsvg-convert、resvg_py、CairoSVG。没有可用引擎时省略 `--png`，用环境提供的其他渲染器从同一 SVG 导出。核对实际预览中的字体、透明度、嵌套矢量和像素尺寸。不能将改扩展名当作转换。
- **交付转换**。案例若要求独立映射、样式两文件，将 assets、stage_map、含实例与边的 figures 作为映射，style 单独写出，字段按契约重排。记录共享版本和单位。也可按要求合并为单个文件。源路径以随交付的资产目录或已提供的输入为基准。不能另交资产时，把生成素材标明所在 SVG、节点 ID 和提取办法（图层内 image 的 data URI 解码），或采用契约许可的自包含配置。另附实际使用字体、回退记录、确认的样式参数和必要放置规则，使另一个执行者能继续使用。

## 精确图块

Pillow 可用时，以下操作使用单帧普通 8 位栅格图，坐标是原像素，右、下界不包含。提取的片段按原尺寸整像素定位，禁止重采样。相同源图在不同位置缩放也可能出现取整差异。若允许缩放且要求最终像素一致，先按目标尺寸渲染一次，核准后固定这一派生版本并原尺寸复用，记录原件与派生件关系。原件要求原样嵌入时不要替换源文件。检查真正交付的 PNG。

```sh
python "$S/scripts/regions.py" extract original.png 10 20 210 120 crop.png
python "$S/scripts/regions.py" check original.png final.png 10 20 210 120
python "$S/scripts/regions.py" check-icon icon.png final.png 40 80 --background '#ffffff'
```

`check` 逐像素比较 RGBA，若允许移动可加 `--at X Y` 指定目标左上。`check-icon` 只比较未缩放图标的非全透明部分在指定纯色底上的可见像素。差异返回 1，需查明原因。高位深、色彩管理或医学数据等请保留原始数据，不将此检查当作原始数值验证。
