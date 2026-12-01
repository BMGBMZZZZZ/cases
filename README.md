# 电力系统算例库

收录电力电量平衡、潮流、最优潮流、短路与开断校核、保护灵敏度、电动机起动、状态估计、谐波、机电暂态及 AIDC 供电并网算例。工程部分保留 TR4 两个阶段的输入、逐时轨迹、网架与结果。共 24 个集合、[93 条算例与工况记录](catalog/cases.json)。同一网络可以有多个独立工况。

**测试仿真引擎**可从[测试覆盖与复算](regression/README.md)进入。15 个回归集合覆盖无功限值、移相与分岛、N−1、优化不可行、储能触限、分相结果、故障端口、坏数据、谐波、暂态稳定、限流逆变器故障与保护灵敏度、电容器谐振与电抗率、光储微电网经联结组与接地方式的不对称短路及开断校核、孤网电动机起动与构网储能限流，以及 AIDC 的中压 2N 转供、大负荷暂降穿越和 GPU 负荷振荡；最大交流潮流基准为 PEGASE 9,241 母线。PowerFactory 等只能导出表格的引擎，可用 [results_csv.py](tools/results_csv.py) 把参考结果转成 CSV 模板，填值后比对。全库 37 项可执行检查由 `tools/run_regressions.py` 统一调度，见[复算与体检](#复算与体检)。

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

## 复算与体检

`tools/run_regressions.py` 可从任意目录调度全库 37 项检查。某项失败时继续执行其余项，最后以非零退出码汇总。无参数时运行 15 项仅需 Python 3.10+ 标准库的快速检查；`--all` 运行全部，`--without` 按依赖排除，`--suite` 指定若干项，`--list` 列出每项的依赖和入口。

| 依赖 | 检查项 | 内容 |
| --- | --- | --- |
| Python 3.10+ 标准库（默认） | `catalog` `ac-limits` `faults` `harmonics` `smib` `rustpower-5bus` `feeder-blobs` `ibr-protection` `capacitor-resonance` `aidc-mv-2n` `aidc-ride-through` `aidc-gpu-oscillation` `microgrid-sc` `motor-starting` `results-csv` | 索引与 SHA-256 清单；交流限值与分岛；序网短路与保护端口；谐波相量；单机首摆；雅可比稀疏结构；IEEE 馈线上游文件；限流逆变器故障与保护灵敏度；电容器谐振与电抗率；AIDC 主接线、暂降穿越与负荷振荡；微电网不对称短路与开断校核；孤网电动机起动；全部参考文件的 CSV 往返 |
| Python 标准库 | `tr4-archive` | 解包 TR4 全部 123 个成员并逐一校验，临时占用约 111 MB |
| Node.js 22+ | `storage` `tr4-phase1` `microgrid-bridge` | 储能边界；TR4 阶段一 10 个工况重放，首次联网下载 HiGHS 或用 `--highs-archive` 指定本地包；失网桥接，用 `--fsm-mg` 指向固定版本的执行器检出 |
| pandapower 3.5.6 环境 | `dc-contingency` `dispatch-opf` `state-estimation` `large-ac` `faults-pandapower` `ibr-protection-pandapower` `capacitor-resonance-dss` `aidc-mv-2n-pandapower` `microgrid-sc-pandapower` `microgrid-sc-dss` `motor-starting-pandapower` `matpower-pglib-ac` `pandapower-networks` `iec60909-4` `tr4-phase2` | 分布因子与 N−1；DC-OPF；状态估计；PEGASE 9,241 母线；序网短路、限流逆变器短路、AIDC 主接线潮流与短路、微电网短路、电动机起动运行点的交叉核对；电容器谐振和微电网不对称短路的 DSS-Extensions 独立求解；MATPOWER 与 PGLib 交流复算；教程与 CIGRE 网络；IEC TR 60909-4 回归，联网读取上游测试文件或用 `--iec-source` 指定本地文件；TR4 阶段二潮流与短路 |
| ANDES 2.0.0 环境 | `kundur` | Kundur 双区域四机故障轨迹 |
| Windows 与 EPRI OpenDSS COM | `harmonics-opendss` `ieee13-opendss` | OpenDSS 谐波与 IEEE 13 逐相复算 |

两类 Python 环境的锁定版本见 [requirements-power.txt](tools/requirements-power.txt) 和 [requirements-andes.txt](tools/requirements-andes.txt)。ANDES 会自行解析 NumPy、pandas 版本，宜与 pandapower 分装。以下为 Linux 示例；Windows 的解释器位于 `.venv-power\Scripts\python.exe`。

```sh
python -m venv .venv-power
.venv-power/bin/python -m pip install -r tools/requirements-power.txt
python -m venv .venv-andes
.venv-andes/bin/python -m pip install -r tools/requirements-andes.txt
python tools/run_regressions.py --all --without opendss --power-python .venv-power/bin/python --andes-python .venv-andes/bin/python --fsm-mg ../fsm-mg
```

2026-11-30 在 Linux、Python 3.13.18、Node.js 22.23.5 和上述锁定环境下执行 `--all`：需要 Windows COM 的两项和需要 fsm-mg 检出的一项未运行，其余 34 项全部通过，耗时约 101 s，其中 TR4 两阶段复算分别约 21 s 和 22 s。修改任何受控文件后，`catalog` 会因 SHA-256 不符而失败；确认改动后按下节刷新清单。

## 索引、版本与引用

- [cases.json](catalog/cases.json) 按 ID、集合、研究类型、格式和入口组织记录。`delivery` 表示交付方式：`bundled` 随仓库存储；`generator` 从指定软件版本构造；`reference` 从原发布者或授权出版物获取。`selector` 区分同一文件中的工况、章节或调用参数。
- [schema.json](catalog/schema.json) 定义索引的 JSON Schema；[sha256.json](catalog/sha256.json) 记录仓库文件指纹。TR4 压缩包另附成员级校验，公开模型另附上游版本或文件指纹。
- 增加算例时，沿用所属软件的原生格式，记录数据作者、固定发布版本、源链接及授权条件。写明建模假设、单位、标幺基准、功率正方向、复算命令、参考量和误差容限。编辑索引并将交付文件加入 Git 暂存区后，可运行 `python tools/validate.py --refresh` 更新校验清单。
- 引用时记录仓库提交、算例 ID、上游版本、求解器和运行选项。数据许可按各集合说明和原始文件头执行。IEC 正版报告中的接线图、参数表与标准参考值通过 [IEC 出版页](https://webstore.iec.ch/en/publication/66482) 获取。
