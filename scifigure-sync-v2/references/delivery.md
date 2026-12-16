# 按实际契约交付

先读本轮任务和 `case.json` 的 `output_contract`。从要求中单独抄下本轮交付范围、文件名、相对路径基准、字段类型、顺序及允许的选项。不要从已经生成的 `result.json` 反抄检查规则。逐项核对稿件、素材映射与样式配置，再按契约组织结果对象，保留原始 `case_id` 和它的类型。只交本轮指定的文件。

## 明确约束

简单案例可在命令末尾用 `--expect` 列出所有必交文件。描述性契约或多层字段宜在工作区另写 `rules.json`，不要放入交付目录。以下仅演示一张图和一份联合配置的契约，键名、下标、数量和路径应按实际要求重写。

```json
{
  "fields": {
    "/figures": {"type":"array","length":1},
    "/figures/0": {"type":"object"},
    "/figures/0/id": {"equals":"A"},
    "/figures/0/vector": {"file":"fig/A.svg"},
    "/figures/0/preview": {"file":"fig/A.png"},
    "/configuration": {"file":"series.json"}
  },
  "files":["series.json"],
  "pairs":[["fig/A.svg","fig/A.png"]]
}
```

- 三组规则按需填写，列出的约束全部生效。字段用 JSON Pointer 定位，从 0 编号。键名中的 `/` 写作 `~1`，`~` 写作 `~0`。多张图要分别列出各自的路径。若顺序未限定，勿强加顺序。
- `type` 用 JSON Schema 的类型名称。可用 `length` 检查数组长度、对象键数或字符串长度。用 `equals` 检查指定值。
- `file` 要求该字段为单个文件路径，并核查实际文件。填 `true` 允许自定文件名，填 `["C.svg","C.png"]` 表示该字段的值只能是其中一个字符串。若实际要求是数组，用数组类型再逐个约束元素。
- `files` 可要求交付未在结果字段中直接列出的文件。`pairs` 每项依次是明确要求的 SVG 和 PNG 文件名，支持不同目录或主名。路径相对输出根目录，或依任务使用输出根目录内的绝对路径。

```sh
python "$S/scripts/check_delivery.py" --case /input/case.json --out /app/output \
  --rules /app/work/rules.json --sheet /app/work/review.png
```

如有 Pillow 和栅格预览，可生成上述联系表，按终端编号查看。没有预览时省略 `--sheet`。同尺寸 PNG 可加 `--size W H`。多种尺寸时按组运行，分别用 `--expect` 指定当前组的 PNG。

## 如何判读

非零退出先修错再复查。检查项包括显式路径、空文件、JSON、部分 SVG 结构与失效引用、常用内嵌图像。外部资源不会联网获取。完整的本地 JSON Schema 需要兼容的 jsonschema 与 referencing。无完整结构时保留 `PARTIAL` 警告，显式规则仍会执行。逐条核对自然语言要求、未约束字段和额外交付限制。

结构通过也要实际打开成图。配对检查确认文件和引用，另用 [渲染复核](proof.md) 逐对检查预览与 SVG 的画面、编辑性和遮挡。修改后从同一份最终 SVG 重新导出 PNG，重跑检查。
