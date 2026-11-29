# 五母线转供与交流潮流雅可比校核

本例来自 EL-grid 的 Rustpower M0 数值校核。5 个母线中含 2 个 PQ、2 个 PV 和 1 个平衡节点。6 条支路组成环网，支路 2 含非单位变比和移相角。每种接线使用两个给定电压运行点，分别核对节点注入及其导数，可用于比较转供前后稀疏矩阵的结构。输入提供的是电压状态，无需进行潮流迭代求解。

| 文件 | 用途 |
| --- | --- |
| [case.json](case.json) | 输入。母线、支路从 0 编号，阻抗、幅值、注入采用标幺值，相角单位为 rad。充电电纳给出单端值，变比位于 from 端 |
| [expected.json](expected.json) | 从本机 Rust 校核记录提取的 Y 矩阵非零元数及雅可比各列的非零行号 |
| [verify.py](verify.py) | Python 3 标准库验证，分别使用节点导纳矩阵解析求导和支路端口中心差分 |

在仓库根目录执行：

```sh
python examples/rustpower-5bus/verify.py
```

按原接线、支路 1 由母线 2 转接至母线 3、恢复原接线的顺序检查 6 个状态、216 个导数。雅可比行次序为 PQ/PV 母线有功、PQ 母线无功，列次序为对应相角及 PQ 母线幅值。每个状态有 17 个非零导纳、22 个非零导数。转供后非零导数位置改变。中心差分步长为 1e-5，导数绝对误差限值为 1e-7；两种注入算法的复功率差限值为 1e-12 pu。

**来源。** EL-grid 本地合成，输入由 `Rustpower 引擎重写/checks/upstream_kernel/src/main.rs` 中的 `feeder()` 和 `evaluate()` 展开。原文件 SHA-256 为 `ef6b1c996fa2a64a09628154769eb3deff3cb124b0a41bbcea0f37198f0cb546`。稀疏结构基线来自 `Rustpower 引擎重写/evidence/upstream_kernel/baseline.json`，SHA-256 为 `99cf742f38ac92e07e8ce94ce09cfc8c657270aeebf5bc714a2b5cea928247f5`。此处的独立计算器使用本仓库 JSON，复核原试验中的矩阵特征。
