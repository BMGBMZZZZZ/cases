# IEEE 13 节点馈线的分相电压回归

本项直接调用仓库内[IEEE 13 节点 OpenDSS 模型](../../public/ieee-feeders/models/13Bus/IEEE13Nodeckt.dss)，检验不平衡潮流、缺相连接和调压器控制。该模型由 EPRI 发布，[馈线清单](../../public/ieee-feeders/manifest.json)记录 SVN r3364 与输入文件校验值。

## 结果口径

[reference.json](reference.json) 是 EPRI OpenDSS 11.0.0.1（64 位）执行原模型并再次 `Solve` 的快照结果。源模型的调压器自动控制保持启用。16 条母线含电源、调压器等建模节点，共 41 个实际存在的非地相节点。采用母线对地 RMS 电压、基于该母线标称相电压的 p.u. 值，以及相对模型电压源的绝对相角（度）。每条记录同时给出母线、OpenDSS 电气节点号与相别，映射为 1→A、2→B、3→C。

| 核查位置 | 实际相别 | 回归值 |
| --- | --- | --- |
| 611 | C | 0.960843 p.u. |
| 652 | A | 0.975334 p.u. |
| 645、646 | B、C | 保留两个节点，无 A 相记录 |
| 684 | A、C | 0.980873、0.962859 p.u. |
| 675 | A、B、C | 0.976273、1.042631、0.962955 p.u. |
| 调压器 Reg1、Reg2、Reg3 | 三台独立控制 | 第 2 绕组分别为 +9、+6、+9 档，变比分别为 1.05625、1.03750、1.05625 |

IEEE 原始报告说明了基准电压与调压档位的发布口径。本目录数值由上述 EPRI 模型实算。该模型注释还给出了用于对齐出版物的固定分接头选项，其控制条件与此处的自动调压不同。进行跨工具对照时应对齐控制模式、电源相角、低压侧基准和相别。[IEEE 工作组原始说明](https://ewh.ieee.org/soc/pes/dsacom/testfeeders/testfeeders.pdf)

## 复算

在仓库根目录、已注册 EPRI OpenDSS COM 的 Windows PowerShell 环境运行。输出路径可以替换为已有目录下的其他文件。Python 比对脚本只使用标准库。

```powershell
.\regression\ieee13-phase\solve.ps1 -Output "$PWD/ieee13-result.json"
python regression/ieee13-phase/verify.py ieee13-result.json
```

其他求解器可按参考文件字段输出候选 JSON。比较时按母线和电气节点号关联，行序自由。缺相应省略，补零、漏相、重复节点或错贴相别均会判定失败。电压幅值容差为 0.01 V 和 $10^{-6}$ p.u.，相角使用跨越 ±180° 的最短角差，容差 $10^{-4}$°。调压器档位与绕组须逐项相同，变比绝对容差 $10^{-8}$。
