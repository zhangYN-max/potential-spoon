# SciAudit 2.0.0

把表格和 SQLite 里的科研观测转成交付结果。审阅者能从均值差、检验或图上的点找到样本、未纳入原因、清洗规则、原始读数和复跑代码。

[Agent 入口](SKILL.md) · [计划和字段](references/plan.md) · [统计方法](references/methods.md) · [镜像与备选规则](references/robustness.md) · [交付约定](references/delivery.md) · [恢复](references/recovery.md) · [验证记录](SUBMISSION.md)

## 安装与使用条件

将 sciaudit 完整目录置于 Agent 的 Skill 目录。平台由评测器安装。对常见表格、xlsx、JSON、TSV 或本地 SQLite 使用 Python 3.10 至 3.12。依赖见 requirements.txt，可从 PyPI 或可信离线缓存安装。运行不需要外部服务。只读数据库依赖标准库 sqlite3，绘图用 Matplotlib 和 Pillow，JSON Schema 检查用 jsonschema。运行示例前在本目录先执行以下命令。

```sh
python -m pip install -r requirements.txt
```

本地验证使用 Windows、CPython 3.12.3、NumPy 2.1.3、pandas 2.2.3、SciPy 1.15.3、Matplotlib 3.10.3、Pillow 11.2.1、openpyxl 3.1.5 和 jsonschema 4.24.1。运行时需可写工作区和字体缓存。中文图题缺字时使用可用字体或有明确对照的英文标签。每次运行记录实际版本。

## 最小调用示例

从本目录运行，输出路径须为新的目录。[示例任务](examples/case.json)要求按[字典](examples/dictionary.md)清洗[原始读数](examples/measurements.csv)，给出两个区域的均值差、分组结果与证据。示例已附[填写完毕的计划](examples/plan.json)，不需要编辑。实际任务可在 scan 时加 `--draft plan.json` 生成草稿供 Agent 核实。

```sh
python -B scripts/contract.py scan --case examples/case.json --out ../demo
python -B scripts/run.py --plan examples/plan.json --out ../demo
```

**示意输出，全部为合成数据**。输入 11 行，重复和质检失败各剔除 1 行，保留 9 行。East 的 5 个合格试件中有 4 个有效读数，West 的 4 个试件全部有效。西区均值 2.20 cm，东区均值 1.50 cm。按示例独立性与分布假设，西区减东区的均值差为 0.70 cm，Welch 95% 区间约为 [0.196, 1.204] cm。样本小且东区有未测值，区域差异不能解释为因果。

验证时从 result.json 的 difference_cm 经 bindings.json 定位 D1.effect，再按 D1 查询 membership.csv，以 rid 对应 cleaned.csv 的 __rid，回查 changes.csv 和 raw/m.csv。西区原始毫米读数为 21、18、24、25，东区为 12、16、14、18，换算后均值差为 (88−60) ÷ 4 ÷ 10 cm。图中误差线为各组均值的区间，均值差的区间见主结论。

可独立检查最终交付、从快照复算。replay 不执行原数据附带的代码，只在可信的自身输出上运行。

```sh
python -B scripts/contract.py check --case examples/case.json --out ../demo
python -B scripts/replay.py --from-run ../demo --out ../recalculated
```

## 如何接入真实任务

提供原任务、数据、字典和输出要求。列映射、单位换算、键与清洗优先级均在计划中显式指定。脚本不自动推断实验单位、缺失机制、合理的排除理由或因果关系。主分析只需清洗时可省略统计及作图。不带 case 和 delivery 的计划可单独运行，生成与 run.json 同结构的默认结果。带 case 但无 delivery 时，最后按约定用 finish 交付。定制分析、外部补充代码、语义和文字结论须另行验证。

| 复核对象 | 主要产物 |
|---|---|
| 原始版本、字典与字段 | plan.json、rules.json、snapshots/、sources.json、raw/、queries/ |
| 原始问题和实际处置 | preflight.json、aligned.csv、steps.json、changes.csv、cleaned.csv |
| 有效分母和排除原因 | statistics.csv、tests.json、membership.csv、exclusions.csv |
| 双来源复算及备选规则 | robustness.json、robustness/ |
| 图表与结论 | figures/ 下每图的 CSV、JSON、PNG、SVG 和根目录 report.md |
| 环境、复跑与内容检查 | run.json、code/、manifest.json、validation.json、checkpoint.json、replay_check.json |
| 最终交付 | result.json、bindings.json、delivery_check.json、delivery_manifest.json |

文件按需生成。预检仅记录原始输入疑点及各类总数，最多展示 300 个实例。实际清洗以 changes.csv 为准。检验排除表只列清洗后未参加成功检验的行，清洗前剔除的另查变化表。运行 0 表示已配置的检查通过，2 需查未完成项，1 表示运行失败。快照、行级日志、派生文件可能包含原始数据，须按输入授权范围保管。哈希可识别意外修改，不能证明输入真实或防止整套资料被替换。

## 自测与维护

```sh
python -B -m unittest discover -s tests -p "test_*.py" -v
python -B tests/test_inference_v2.py --stress
python -B tests/compare_checks.py
python -B tests/measure_resume.py
```

以上脚本使用临时目录和合成材料。另有可选的版本对照，取得 [v1 的 sciaudit 子目录](https://github.com/zhangYN-max/potential-spoon/tree/870809b7778148dc648e46cd8826fc3c319a06a0/sciaudit)后运行 `python -B tests/benchmark_v2.py --v1 路径`。旧版只用于开发对照，非运行依赖。维护时先增加失败样例与正对照，再修改脚本、common.py 的 VERSION 和相应文档。适合能放入内存的数据。混合模型、复杂插补、任意文档解析、外部数据库服务及交互图需额外实现。测试与示例为自建材料，第三方库遵循原许可。
