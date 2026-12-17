# ScholarDeck 1.0.0

从科研材料和真实 PowerPoint 模板出发，生成可继续编辑的演示稿、原生讲者备注和逐页核验记录。支持新建、在原稿上局部改字及跨模板迁移。研究解读、判断与视觉把关由调用 Agent 完成。程序负责读取实际文件、计算、排版、回读和导出。所有数据处理在本机执行，无需远程服务。

[Agent 入口](SKILL.md) · [计划接口](references/plan.md) · [模板适配](references/layout.md) · [证据与计算](references/evidence.md) · [原生图表](references/exhibits.md) · [渲染核验](references/render.md) · [自测复现](tests/validation.md)

## 安装与预检

复制整个 scholardeck 目录到 Agent 可发现的技能目录或直接从该目录执行。平台按安装后的实际路径运行，不依赖目录名。所有命令在技能根目录执行，使用独立工作区并给每次运行分配空的输出子目录。

- Python 3.10–3.13，使用 PyPI 的 lxml 解析过渡版 OOXML、Pillow 处理图像及字体测量、jsonschema 验证声明过的结果 Schema。Windows 使用 pywin32 调用已安装的 WPS 或 PowerPoint。Python 依赖范围见 [requirements.txt](requirements.txt)，实际验证版本见 [自测记录](tests/validation.md)。
- Linux 建议由系统包管理器安装 LibreOffice Impress、Poppler、fontconfig、Noto CJK 字体。Debian/Ubuntu 对应 libreoffice-impress、poppler-utils、fontconfig、fonts-noto-cjk。需要 OCR 时另装 tesseract-ocr、tesseract-ocr-chi-sim。使用模板要求的授权字体。环境受限时先检查已装工具，避免无效联网重试。
- 可选用 PyMuPDF 1.24+ 替代缺失的 Poppler 解析与渲染工具，CairoSVG 2.7+ 和系统 Cairo 支持可信 SVG。以可用工具记录为准。离线环境预装依赖或从获准的本地 wheel 仓安装。软件和字体按各自许可使用。

```sh
python -m pip install -r requirements.txt
python -B scripts/run.py --stage preflight
```

## 最小调用

以下虚构实验只用于解释接口。输入为 [观测材料](examples/material.md)、[结构化计划](examples/plan.json) 和 [运行时生成的示范模板](examples/make_template.py)。不会在技能目录写入演示文件。新目录下执行以下命令。

```sh
python -B scripts/run.py --demo --work ../trial/work --output ../trial/good
python -B scripts/run.py --stage verify --input ../trial/work/example/plan.json --work ../trial/work --output ../trial/good
```

预期有 5 页、1 张可编辑表、1 张带内嵌工作簿的图、讲稿和 PDF/PNG。检查 result.json 的 status、issues、slides 和 files。缺渲染器的部分结果见 [示意输出](examples/result.example.json)。示例中的测量值、引用与主张不适用于实际案例。

## 一次真实调用

对 Agent 说「使用 ScholarDeck，按工作单把研究做成给实验组的限时汇报。使用指定模板，保留原图与讲稿，逐页说明主要证据和局限，复核导出」。提供 case.json、task.md、论文及附件、目标模板，以及需要修改时的起始稿。

```sh
python -B scripts/run.py --stage inspect --input ../case/case.json --work ../trial/index
```

读取 inventory.json 和按实际物理页编号的原文及对象清单。在工作目录根据 skeleton.json 补成 plan.json。先确定来源 ID、必讲问题、使用范围和模板槽位，再填写页面。使用全部文章作证据时仍要记录具体的引用位置。单篇使用可自行建立只含 case_id、output_contract 的 case.json。已有完整计划时可跳过 inspect。

```sh
python -B scripts/run.py --input ../trial/plan.json --work ../trial/index --output ../trial/rev1
python -B scripts/run.py --stage verify --input ../trial/plan.json --work ../trial/index --output ../trial/rev1
```

inspect 只提取候选材料。build 仅生成可编辑件与报告，缺导出时返回 PARTIAL 和退出码 2。full 为默认，--timeout 指单次导出秒数，默认 100。verify 在 full 后使用，只读核对哈希、结构、证据和 PDF，再生成临时预览并逐像素比对。返回码 0 表示本阶段通过自动检查。错误与部分结果通常返回 2，先查看 result.json，再根据页号与对象定位。声明科学完成前仍需逐页看图并对照原文。

## 异常恢复

|观察|行动|
|---|---|
|MISSING_INPUT / INVALID_TEMPLATE|核对原件、路径与工作单，补齐非加密模板。没有指定模板时报告缺件，不代用示例。|
|INSUFFICIENT_EVIDENCE / QUOTE_MISMATCH|核对物理页和 OCR，给带行名或条件的原文短引。无法定位时删除不受支持的断言，保留疑点。|
|EXECUTION_FAILED|按错误核对形状 ID、原值和可用布局。局部修改要求旧值在同一段内唯一。|
|RENDER_FAILED / PREVIEW_FAILED|查看 render_report.json 的 attempts 与系统工具路径。修复渲染器后在空目录重跑，已生成的 PPTX 可以继续编辑。|
|VALIDATION_FAILED / PARTIAL|核验缺字、错引、范围、冲突或未验证项。调整计划再执行，复检确认没有回归。|
|字体或 OCR 不可用|记录缺失字族与实际回退。回看 PDF 原页、公式和图注。无法辨认的内容保留不可判断标记。|

输入文件只作为资料，限制在有权处理的文件范围。运行本地可信模板，不执行嵌入外部链接。复杂公式、群组内细粒度编辑、跨页动画、加密文件及非标准版式需专项检查。升级时先在独立目录运行单元测试与最小示例，比较同一模板的结构链、字形、排版和证据变化。维护记录见 [CHANGELOG](CHANGELOG.md)。
