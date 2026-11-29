# TR4 微电网工程算例

本目录发布 2026-11-25 冻结的阶段一 V2.0 复算输入与结果，以及由其运行轨迹生成的阶段二网架、断面和计算结果。项目负荷根据设计工况构造，光伏按典型气象年计算。源文件的时序分类为 `synthetic_derived`。

| 计算 | 输入规模 | 结果 |
| --- | --- | --- |
| 逐时调度和电量平衡 | 6 个全年工况、4 个带预热的短窗工况 | 全部 10 个完成，保留逐时功率、区间积分、SOC、事件与状态转换 |
| 交流潮流 | 51 个物理区间经标签和设备容量映射组成 62 个断面算例 | 54 个收敛、8 个因设备容量拦截，附各母线与支路明细 |
| 短路筛查 | 两种外网主供、孤网及多个故障类别，共 168 条工况记录 | 24 条外网单源三相短路有数值，144 条保留缺失参数和原因 |

## 解包及复算

从仓库根目录运行以下命令。解包使用 Python 3.9+ 标准库，在 `projects/tr4/data/` 还原输入与结果，逐一校验归档及文件 SHA-256。可以在子命令前传入 `--data PATH` 指定另一空目录。

```powershell
python -X utf8 projects/tr4/local_case.py unpack
python -X utf8 projects/tr4/local_case.py verify
```

阶段一可先跑一周工况，或把 `--case` 改为 `all` 重跑全部十个。阶段二复算已冻结的潮流和短路断面。两组脚本均接受单独的输出目录。依赖与运行选项见[阶段一求解器](solvers/tr4-phase1/)及[阶段二求解器](solvers/tr4-phase2/)。

```powershell
python -X utf8 projects/tr4/solvers/tr4-phase1/replay.py --case S1_Cloudy_Week --output tr4-replay-phase1
python -X utf8 projects/tr4/solvers/tr4-phase2/replay.py --output tr4-replay-phase2
```

只核对四个 pandapower 快照时，在安装了 pandapower 3.5.6 的 Python 3.12 环境运行下式。该项对所有带电母线电压逐一比较，绝对容差 10⁻⁶ p.u.。

```powershell
python -X utf8 projects/tr4/local_case.py models
```

## 数据位置

[归档索引](archives/index.json)按压缩包列出全部成员的路径、字节数、SHA-256。每个 `.tar.xz` 均可单独打开。下列路径均相对于解包目录。

| 路径 | 内容 |
| --- | --- |
| `phase1/inputs/` | 10 个编译输入，每份含时间窗口、逐时分组源荷、控制与设备参数 |
| `phase1/source/` | 负荷日历与逐时设计曲线，PVsyst 首年与老化年 8,760 h 发电、逆变器输出及限功率损失。原始气象序列和报表页眉省略 |
| `phase1/cases/<ID>/` | 逐时 CSV、压缩区间 JSON、工况汇总、状态转换，S4 另附事件组装 |
| `phase1/reference/` | 正式时段核验结果、270 项历史对照及审计明细。`historical/` 下有阶段二标签选取依据 |
| `phase2/topology/`、`phase2/models/` | 方案 C 结构化设备和拓扑、运行方式、设备编号映射、4 个 pandapower AC 快照 |
| `phase2/mapped_inputs/` | 62 个断面算例、源荷分配、索引与逐标签核对记录 |
| `phase2/power_flow/` | 断面、母线、支路、外网、电源和负荷结果，含历史对照与限额筛查 |
| `phase2/short_circuit/` | 全部 168 条工况和 24 个实算结果、原始求解器数据与核查 |
| `phase2/historical/` | 阶段二首轮冻结结果与断面，含 N−1 参照资料。与 V2.0 批次分目录保存 |
| `phase2/independent_verification.json` | 阶段衔接、潮流及短路批次核查摘要 |

本包保留计算输入、设备参数及结果。人员信息、绝对工作路径、内部报告和演示文档已剔除。冻结的技术哈希用于追溯归档原件。两份阶段一元数据中的人员目录已改为相对路径，发布字节的哈希以本目录归档索引为准。

## 工况与结果口径

[简表](scenario_summary.csv)按正式窗口列出需求供电率、购电量占需求电量、已利用光伏占可用光伏和缺供占比。完整 MW、MWh 和 SOC 见解包后的 `phase1/reference/verified_summary.csv`。购电有功为正，储能放电为正，母线电压单位 p.u.，初始对称短路电流单位 kA。

| 工况 | 含义 | 正式统计时长 |
| --- | --- | ---: |
| S0 | 首年基准 | 8,760 h |
| S1、S1 同期基准 | 阴雨重载周及同期对照 | 各 168 h |
| S2、S2 同期基准 | 晴空轻载周及同期对照 | 各 168 h |
| S3 | 远景负荷及老化光伏，购电上限 26 MW | 8,760 h |
| S4 | 失网、孤网接管、复网及光伏降额 | 8,760 h |
| S5 | 单独施加光伏老化 | 8,760 h |
| S6 | 单独施加负荷增长 | 8,760 h |
| S7 | 与 S3 同源荷，购电上限提高至 30 MW | 8,760 h |

时间步长为 1 h，项目时钟采用 UTC+02:00。PVsyst 电气源表沿用典型气象年 1990 的日期标签。编译输入按月、日、小时与 2026 年设计负荷对齐。四个短窗工况均另有 72 h 预热。S4 的冻结口径将显式降额从可用光伏及弃光电量中扣除。阶段二的短路数值使用典型外网等值，全源与不对称故障仍需电机和变流器故障模型、负序及零序参数、接地边界。

## 从原工程比对

持有已有 EL-grid 工作区的使用者也可按[原件映射清单](manifest.json)导入 25 份关键文件，对比其时间轴、270 项历史核验、潮流与短路状态。该轻量导入适合对照版本。完整发布包使用 `unpack` 解包。

```powershell
python -X utf8 projects/tr4/local_case.py --data tr4-local-check import D:/projects/EL-grid
python -X utf8 projects/tr4/local_case.py --data tr4-local-check verify
```

公开整理范围覆盖本算例的数值复算。项目资料的使用权随原始授权，第三方求解器按各自许可使用。
