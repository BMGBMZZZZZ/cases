# 经典 IEEE 输电系统的原始 CDF

华盛顿大学 Power Systems Test Case Archive 保存了历史潮流案例的定宽 IEEE Common Data Format 文件。下表提供五个归档页面和对应原始文本入口。下载时保留原始空格与行宽，按归档的 CDF 字段定义读取。[归档索引](https://labs.ece.uw.edu/pstca/index.html) · [CDF 列定义](https://labs.ece.uw.edu/pstca/formats/cdf.txt) · [归档用途说明](https://labs.ece.uw.edu/pstca/pg_tcaintro.htm)

| 系统 | 归档说明 | 原始数据 | 使用时关注 |
|---|---|---|---|
| IEEE 14 | [案例页](https://labs.ece.uw.edu/pstca/pf14/pg_tca14bus.htm) | [ieee14cdf.txt](https://labs.ece.uw.edu/pstca/pf14/ieee14cdf.txt) | 1962 年美国电力系统片段，原始线路热限额缺失 |
| IEEE 30 | [案例页](https://labs.ece.uw.edu/pstca/pf30/pg_tca30bus.htm) | [ieee30cdf.txt](https://labs.ece.uw.edu/pstca/pf30/ieee30cdf.txt) | 部分基准电压由整理者估算，线路热限额缺失 |
| IEEE 57 | [案例页](https://labs.ece.uw.edu/pstca/pf57/pg_tca57bus.htm) | [ieee57cdf.txt](https://labs.ece.uw.edu/pstca/pf57/ieee57cdf.txt) | 原始线路热限额缺失，归档者提示部分阻抗可能有转录误差 |
| IEEE 118 | [案例页](https://labs.ece.uw.edu/pstca/pf118/pg_tca118bus.htm) | [ieee118cdf.txt](https://labs.ece.uw.edu/pstca/pf118/ieee118cdf.txt) | AEP 系统历史数据，归档者指出线路 MVA 限额为后加值 |
| IEEE 300 | [案例页](https://labs.ece.uw.edu/pstca/pf300/pg_tca300bus.htm) | [ieee300cdf.txt](https://labs.ece.uw.edu/pstca/pf300/ieee300cdf.txt) | IEEE Test Systems Task Force 开发，归档同时提供 PTI 格式 |

同一节点数可以对应不同参数版本。复现历史潮流应登记原始输入、基准功率和版本；使用 MATPOWER 时可从 [8.1 固定版本清单](../../matpower/README.md) 获取 CDF 转换文件。复现最优潮流目标值时可选用 [PGLib-OPF 发布版](../pglib-opf/README.md) 的对应输入和上游基准。
