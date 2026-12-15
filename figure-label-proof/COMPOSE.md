# 允许后处理时的局部合成

先读案例的能力边界。仅在允许时使用 Python 3、Pillow 和本地可用字体。可选 fontTools 检查字体字符表，未安装时 layout.json 中 cmap_checked 为 false，须另查缺字。不要求联网安装依赖。若不允许脚本编辑，直接用生图工具返修并人工逐处校样。

在工作目录中准备 plan.json。以下是格式示例，路径、字体、文案、颜色和坐标均需按当前原图测量替换。输入图与生图模型给出的 plate 必须已经在原图坐标系对齐。比较四角和每处附近的固定线段，不能只看宽高相同。局部漂移时重新生成，避免盲目缩放贴回。

```json
{
  "source": "/input/original.png",
  "plate": "/app/work/edited.png",
  "protect": [[300,120,348,156]],
  "style": {"font":"/path/latin.ttf","px":24,"min_px":22,"color":"#203450"},
  "edits": [
    {"id":"panel-A-label","action":"model","erase":[[75,110,198,142]]},
    {"id":"panel-B-heading","action":"replace","erase":[[430,96,591,130]],
     "box":[360,78,695,165],"align":"center","gap":6,
     "groups":[
       {"text":"光谱信号","font":"/path/cjk.ttc","index":0},
       {"text":"Spectral signal","ratio":0.9}
     ]},
    {"id":"panel-C-cut","action":"delete","erase":[[710,109,780,135]]}
  ]
}
```

- 左上为原点，框为整数像素 [左,上,右,下)，右、下不含。protect 列出需避开的线、图形及非目标文字。每个 id 唯一，各项操作的矩形范围互不重叠。erase 是需替换的原图区域列表，尽量紧贴旧墨迹且含抗锯齿边。相邻标签共用行时可按整行编辑，但核对表仍逐目标记录。
- model 直接从已核准的模型输出复制对应区域，范围须容纳全部旧字和新字。delete 从模型的无字修复区域取背景。replace 同样取无字背景，再在 box 内排新文。若要混用，分别给模型指定哪些区域改字，哪些只清底。原图其他像素直接保留。若单个 delete/replace 位置确为纯色且规则允许，可给该项写入取样所得的 fill 颜色。禁止用整块纯色覆盖有纹理、线条或渐变的区域。
- groups 顺序即从上到下的文本块，单语通常一组。text 直接从输入读取。允许用 lines 指定换行，例如 `{"text":"Signal intensity","lines":["Signal ","intensity"]}`，拼接须逐字符与 text 相等。折行处普通空格留在行尾，显示时移除行边普通空格。若需保留首尾空格的视觉宽度，改用其他允许的方法。
- px 为基准像素字号，从它逐级试排到 min_px，省略 min_px 时固定字号。按实际 DPI 换算 pt，检查最终每行 px × ratio 仍符合下限。gap 为行间净空像素。align 可取 left、center、right。angle 可取逆时针 0、90、180、270。每组可单配 font、index（字体集合中的序号）、ratio 和 color。先用实际字体检查试排，匹配同级大小和字重。若缺少上标负号等字形，查找合规的完整字体，不能换成普通连字符。多层分式、复杂数学基线或弧形字不适用此简易排字器，可用已确认的模型补丁。
- 有贴线、填充穿帮或尺寸不合时先核实框和实际可用空间，调整语义换行和间距。禁止通过删除保护框、科学限定语或无限缩小字号来消除报错。

在 /app/work 中执行 `python3 "$S/scripts/compose.py" plan.json proof1`，每次选新目录，失败时不要使用旧文件。检查 proof1 中的 candidate.png、diff.png（白色表示像素有变化）和 layout.json（行、字号、实际变化像素数）。框外像素相同仅说明未越出规划范围。对照原图查看每个框内有无旧字、新字是否完整、周围线和纹理是否延续。通过目视核验后才将候选图复制到约定成图路径，另写 labels_check.json。
