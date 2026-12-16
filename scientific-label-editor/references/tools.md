# 辅助工具与工作文件

脚本均在 `/skills/weekly-skill/scripts`。以下命令在 `/app/work` 运行，先设 `D=/skills/weekly-skill/scripts`。输入使用 UTF-8 JSON。文件路径按实际情况修改。先确认任务允许对应操作。没有 Python 或可选库时，按入口做视觉检查和逐项手工核对，不虚报程序验证。

## 读取任务与检查输出

```sh
python3 "$D/contract.py" /input/case.json
python3 "$D/contract.py" /input/case.json --inputs /input
python3 "$D/contract.py" /input/case.json --outputs /app/output
```

第一条只解析字段清单。第二条按 `input_files` 校验存在性和给出的长度、SHA-256。第三条检查 `result.json`、本例 ID、必填字段、固定值、路径及非空 JSON 报告。Pillow 可用时验证并解码 PNG，否则只查头部，另用查看器打开。检查返回的图像尺寸、未引用文件和警告。结构通过不验证图片语义、详细任务指定的报告内容或调用真实性。非字段映射形式的约定请直接按本例规范逐项核验。

## 实测长标签

仅用于确定候选排版，不生成图像。把 `fit.json` 中字体改成实际获准且存在的文件。

```json
{
  "box":[270,105], "padding":6, "font":"approved-font.ttf",
  "size":26, "min_size":22,
  "variants":[["反应时间","Reaction time (min)"],["反应时间","Reaction","time (min)"]]
}
```

```sh
python3 "$D/fit.py" fit.json
```

单个水平标签框，像素单位，单字体，TTC 取第一个字面。先从已确认文本准备每种完整分行，工具只在换行处容许插入或替代一个普通空格。上例两种方案保留相同词序。`padding` 是各边留白，默认 0。`gap` 可指定行间净空，默认字号的 20% 取整且至少 1 像素。由大到小实测，优先靠前的等字号方案。`xy` 为相对于框左上的左侧基线起点，`bbox` 为实际字迹的半开范围。只作为编辑提示，不能证明模型成图一定容得下。

需要 Pillow。可选 fontTools 的 `coverage=cmap` 只说明存在字符映射，未装时为 `unverified`。退出 2 表示缺字或最小字号仍放不下，先核对许可字体、分行或扩大净空，不能擅删文字。退出 1 代表工具或输入错误。不同字体、旋转、分式等需分段复核。

## 对比可写区以外的像素

`zones.json` 使用整图左上角为原点的整数像素 `[左,上,右,下]`，不含右边和下边。可写区是 `edit` 并集减 `protect` 并集。范围由实际原图和排版决定，以下只是坐标示例。

```json
{"edit":[[102,42,282,97],[341,200,485,271]],"protect":[[102,42,110,58]]}
```

```sh
python3 "$D/regions.py" /input/original.png candidate.png zones.json --review pairs.png
```

要求 Pillow、方向正常、同尺寸单帧图像，面向常见 8 位彩色、灰度或索引图。`pairs.png` 按框排列，左原图右候选，各带最多 8 像素上下文。`outside.changed_pixels` 统计可写区外任一 RGBA 通道不同的像素数，`max_delta` 是最大通道差。`empty_edits` 是完全无变化的框号，从 1 起。相交框共享像素，不要把计数相加。退出 0 仅代表比较成功。像素差可能来自重新编码，要实看差异位置。几何走样、错字和遗漏都可能发生在可写区**内**。

只有本例允许后处理、候选已经对齐、框内编辑正确且不破坏原有图形时，才执行可选的局部合成。

```sh
python3 "$D/regions.py" /input/original.png candidate.png zones.json --restore merged.png
python3 "$D/regions.py" /input/original.png merged.png zones.json --review final-pairs.png
```

`--restore` 将可写区内的模型像素与区外的原图像素合成到新 RGBA PNG，重新读取并单列 `restored`。不会画字或修正错字。只保证解码像素，不保留全部颜色配置、DPI 等元数据，有相应硬要求时另行检查。必须复查最终全图和局部接缝。工具不会覆盖已有输出。

## 逐项核对示例

下列示例展示工作文件的结构，不代表已进行核验。按版本分开运行。`plan.json` 只写依据和目标。`version` 为本次版本标识，`id` 唯一定位一次出现，可另列同名保护项。整段删除时 `expected` 为空串，明确新增时 `action` 用 `insert`、`before` 为空串。部分删除核对保留全文，并可为被删片段增加独立子项。

```json
{
  "case_id":"demo", "version":"en",
  "labels":[
    {"id":"A1","where":"A 面板上方","action":"replace","before":"CO2","expected":"CO₂"},
    {"id":"B1","where":"B 右上阈值","action":"delete","before":"≥ 5%","expected":""},
    {"id":"B2","where":"B 左下角","action":"keep","before":"CO2","expected":"CO2"}
  ]
}
```

从**最终图**独立建立 `seen.json`。记录目视结果，工具无法代读。`method` 限 `visual`、`ocr+visual`、`ocr` 或 `unverified`。不确定用 `null`，确认区域已清空才用 `""`。`legible` 表示可明确辨认或确认已清除，`anchored` 表示位置和关联无误，`clean` 表示无残字、重影或遮挡。`note` 写观察依据和真实换行。若换行仅为排版，可按原文连接回读，保留词间原空格。强制换行用 JSON 转义 `\n`，实见分行也要一致。

```json
{
  "case_id":"demo", "version":"en",
  "labels":[
    {"id":"A1","observed":"CO₂","method":"visual","legible":true,"anchored":true,"clean":true,"note":"2 位于 O 右下方"},
    {"id":"B1","observed":"","method":"visual","legible":true,"anchored":true,"clean":true,"note":"比较符和百分号均已消失，框线连续"},
    {"id":"B2","observed":null,"method":"unverified","note":"原位置过小，需放大复查"}
  ],
  "overall":{"language":true,"layout":true,"preservation":null,"note":"尚未确认 B 左下角"}
}
```

```sh
python3 "$D/audit.py" plan.json seen.json report-v1.json
```

退出 1 表示清单无效、漏项、多项、重复 ID 或文件错误。退出 2 仍生成报告，存在差异或待核项。示例中 B2 待核且保真尚未确认，因此不能通过。`differences` 给出文本差异的零起始位置和码位，不做 Unicode 归一。仅 OCR 或缺少必要判断时无法标为完全匹配。退出 0 只说明录入的数据一致且复核者给出肯定判断，脚本不识别图片。保留真实失败信息。对照 `task.md` 补齐或转换指定字段后再交付，用新文件名保存每次检查。
