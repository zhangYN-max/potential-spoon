# 用交付稿复测系列图

从正式输出重新读取 PNG、JPEG，或用相同渲染器把交付 SVG 与原稿分别渲染到工作区。把保留的旧图和本轮新图一起传入，避免只检查新增图。预期框和尺寸依据任务、原稿、经核准的变更填写，不能用待检图倒推。留意 SVG、预览和实际交付图是否一致。

## 输入

`scripts/pixels.py` 提供 `measure(rows, style, audit, refs=())`。Python 3.9+，像素检查只需 Pillow。返回可写入 JSON 的字典。以下示意假设每图的事实及样式已读入，路径均为本地 Path。

```python
from pixels import measure

fig["_original"] = original_png
result = measure([(fig, output_png), (retained, retained_png)],
                 style, work / "_audit", [original_png, reference_png])
```

- 每图含 `id`、`size`、`objects`，可加 `labels`、`width_mm`、`protect`。按 `size=[W,H]` 所示的根画布像素填写所有框 `[x,y,w,h]`，原点在左上角。渲染倍率改变时脚本自动换算。只有输入明确给出刊宽时才填正数 `width_mm`。
- 对象用 `id/class/state/box`，文字用 `id/role/text/box`。框应围住预计可见图形，保留少量空隙，避开箭头和邻字。文字框缺失时记录未测。可给任一框指定局部 `background` 和预期主要墨色 `color`，均为六位十六进制 sRGB。
- 仅对明确的**可见墨迹**限制填写 `limits`，例如 `{"min_width_px":34,"max_height_mm":15}`。允许 `min_` 或 `max_` 配 `width_px`、`height_px`、`width_mm`、`height_mm`、`area_px`。面积单位为画布像素平方。含留白的素材视口、字号和墨迹框有不同含义。
- `protect` 是必须逐像素保真的矩形列表。脚本比较同分辨率原稿 `_original` 与输出的解码 RGBA 字节，包括全透明位置的 RGB。框向外取整。仅在要求像素不变时启用，重新压缩 JPEG 也可能改变像素。缺原稿、分辨率不符、无法比较或发生改变都记入错误。16 位 PNG 需另用原位深工具复核。

## 看报告并复核

1. 先看 `status`、`errors` 和 `review`。至少读到一张成图才标 `checked`，仍要逐一查漏测项。无待检图为 `skipped`，无 Pillow 或所有成图均无法读取为 `unavailable`。显式限制无法验证、保护区异常、整张纯色或框内全为背景需处理。低对比度、碰边、缩小等提示需看原尺寸图确认。缺渲染时补渲染再测，不能据此确认图面合格。
2. 逐行查看 `table`。对透明图先按 `style.background` 合成，默认白色。与背景任一通道相差超过 12 视作墨迹。报告可见框、覆盖面积、占框比例、相对画布宽高、可选毫米值和相对原稿宽高。任一边缩至原稿 60% 以下会提示。文字检查整框墨迹高，若给出 `style.sizes[role]`，低于 0.4 或超过 1.4 倍字号时复核下标、换行、字体回退及子段缩放。
3. `ink_colors` 列出最常见的四种非背景色及占比。首色与指定 `color` 或 `style.palette` 中最近色比较，报告 D65 下的 ΔE76。超过 65,536 种颜色的框不估主色。高光、渐变、抗锯齿、压缩和有色底板会改变统计，须对照原件分清轮廓、填色和科学状态色。
4. `groups` 按对象类别与状态或标签角色列出成员和最小、中位、最大值。全组有刊宽时比较毫米值，否则比较画布像素。尺寸、覆盖率最大值比最小值高出 30%，估算线宽高出 50%，或与首个成员主色差超过 10 时复核。线宽取高对比度横纵连续像素段长度的下四分位，对实心块、斜线及纹理只作线索。实际字体、描边、文字内容和素材身份另查源层与成图。
5. 上述提示可经 `style.thresholds` 调整，默认 `{"ink":12,"shrink":0.6,"drift":0.3,"stroke_drift":0.5,"delta_e":10}`。记录调整依据。改变 `ink` 会同时改变墨迹测量值。遇到斜排、背景渐变、邻物入框或重排，先校准框或分层检查，勿仅靠放宽阈值消除提示。

工作区的 `contact.png` 每页最多八张，后续页从 `contact-2.png` 起。用 `panels` 的序号对应成图和参考图，按本次 `sheets` 清单查看。参考图只列入对照页。仅按要求设 `style.grayscale=true` 生成各图原像素灰度稿，文件名见 `panels`。给定刊宽时写入相应 DPI，按实际尺寸打印，另核对灰度可辨性。缩略图无法证实小字、数量、箭头方向和语义。像素模块不运行 OCR 或视觉模型，`ocr` 和 `vlm` 均标为 `skipped`。独立审阅时据实另记工具、发现与修正。复用包的 `checks` 保存实际采用的阈值，配合配置中的 `protocol` 延续检查。
