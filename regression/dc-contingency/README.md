# 四母线直流潮流与 N−1 分布因子

A、B、C 为环网，D 经单支路接入 C。原创数据见 [case.json](case.json)，预期值见 [expected.json](expected.json)。模型采用无损 DC 潮流、100 MVA 基准，节点净注入以发电为正，支路有功按 from → to 为正，限额单位 MW。支路均无移相和非标准变比。

| 工况 | 应核对的结果 |
| --- | --- |
| A 向 C 增加 10 MW 交易 | AB、BC、AC 分别增加 5 MW，CD 不变。以四个不同母线为参考分别求解，结果一致 |
| 分别断开 AB、BC、AC | 断开 AB 后 AC 过载；断开 BC 后均不越限；断开 AC 后 AB 和 BC 均过载 |
| 断开 CD | 网络分为 ABC 和 D 两个分量，净功率分别为 +20 MW 和 −20 MW。该停运的整列 LODF 无定义 |

预期流量可用环路电压方程手算。例如基态令 AB 流量为 `f`，BC 和 AC 的流量分别为 `f−40` 和 `100−f`。依各支路电抗有 `0.1f+0.2(f−40)=0.3(100−f)`。断开任一环线后，支路流量由节点功率平衡唯一确定。校验程序另行组装节点电纳矩阵求解，并以停运前后的有功差求取 LODF。桥支路的退出需重新分岛，本例报告各岛功率缺额和盈余。

在仓库根目录运行。基本校验依赖 NumPy；增加 `--pypower` 时还用 pandapower 3.5.6 的 PTDF/LODF 函数核对交易因子与三个非解列停运列。容差为绝对误差 10⁻⁹（潮流为 MW，分布因子无量纲）。

```sh
python regression/dc-contingency/verify.py --pypower
```

分布因子定义及桥支路列处理见 [MATPOWER PTDF](https://matpower.org/documentation/ref-manual/legacy/functions/makePTDF.html) 和 [MATPOWER LODF](https://matpower.org/documentation/ref-manual/legacy/functions/makeLODF.html)。
