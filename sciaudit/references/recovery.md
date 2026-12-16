# 定位、重跑与交付

1. 检查 run.json 的 stage、notes、error 和 events，以及 sources.json 的完整查询、参数、schema、状态。读原字典和真实表结构，确认路径大小写、权限、编码、标题行、单位、列名、键和 NULL。找不到数据库时不可新建空库替代。只处理获准材料。缺失软件需报告具体模块和受影响产物。必要时用 Python 标准库 csv、sqlite3、statistics 先完成可证的子集，保留代码和验证记录。
2. 输入缺失写 missing_material，无法据材料决定写 unresolved，计算失败写 failed，已完成一部分写 partial，未要求写 not_applicable。若输出约定有枚举，按原枚举映射并附具体原因和受影响字段。不可把无法估计的统计量写成零。查询报错保留语句、实际错误和修复后结果。表侧独立计算只在语义可证时作为有标注的替代，不能冒充成功的数据库查询。
3. stage=clean 查 changes.csv 找出相应 step 和原行。若仅图或统计需重做，运行 `python scripts/run.py --plan next.json --out fresh --resume prior`。传入目录必须是本任务自己生成的可信结果。键包含软件、代码、输入和清洗规则，检查点源有 WAL 或附表失败时不复用。验证不通过则完整重跑到新目录。仅把最终核实的一版交付，保留必要的差异与失败记录。
4. 原始定位从统计编号进入 membership.csv，included=1 才在分母内。rid 是来源名和从 1 开始的结果序号，连接时用 + 追加右表位置。按 raw/来源.csv 的数据记录序号定位，再查 sources.json 的 line_ends、工作表与 header、JSON 指针或查询和主键，snapshots/ 是原始字节副本或注明的 SQLite 一致性备份。CSV 仅为便读视图，需区分空文本与 NULL 时回查快照。
5. verify.py 核查主流程哈希、行数守恒、描述量、图表数据和报告一致性。图像语义、推断适用性、额外代码、SQL 含义及最终合同单独检查。不要重新生成哈希来掩盖不一致。plan.json 和 code/ 可供重跑，移动目录后将来源路径改为 snapshots/ 的实际路径。交付时确认所有引用使用最终相对路径，打开图表和 Markdown，检查 result.json 能严格解析。
