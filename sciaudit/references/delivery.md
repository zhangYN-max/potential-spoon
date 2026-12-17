# 从问题到最终字段

完整接口见 [合成计划](../examples/plan.json)。以原始 case_id 和 output_contract 为准，按原嵌套结构填写 plan.delivery.bindings。不要把整个内部的 run.json 塞进一个字段代替具体回答。扫描识别 properties、required_fields、fields 等常见结构及 required_files、required_artifacts、output_files。文件描述可用 path、filename 或 name。文本、歧义或不同格式必须逐项读原文，用 fields 数组明确全部顶层结果字段，用 required_files 补足所需相对路径。scan 不解析任意自然语言。原约定允许空值时用 JSON Schema 的 null 类型表达。程序会验证字段存在、完整 schema 及 case_id，不擅自添加状态字段。

## 绑定与独立目标

以下只示意 delivery 内部。假设两个独立区域的温差用名为 gap 的 Welch 检验估计，方向为 B 减 A，主结果按题面保留三位小数。图的 id 为 blocks，状态枚举与本工具相容。实际计划中需先配置相应统计和图。

```json
{
  "bindings": {
    "status": {"$from":"/status"},
    "answer": {
      "delta": {"$round":[{"$metric":"gap.effect"},3]},
      "interval": {"$metric":"gap.interval"},
      "n": {"$metric":"gap.n"},
      "mean_a": {"$summary":{"field":"temperature","group":{"batch":"A"},"stat":"mean"}}
    },
    "evidence": ["membership.csv","report.md","primary.png"]
  },
  "targets": {
    "/answer/delta": {"kind":"difference","id":"gap","y":"temperature","group":"batch","levels":["B","A"],"unit":"K","digits":3},
    "/answer/mean_a": {"kind":"summary","field":"temperature","group":{"batch":"A"},"stat":"mean","unit":"K"},
    "/answer/n": {"kind":"metric","id":"gap","stat":"n"}
  },
  "file_map": {"primary.png":"figures/blocks.png"},
  "evidence_fields": ["evidence"]
}
```

- 普通 JSON 值照写。只有示例中的单键对象才是取值表达式。$from 用 JSON Pointer 从 run.json 取原值，如 /steps、/summaries、/robustness。$metric 取命名检验、比较或图的字段，例如 gap.p_adjusted、gap.effect 或描述比较 gap.value。各类 id 请保持全局唯一。$summary 按字段与组标签精确选择，未分组时 group 为空对象。$groups 取符合 field 和 by 列表的所有摘要。$round 使用 Python round，仅在最终显示层使用。
- targets 单独记录任务预期。键为顶层字段名或以斜线开头的 JSON Pointer。difference、ratio 必填 id、y、group、levels，分别复算均值差和比值。配对均差还填 pair 并绑定 paired 检验。可选 unit、两组有效数 n 和 digits。groups 验证分组摘要全集，单分组列可用 levels 指定必需水平。summary 和 metric 核对指定统计量，nonempty 核对非空。支持按输入重算的方法见 [统计说明](methods.md)。方向、单位和样本取自原题与字典，不能从输出倒推要求。targets 不会自动理解自然语言。
- file_map 以最终相对路径为键，值为当前运行清单中的真实文件，按原字节复制，不能用于换格式。evidence_fields 指明纯文件路径或路径数组所在的字段。包含说明文字或来源对象时请用更精确的嵌套路径，如 /evidence/0/path。仅引用成品目录内文件。纯文字来源使用空列表并另列 required_files。证据须可打开，图片需实际检查显示效果。
- 文件不应指向旧运行。自定义计算先在计划的 delivery.required_files 中登记路径，再实际生成，保留代码与版本。补充 JSON 可用 {"$json":{"file":"extra.json","pointer":"/value"}} 引用，另登记该文件并提供独立验证。补充代码的科学语义须自行核对。自定义文件首次登记只能确认存在与格式，交付后复查哈希。
- 如果把已有额外文件交给 finish 复核，先检查是否为本轮生成。严禁覆盖已由主流程签名的文件。若需定制报告，使用独立文件名。无自动回填需求时可先只做分析，再编写独立的 answers.json，如 [示例](../examples/answers.json)。

## 重试

```sh
python -B "$S/scripts/contract.py" finish --case "$C" --out "$O" --answers answers.json
python -B "$S/scripts/contract.py" check --case "$C" --out "$O"
```

映射有误时只改工作区 answers.json 即可，finish 仍遵循已保存计划里的 targets。需要改变计划或统计时用新目录和符合条件的检查点。检查报告在 delivery_check.json，失败草稿在 candidate.json，成功时按文件原子替换 result.json。检查不通过时已有结果可能仍是上一次发布版本，须核实状态和时间。正式字段或科学解释无法自动表达时，按照原约定直接交付可证明的部分，附实际验证方式与未通过项目。
