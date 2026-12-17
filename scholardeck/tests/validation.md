# 1.0.0 验证与复跑

本页记录的是公开虚构示例的本地测试。正式三例和对照由平台运行。使用 Python 3.12.3、lxml 6.1.0、Pillow 11.2.1、jsonschema 4.24.1、pywin32 311、WPS 12.0、pdftoppm 26.11.0、pdftotext 与 pdffonts 23.02.0。测试机未安装 LibreOffice 和 Tesseract，未据此确认 Linux 视觉一致性或 OCR 准确率。

## 重做实验

从技能根目录执行。每轮选择未使用的 trial 目录。负对照步骤应返回退出码 2，继续单独执行比较命令。

```sh
python -B -m unittest discover -s tests -v
python -B scripts/run.py --demo --work ../trial/work --output ../trial/good
python -B scripts/run.py --stage verify --input ../trial/work/example/plan.json --work ../trial/work --output ../trial/good
python -B tests/negative_control.py ../trial/work/example
python -B scripts/run.py --input ../trial/work/example/injected.json --work ../trial/work --output ../trial/faults
python -B scripts/compare.py ../trial/faults ../trial/good
```

## 观察与判据

43 项自动化测试全部通过。包括真实 PDF 读取、图表缓存和工作簿不一致、单位与百分比、行值错配、图片比例、4∶3 与 16∶9 表格重排、原稿保护、资源失效、字体缺失信号、空白区域、输出字段、保存后主题篡改、重复构建和导出失败。依赖工具不可用时注意测试输出中的跳过项。

正常稿与带错稿使用同一份材料、模板、引擎和页数预算。正常稿 5/5 页继承可追溯，17 个对象、6 个表格单元格、7 处数值、28 个内容字段与 5 个来源锚点通过相应检查。84 秒减 69 秒为 15 秒，复算通过。该次脚本运行耗时 6.188 秒，带错稿 5.891 秒。仅一对运行，不含 Agent 阅读、编写计划或人工复核时间，不能据此推断速度优势。

|注入变更|定位|带错稿检测|正常稿|
|---|---|---|---|
|把差值 15 秒写成 25 秒|第 3 页标题|VALUE_OR_UNIT|无|
|把表 1 写成表 9|第 3 页表注|FIGURE_TABLE_MISMATCH|无|
|交换两行中位数|第 3 页两行|ROW_VALUE 两处|无|
|正文框侵入标题与品牌区|第 5 页|OVERLAP 和 BRAND_COLLISION|无|

两稿都能生成 5 页 PDF，且证据引用覆盖率均为 100%。逐行数值比对与空间检查将复核范围定位到第 3、5 页，带错稿返回 VALIDATION_FAILED。故障由测试脚本主动注入。正常稿来自原计划，科学错误需要依据原文修订。脚本可自动处理一部分布局问题，不会改写科学数据。本试验用于区分检测能力和文件可打开性。

本次复核 SHA-256（模板、材料与 PPTX，可在 manifest.json 内查）

- template.pptx 6b9713f5a2fbfca2de5688e058531134ee41a59bad67aec12064a77ef445aa58
- material.md 283173978036f1f27ef772efe2a1207e727fd1fc3289a8d636009c1dbeb1c3a3
- 正常演示稿 efac17d77e1407f43bba37d0ebe23681f9c60d7dabfe032bd920c4229620bfd4
- 带错演示稿 488848c87d8e57bb264a5ce9dcdc7fcf0cd6b0bda647fb04bc7c47684f01d28b

不同平台的字体、压缩库和 XML 序列化可能改变哈希。跨环境要重做结构和渲染核验。使用 compare.py 比较两次实际交付前，先检查 same_recorded_conditions 和 differences，确认输入、导出环境、约束和意图可比。相同条件只支持观察差异，不能代替随机对照。
