# 并网微电网失网后的储能桥接

15 分钟合成回放，负荷恒为 1.20 MW。第 4 分钟并网开关断开，储能立即接管。第 12 分钟柴油机通过实际带载反馈后供给 0.60 MW，储能承担余下负荷。本例用于验证设备反馈、供电电源切换及电量核账。

[scenario.json](scenario.json) 保留同一所有者 `fsm-mg` 工程中的合成输入。上游说明记录了 EL-grid 早期 EMS 示例的来源。[固定版本的输入](https://github.com/BMGBMZZZZZ/fsm-mg/blob/858a172e6e63edbfabe4c16358fe05834d77d368/examples/grid-loss-bridge.json) · [上游取材说明](https://github.com/BMGBMZZZZZ/fsm-mg/blob/858a172e6e63edbfabe4c16358fe05834d77d368/docs/provenance.md)

在 `cases` 仓库根目录安装执行器并复算，需要 Git、Node.js 22+ 和 Python 3。已有同一版本执行器的读者可直接执行最后一行。回放本身仅使用 Node.js 内置模块。

```sh
git clone https://github.com/BMGBMZZZZZ/fsm-mg.git ../fsm-mg
git -C ../fsm-mg checkout --detach 858a172e6e63edbfabe4c16358fe05834d77d368
python examples/microgrid-bridge/verify.py ../fsm-mg
```

[expected.json](expected.json) 给出电量、终态和柴油实际带载时刻。并网供电 0.08 MWh，储能放电 0.19 MWh，柴油发电 0.03 MWh，合计供电 0.30 MWh；物理缺供电量为零。

在统一运行器中，本例对应 `microgrid-bridge`，须用 `--fsm-mg ../fsm-mg` 指定上述检出。未指定时，`--all` 会跳过本例并在汇总中注明。

本例只核对状态转换时刻和电量账，并假设储能在失网瞬间无缝接管。失网检测时间、PCC 开关分闸时间、储能构网能力和负荷阶跃承受能力、切换过程中的电压与频率暂态都不在核对范围内。并网型 DER 的非计划孤岛防护和计划孤岛的切换要求分别见 IEEE 1547-2018 和 IEEE 2030.7-2017 等标准，相关时序需要另配机电或电磁暂态模型核对。
