# 科研汇总表清洗与交付 · 2.0.0

[调用入口](SKILL.md) · [运行计划](references/plan.md) · [规则字典](references/rules.md) · [适配说明](references/delivery.md)

## 好任务

当一张论文汇总表被重复转录，两个版本的浓度可能完全等价，但同一行的百分比却互相矛盾。按整行消重会连同有效信息一起删除。若再把未检出和真实零混为一类，报告连可用数值的分母也会错。

本作品处理数据字典、指标单位及质控规则、清洗工单约束下的转录表。以**源文件、记录号、测量列**定位每个单元，以字典定义的业务键判重。保留原值、候选换算值和准用值。无证据的修复、未报告的测量和冲突均可追踪。适用于中小规模的已发表汇总表。不得从汇总值推断总体或填补无效值。

## 好作品

将此目录作为 Skill 安装，Agent 读取当前材料后把本例规则与输出映射写入 plan.json。仅需 Python 3.10+ 标准库，无在线服务。下列命令从技能目录执行，Windows 可以使用 python。示例输入为 [合成汇总表](examples/table.csv)、[字典与工单](examples/dictionary.md)、[合同](examples/case.json)、[计划](examples/plan.json) 和 [指标配置](examples/rules.json)。

```sh
python3 -B scripts/case.py inspect examples/case.json
python3 -B scripts/deliver.py --case examples/case.json --plan examples/plan.json --out demo-run
python3 -B scripts/deliver.py --case examples/case.json --plan examples/plan.json --out demo-run --check
python3 -B scripts/case.py check examples/case.json demo-run/result.json --artifacts cleaned.csv quality.json decisions.csv
```

示例中，01 行的 0.00200 g/L 和 02 行的 2.00 µg/mL 规范成同一量纲、同一主键下的 2 mg/L，按字典保留 01。09 行的 85% 与 10 行的 92% 同键冲突，另一批次 11 行的 92% 不受影响。12 行 ppm 缺少换算依据。示意输出节选如下，仅用于演示。

```json
{
  "case_id": "demo-aggregates",
  "status": "partial",
  "review": ["09", "10", "12"],
  "excluded": ["02"],
  "verification": {"reconciled": true, "checked_cells": 14, "checked_values": 4, "clean_rows": 10}
}
```

| 复核问题 | 应查看的交付物 |
|---|---|
| 当前合同要求的答案在哪 | result.json，按原键与类型绑定，缺口写入 verification.json |
| 数据能否用于下游 | cleaned.csv 的值与状态，decisions.csv 的 eligible，audit/core/eligible.csv |
| 单元格为何改变 | changes.jsonl、duplicates.json 和 audit/source_index.json，按 record 连接原始位置 |
| 汇总能否重算 | quality.json、quality.md 和 samples.csv。按来源列与指标分别列出分母、空值、警告及受影响 ID |
| 能否复跑 | manifest.json 列出文件指纹和 replay_argv。audit 下包含原始快照、计划、脚本和逐条审计记录 |

命令返回 0 表示程序完成，结果仍可能因待核项标记为 partial。返回 3 表示合同有未映射或不合规项，保留已生成的证据。返回 2 时检查输入、权限、编码和规则，切换新目录重跑。未知单位、查询失败、材料缺失或相互矛盾的 QC 不可默认为正常值。对特殊文件格式或临床、实验语义没有通用推断能力。需要 PDF、工作簿或数据库时，按实际运行环境另存可复跑适配代码和版本。

## 好效果

第二版将第一版需另行编写的多表投影、逐单元定位、合同导出与回读检查合并到一次执行。每个冲突按指标单独裁决。字节探测仅提供可核实的线索。一个合成记录可以同时有多个问题，最终处置仍只有一种。

**本地实测，非官方评分**。运行下列命令复查 14 项核心测试与 17 项交付测试。覆盖真零与删失、不同编码、字段冲突、精度、跨文件等价、宽表回填、嵌套 JSON、字节定位、合同缺项、结果篡改、不可写目录及独立进程重放。

```sh
python3 -B scripts/selftest.py
python3 -B scripts/test_delivery.py
python3 -B scripts/compare.py
```

在专门构造的 9 个边界单元上，按照手写的“语义状态与最终去向均正确”标准，原版命中 6 个，第二版命中 9 个。两个引擎都得到同一组原始记录、同样的字面变体和单位别名。第二版另有显式容差配置和 QC 矛盾检查，修复一条未检出与判废冲突、两条组内差值在工单容差内的记录。该对照只测指定能力，不能外推为准确率或平台增益。

如需复核版本差异，可选用已取得的[第一版固定目录](https://github.com/zhangYN-max/potential-spoon/tree/e9efbf504c4ea925f66e78bfb1b24883b3be43ac/research-data-cleaning)，运行 `python3 -B scripts/compare.py --baseline 可信的第一版目录`。常规使用和第二版自检不依赖该目录。规则改变时先添加边界断言，再复跑与核对源记录。正式三案例和对照组成绩以平台评测为准。

### 方法参考

公开同题项目中，[Lhkbg](https://github.com/Lhkbg/buct-p2-scientific-skills/tree/ddc6b4769198ff5c76fa72a950e03be316217616/submissions/01-data-cleaning) 提供了分类型抽查思路，[LedgerClean](https://github.com/Sumnesoon/bohrium-ledger-clean) 展示了运行计划与交付映射，[paper-data-clean](https://github.com/yeyuetingyan/bohrium-paper2deck/tree/ff7678913588793ff61cf0e096198f53477b34e1/p2/dataclean) 讨论存储故障取证。第二版在本项目第一版基础上独立实现，运行时无需下载上述项目。
