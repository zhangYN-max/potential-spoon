# SciViz Audit 1.0

**科研图件从哪一行数据来？** 这个 Agent Skill 把原始表或 SQLite 查询、清洗规则、图形对象、实际导出文件与最终回答连在一起。可以查到某组误差线由哪些行计算、区间端点有没有画错、图注和交付字段取自哪份统计量。

[Agent 入口](SKILL.md) · [参数和方法](references/interface.md) · [出版复核表](references/review.md) · [验证记录与边界](SUBMISSION.md)

## 一次跑通

在含 SKILL.md 的目录执行。使用 Python 3.10+，建议 3.12。已具备依赖时跳过安装。只使用本地输入，不需要账户、网络服务、GPU 或图形桌面。输出选一个新目录。

~~~bash
python -m pip install -r requirements.txt
python -B scripts/case.py inspect --case examples/case.json
python -B scripts/run.py --spec examples/spec.json --case examples/case.json --out ../demo-run
python -B scripts/case.py finish --case examples/case.json --bind examples/bind.json --out ../demo-run
python -B scripts/case.py check --case examples/case.json --out ../demo-run
~~~

作为 Skill 使用时把整个目录放到 Agent 可发现的技能路径，保留 scripts 和 references 的相对位置。Agent 读 SKILL.md 后可在任意目录调用绝对脚本路径。实际案例要读其任务书和合约，重新写 spec 与字段绑定，不复用演示结论。

### 示例输入与示意输出

[合成读数](examples/readings.csv) 每行是一次独立校准。run 为记录键，setting 是 Low 或 High 两档，signal 是 mV，ND 表示未读到数值。字段约束在 [spec.json](examples/spec.json) 中。演示目标是按档位求均值，并在一张 85 × 78 mm 的图上展示 95% t 区间。

| 档位 | 原始行 | 有效 n | 均值 mV | 均值的 95% CI，mV |
|---|---:|---:|---:|---|
| Low | 4 | 3 | 6.0 | [1.03, 10.97] |
| High | 4 | 4 | 10.5 | [8.45, 12.55] |

这是合成示例。Low 的有效值为 4、6、8，样本 SD 为 2，半宽为 t(0.975,2) × 2 / √3。第 4 条读数仍在快照和清洗日志中。两档估计的精度不同，不能只凭区间位置推断显著性。最终 result.json 节选如下。

~~~json
{"case_id":"demo-calibration","status":"WARN","means_mV":{"Low":6.0,"High":10.5},"figure":"signal/figure.pdf"}
~~~

WARN 提醒有缺失。阅读 signal/figure.png、signal/caption.md、signal/statistics.json 和 signal/audit.json。沿 signal/mapping.json 的行号回到 snapshot.csv，profile.csv 汇总所有列的缺失、唯一值和数值范围。source.json 保留原始字节哈希。报告在 report.md，逐图状态及输出文件哈希在 analysis.json。未经 finish 或案例脚本完善的草稿不能当最终交付。

### 重跑和检查

保持相同工作目录与依赖，执行归档的脚本。在新环境可用 --input 指定同字节原件。多个输入还需恢复 compare 中的路径。复跑后对照统计和元素映射，跨平台的字体栅格化可能不完全相同。

~~~bash
python -B ../demo-run/reproduce/run.py --spec ../demo-run/reproduce/spec.json --verify-source ../demo-run/source.json --out ../demo-repeat
python -B ../demo-repeat/reproduce/case.py finish --case examples/case.json --bind examples/bind.json --out ../demo-repeat
python -B -m unittest discover -s tests -v
python -B tests/ablation.py
~~~

## 环境和维护

依赖来自 PyPI。实测 Python 3.12.3、NumPy 2.1.3、pandas 2.2.3、Matplotlib 3.10.3、SciPy 1.15.3、Pillow 11.2.1、openpyxl 3.1.5、jsonschema 4.24.1。各次运行记录实际版本。SQLite 使用 Python 标准库。工作流需要 NumPy、pandas、Matplotlib、Pillow，t 区间、检验和秩相关建议安装 SciPy，Excel 读取使用 openpyxl，JSON Schema 验证用 jsonschema。requirements.txt 为依赖下界，未逐一验证所有版本组合。

字体来自本机或 Matplotlib。英文默认 DejaVu Sans，中文优先查找 Noto Sans CJK SC 等字体。需使用系统已获授权的字体，包内不分发字体。配色和标记在 scripts/draw.py。色觉模拟采用 Machado 等人 2009 年模型的完全绿色觉缺陷矩阵近似，仅为筛查。PDF 页面和字体检查针对 Matplotlib 生成的 PDF，不替代印刷厂预检。

本工具覆盖表格和数据库到统计图的路径。无法自动确认实验设计、单位来源、混杂、因果或未经说明的口径。大表完整读入内存，超大表应先在 SQLite 分块或按明确规则汇总。发现缺陷可在本仓库 Issues 提供去标识的最小输入、spec、运行环境和失败检查编号。修改图型或统计规则后先加回归测试，再复跑示例和错误注入对照。
