# 输电算例交流复算

从仓库根目录执行下列命令。输入来自 `public/matpower/data` 和 `public/ieee/pglib-opf` 中的九个原始 MATPOWER v2 数值文件。统一运行器中的对应检查项为 `matpower-pglib-ac`。

```bash
python -m pip install -r tools/requirements-power.txt
python verification/ac/check_matpower_ac.py public
```

[ac_baseline.csv](ac_baseline.csv) 记录本次计算的母线数、电压幅值范围、最大有功或无功失配及最优潮流目标值。运行环境为 Python 3.12.0、pandapower 3.5.6、SciPy 1.18.1、NumPy 2.4.6。脚本从文本读取各算例的数值矩阵，并对母线重新编号以建立内部矩阵索引。

- **MATPOWER 的三个算例**采用交流牛顿潮流。发电机有功计划与 PV/平衡母线电压设定取文件原值，PV 母线保持电压控制。最大失配为所有非平衡节点的有功失配及所有 PQ 节点的无功失配绝对值的最大值，收敛门槛为 `1e-6` MW 或 MVAr。
- **PGLib 的六个典型运行工况**调用 pandapower 所含的 PYPOWER 原始内点求解器。保留发电机出力及电压上下限、两端视在功率限制、母线相角差限制及发电成本。求解器返回成功后，脚本重算全部节点有功和无功平衡，并将成本（美元/小时）按五位有效数字与上游 AC 列逐项比对。基准文件提供高精度本地结果，上游表给出参照精度。[PGLib v23.07 官方参考表](https://github.com/power-grid-lib/pglib-opf/blob/dc6be4b2f85ca0e776952ec22cbd4c22396ea5a3/BASELINE.md)

## 基线比对

标准输出为 CSV，各行写出后立即与 `ac_baseline.csv` 同名行比对，判定写到标准错误流。母线数和计算类型须相同，最低、最高电压幅值的绝对差不超过 10⁻⁶ p.u.，最优潮流目标值的相对差不超过 10⁻⁶。两项容差与求解器自身的收敛判据同量级；最大失配只按上述收敛门槛检查，不与基线逐位比较。任一项不符、缺行或多行时以退出码 1 结束。评估其他软件版本时可加 `--no-baseline`，仅输出结果而不比对。

2026-11-30 在 Linux、Python 3.13.18 及 [锁定环境](../../tools/requirements-power.txt)下复算，九个算例的电压极值与基线在 9 位小数上一致，目标值相对差小于 10⁻¹³。
