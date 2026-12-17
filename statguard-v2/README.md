# StatGuard 2.0　科研数据分析和可复核报告

适合用真实字典核对观测粒度、分组或匹配比较、关联回归、多终点筛选与研究解释。科研问题和输出契约由 Agent 解释，数值工作流确定性运行。安装时将整个目录放在一起，Agent 从 [SKILL.md](SKILL.md) 进入。全部脚本通过自身路径定位。正式数据留在运行环境中。

## 五步跑通示例

需 Python 3.10 以上及 [requirements.txt](requirements.txt) 中的常规科学栈。标准库提供 sqlite3。环境已备好时不需要联网或安装。无外网可预备相应平台的本地 wheel 目录，用 python -m pip install --no-index --find-links WHEELS -r requirements.txt。实测 Python 3.12.3、NumPy 2.1.3、pandas 2.2.3、SciPy 1.15.3、statsmodels 0.14.6、Matplotlib 3.10.3。资料来自本目录源码及自建示例，不调用远程推理、数据或绘图服务。

在本包根目录执行，以下均为**合成示例**。输出到包外的空目录。

~~~sh
python -B scripts/statguard.py inspect --input examples --work ../demo-work --auto-plan
python -B scripts/statguard.py run --plan examples/plan.json --output ../demo-out
python -B examples/project.py ../demo-out
python -B scripts/statguard.py audit --case examples/case.json --output ../demo-out --strict
python -B ../demo-out/reproduce.py ../demo-repeat
~~~

示例的人工决策已在 [plan.json](examples/plan.json) 给出。id 为唯一读数，group 是组别，y 为时长秒，NA 为缺测，A 减 B。先看体检，再对照确认计划。示意输出为 12 条原始记录，一次重复导出，一条有效键缺测，最终 n=10，均值差 1 秒，双侧 Welch p 约为 0.34659。区间跨零。核查报告与图、Risks 和 audit_report.json。复跑脚本重建计算及报告初稿，最终契约需再运行自己的投影脚本。新数据须使用新计划和真实输出契约，禁止直接套用示例的解释。

## 证据入口

|需要核对|入口|
|---|---|
|数据来源、键、字段、单位、设计与异常处置|[参数表](references/plan.md) 和 [计划结构参考](schemas/analysis_plan.json)。结构文件为参考，运行时另做语义和适用性检查|
|效应方向、检验路由、效应量、区间、修复方式|[核算说明](references/methods.md) 和 [七类失败规范](references/guardrails.md)|
|本地实验|[预注册](benchmark/protocol.md)、[实测比较](benchmark/findings.md)。正式测评由平台独立执行|
|验收与维护|python -B tests/test_core.py。改动后核对预设边界、示例、复算哈希，再更新版本说明|

## 使用边界

仅对有权处理的数据使用。原始快照和日志可能含敏感信息，按原数据访问权限保管。支持常规分隔文本、记录数组、JSONL、简单纯值工作表、SQLite 离线快照。工作簿按底层存储值读入，含公式、合并单元格、复杂日期或未提交的数据库事务时须先核对导出。输入、输出与脚本目录分离。缺核心库时提供失败状态及环境说明，补齐后复跑。非必需模块异常仍保存可核部分。

不覆盖实验方案设计、样本量估算、论文写作、因果识别、复杂抽样权重、删失模型或任意多层混合模型。选择代表性样本、理解测量过程及确认科学阈值仍需专业人员。若输出契约与工具支持不同，保留真实分析并报告不能验证的字段。未通过审计不能宣称已通过。

## 从 1.0 迁移

保留既有数值计算中适用的描述、重抽样、校正和模型代码，新增聚类修正、成对同时推断、单位与字段确认、逐项落盘和结果审计。旧版独立保留，不复用旧版自动推断任务语义的入口。版本由发布目录和 Git 提交标识，需要维护时在同一仓库提交脱敏的最小输入、版本和失败信息。
