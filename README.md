# 电力系统算例库

收录电力电量平衡、潮流、最优潮流、短路、状态估计、谐波和机电暂态算例。工程部分保留 TR4 两个阶段的输入、逐时轨迹、网架与结果。共 19 个集合、[75 条算例与工况记录](catalog/cases.json)。同一网络可以有多个独立工况。

**测试仿真引擎**可从[测试覆盖与复算](regression/README.md)进入。10 个新增集合覆盖无功限值、移相与分岛、N−1、优化不可行、储能触限、分相结果、故障端口、坏数据、谐波和暂态稳定；最大交流潮流基准为 PEGASE 9,241 母线。在仓库根目录运行 `python tools/run_regressions.py` 可执行四组仅需 Python 标准库的回归。`--list` 显示全部测试入口。

## 工程与公开基准

| 集合 | 算例与计算范围 | 数据与复算入口 |
| --- | --- | --- |
| [TR4 工程](projects/tr4/) | 6 个全年、4 个短窗调度工况；62 条潮流记录、168 条短路记录 | [完整归档索引](projects/tr4/archives/index.json) · [十工况简表](projects/tr4/scenario_summary.csv) |
| [IEEE 历史输电系统](public/ieee/transmission-sources/) | 14、30、57、118、300 母线 | 华盛顿大学保存的原始 CDF 下载入口、数据缺项说明 |
| [IEEE PES PGLib-OPF](public/ieee/pglib-opf/) | 14、24、30、57、118、300 母线交流最优潮流 | 6 份 MATPOWER v2 模型，v23.07 上游成本与[本地复算结果](verification/ac/) |
| [IEEE PES 配电馈线](public/ieee-feeders/) | 13、34、37、123 节点三相不平衡配电网 | 4 套 EPRI OpenDSS 主文件、依赖、潮流和损耗基准 |
| [MATPOWER 8.1](public/matpower/) | PEGASE 89、ACTIVSg 200/2000，另含 9 个经典模型获取入口 | 3 份原生文件；经典模型按固定版本获取或从本机安装包校验导入 |
| [pandapower 3.5.6](public/pandapower/) | 两个教程网络，CIGRE 中压、中压含风光、低压三个工况 | 2 份原生 JSON、3 个网络构造入口，附电压与外网交换功率基准 |
| [IEC TR 60909-4](public/iec60909/) | 2021 年第 2 版第 5～9 章，另含 pandapower 短路回归 | 5 个官方章节入口；开源实现的三相最大、三相最小、两相最大短路可复算 |
| [五母线转供](examples/rustpower-5bus/) | 3 种接线状态、2 个电压运行点 | 标幺值输入、导纳矩阵和 216 个雅可比元素校核 |
| [微电网失网桥接](examples/microgrid-bridge/) | 15 分钟内并网、储能及柴油机之间的供电切换 | 离网事件输入、固定版本状态机、分电源电量及缺供核账 |

同一母线数可能对应多个版本。例如 IEEE 30 的历史 CDF、MATPOWER 的 `case_ieee30` 和 `case30`、PGLib 的 30 母线最优潮流分别保留，引用或比对时请记录算例 ID 和版本。

## 从算例开始

在仓库根目录运行。第一条命令检验目录和文件指纹，第二条列出短路算例及其入口。TR4 解包约 111 MB；保留 10 份带逐时源荷的编译输入、区间结果和阶段二母线及支路明细。目录核验和解包使用 Python 标准库，各求解器的依赖见相应目录。

```powershell
python -X utf8 tools/validate.py
python -X utf8 tools/validate.py --study short-circuit
python -X utf8 projects/tr4/local_case.py unpack
python -X utf8 projects/tr4/local_case.py verify
```

TR4 的负荷按设计工况构造，光伏采用 PVsyst 典型气象年计算。54 个阶段二潮流断面收敛，8 个断面触发设备容量限制。短路矩阵中，24 条给出典型外网单源三相短路电流，144 条保留待补参数、所缺数据及原因。设备选型或保护校核引用时应同时注明电源贡献范围和运行方式。[TR4 工况与结果口径](projects/tr4/README.md)

## 索引、版本与引用

- [cases.json](catalog/cases.json) 按 ID、集合、研究类型、格式和入口组织记录。`delivery` 表示交付方式：`bundled` 随仓库存储；`generator` 从指定软件版本构造；`reference` 从原发布者或授权出版物获取。`selector` 区分同一文件中的工况、章节或调用参数。
- [schema.json](catalog/schema.json) 定义索引的 JSON Schema；[sha256.json](catalog/sha256.json) 记录仓库文件指纹。TR4 压缩包另附成员级校验，公开模型另附上游版本或文件指纹。
- 增加算例时，沿用所属软件的原生格式，记录数据作者、固定发布版本、源链接及授权条件。写明建模假设、单位、标幺基准、功率正方向、复算命令、参考量和误差容限。编辑索引并将交付文件加入 Git 暂存区后，可运行 `python tools/validate.py --refresh` 更新校验清单。
- 引用时记录仓库提交、算例 ID、上游版本、求解器和运行选项。数据许可按各集合说明和原始文件头执行。IEC 正版报告中的接线图、参数表与标准参考值通过 [IEC 出版页](https://webstore.iec.ch/en/publication/66482) 获取。
