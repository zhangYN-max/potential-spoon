# 规则接口 1.0

Python 3.10+ 标准库，离线运行。三个脚本须同目录。`clean.py DATA RULES NEW_DIR` 接受有表头的分隔文本与 UTF-8 JSON。按文件顺序确定逻辑记录号，首条为 2，ledger 的 line_end 是源文件结束行号。用 CSV 解析器读取含换行的引号字段。源字节原封保存在 input.csv，即使实际为 TSV 或其他编码。相同配置和输入按同一路径可复现计算表。新一批数据连同历史输入一起重跑，确保跨批次消重。不同批次不得仅按行号合并。

## 由工单建立配置

从 [合成字典](../examples/dictionary.md) 对照 [样例配置](../examples/rules.json)。只填有证据的规则。数值常量推荐十进制字符串。

| 顶层字段 | 含义 |
|---|---|
| case_id, dictionary, workorder | 本例标识、字典与工单的来源定位，必填 |
| metric, value, unit | 指标列、值列、可选单位列的真实列名。无单位列时源符号为空串，需显式声明换算，目标也为空时为无量纲 |
| key | 非空列名数组，必须含 metric，不含值和单位。仅 key 列进入标准化主键 |
| id, source | 可选的原记录标识与来源定位列。id 不参与等价判断。source 等其他非键字段默认必须完全一致，若仅为转录位置，可显式列入 ignore |
| ignore | 仅在比较重复内容时忽略的元数据列名数组。仍保留原值。不得忽略有科学含义的差异 |
| encoding, delimiter | 默认 utf-8-sig 与逗号。可指定 gb18030、utf-16 等及单字符分隔符。禁止容错替换乱码 |
| normalize | 各键的有序处理，如 `{"arm":["nfkc","spaces","casefold"],"time":["utc"]}`。strip 去首尾空白，spaces 合并连续空白，nfkc 可能改变符号，仅按字典启用。utc 只接受有时区的 ISO 时间，超过微秒精度隔离 |
| aliases, key_missing | 如 `{"metric":{"含量":"mass"}}` 映射处理后的键。key_missing 如 `{"batch":["NA"]}`。缺失主键不相互合并 |
| markers | 仅用于所有指标共用的值码，指标级同名码优先。空白默认 missing |
| quality | `{"qc":{"A":"ok","B":"warn","F":"invalid"}}`。逐列精确匹配。未列出的码或多列裁决矛盾会待核。优先于数值结果，保留 pre_qc_state |
| metrics | 以规范化指标名为键的规则对象。未知指标隔离。若同名指标有不同上下文，应先构造复合指标名 |
| prefer | 仅限工单明确优先级时启用，见下 |
| distribution | 可选分层描述性筛查，默认关闭 |

### 每指标规则

- `evidence` 与 `target` 必填，分别写来源位置与目标单位。单位符号区分大小写，µ 与 μ 等同，去首尾空白。目标默认恒等。`units` 是源符号到系数的映射，统一为 y = ax + b，例如 `{"g/L":"1000","μg/mL":"1","mg L-1":"1"}`。带偏移写 `[a,b]`。仅确知空单位含义时写 `{"":"1"}`。不要将 ppm、摩尔量或每份用量自动转质量浓度。比例和百分数不得靠大小猜测。
- `markers` 按修复后的文本精确匹配。支持 missing、not_measured、not_detected、below_lod、not_applicable、suppressed、invalid、unresolved。只在字典确立时将哨兵识别为缺失。零、负数可为真实值。`censor:true` 将带小于号的上界解释为低于检出限，保留界限和限定符，不将界限当点估计。比较符含义不明则待核。
- 先去外部空白，按 `substitutions` 映射整个单元格的已证实转录异体，再统一全角数字和符号。不得借此填入缺失值。`embedded:true` 支持数值尾部的已知单位，遇到列值与尾缀不一致则隔离。`decimal_comma:true` 表示逗号小数，`grouping` 可指定另一种单字符千位分隔并检查三位分组。歧义格式按行预处理，不全表猜测。
- `hard:[下界,上界]` 越界判无效，边界可为 null。默认闭区间，`open_min` 或 `open_max` 设 true 改开端点。`integer:true` 和 `valid_set` 检查整数及许可数值。`warn` 是仅标记的闭区间。不要凭经验添加阈值。先用 Decimal 换算原精度判限，再按需设置 `places` 进行半偶舍入。不同的舍入规定另写导出逻辑。原始有效位看 raw 与 parsed，乘法产生的尾零不表示新测量精度。
- 默认不使用分布判断。工单明确需要且数据同质时，`distribution: {"by":["metric","batch"],"min_n":8,"evidence":"工单位置"}` 对保留的可用值按组作线性分位数位置 (n−1)p，标记 Q1−1.5 IQR 与 Q3+1.5 IQR 之外的点。样本不足或四分位距为零时记录跳过原因。只作质量提示，绝不据此删值或对异质汇总表做总体推断。

### 消重与输出

版本列若仅用于排序，需同时列入 `ignore`。例如 `"ignore":["revision"]` 使两个不同版本的相同观测归为等价。仅设置 prefer.column 而不忽略版本时，版本本身的差异仍按元数据冲突计数，虽然仍可选出优先版本。科学含义有差异的批次或时间点应纳入 key，不能用版本排序覆盖。

键完全一致后，按未舍入换算值、状态及未忽略的额外列判断。非数值状态还需原值与单位一致。完全重复或等价转录保留首条，记录所有成员与去向。冲突默认整组隔离。可用 `"prefer":{"valid_first":true,"column":"revision","order":["final","draft"],"evidence":"工单§4"}` 先优先有效值，再按列表从左至右取优，未知等级排末位。可单独指定 valid_first 或列排序。同优先级的不同值仍隔离。若工单要求别的裁决，保留候选链并编写相应的可测适配代码。

| 文件 | 口径 |
|---|---|
| clean.csv | 每个可裁决键一行。_value 空串表示非观测，必须读取 _state。键、目标单位、来源标识一起导出 |
| eligible.csv | clean 中可用的观测，含真实零和需解释的软标记 |
| review.csv | 隔离行，数值留空。冲突候选原状态可以是 observed，仍不可用 |
| actions.csv, ledger.jsonl | 逐记录原值、变换、候选、去向、规则。ledger 中 value 为单行判定值，只有 action=keep 可进最终表。字段的真正最终值看 actions.final_value |
| report.json | field_input 的 blank 是原空白数，missing 是语义缺失，affected 含变化或处置。metrics 按原行统计问题，再分别给出保留分母和空值数。比例为六位小数字符串，零分母为 null。issues 可重叠 |
| manifest.json | 输入名、分隔和编码、代码与各文件 SHA-256、解释器、版本、复跑命令。流程无随机性 |

守恒关系为 raw = kept + excluded + review，kept = eligible + nulls。重复组数、组成员数、排除数是三个不同量。verify.py --replay 检查证据间的算术和对应关系，并用当前可信脚本重放。通过不保证字典翻译正确，需独立按原字典抽核。

空表、乱码、坏列数、重复表头、无效配置、权限和目录冲突会返回退出码 2，标准错误给出 JSON。保留原文件，校正输入或换新输出目录。全缺失可完成核算但没有可用值。脚本为中小型汇总表设计，内存中保留全部记录，超大表按完整业务键分区后再对账。CSV 中的字符串作为纯文本读入，表格软件请显式导入文本列，避免公式解释或自动日期转换。
