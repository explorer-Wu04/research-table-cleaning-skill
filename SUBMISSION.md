# 科研数据可视化 · 从图上一个点回到原始记录

## 好任务

如果一组有三条记录、只有两次有效测量，图上的 n 应该写几？均值的误差线能否从那两行复算？同一份数据同时出现在 CSV 和 SQLite，拼接后会不会重复计数？本作品把这些问题落实到每张图的有效记录、统计口径、视觉元素和文件检查上。适用于有数据字典的实验表、调查记录及只读数据库。没有个体值的汇总表不能还原分布或计算个体级误差。

## 好作品

Agent 入口为 [SKILL.md](SKILL.md)。配置、统计假设、颜色与形状、异常路径、导出及维护见 [METHOD.md](METHOD.md)。在案例环境中先检查材料与合同，再以真实字段写 plan.json，运行 scripts/plot.py。Agent 负责案例特有的查询和推断、检查实际成图、撰写解释、输出完整 result.json，最后用 scripts/casecheck.py 检查结构和文件。图形脚本可单独运行，无需账号或在线服务。

**安装与试用**　在本目录执行以下命令。平台优先使用预装环境。以下为本地实测版本，依赖来自 PyPI，SQLite 由 Python 提供。普通 CSV、TSV 和静态 SQLite 无需 Excel 依赖。只读 xlsx 或 xls 时按需安装 openpyxl 3.1 或 xlrd 2.0 系列。默认字体 DejaVu Sans 随 Matplotlib 提供。

```sh
# 本地 Python 3.12.7，在独立环境缺少依赖时执行安装行
python -m pip install numpy==1.26.4 pandas==2.2.2 matplotlib==3.9.2 Pillow==10.4.0
python scripts/plot.py examples/plan.json demo-out
python demo-out/plot.py demo-out/plan.json demo-replay
```

**示例输入**　[demo.csv](examples/demo.csv) 是六条虚构记录。sample 是样本号，batch 是无序组别，dose 是剂量（mg），response 是响应（mV）。[plan.json](examples/plan.json) 指定缺失码 NA，按样本计数，不插补。两个输出目录都要用新路径。

**示例输出，非正式案例**　demo-out/F01/figure.png 展示均值与样本标准差，F02 为按组设形状和颜色的散点图。两个目录均有 PDF、SVG、灰度预览、图注与 audit.json。run.json 的状态为 review，因为 issues.csv 保留了一条缺失事件。两图有效样本量均为 5。A 组 3 条，均值 5 mV，SD 2 mV。B 组 2 条，均值 8 mV，SD 约 2.828 mV。F01 的第二个 marks 项引用记录 4 和 6，回查得到 6 和 10 mV。第 5 条仍在 clean.csv 中。这里的差异只描述示例样本。

## 好效果

**可复算的对照**　在同一份示例上比较两种计数。按 batch 执行 size 得到 A=3、B=3。把 response 的 NA 按配置读为空后对该列 count 得到 A=3、B=2。前一口径适合统计入组数，若直接用于响应均值的图注就会多算 1 条。以下命令可自行核对。

```sh
python -c "import pandas as pd; d=pd.read_csv('examples/demo.csv'); print(d.groupby('batch').response.agg(['size','count','mean','std']))"
```

**验证范围**　本地将示例扩展到七种图，使用快照和随附代码重跑，逐图比较 audit.json 均一致。另用模拟 SQLite 表检查中文日期列、无效字符串、折线断点及非正数对数轴拦截。对临时副本更改图注，哈希检查能定位被改文件。这些检查针对本工具行为。平台保留正式案例与基础 Agent 对照，尚无据此估算的质量增幅、效率增幅或平台分数。

**复用和维护**　当前接口 v1。添加图型时同时扩展字段解析、统计与绘图、元素回读、图注、来源索引和异常测试。回归检查包括每组有效 n、来源键、分箱边界、单位、图形范围、导出尺寸、灰度和重复执行。默认配置可复制修改，图型配色与线型集中在 plot.py 开头。示例不包含正式数据。任何修改都应重新生成完整目录，勿手工修改哈希覆盖的文件。

图件检查方法参考 Kassis T., Agarwal V., He Y., Patel D., Brueckner A. M. (2026). [Scientific Agent Skills: A Library of Procedural Knowledge for Research Agents](https://arxiv.org/abs/2609.00065) 及其 scientific-visualization 技能。本文配套脚本独立编写。
