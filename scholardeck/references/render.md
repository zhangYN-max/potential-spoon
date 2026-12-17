# 导出与逐页复核

使用独立输出目录。传入本次生成的无宏 PPTX，保留原始材料，禁止覆盖模板。脚本只打开自己的临时副本。默认给 Office 与预览生成合计 100 秒，可通过 `render(pptx, out, timeout=100)` 更改。失败时先交付可编辑文件和已做的检查，不要把上一次导出的 PDF 或截图标为本次成功。

- Linux 使用 PATH 中的 LibreOffice Impress，独立用户配置、无界面，采用 impress_pdf_Export。Windows 也可在本机已装 pywin32 和 Office 时使用 COM，依次尝试 WPS 演示和 PowerPoint。禁止按钮自动点击或修改用户已打开的文件。
- Poppler 的 pdftoppm 把实际 PDF 每页长边渲染到 1440 像素，保存为 previews/slide_001.png 等。pdftotext -bbox 读取文字，pdffonts 逐页读取字体。Debian/Ubuntu 需要 libreoffice-impress、poppler-utils 和原模板所需字体。工具不可用时，可选已安装的 PyMuPDF 1.23+ 做 PDF 栅格化和文字读取。Pillow 完成像素检查。脚本不联网，不自动安装。
- 渲染记录包含引擎和版本、失败尝试、输入文件与输出件 SHA-256、耗时、页数。只有导出记录的 pdf 和 previews 字段实际列出的文件属于此次渲染。PDF 成功而 PNG 失败也应保留 PDF，再安装缺失工具或排查字体后重跑。

## 只读复核

可以独立运行 `python scripts/render.py /app/output/presentation.pdf /app/work/spec.json`。第二个参数是由 PPTX 结构提取的页面规格。下列接口示例采用点为单位，左上原点，矩形依次为左、上、宽、高。text 只放实际可见内容，图片的替代文字不进入核对。

~~~json
{"width":960,"height":540,"slides":[{"shapes":[{"name":"Title","kind":"title","box":[40,24,880,56],"text":"测量方法","font":"思源黑体","size":30}]}]}
~~~

此命令不写入原目录，返回包含逐页检查、异常位置和工具版本的 JSON。出现 FAIL 或 UNVERIFIED 时退出码为 1。独立检查没有配套预览的外部 PDF 时可显式设置 require_previews 为 false。正式交付时保留默认值 true。

| 异常 | 依据与处理 |
|---|---|
| PDF_PAGE_COUNT / PDF_SIZE | 检查隐藏页、讲义模式和模板尺寸。容许 PDF 纸张与页面相差 1 pt |
| PDF_TEXT_OVERFLOW | 指定区域内字数不足，邻近范围存在这些字。先查是否发生文本移位或续行，必要时调间距、换版式或重排。切勿擅自删掉结论、缩小到字号下限以下或违反固定页数 |
| PDF_TEXT_MISSING / PDF_PAGE_TEXT_DEFICIT | 形状附近或全页字符数量不足。按形状名检查重复值、符号、末行与字体缺字。PDF_NO_TEXT_LAYER 代表没有可核实的文本层，需查 PNG |
| PDF_TEXT_ORDER / PDF_NUMBER_ORDER | 区域中文字数量充足，阅读顺序与源文字不完全相符，或未找到原顺序的小数及百分数。重点对照数字顺序、上下标和正负号 |
| PDF_TABLE_CELL | 对带 cells 的原生矩形表格，按 OOXML 列宽和行高还原每格范围，核对中心落在该格内的 PDF 文字，边界容差最多 2 pt。R2C1 表示第 2 行第 1 列。排查单位、错行、数值串列及自动增高。原稿合并单元格另行逐项对照 |
| PDF_TEXT_INVISIBLE / PDF_LOW_CONTRAST | 标题、正文及图注中至少三个字符的区域颜色完全一致，或按 RGB 通道极值计算的相对亮度对比度上限低于 3（18 pt 起）或 4.5（较小正文）。上限较高也不能证明局部清晰，仍需看图 |
| PDF_FIGURE_BLANK / PDF_LOW_VARIATION | 图表区域去掉至多 2 pt 边框后，RGB 最大通道标准差低于 0.05 或 2。对照原图确认显示正常、图例和坐标轴完整 |
| PDF_FONT_SUBSTITUTION / PDF_FONT_UNEMBEDDED | 请求的字体未见于该页，或该页含未嵌入字体。检查字体别名、中英文字体、授权与可用回退，必要时在同环境重导 |
| PNG_PDF_DIFFERENCE / PNG_MISSING | 在临时目录从同一 PDF 重新渲染，检查尺寸与逐像素差异。先确认预览版本，再排除渲染器版本差异 |

字符核对采用 Unicode NFKC、空白及项目符号归一化，并保留字符出现次数。字框横向容差为 max(2 pt, 0.12 × 字号)，纵向为 max(3 pt, 0.25 × 字号)。表格与图表可能按列读取，不做整块顺序等价判定。字体出现仅能定位到页，不能证明每个字形均由该字体渲染。像素方差不能识别错图、被遮挡的元素或丢失的小图例。逐页查看 PNG 与来源，特别复核文字终点、重叠、图注、页脚、图表关键数值、原稿保留项目。另从 PPTX 读回备注，幻灯片 PDF 本身无法证明备注正确。
