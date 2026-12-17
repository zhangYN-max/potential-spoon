# 最终交付与跨轮续作

## 原件、扫描选择器和成品

`scan` 的 inventory 中每个 SVG 元素有 locator。`id` 是原稿里实际存在的 ID。`scan_id` 是临时选择器，两者都可作为事实表 target。缺原始 ID 时，引用原件要带 source_file 和 locator。`locator.path` 表示从根逐层数第几个元素，索引从 0 开始，不数文本和注释，不删除 style。`[]` 为根。定位器还记录标签和原始文件 SHA-256。原始字节有变动必须重扫。

`build` 会为列出的源对象、标签和连线生成 elements 条目，分别保存原件定位和导出 ID。`source.svg#临时编号` 会被拒绝。若案例还要求特定字段，如原元素路径或替换后的文字，直接从同一条扫描记录取实际值，填入下面的 mapping_fields。真实片段引用只在文件中有该 ID 时使用，同名文件要区分 `input/` 和 `output/`。

## 选择交付格式

先在事实表的 delivery 中写完整清单、文件相对路径和必要的配置字段。检查结果顶层 case_id、每幅图路径、字段层级、类型、数组顺序。严格对应真实 output_contract，不能把以下示例的键名照搬到别的题目。

- 格式自由时只用 mapping、style、result 三项。mapping 保留全部锁定的状态、母版、样式、检查规则及逐图来源。style 单独给出样式。要求合并时只填 mapping 和 result。
- 需要两个配置顶层恰好为本轮各图 ID 时，使用 by_panel。脚本生成的 mapping 每图内含 counts、instances、elements、size 和 files，第一幅另有唯一的 `_series`，保存可恢复配置。style 每图内含实际样式。两个可选的 fields 按图添加指定键，不得覆盖内置键。每图都应使用事实表一致的 ID。以下为一幅名为 view 的图使用的 delivery 片段。

~~~json
{
  "mapping":"map.json",
  "style":"look.json",
  "by_panel":true,
  "mapping_fields":{"view":{"caption":{"source_file":"original.svg","source_path":[1,0],"text":"Detector"}}},
  "style_fields":{"view":{"caption_size_px":18}},
  "result":{"case_id":"example","art":{"view":["view.svg","view.png"]},"map":"map.json","style":"look.json"}
}
~~~

若 mapping、style 内部也完全禁止扩展，优先服从明示字段。把允许保留的原件、状态和规则放入获准位置，在工作区另写确定性的正反转换并实测从成品恢复。不得自加文件、把私有内容藏进无关字段或宣称原生恢复成功。没有合法承载位置、顶层禁止 case_id 或输入互相冲突时，如实指出具体受限项。不能跳过契约检查。

## 增补、替换与最终复查

1. 只读原始 case.json、task.md 和可用的前轮交付。对上面两种格式均直接用 `--previous 上轮映射文件`，不手工抽出 _series。同目录同名的配套样式文件在场时也会比对摘要。先 scan，读取 inventory.locked 的可用键、协议和实际样式。保留上一轮配置的原始文件。
2. 新建工作区。事实表只写本轮要求的图。用精确的 class 和 state 选母版，配置恢复的对象不要再写指向上轮输入的 asset，也不要从预览重画。只需原有母版时 reuse_spec 可以是 `{}`，若工具不可用按实际补 generation 记录。不要重录旧资产、改写锁定属性或把上轮 case_id 复制成当前 ID。未用到的变体仍会保存。续作只交新图时不需要旧稿。要原样交还旧稿时仍需其文件。
3. 在同一工作目录运行 build、audit 和 seal。对任何新增的适配代码，**在生成前**写好本轮字段表。不得在终检后另写更精简的 JSON。seal 从实际目录读取，核对文件集合、成图摘要、真实来源和配置，调用下一轮相同的读取器。如果省略 case_id，工具在其余检查通过后补入。异值、嵌套字段不符、指向另一张已存在的图、样式漂移或伪造链接均应先处理。用新工作区单独复验时传 `--mapping 文件名 --style 文件名`，有额外交付或文字条件要保留真实工作表一并审计。
4. 终检回执仅留在工作目录。遇到未解析的自然语言条件须逐项对照。缺少 jsonschema 时不能声称已验证所给 Schema。文件摘要只能识别变化，无法证明最初语义正确。控制台结果与回执有冲突时复查磁盘成品。
