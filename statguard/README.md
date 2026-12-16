# StatGuard · 科研统计分析与结果解读

**v1.0.0** · 可调用的 Agent Skill · Python 3.10+

面向有数据字典的测量记录、分类和配对数据及 SQLite 查询快照。核心问题是某个差异有多大、有多不确定、换一种可辩护的数据处理规则后是否仍成立。分析保留原始记录定位、统计量、区间、调整后的显著性判断和可复跑代码。

## 开始使用

Agent 读 [SKILL.md](SKILL.md)，按当前任务准备输入和最终结果契约。直接用脚本时，从本目录执行下列命令，选择一个尚未使用的输出目录。只在依赖缺失且允许安装时从 PyPI 安装。

```sh
python -m pip install -r requirements.txt
python -B scripts/run_analysis.py --input examples/example.csv --dictionary examples/dictionary.csv --config examples/config.json --output ../demo-run
python -B scripts/validate.py --output ../demo-run
python -B ../demo-run/reproduce.py ../demo-replay
python -B -m unittest discover -s tests -v
```

reproduce.py 相对路径从证据目录算起。示例是合成数据。[手算核对与示意输出](examples/expected_output.md) 包括预期差值和区间。替换为新材料时，先按 [接口说明](references/interface.md) 建立字典和分析计划。输入可来自 CSV、TSV、JSON、JSONL、XLSX 或静态 SQLite 文件。程序不依赖网络、远程服务或个人配置。

## 读懂结果

先查 result.json 的 status、warnings 与 uncertainty，再打开 report.md 和 figures/。按结论编号在 analyses[].tests 中定位方向、效应和校正家族。data/audit.csv 追溯清洗，statistics/overview.json 给出清洗后全表概况，statistics/A001.csv 等子表保留原始行号。evidence/ 包含版本、规则、执行事件和自检。复跑所需的源数据、代码与参数均在该次运行目录内。原始快照可能含敏感数据，只在相应权限范围内保存和分享。

- [统计选择与依据](references/methods.md) 覆盖方法、假设、效应方向、区间、敏感性及解读。
- [查询、核验、失败恢复与契约映射](references/delivery.md) 说明输出与复查步骤。
- [计划结构](schemas/config.schema.json) 与 [内部结果结构](schemas/result.schema.json) 供机器检查，最终结果须映射到实际任务提供的契约。
- [验证集](tests/test_statguard.py) 可独立复跑。自检通过表示列出的检查成立。未解决的单位、研究设计、来源或因果问题仍需人工判断。

## 依赖与边界

测试环境为 Python 3.12.3、NumPy 2.1.3、pandas 2.2.3、SciPy 1.15.3、matplotlib 3.10.3、statsmodels 0.14.6、openpyxl 3.1.5 和 jsonschema 4.24.1。SQLite 使用 Python 标准库。核心计算依赖前三个科学库，绘图使用 matplotlib，模型与部分分类区间使用 statsmodels，XLSX 需 openpyxl，结构校验使用 jsonschema。版本范围见 [requirements.txt](requirements.txt)，上述组合为实测环境。缺少中文字体时按原字典提供可读英文缩写映射或选用已安装字体后重绘。

适用于能在内存中处理的结构化数据。复杂抽样、删失与生存数据、非独立聚类、多层模型、重复测量均值模型和因果识别需按设计补充建模。工具不设计实验、不估算样本量、不自动赋予实际意义。禁止用示例代替用户资料。多表、特殊类型或特定图表需按任务补充脚本。

## 维护

本版包括输入与契约检查、按终点清洗与统计分析、保留比较家族的异常点敏感性复算、可独立回放的证据目录。变更方法或版本后运行全部测试，记录方法、配置和数值变化。反馈问题请附脱敏最小输入、版本、期望与实际行为，勿提交个人原始数据。
