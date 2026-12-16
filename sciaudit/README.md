# SciAudit 1.0.0

给 Agent 的多步骤科研数据分析工具。回答一个常见的复核问题——报告所用的记录、筛选条件、分母和图表能否从原始材料重新得到。

[Agent 入口](SKILL.md) · [计划字段](references/plan.md) · [方法选择](references/methods.md) · [失败恢复](references/recovery.md) · [实验记录](SUBMISSION.md)

## 安装

将本目录完整放到 Agent 的 Skill 目录中，保留 scripts 与 references 的相对层级。评测环境由平台安装。在已有科学 Python 的环境直接运行。离线运行不需要外部服务、私有文件或网络。手动准备环境时使用 Python 3.10 至 3.12 和可获取的 PyPI 包或本地镜像。

```sh
python -m pip install -r requirements.txt
```

本地验证环境为 Windows、CPython 3.12.3、NumPy 2.1.3、pandas 2.2.3、SciPy 1.15.3、Matplotlib 3.10.3、openpyxl 3.1.5、jsonschema 4.24.1。实际版本写入每次的 run.json。SQLite 用 Python 标准库。scan 只需标准库，分析依赖 NumPy、pandas 和 SciPy，绘图才需 Matplotlib，XLSX 才需 openpyxl，正式 JSON Schema 校验使用 jsonschema。运行时缓存目录须可写。缺少中文字体时用环境内的中文字体，或指定有字典映射的英文图题、label 及分类名并保留对照。不要忽略缺字提示。

## 运行一个完整的合成示例

从本目录执行，选择全新的输出路径。例子为自建单位换算练习，输入和示意结果都不属于平台案例。输入有 [任务与字段约定](examples/case.json)、[数据字典](examples/dictionary.md) 和 [测量记录](examples/measurements.csv)。[计划](examples/plan.json) 声明假设和处理顺序，[字段映射](examples/answers.json) 只通过指针引用计算结果。

```sh
python -B scripts/contract.py scan --case examples/case.json --out ../demo
python -B scripts/run.py --plan examples/plan.json --out ../demo
python -B scripts/verify.py --out ../demo
python -B scripts/contract.py finish --case examples/case.json --out ../demo --answers examples/answers.json
python -B scripts/contract.py check --case examples/case.json --out ../demo
python -B scripts/replay.py --from-run ../demo --out ../recalculated
```

**示意输出，合成数据**。原始 11 行，重复导入和未通过质检各排除 1 行，清洗表 9 行。East 有 5 个合格试件、4 个有效读数，West 有 4 个合格试件、4 个有效读数。东区平均 1.5 cm，西区 2.2 cm。按示例的独立近似正态假设，西减东为 0.7 cm，Welch 95% 区间约为 [0.196, 1.204] cm。样本少，未测值可能影响结论，不能推断采样区域的因果作用。

复核一条数字时，在 result.json 查 difference_cm，经 bindings.json 找到 run.json 的 tests 第 1 项 D1。在 membership.csv 筛 D1，再以 __rid 查 cleaned.csv、changes.csv 和 raw/m.csv。西区原始毫米读数为 21、18、24、25，东区为 12、16、14、18，换算后两组均值差等于 (88−60) ÷ 4 ÷ 10 cm。图中的区间是各组均值的区间，与均值差的区间有不同含义。

## 在自己的数据上使用

给 Agent 提供任务原文、真实材料、字段字典和输出要求，让它按 SKILL.md 操作。手动执行时复制并修改计划，所有数据路径相对计划文件。只需清洗可省略 summaries、tests、plots。缺少 case.json 时省略 case，直接 run 和 verify，空目录中将得到与 run.json 同结构的默认 result.json。使用外部合同则必须按合同另行 finish 或手工交付，不能把中间结果当成完成。

| 复核对象 | 文件 |
|---|---|
| 研究问题、映射与来源 | plan.json、rules.json、snapshots/、sources.json、raw/、queries/ |
| 去留及变换 | aligned.csv、steps.json、changes.csv、cleaned.csv |
| 指标与样本 | run.json、statistics.csv、tests.json、membership.csv |
| 图表与说明 | figures/ 下每图的 CSV、JSON、SVG、PNG 和 report.md |
| 环境、重跑和检查 | code/、manifest.json、checkpoint.json、validation.json、replay_check.json |
| 约定字段交付 | result.json、bindings.json、delivery_check.json |

文件按需生成。run.json 的 events 给出起始以来各阶段秒数，notes 和 error 给出限制与错误。退出码及恢复见 SKILL.md。manifest 只覆盖流水线文件，后续的合同、补充分析和图形可读性单独核对。replay 会从本机可信的完整快照重新计算并逐项比较，使用当前脚本，不执行待核数据中的代码。若修改缩放、版本或软件，需解释差异。可用保留的 code/ 与原版本依赖复现。

## 维护和自测

```sh
python -B tests/test_workflow.py
python -B tests/compare_checks.py
python -B tests/measure_resume.py
```

维护时先加合成回归用例，修改对应模块，更新 common.py 的 VERSION 和方法说明。功能测试核对已知量与失败边界，第二个脚本比较同一批故障的检出情况，第三个脚本测量同进程清洗检查点的复用。所有测试使用临时目录。样例与测试数据均在本项目构造，第三方库按各自许可使用。

适合能放入内存的科研表格、分组分析和本地 SQLite。按行保留证据会增加存储开销。多层模型、任意文档解析、外部数据库服务和复杂交互图需另外实现。快照及日志可能含原始研究数据，按输入权限保存和交付。哈希用于发现意外变化，无法证明数据本身真实或防止整套材料被替换。
