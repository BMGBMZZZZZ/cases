# 两母线 DC-OPF 调度与不可行判别

四个原创工况共用 A、B 两个母线。A 侧机组 GA 的线性边际成本为 20 USD/MWh，B 侧机组 GB 为 50 USD/MWh。固定需求全部位于 B，不允许切负荷，机组最小有功均为零。算例采用无损 DC 潮流，支路电抗 0.1 p.u.、基准容量 100 MVA、A 侧参考角 0°。[输入](cases.json) · [手算参考结果](expected.json)

| 工况 | B 负荷 / 线路限额（MW） | GA / GB 上限（MW） | 最优出力 GA / GB（MW） | 成本（USD/h） | 判据 |
|---|---|---|---|---:|---|
| `uncongested` | 90 / 100 | 120 / 60 | 90 / 0 | 1,800 | AB 送 90 MW，B 相角 −5.156620°；A、B 节点边际电价均为 20 USD/MWh |
| `congested` | 90 / 60 | 120 / 60 | 60 / 30 | 2,700 | 线路正向限额生效，B 相角 −3.437747°；A、B 电价分别为 20、50 USD/MWh |
| `infeasible-transfer` | 130 / 60 | 120 / 60 | 无可行调度 | — | 装机合计 180 MW，B 最大可得 60+60=120 MW，缺口 10 MW |
| `infeasible-generation` | 90 / 100 | 40 / 35 | 无可行调度 | — | 两机最多供应 75 MW，缺口 15 MW，线路未构成瓶颈 |

## 方程与验收

取 AB 潮流 $f$ 以 A→B 为正，$P_A$、$P_B$ 表示机组有功，$D_A$、$D_B$ 表示母线负荷。两端有功平衡为 $P_A-f=D_A$、$P_B+f=D_B$，潮流方程为 $f=(100/0.1)(\theta_A-\theta_B)$，相角以弧度代入。约束包括线路双向有功限额以及发电上下限。目标为最小化 $20P_A+50P_B$。节点边际电价取各母线需求增加 1 MW 对最优小时成本的局部一阶增量。

手算时先用低成本 GA 满足 B 的需求，达到任一线路或发电上限后再由 GB 补足。容量不足时，主问题状态为 `infeasible` 且 `solution` 必须为 `null`。另建允许削减 B 负荷的线性规划，求得最小缺口 `minimum_shortfall_mw`，以区分约束冲突的程度。这个诊断量不会产生主问题的调度、潮流或电价。

[verify.py](verify.py) 在独立的四变量线性模型中调用 SciPy 的 HiGHS 求解，比较调度、潮流、母线角、电价、成本、限额状态与缺口。四个工况依次求解后，再次运行首个可行工况检查恢复。数值绝对容差为各字段原单位的 $10^{-6}$。本目录不设交流电压幅值、无功限制和交流损耗。复算使用的 SciPy 版本为 1.18.1。

从仓库根目录运行下列命令。第一条需要 SciPy；第二条仅需 Python 标准库，外部引擎的文件字段须与 `expected.json` 对应。

```sh
python regression/dispatch-opf/verify.py
python regression/dispatch-opf/verify.py --results my-dispatch-results.json
```

