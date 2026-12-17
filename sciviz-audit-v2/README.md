# SciViz Audit 2.0.0

从科研表格或 SQLite 生成可核验统计图。交付时能沿着“结果字段 → 分组统计 → 原始记录”和“保存的 SVG → 绘制位置 → 数据坐标”两条路径复核。适合需要同时交付图件、图注、代码和计算依据的 Agent。

从 [SKILL.md](SKILL.md) 开始。另见 [参数与数据字典](references/interface.md)、[选型与审稿检查](references/review.md)、[验证设计](references/validation.md) 和 [提交说明](SUBMISSION.md)。

## 从空目录复现一个示例

在本目录运行。建议 Python 3.11 或 3.12 和单独的虚拟环境。已具备依赖的离线环境跳过安装。下面使用未占用的输出目录。

~~~bash
python -m pip install -r requirements.txt
python -B scripts/main.py --input examples --work ../example-work --plan examples/plan.json --output ../example-output
python -B scripts/case.py check --case examples/case.json --out ../example-output
python -B scripts/glyphs.py ../example-output/viz/signal/figure.svg
python -B ../example-output/replay.py ../example-repeat
~~~

[示例输入](examples/readings.csv) 是自建合成校准记录。run 是独立运行编号，setting 为有序的 Low 和 High，signal 是 mV 读数，ND 代表无读数。字典区间为 0 到 20 mV，越界仅作标记。[示例任务](examples/case.json) 和 [调用计划](examples/plan.json) 展示无隐含路径的完整接口。

以下只展示示例结果的部分字段。Low 从 4 条中保留 3 条，High 保留 4 条。WARN 记录排除，图中误差线是双侧 95% t 区间。样本很小，区间依赖独立、近似正态的前提。

~~~json
{"case_id":"demo-calibration","status":"WARN","means_mV":{"Low":6.0,"High":10.5},"figure":"viz/signal/figure.pdf"}
~~~

可编辑 SVG 可在 export 设置 editable_svg 为 true。默认用路径保形。主图是 85 mm × 78 mm 的 PDF、SVG 与 600 dpi PNG。SVG 的数据图元有稳定标识，矩阵是内嵌栅格，代码与配置可编辑。直接读 report.md、result.json、review.json 和 contract_check.json。核对清洗规则与图注后再使用。

## 应用于新案例

1. 输入目录放 case.json、task.md 和真实材料。运行 main.py --input 输入目录 --work 工作目录 --inspect，再核对 inventory.json 与 proposed.json。读取字典、任务、源版本和返回要求。仅当任务已经结构化且字段清楚时，可省略 --plan 直接试跑。自动拟定的图可能缺筛选和推断依据，出现初稿提示时需明确填写计划。
2. 将提议改成本案计划。逐图设置目标、字段、单位、缺失、分组、限制、统计、图注和版面。在 binding 中写原合约的键和引用，按需给 SQL 及逐项证据。用 --plan 和 --output 指向新目录完成分析。表格和数据库以实际源文件为准。需要多个来源、异构拼图或特殊估计量时可分步运行，相关脚本与入口均须保留。
3. 退出 0 说明本次程序检查通过，仍需检查结论是否回答了实际问题。退出 2 时读取具体错误、各面板状态及未绑定字段。缺输入或依赖、分析不能成立、某一图失败、可解释的警告应分别说明。不得补造数值或强制改成成功。保留首轮结果，修正后在新目录复算。
4. 单机复现需要 inputs、plan.json、replay.py 和 viz/reproduce。若源文件哈希不同先查来源。版本、平台和字体会影响字节结果，跨环境以统计、图元与物理规格的一致性为准。输出带有真实数据快照，只在授权范围内交付。

## 资源和边界

- Python 3.12.3、SQLite 3.45.1、NumPy 2.1.3、pandas 2.2.3、Matplotlib 3.10.3、SciPy 1.15.3、Pillow 11.2.1、openpyxl 3.1.5、xlrd 2.0.2、jsonschema 4.24.1 是本轮验证环境。[依赖](requirements.txt) 来自 PyPI，下界组合未逐个测试。SQLite、哈希和 XML 使用标准库。旧 XLS 需 xlrd，XLSX 需 openpyxl，统计推断与 OLS 需 SciPy。环境不允许安装时优先核对同源表格或数据库，明确记录无法读取的材料。
- 英文用 Matplotlib 随附 DejaVu Sans。中文自动找 Noto Sans CJK SC、Microsoft YaHei 等已安装字体，缺字会报错。包内无外部分发字体。颜色、符号和线型可在 [绘图模块](scripts/draw.py) 复用。灰度和绿色觉缺陷预览仅供筛查。PDF 检测面向本工具的 Matplotlib 输出。
- 适用中小型长表、同量纲宽表、内联记录、只读数据库和已定义的描述及比较任务。数据整体读入内存，超大表应先通过可复核的 SQL 缩小范围。不能自动确定实验设计、临床意义、因果、复杂抽样、删失、图像物理标定、专门期刊全部规范或任意 SQL 语义。复杂情形需按原题补充方法和验证。
- [早期版本](https://github.com/zhangYN-max/potential-spoon/tree/main/sciviz-audit) 独立保留。分步接口仍支持 [原配置](examples/spec.json) 与 [原绑定](examples/bind.json)。建议在仓库 Issues 附去标识的最小输入、环境和失败项。修改规则先添加反例，再运行验证套件。
