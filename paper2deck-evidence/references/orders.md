# 从工作单回到原件

## 首次读取

保留 case.json 原标识、output_contract 的字段和语义。逐项读 task.md、material.json、artifacts/slide-workorder.json、所有正式原件。如果文件位于其他路径，传实际 --case，核对同级与子目录。可先从 intake.json 的 office 读到各页 #形状ID、布局和可用槽位，再从对应 F*.json 读精确文本、表、图表序列、备注、主题、母版与坐标。简表中的文本会截短，不能直接当作证据或旧值。

取证时把每份原文的通读范围、关键页、排除理由、无法读取的页写入 source_review。材料清单本身不构成论文证据。skeleton.json 可能把清单等辅助文件列为候选来源，删去无关项并说明理由。自动识别的数字字段见 intake.json 的 identified_limits，终端摘要键为 limits，duration 和 total_seconds 暂按时间上限解释，秒数必须严格相等时显式填 constraints.exact_seconds。口头说明、页数是否含备份页、中文工作单、专业缩写、不同时间单位及冲突值需按原要求重新核对。必须有封面时计入总页数。可用以下方法按重要性分配整数秒，再根据讲稿实测调整。

```sh
PYTHONPATH="$K/scripts" python -B -c 'from intake import allocate; print(allocate([1,2,4,2],90))'
```

## 三种操作与示意片段

- 新稿在目标模板内部选版式。检查封面、方法、图表与结论的 layout，不要复制样例页。原模板无图槽时检查可用正文槽或给 boxes，详见 [版式](layout.md)。模板有定制页脚、Logo 或页码时不要以新色块遮盖。
- 局部编辑保留真实 starter。先列出每页哪些对象需变、哪些必须不动。若工作单要求同步套版，传 template 并为兼容页设置 relayout。起始稿已有要求的主题且严禁重排时，保留原布局并核实归属，记录比对证据。不要为消除提示随意换母版。
- 迁移要保留对象时先按原页走 relayout。换版不会自动移除对象自己的绝对坐标与字号。画布不等、槽位类型不符时，若允许按内容重组，使用顶层 `"recompose":true`，同时写 starter 与 template。各新页用 `"adapted_from":[1,2]` 代替 original 和 edits。脚本在目标模板上新建原生页，检查来源页覆盖，记录被替换、保留和新增的内容。原对象 ID、动画与其他局部样式不会继承。若要求保护这些特性，不得使用重组。新增页可无来源原页，必须有科研证据。授权删页时显式给 allow_drop 和理由。

以下均为示意，合入已有 slide 规格。第一个片段保留第 2 页，保护一句话，并替换一个原有段落。title 和 points 应与实际编辑后的可见文字一致。第 2 个片段仅适用于允许重组的情况。

```json
{"original":2,"edits":{"#4":{"paragraph":0,"expect":"单次差异显著","text":"仅观察到单次差异"}},"keep_text":["相同设备"],"replace_notes":true,"reason":"原文未报告显著性检验，纠正断言并同步讲稿"}
```
```json
{"adapted_from":[2,3],"layout":3,"slots":{"title":0,"body":1,"visual":2},"keep_text":["相同设备"],"reason":"工作单允许合并，原页尺寸不兼容，在目标模板内重排方法和证据"}
```

keep_text 检查去空白后的文字在原页与成稿是否同时存在，不能代替位置、样式、媒体或完整语义检查。slide_diff.json 中 text_lineage 按整行对照文字、表格值、图表系列，前后表述不同归入改写候选。保留的旧文字同样需逐项对照论文，尤其是旧备注、图例、分母和页码。相同数字换组，须逐格追踪。配图和无文本对象另看 starter_comparison 与真实预览。

## 交付接口与复跑

公开接口示例的七个根字段会自动生成。editable_source 和 export_artifact 默认为真实相对路径，未导出时为 null，不能填空壳路径。content_map 为逐页数组，含讲解秒数、主张、图表证据、定位和实测对象数。compliance_checks 为检查对象，exceptions 为异常列表。若实际类型或结构不同，按原契约在 result_fields 填真实附加字段或定制结构，勿用字段说明代替值，勿覆盖检查结果以掩盖问题。脚本能按常见对象或列表描述调整字段类型。遇到更严格的 schema 时对照其 required、enum、文件名和相对根目录逐项检查，最终以真实任务定义为准。必要时用工作区脚本适配结果，针对同一组实物重验并刷新清单。

先看 validation.json、coverage.json、slide_diff.json、speaker_notes.md 和 render_report.json，再核 result.json。保留原输入与旧输出目录，重跑时给新的 --out。两版用稳定的 slide.id、证据 id 比较。

```sh
python -B "$K/scripts/run.py" diff /app/work/v1 /app/output > /app/work/changes.json
```

revisit 是需要重新复核的候选页。被引用原件发生变化，即使文字未改也可能触发复核。preview_changed 为 null 表示缺少至少一侧预览，不能解释为画面未变。对照文件摘要确认旧目录完整，再整体恢复上一版并保留配套原件。不要混用不同版本的演示稿、PDF、讲稿、证据与签核。
