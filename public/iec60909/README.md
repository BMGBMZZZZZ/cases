# IEC TR 60909-4 短路算例

## 官方算例入口

**IEC TR 60909-4:2021（第 2 版，2021-06-24）** 给出在 50 Hz、60 Hz 三相交流系统中应用 IEC 60909-0 的计算示例。选择校核对象时应记录版次和章号。官方模型参数、接线图和对照表可从 IEC 出版物获取；本目录收录官方索引。[IEC 出版页](https://webstore.iec.ch/en/publication/66482) · [IEC 版权说明](https://webstore.iec.ch/en/copyright)

| 2021 版章号 | 算例 | 适合核对的内容 |
| --- | --- | --- |
| 5 | 低压系统 | 低压短路电流计算 |
| 6 | 含异步电动机的中压系统 | 电动机对短路电流的贡献 |
| 7 | 发电机组及厂用网络 | 机组和多组厂用电动机的建模 |
| 8 | 风电机组 | 风电机组的短路电流计算 |
| 9 | 多电压等级高压试验网络 | 在同一网络中逐故障点比对数字程序与报告结果 |

第 4 章给出序网络建模背景。旧版数据请注明 IEC TR 60909-4:2000。2021 版修订了旧算例，并增加风电机组算例。[2000 版记录](https://webstore.iec.ch/en/publication/3892)

## 可运行的 pandapower 回归算例

`run_checks.py` 调用 pandapower 3.5.6 上游 `iec_60909_4()` 网络及其测试断言，用于复核本机求解器在多电压等级、含发电机及电动机网络中的表现。与 2021 版第 9 章主题对应。上游测试结果仅代表该软件模型；按 IEC 正式验算时，应使用授权版报告中的数据和参照结果。

从仓库根目录运行：

```shell
python -m pip install "pandapower==3.5.6" "pytest==9.2.0"
python public/iec60909/run_checks.py
```

默认读取固定 Git 提交的单个测试文件，然后校验 SHA-256。已有该文件时可断网运行：

```shell
python public/iec60909/run_checks.py --source /path/to/test_iec60909_4.py
```

上游提交为 `fe517927858f8ffb8ef28db5a15f1a175f57dbbd`。测试文件的 SHA-256 为 `b3d84b681b14824942b13ed36ab0be3586f1b6566d85676a45c03a0c0ee14c48`（LF 换行）。仓库中保留调用脚本，上游模型与断言来自同一版本。[测试文件](https://github.com/e2nIEE/pandapower/blob/fe517927858f8ffb8ef28db5a15f1a175f57dbbd/pandapower/test/shortcircuit/test_iec60909_4.py) · [pandapower BSD-3-Clause 许可证](https://github.com/e2nIEE/pandapower/blob/fe517927858f8ffb8ef28db5a15f1a175f57dbbd/LICENSE)

| 故障工况 | 上游测试检查的量 | 本次结果 |
| --- | --- | --- |
| 三相，最大 | 初始对称短路电流、峰值电流、短路容量 | 通过 |
| 三相，最小 | 初始对称短路电流；采用上游测试给定的线路终温、外部电网最小短路容量 | 通过 |
| 两相，最大 | 初始短路电流、峰值电流、短路容量 | 通过 |
| 单相接地，最大 | 近发电机故障，上游对该测试设置跳过标记 | 跳过 |

2026-11-29 在 Windows、Python 3.12.0、pandapower 3.5.6、pytest 9.2.0 下执行。三个通过项均运行了短路求解并与上游断言比较。求解器对本模型中变压器额定电压与母线电压不一致时的故障电压、支路功率给出适用范围提示；这两类输出不在表中检查范围。
