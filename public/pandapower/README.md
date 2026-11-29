# pandapower 配电网算例

这五个算例用于比较配电网稳态交流潮流。两个教程算例提供 pandapower 原生 JSON，三个 CIGRE 算例用指定版本的内置函数在本机生成。网络名称、工厂函数、参数和源码位置见 [cases.json](cases.json)。

| 算例 ID | 工况与用途 | 母线数 | 最低电压 / pu | 外网有功 / MW |
| --- | --- | ---: | ---: | ---: |
| `example-simple` | 110/20 kV，有发电机、静态发电机和开关的基础示例 | 7 | 1.020000 | −6.741115 |
| `example-multivoltage` | 380/110/20/10/0.4 kV，含三绕组变压器与开环中压线路 | 57 | 0.842480 | 120.838108 |
| `cigre-mv` | CIGRE 中压配电网，无分布式电源 | 15 | 0.922980 | 45.045732 |
| `cigre-mv-pv-wind` | 同一中压网接入 8 个光伏单元和 1 个风电单元 | 15 | 0.946916 | 43.196502 |
| `cigre-lv` | CIGRE 低压配电网，含 3 台配变 | 44 | 0.912269 | 0.714929 |

外网有功按 pandapower 的 `res_ext_grid.p_mw` 汇总，正值表示外网向模型供电。母线数按输入设备表计数，包含由闭合母联开关连接的母线。CIGRE 中压两个工况均采用上游实现的 110 kV 外网。表中数值为本仓库复算的运行点。

## 运行

在本目录执行以下命令。已安装该版本及依赖的环境可以直接离线执行第二条命令。

```bash
python -m pip install -r requirements.txt
python run_cases.py
```

选取单一算例并导出计算前的模型：

```bash
python run_cases.py --case cigre-mv-pv-wind --export-dir outputs
```

教程算例默认从 [models](models/) 中的 JSON 载入。执行 `python run_cases.py --from-factory` 可用同版本的官方函数重建教程算例并核对结果。CIGRE 三项均从已安装的软件包构建，运行期间无需下载数据。

## 校验口径

[baseline.csv](baseline.csv) 记录母线、带电母线、线路、双绕组及三绕组变压器、开关和静态发电机数量，以及电压幅值极值和外网交换功率。运行脚本检查上述设备计数，执行平衡交流牛顿潮流，并逐项比较结果。采用直流初始化，计算电压相角，潮流收敛容差为 `1e-8` MVA，关闭 Numba 和 lightsim2grid 加速。基准比较取相对容差 `1e-7`、绝对容差 `1e-6`（按各列单位）。

实测环境为 Python 3.12.0、pandapower 3.5.6、pandas 2.3.3、NumPy 2.4.6、SciPy 1.18.1。

## 来源与许可

- 教程算例采用官方 v3.5.6 实现，源码提交为 `fe517927858f8ffb8ef28db5a15f1a175f57dbbd`。两个模型在保留设备和工况参数的基础上清空潮流解后导出。版权与许可见 [pandapower BSD-3-Clause 声明](LICENSE-pandapower.txt)。[官方教程算例](https://pandapower.readthedocs.io/en/v3.5.6/networks/example.html) · [固定版本源码](https://github.com/e2nIEE/pandapower/blob/fe517927858f8ffb8ef28db5a15f1a175f57dbbd/pandapower/networks/create_examples.py)
- CIGRE 工况引用 pandapower 对 CIGRE Task Force C6.04.02 第 575 号技术手册（2014）的实现。本目录提供函数、参数与实算摘要。原手册由 CIGRE 发布。[pandapower 模型说明](https://pandapower.readthedocs.io/en/v3.5.6/networks/cigre.html) · [固定版本源码](https://github.com/e2nIEE/pandapower/blob/fe517927858f8ffb8ef28db5a15f1a175f57dbbd/pandapower/networks/cigre_networks.py) · [CIGRE TB 575](https://www.e-cigre.org/publications/detail/575-benchmark-systems-for-network-integration-of-renewable-and-distributed-energy-resources.html)

