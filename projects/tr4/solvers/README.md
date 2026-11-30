# TR4 复算

以下命令均在 `projects/tr4` 下运行。先用 `python local_case.py unpack` 解包输入及用于对照的冻结结果。两个入口均接收新的输出目录，原始对照结果可用于反复验算。

## 阶段一　微电网时序电力电量平衡

需要 Python 3.10+、Node.js 22+。阶段一输入已编译，直接送入和原工程一致的 Node 引擎。短时窗口可先运行 S1，全量命令覆盖 S0～S7 和两个同窗基准。

```sh
python solvers/tr4-phase1/replay.py --case S1_Cloudy_Week --output ../tr4-s1-run
python solvers/tr4-phase1/replay.py --output ../tr4-phase1-all
```

[engine-source.zip](tr4-phase1/engine-source.zip) 保存从 EL-grid `phase1_v2/engine/runner.cjs` 递归引用的 CommonJS 源码、三份冻结模型和 HiGHS 版本清单，共 62 个文件。保留原始字节，以便匹配引擎对模型的 SHA-256 校验。运行时提取到临时目录，首次使用的外部包为 MIT 许可的 `highs@1.15.4`。每次执行先校验压缩包和运行时文件，再逐工况校验结束时间覆盖长度、负荷、实供、物理缺供、关键负荷缺供、进出网、光伏实发和储能充放电量共 10 项。每个工况输出 `summary.json`、`hourly.csv`、`intervals.json.gz` 和状态转换等文件。

命令默认从 npm 下载固定版本的 HiGHS 发布包。离线复算可在任意联网设备下载，再传入参数 `--highs-archive path/to/highs-1.15.4.tgz`。包的 SHA-256 为 `a4a0b519778019c0ac31a66358348e4361afc5576576cad782e606633281def1`。[HiGHS 发布包](https://registry.npmjs.org/highs/-/highs-1.15.4.tgz)

## 阶段二　断面潮流与短路筛查

原批次使用 Python 3.12、pandapower 3.5.6。建议在独立 Python 环境中安装锁定的直接依赖。执行器将复算冻结的断面和外网三相短路，并与发布的结果逐项比较。

```sh
python -m pip install -r solvers/tr4-phase2/requirements.txt
python solvers/tr4-phase2/replay.py --output ../tr4-phase2-run
```

建模函数调用 `pp.runpp` 时未指定潮流后端。pandapower 默认 `lightsim2grid="auto"`，环境中装有 lightsim2grid 时会自动改用该后端，因此依赖清单将其列为注释中的可选项。2026-11-30 分别在装与不装 lightsim2grid 1.3.1 的环境中复算，两者均通过；62 个断面汇总、1,296 行母线和 1,080 行支路结果的最大差值不超过 10⁻¹⁰，168 行短路矩阵一致。

- **潮流。** [建模代码](tr4-phase2/build_pandapower.py)取自 EL-grid 方案 C 的 `build_pandapower.py`，设备建模、开关初态和源荷还原沿用原模型。[断面求解代码](tr4-phase2/power_flow.py)取自阶段二 `工程/power_flow.py`。入口读取 62 个映射工况，计算 54 个获准断面的平衡交流潮流，对照 PCC P/Q、负荷、损耗、电压、设备负载率等 9 项指标及各母线电压；其余 8 项保留超容量状态。输出工况、母线、支路、PCC、电源和负荷逐项结果。
- **短路。** 读取历史 168 行工况矩阵，两种主供接线分别执行最大、最小外网等值。保留原线路电阻和温度，切除电机、储能及其他站内电源，核对六个 10/35 kV 母线的三相金属性短路 `ikss_ka`、峰值电流及短路容量，共 24 项。其余 144 行保留参数待核状态。在 `short_circuit_matrix.csv` 可按工况 ID 对照，在 `verification.json` 可查看本轮覆盖数。
- **对照范围。** 发布的阶段二参考结果来自 PowerSim 候选工具。此处采用 pandapower 的公共求解接口和原工程的建模函数，执行相同冻结输入及复算容差。历史候选工具的界面、用户目录和本机配置没有运行依赖。

两阶段均支持 `--data <解包后的阶段目录>`，分别指定包含 `inputs/` 或 `mapped_inputs/` 的目录。

统一运行器的 `tr4-archive`、`tr4-phase1` 和 `tr4-phase2` 三项分别对应解包校验、阶段一全部 10 个工况和阶段二全部断面。每项先在临时目录完整解包，运行结束后删除，不改动 `projects/tr4/data/`。
