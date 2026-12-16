# 原位修改已有 SVG

适用于能明确定位的静态矢量图。先按任务和原件独立记录每一阶段、实例、指定素材、原文、术语变更和样式。**同一系列可以共享参数，各张图仍须分别定位节点。** 不要按素材列表的顺序猜测阶段。工具不分析科学意义，不调用图像模型。

## 最短流程

1. 对照原图和图层树定位。优先用 XML id。无 id 时按原稿 `list(root.iter())` 从 0 开始编号，根、defs、title 和 tspan 也占编号。下列命令只做枚举。

```sh
python -c 'import sys,xml.etree.ElementTree as E
for i,n in enumerate(E.parse(sys.argv[1]).getroot().iter()):
 print(i,n.tag.split("}")[-1],n.get("id",""),(n.text or "").strip()[:60])' "$SOURCE"
```

2. 从实际的样式、素材和术语文件取值，写工作区 `edits.json`。下例示范给节点和有向边补语义属性、替换纯图标、将批准的术语绑定到相应文字。数字 17 是示例原稿中的元素序号，字符串 `"17"` 代表 XML id。每个目标只写一次。

```json
{
  "edits": [
    {"target":"panel-a","attrs":{"data-node":"a","data-stage":"record"}},
    {"target":"icon-a","asset":"viewer.svg","box":[12,8,96,96],"attrs":{"data-asset":"camera"}},
    {"target":17,"old":"Cam.","text":"Camera","attrs":{"data-label-for":"a","fill":"#173451","font-family":"Arial, sans-serif","font-size":22}},
    {"target":"connector","attrs":{"data-from":"a","data-to":"b","stroke":"#087E80","stroke-width":3}}
  ]
}
```

3. 生成副本。`ASSETS` 指向指定素材所在目录，默认以 edits.json 所在目录为基准。用最终 SVG 重新生成 PNG，必须检查渲染结果。下面命令假设 `S` 是技能根目录，`SOURCE` 是原稿路径，PNG 需要环境有可用渲染器。

```sh
python "$S/scripts/native.py" "$SOURCE" edits.json work.svg --assets "$ASSETS"
PYTHONPATH="$S/scripts" python -c 'from compose import preview
from pathlib import Path
preview(Path("work.svg"),Path("preview.png"))'
```

## 范围和保护条件

- `attrs` 支持常用 SVG 呈现属性、`data-*` 及文字坐标 x/y/dx/dy。使用属性原名，逐个指定。只改视觉时可省略 old/text。不直接设置 style、id、transform 或 viewBox。工具会同步同名行内样式。复杂 CSS、继承、共享定义和缺失字体仍需查看实际效果。修改 defs 会影响其全部引用，改单个实例优先选 use 本身。`data-from` 等供核对，不会改变连线的真实几何方向。
- `old` 与 `text` 配对，逐字核对叶级 text 或 tspan 的旧值，包含首尾空格。已有上下标、多段标签应分别定位片段。术语表未授权的表意变化、缩写猜测和跨标签全局替换都不做。
- `asset` 与 `box` 配对。box 为目标元素自身变换生效前的局部 [左,上,宽,高]，旧形状的 x/y 不会自动叠加。直接替换单个占位图标，不选整幅图或含标签、关系、数据的父组。可加 `sha256` 核验输入文件。素材需为独立静态 SVG，带 viewBox 或明确的像素宽高，只支持本地引用与简单行内样式。保持原比例居中，每个实例有独立的子 SVG、局部 ID 和引用。`data-source-sha256` 是输入文件的哈希。无显式 data-asset 时取素材文件主名。
- 不支持的外部资源、复杂滤镜或样式表应先在副本中按原稿许可解析或改用原生矢量工具。替换后检查源图全局样式是否渗入素材、旧文字是否残留、裁剪和文字边界是否正确。逐个核对真实图形与元数据，检查原图所有非目标对象，保持旧图与中间文件在交付目录外。
