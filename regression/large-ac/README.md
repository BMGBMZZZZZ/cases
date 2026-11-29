# PEGASE 9,241 母线交流潮流复算

本例调用 pandapower 3.5.6 发行包中的 `case9241pegase()`。三次运行共用同一网络对象，用于测试大规模稀疏方程、复用上一个解作为初值，以及负荷恢复后的数值一致性。模型和文献出自 PEGASE，pandapower 从 MATPOWER 数据转换。安装指定版本后可离线构建。[上游模型说明](https://pandapower.readthedocs.io/en/v3.5.6/networks/power_system_test_cases.html#case-9241pegase) · [固定版本 MATPOWER 原始文件与作者](https://github.com/MATPOWER/matpower/blob/1a828c7af590714499284e36ee9c81273388c594/data/case9241pegase.m)

| 顺序 | 负荷 P、Q 比例 | 初始状态 | 最低电压 / pu | 外网有功 / MW |
| --- | ---: | --- | ---: | ---: |
| 基态 | 100% | DC 初始化 | 0.823173290 | 2508.680785 |
| 负荷上调 | 101% | 上一潮流解 | 0.817150373 | 6170.789495 |
| 恢复基态 | 100% | 上一潮流解 | 0.823173290 | 2508.680785 |

[逐母线基线](expected.csv.gz)保存基态与负荷上调两个运行点的全部电压幅值及相角，恢复工况与首个基态共用参考值。母线序号采用 pandapower 输入索引，幅值为 pu，相角以度计；运行过程中使用同一参考母线。幅值绝对容差为 10⁻⁷ pu，相角环绕至 ±180° 后的容差为 10⁻⁵°。[汇总基线](expected.json)另给出极值、外网有功及线路和变压器损耗。在新引擎中导入模型时应保持发电机电压控制、不执行无功限值切换，并对齐母线索引、参考角和变压器模型。

```sh
python -m pip install pandapower==3.5.6
python regression/large-ac/verify.py
```

运行器逐次报告潮流迭代次数与本机耗时。计时包含组网和潮流求解，不含从发布包载入模型。上述参考值为指定转换模型的本地数值回归；执行时间取决于 CPU、数值库、线程设置与系统负载，数值验收使用物理量容差。
