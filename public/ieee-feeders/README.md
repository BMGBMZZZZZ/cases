# IEEE PES 配电测试馈线

收录 IEEE PES 13、34、37 和 123 节点径向配电测试馈线的 EPRI OpenDSS 实现。四组模型用于三相不平衡稳态潮流和软件回归。IEEE 工作组给出基准说明与参考解，EPRI 发布可运行的 DSS 模型。[IEEE PES 馈线目录](https://cmte.ieee.org/pes-testfeeders/resources/) · [EPRI 对算例目录的说明](https://opendss.epri.com/ExamplesDocsandTestCases.html)

| IEEE 算例 | OpenDSS 主文件（相对本目录） | OpenDSS 母线数 | 电源注入 kW | 电源注入 kvar | 全网有功损耗 kW |
| --- | --- | ---: | ---: | ---: | ---: |
| 13 节点 | [IEEE13Nodeckt.dss](models/13Bus/IEEE13Nodeckt.dss) | 16 | 3567.054 | 1736.440 | 112.392 |
| 34 节点 Mod 1 | [ieee34Mod1.dss](models/34Bus/ieee34Mod1.dss) | 37 | 2047.039 | 283.280 | 273.507 |
| 37 节点 | [ieee37.dss](models/37Bus/ieee37.dss) | 39 | 2588.352 | 1572.555 | 152.345 |
| 123 节点 | [IEEE123Master.dss](models/123Bus/IEEE123Master.dss) | 132 | 3615.242 | 1311.515 | 95.977 |

表中数据取自 2026-11-29 的 EPRI OpenDSS 11.0.0.1（64 位）快照潮流，四例均收敛。OpenDSS 的母线计数包含电源、调压器等附加母线。电源注入按供给馈线为正，全网有功损耗取自求解器的 `ActiveCircuit.Losses[0] / 1000`。原模型保留各自的调压器控制方式。与论文的潮流解对照时，需要核对分接位置和控制状态。

## 复算

下载完整子目录，启动 OpenDSS。以下示例使用 Windows，将路径替换为本机主文件的绝对路径。其他三个算例按表中主文件切换。命令末行显示当前算例的潮流结果。

```text
Clear
Compile "C:\cases\public\ieee-feeders\models\13Bus\IEEE13Nodeckt.dss"
Solve
Summary
```

在仓库根目录运行 `python public/ieee-feeders/verify.py`，可离线核对 14 份模型文件和 1 份许可证的 Git blob 标识。上游文件使用各自原始换行。13 和 34 节点目录中的 `IEEELineCodes.dss` 依主文件引用统一了扩展名大小写，文件内容保持上游字节。34 和 123 节点目录另附原始母线坐标，进行稳态求解时可保留默认坐标设置。

## 版本与许可

模型取自 OpenDSS SVN r3364，使用 DSS-Extensions 保存上游原始版本的 `opendss-official-svn` 分支快照。上游提交为 `2f65ebd3ea21546102fc96345fc0cee7bcf33537`。每个文件的上游路径、Git blob 标识和潮流回归数值均列在 [manifest.json](manifest.json)。EPRI 模型按 BSD-3-Clause 分发，完整声明见 [LICENSE-EPRI.txt](LICENSE-EPRI.txt)。[上游 SVN](https://svn.code.sf.net/p/electricdss/code/trunk/) · [固定版本源文件](https://github.com/dss-extensions/electricdss-tst/tree/2f65ebd3ea21546102fc96345fc0cee7bcf33537/Version8/Distrib/IEEETestCases) · [镜像分支说明](https://github.com/dss-extensions/electricdss-tst#readme)
