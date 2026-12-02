# TR4 典型设计参数化算例（八套主接线，七步流程）

在既有 `projects/tr4`（方案 C）之外新建的参数化算例，对应《TR4 结题待完成工作清单｜一次网架、设备选型与继电保护》。
计算工具 pandapower 3.5.6 + Python；独立复算工具 DIgSILENT PowerFactory（脚本已给，**未实测**）。

## 用法

```bash
python run.py --scheme all --workers 4      # 全量，约 45 min（4 核）
python run.py --scheme all --report-only    # 读 runs/ 缓存重出报表
python verify/check_r2.py && python verify/check_modes.py && python verify/check_sc.py && python verify/check_settings.py
```

## 输入

| 文件 | 内容 |
|---|---|
| `schemes/base.json` | 公共参数；没有资料的参数写成 `{"value":…, "interval":[…]}`，每组带 `basis` 说明来源 |
| `schemes/S1…S8.json` | 八套主接线的差异项（电压等级、主变台数容量、联络线、容量、是否并网） |
| `profiles/tr4_shapes_8760.csv` | 负荷、光伏（首年、老化）8760 h 标幺曲线，取自 TR4 负荷 v0.2 与 PVsyst |

## 七步与输出（`results/<方案>/`）

| 步骤 | 模块 | 输出 |
|---|---|---|
| 1 能量层状态机 | `mgflow/energy.py` | `01_energy.json` |
| 2 方式枚举 | `mgflow/modes.py` | `02_modes.csv`、`02_n1.csv` |
| 3 全年时序潮流 | `mgflow/qsts.py` | `03_qsts_summary.csv`、`03_ilmax.csv`（含 N-1） |
| 4 越限处置闭环 | `mgflow/qsts.py` | 汇总表中的 `closure_*`、`net_shed_*`、`unresolved_*` |
| 5 方式定稿与断面 | `mgflow/finalize.py` | `05_mode_set.json`、`05_truth_table.csv`、`05_switching.csv`、`05_sections.json` |
| 6 短路扫描 | `mgflow/sc.py` | `06_fault_levels.csv`、`06_equipment_check.csv` |
| 7 保护判定与整定 | `mgflow/protection.py` | `07_settings.csv`、`07_protection_scheme.csv`、`07_zones.csv`、`07_transient_tasks.csv` |

总览在 `results/overview.csv`，公式目录（50 条）在 `results/formula_catalogue.csv`。

## 主要假设与适用范围

- 电压限值 0.95～1.05 p.u.，支路负载率 ≤ 100%；场景 base 与 stress（负荷 ×1.15、老化光伏、两周阴雨）。
- 方式合法性：单岛且有构网电源、辐射不成环、无空充元件、35 kV 接地点唯一、10 kV 消弧线圈每片一台。
- 短路第一层按 IEC 60909-0:2016 等效电压源法（变流器为 k·I_n 电流源）；第二层为稳态非线性序网
  （跟网无功电流随电压、构网为电抗后电压源加限流、负序抑制或负序导纳两种、负荷按恒阻抗），按参数区间取样。
  最小方式取“只有黑启动储能单元在线、光伏退出”，偏保守。
- 保护系数为行业常用值，**DL/T 584-2017 条款未逐条核对**。
- 稳态工具判不了的内容（孤岛存活、限流持续时间、电动机启动、空充主变、同期）只列任务单，不给结论。
- 柴发默认不投（`diesel.enabled=false`）；S1/S2 保留了 R2 模型的 S–H 线路，图册 1 号图没有这段线路。

## 已定的设计决定（2026-12）

| 决定 | 落实位置 |
|---|---|
| 10 kV 电容器改为 F 点就地补偿 | `base.json` `cap10.bus` |
| 纯离网方案（S2/S4/S6/S8）负荷降到 0.4 倍 | 各方案 `load_mw_per_section` |
| 最小方式按“只有黑启动储能单元在线” | `sc.theta_anchor` |
| 单主变检修方式的切负荷按计划限电 | `base.json` `operation_policy` |
| S1 的 L–F 馈线加大截面（1200→1600 A，等效截面 4/3 倍为假设） | `S1.json` `feeder.LF` |
| 纯离网方案保护按差动 + 电压型 | 各方案 `protection.philosophy` |
| 储能变流器故障期间提供负序电流（规格要求） | `base.json` `pcs.neg_seq`、`pcs.spec_requirements` |

## 验算

| 脚本 | 内容 | 结果 |
|---|---|---|
| `verify/check_r2.py` | S1 模板复现 1 号 R2 的 13 个调压断面 | 最大偏差 1.6e-6 p.u.，越限项数全部一致 |
| `verify/check_modes.py` | S1 合法方式与手工清单逐个比对；S7、S8 计数 | 24/24、4、2，一致 |
| `verify/check_sc.py` | X1 三相、S1 单相手算；与 pandapower `calc_sc` 对拍 | 手算一致；对拍偏差 ≤ 0.13% |
| `verify/check_settings.py` | 电流手算抽查；FX1、T1 一组定值手算 | 一致 |
| 时序潮流内核 | 每 400 h 用 `runpp` 抽查 | 偏差 < 1e-8 p.u. |
| `digsilent/pf_recheck.py` | PowerFactory 建网、逐断面潮流、IEC 60909 三相短路对比 | 未运行 |

## 未覆盖

拓扑库与图纸、设备位号、谐波、可靠性指标、两个投运项目（拉果错、麻米措）对验、评审意见闭合；
第二层短路有少量样本不收敛（见 `overview.csv` 的 `sc_nonconverged`），已从区间中剔除。
