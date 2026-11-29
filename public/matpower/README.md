# MATPOWER 输配电算例

固定版本为 MATPOWER 8.1，提交 `1a828c7af590714499284e36ee9c81273388c594`。原生文件采用 MATPOWER case format v2。各算例的原始地址、Git 对象编号、文件大小、SHA-256 和规模见 [manifest.json](manifest.json)。[发行说明](https://github.com/MATPOWER/matpower/releases/tag/8.1) · [字段和单位](https://github.com/MATPOWER/matpower/blob/1a828c7af590714499284e36ee9c81273388c594/lib/caseformat.m)

## 随仓库提供的模型

| 数据文件 | 母线 | 机组记录 | 支路记录 | 建模对象 |
|---|---:|---:|---:|---|
| [case89pegase.m](data/case89pegase.m) | 89 | 12 | 210 | 欧洲高压输电网络的合成模型 |
| [case_ACTIVSg200.m](data/case_ACTIVSg200.m) | 200 | 49 | 245 | 美国伊利诺伊州代表性合成电网 |
| [case_ACTIVSg2000.m](data/case_ACTIVSg2000.m) | 2,000 | 544 | 3,206 | 美国得克萨斯州代表性合成电网 |

三份原文件均标注 CC BY 4.0，本仓库逐字节收录。PEGASE 的作者为 Cédric Josz、Stéphane Fliscounakis、Jean Maeght 和 Patrick Panciatici。ACTIVSg 的作者为 A. B. Birchfield、T. Xu、K. M. Gegner、K. S. Shetye 和 T. J. Overbye。引用时请保留文件头列出的论文。MATPOWER 的 BSD-3-Clause 适用于软件代码，算例按各自的来源和授权管理。[数据许可](https://creativecommons.org/licenses/by/4.0/) · [MATPOWER 授权说明](https://matpower.org/license/)

安装 MATPOWER 后，在仓库根目录的 MATLAB 或 GNU Octave 控制台运行以下示例。返回结构中的 `bus`、`gen`、`branch` 分别是母线、机组和支路结果。

```matlab
mpc = loadcase(fullfile(pwd, 'public', 'matpower', 'data', 'case89pegase.m'));
result = runpf(mpc);
assert(result.success);
```

## 从官方发行版取得的经典模型

| 名称 | 母线 | 机组记录 | 投运支路 / 总支路 | 来源与用途 |
|---|---:|---:|---:|---|
| `case9` | 9 | 3 | 9 / 9 | 三机九节点教学系统 |
| `case14` | 14 | 5 | 20 / 20 | IEEE 14，CDF 转换版 |
| `case_ieee30` | 30 | 6 | 41 / 41 | IEEE 30，CDF 转换版 |
| `case30` | 30 | 6 | 41 / 41 | Alsac–Stott 30 节点修改版，负荷、机组数据等有差异 |
| `case33bw` | 33 | 1 | 32 / 37 | Baran–Wu 配电网，五条联络支路初始断开 |
| `case39` | 39 | 10 | 46 / 46 | 新英格兰输电系统 |
| `case57` | 57 | 7 | 80 / 80 | IEEE 57，CDF 转换版 |
| `case118` | 118 | 54 | 186 / 186 | IEEE 118，CDF 转换版 |
| `case300` | 300 | 69 | 411 / 411 | IEEE 300，CDF 转换版 |

用 Python 3.8 或更高版本在仓库根目录运行以下命令。省略算例名可取得表中全部九个文件。脚本逐个核验 SHA-256，默认写到本目录 `downloaded/`。已安装 MATPOWER 8.1 时可用 `--source-dir` 指向发行包的 `data` 目录，离线读取同一版本。

```sh
python public/matpower/fetch_classic.py case9 case14 case_ieee30
python public/matpower/fetch_classic.py --source-dir /path/to/matpower8.1/data
```

`case33bw.m` 在 MATLAB 函数内将负荷从 kW 换算为 MW、支路阻抗从 Ω 换算为标幺值。请通过 `loadcase` 加载，直接解析矩阵字面值会漏掉这两步。与 IEEE 经典输电模型交叉对比时可查阅 [UW 原始 CDF 索引](../ieee/transmission-sources/README.md) 和 [PGLib 最优潮流版本](../ieee/pglib-opf/README.md)。
