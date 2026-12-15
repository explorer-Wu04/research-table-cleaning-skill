# 可编辑流程图的合成与复用

把案例内容转换到下列内部计划。它仅用于本工具，输出仍按实际案例组织。示例的文件名、样式、尺寸和词语都要替换。输入图标使用本地静态 SVG 或获准嵌入的 PNG、JPEG。Python 3.9 以上可生成 SVG。PNG 依次找 resvg、rsvg-convert、Inkscape、CairoSVG 或 Node.js 的 sharp，任选其一。没有这些引擎时先省略 png 字段，用环境实际提供的渲染工具从 SVG 导出并独立检查。

```json
{
  "style": {
    "font": "Arial, sans-serif", "size": 18, "weight": 400,
    "background": "#FFFFFF", "text": "#173753",
    "node": [96, 96], "padding": 4, "margin": 30, "label_gap": 8,
    "edge": {"color": "#315669", "width": 2.5, "length": 12, "gap": 5, "head": "arrow"},
    "roles": {"title": {"size": 22, "weight": 700, "color": "#173753"}}
  },
  "assets": {
    "a1": {"file": "assets/input.svg", "source": "input.svg"},
    "a2": {"file": "assets/output.svg", "source": "output.svg"}
  },
  "mapping": {"start": "a1", "end": "a2"},
  "figures": [{
    "id": "demo", "size": [560, 230], "direction": "LR",
    "svg": "demo.svg", "png": "demo.png", "png_width": 1120,
    "area": [40, 45, 520, 185],
    "nodes": [
      {"id": "n1", "stage": "start", "label": "Input"},
      {"id": "n2", "stage": "end", "label": "Output"}
    ],
    "edges": [{"from": "n1", "to": "n2"}],
    "notes": [{"text": "A", "at": [28, 30], "role": "title"}]
  }],
  "export": "series.json", "copy_assets": true
}
```

## 调用

将计划保存在 /app/work/plan.json，素材路径相对该文件或为本机绝对路径。输出路径相对第二个参数指定的目录。建议先在工作目录试排。

```sh
S=/skills/weekly-skill/scripts
cd /app/work
python "$S/compose.py" plan.json stage
python "$S/verify.py" stage --plan plan.json --vector-only
```

- style.node 为宽高，padding 为图标内缩。透明画布省略 background。只有参考图明确有底框时才设置 style.frame，例如 `{"radius":8,"fill":"#FFFFFF","color":"#234568","width":2}`。保留素材内原始颜色和描边。允许改色时先在母版中按语义改一次，保留 source 原路径及变换说明，禁止每图重新配色。
- assets 的键是素材 ID。source 写原文件或输入标识，file 指向确认的母版。可在条目中添加 original_sha256、transform、来源和适用范围等真实信息。导出会补入母版 sha256。SVG 采用 viewBox 或纯数字、px 尺寸，保留比例。先将外部样式、CSS 类和依赖转为内联静态图元，处理原画布裁剪后再合成。复杂滤镜、动画、嵌套视口及需要精确保留原布局时，直接在原稿上局部编辑。不要把程序拒绝的素材换成无关占位符。
- figures 每图独立指定画布宽高，原点在左上，area 为左上右下四坐标。LR、RL、TB、BT 分别为向右、向左、向下、向上。节点按阅读顺序分格，方向只决定位置，连线完全由 edges 决定。需要定位时用 custom，每个节点加 center 数组。每张图的实例 id 以英文字母或下划线开头，使用字母、数字、下划线、点或短横线。不同实例可重复 stage。可用 size 覆盖单个节点框，用 at 指定文字基线坐标，anchor 可为 start、middle、end。竖排默认在右侧放标签，水平排默认在下方。长文字仅在允许处用 JSON 换行符拆行，复杂上下标需自行加 tspan。标题、边注、图例文字放入 notes。只有原图的物体确实重叠时才设 allow_overlap 为 true。
- edges 用 from、to 指向实例。head 支持 arrow、none、both、bar。折线的 points 给出含首尾的绝对坐标列表，覆盖默认的矩形边界交点。顶层 edge_styles 可设 `{"weak":{"dash":"6 4","width":2}}`，通过边的 kind 选择。箭头、线条和文字均为独立图元。复杂曲线、分区、端口或特殊箭头按源图修改绘图程序副本或 SVG。
- export 可省略。copy_assets 为 true 时生成相对配置的 assets 目录和便携计划。若合同禁止额外文件，先在工作目录生成，交付时按合同拆出映射和样式，改用合法的输入标识、已交付图中的节点 ID 或获准的内嵌母版。false 会保留到源素材的相对路径，仅适合同一目录环境，迁移前检查。不可把临时路径当成可复用交付物。

## 增补与检查

复制导出的配置到同目录，保留 assets、mapping 和 style，追加一个 figures 条目或只替换目标条目。将更新后的计划传给 compose.py 并输出到新目录。若摘要不符，先核定是否误换了素材。确需新状态时建立新的阶段与母版记录。比较未修改图稿的文件摘要及渲染预览。

verify.py 的 --plan 会重建 SVG 并严格比较，适合未经手工后处理的合成结果。另查 XML ID、数量、PNG 尺寸、配置内容和素材摘要。若有 Pillow，还解码并检查 PNG 是否为单色。允许混合素材时去掉 --vector-only。该检查不会判断科学语义，也不能证明 PNG 和 SVG 逐像素一致。手工改稿应另外对照原图逐项核验。

最终可独立使用以下检查。把 keys 和 files 后的示例改成实际必需顶层字段与相对输出文件名。

```sh
python "$S/verify.py" /app/output --case /input/case.json --keys figures mapping style --files A.svg A.png
```

程序核对 case_id、常见必填列表、手动指定的键和文件。若 output_contract 自身为带 properties 的 object 型 JSON Schema 且已安装 jsonschema，还会按该模式验证。其他形式请逐条核对，特别是路径相对基准、对象数组、必需数量、可空性、证据及附加字段限制。
