# 暂态稳定回归算例

| 算例 | 输入与扰动 | 校验对象 |
| --- | --- | --- |
| [ANDES Kundur 双区域四机](andes-kundur/) | 固定版本上游工作簿，5 号母线发生 100 ms 三相短路 | 4 台同步机的转速和相对功角轨迹 |
| [单机无穷大母线](smib/) | 50 Hz 经典摆动方程，同一故障分别在 120 和 220 ms 切除 | 两种首摆状态、切除临界角和临界时间 |

## Kundur 双区域四机

本例执行 ANDES 2.0.0 官方时域仿真教程中 5 号母线的三相接地故障。版本随包提供的网络含 10 个母线、15 条线路/变压器支路，及 4 台配置 TGOV1 和 EXDC2 的 GENROU 同步机。禁用工作簿预设的 2 s 线路开断事件，1.0 s 投入短路，1.1 s 清除，积分到 5 s。故障模型采用教程默认的 0 pu 电阻和 1e-6 pu 电抗。[上游工作簿](https://github.com/CURENT/andes/blob/v2.0.0/andes/cases/kundur/kundur_full.xlsx) · [官方时域仿真教程](https://docs.andes.app/en/v2.0.0/tutorials/04-time-domain.html) · [项目许可](https://github.com/CURENT/andes/blob/v2.0.0/LICENSE)

在仓库根目录安装固定版本后运行。求解器读取安装包附带的原始输入，并校验 [case.json](andes-kundur/case.json) 中的 SHA-256。Git blob 为 `b0e67c72290f0210df108fac75e5e76cf865233c`。首轮安装和方程代码生成后可离线复算。

```sh
python -m pip install andes==2.0.0
python regression/transient-stability/andes-kundur/replay.py
```

[expected.csv](andes-kundur/expected.csv) 保存本仓库在固定模型与求解器上生成的黄金轨迹。为适配自适应步长，对解算状态在 11 个时刻线性取样。每个机组记录转速标幺值和相对第 1 台机的电气功角（度），共 88 个数值。比如 1.25 s 时机组 3 的转速为 1.00303947 pu，相对角为 −44.357974°。回归容差为转速 0.00004 pu、角度 0.12°。可添加 `--output samples.csv` 导出本次采样结果。

## 单机无穷大母线

[输入参数](smib/case.json)为本仓库独立构造的教学算例。机械功率为 0.8 pu，惯性常数为 4 s，故障前、故障中、切除后的最大传输功率分别为 1.6、0 和 1.2 pu。忽略阻尼，故障于稳态时刻 0 投入。摆动方程使用电气弧度和秒，功率以同一台机容量为基准。

```math
\ddot{\delta}=\frac{2\pi f}{2H}\left(P_m-P_{\max}\sin\delta\right).
```

[replay.py](smib/replay.py) 以 1 ms 步长使用四阶 Runge–Kutta 法积分，最后一步精确对齐切除时刻。首摆内速度从正变负判为稳定；越过故障后不稳定平衡角且速度仍为正判为失稳。脚本独立使用等面积法、故障段恒加速度解析式和故障后能量积分校核，并以二分法测得临界故障持续时间区间。该零阻尼算例的稳定工况会继续振荡。[等面积判据与临界切除时间，NPTEL 第 2 章](https://archive.nptel.ac.in/content/storage2/courses/108106026/chapter2.pdf)

```sh
python regression/transient-stability/smib/replay.py
```

该入口仅使用 Python 3.10+ 标准库。初始功角 30°，临界切除角 59.103545°，临界切除时间的解析值 179.825673 ms，落在时域仿真得到的 179.815674～179.833984 ms 内。120 ms 切除后首摆最高 84.1777°。220 ms 切除后转子越过 138.189685° 时，其相对同步速度偏差为 +0.0148354 pu。可添加 `--output result.json` 保存本次结果。[解析参考值](smib/expected.json)
