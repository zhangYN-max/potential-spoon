---
name: statguard
description: 科研表格和 SQLite 的统计分析与结果解读。当任务涉及数据字典、清洗去重、分组比较、配对或聚类、相关回归、多指标校正、效应量区间、科研图表或结果核验时使用。以实测证据生成案例契约要求的结果。
---

# StatGuard 2.0

每案独立运行。先读任务书、case.json、字段字典和原始材料，确认问题、口径和交付路径。决策由你完成，脚本负责计算及核验。禁止从目录名称猜内容。不要读取本包 benchmark 或 tests 来作答。禁止在正式案例使用示例答案。

## 三条命令与两次决策

定位本文件同级 scripts/statguard.py。下例在任务工作目录运行，改用当前 Skill 根目录及平台指定的真实路径。输入目录、工作目录、输出目录必须分开。Python 参数传路径字符串，禁止修改原始材料。

~~~sh
python -B "$SKILL/scripts/statguard.py" inspect --input "$INPUT" --case "$INPUT/case.json" --work "$WORK" --auto-plan
python -B "$SKILL/scripts/statguard.py" run --plan "$WORK/analysis_plan.json" --output "$OUTPUT"
python -B "$SKILL/scripts/statguard.py" audit --case "$INPUT/case.json" --output "$OUTPUT" --strict
~~~

1. 读 work 中的 inventory.json、field_profile.csv、database_audit.json、contract_skeleton.json。核对首行、分隔符、字典、原始行数、主外键、量纲和具体问题。多个候选表时显式选 source。SQLite 同源副本须实际查询、按字段映射比较全行多重集，并记录连接前后行数。无外键声明时按字典填 joins。契约骨架只负责列出字段约束。
2. **编辑 analysis_plan.json**。现在读 [字段和参数](references/plan.md)。保留草案 root 相对 work 的关系。按字典逐列确认类型，整数编码默认需要审核。给每个连续量填单位和 basis，未知写 unknown。区分测量键、独立观察单位、聚类键、配对键。如要求检查相同条件，填 conditions。显式声明每个终点、估计目标、顺序、家族与比较。记录决策和材料定位，最后填 plan_status 为 CONFIRMED。口径无法确认时保留问题，先完成有依据的部分。
3. **run** 目标为新目录，保留原始副本、表、变更、诊断、效应、敏感性、图、环境和复跑脚本。退出 2 时先查 failure.json 或 calculation.json 的 status、messages、risks，次要失败不抹掉已有成果。纠正计划后用新暂存目录重跑并交付完整一致的版本。无资料、证据不足、方法不适用与执行错误分开报告。
4. **你负责语义交付**。在 work 写一个可复核的投影脚本，从 calculation.json 原精度取值，按原始 output_contract 创建 output/result.json，并把脚本放入 output 便于复跑。保留 case_id、状态、原始定位、主结果、解释、不确定性、风险和文件指针。原契约禁多余键时将补充证据留在报告及旁文件。不漏嵌套键，不把示意输出当真实结果。见 [方法与报告](references/methods.md)。
5. 在自动 report.md **追加**针对研究问题的解读，保留原生成行。区分关联与因果、统计与实际意义、探索与验证。交代敏感性是否改变方向或判定，未知单位和替代解释，按要求列出字段字典及来源。必要时补充独立计算脚本、输出表和可编辑图源。检查图像和标注。将未决问题明确交给使用者。
6. **audit** 验收后再交。读 audit_report.json 的 errors、notes、links，修复投影或证据后复核。不得篡改计算产物或删掉问题以通过。无法自动校验的语义逐项人工对照原文，披露未通过项。计算通过不代表科研判断正确。

## 优先检查

- 原始行 = 清洗保留 + 排除。有效 n 逐终点计算，另列配对数和簇数。无主键同值行全部进入主分析，另作去重复算。仅凭组合相同不能认定同一受试单位。
- 先核对效应方向、参考组、假设和单位，再读统计量、自由度、原始 p、调整 p、效应及区间。组内分布和残差各自检查。结果不稳须限定结论。多终点报告全表，不能只报达阈值者。
- 有特殊输出字段或超出内置能力的任务，保留本工具可验证部分，用允许的科学栈明确补算、记录输入行与版本、独立复核。不要为适配工具更改题意。设计、样本量规划和论文写作不在范围内。
- 详见 [七类失败与恢复](references/guardrails.md)。新用户从 README.md 运行最小示例。
