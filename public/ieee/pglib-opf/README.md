# IEEE PES PGLib-OPF 基准

本目录收录 IEEE PES 算法验证基准任务组维护的 PGLib-OPF v23.07 六个典型运行工况，用于 AC 最优潮流。所有 `.m` 文件均与上游提交 `dc6be4b2f85ca0e776952ec22cbd4c22396ea5a3` 对应文件字节一致。原发布者对机组能力、成本和线路约束的处理见各文件注释。[版本来源](https://github.com/power-grid-lib/pglib-opf/tree/dc6be4b2f85ca0e776952ec22cbd4c22396ea5a3)

| 算例文件 | 母线 | 机组记录 | 支路 | 上游 AC-OPF 目标值（USD/h，按上游精度） |
|---|---:|---:|---:|---:|
| [IEEE 14](pglib_opf_case14_ieee.m) | 14 | 5 | 20 | 2,178.1 |
| [IEEE RTS-24](pglib_opf_case24_ieee_rts.m) | 24 | 33 | 38 | 63,352 |
| [IEEE 30](pglib_opf_case30_ieee.m) | 30 | 6 | 41 | 8,208.5 |
| [IEEE 57](pglib_opf_case57_ieee.m) | 57 | 7 | 80 | 37,589 |
| [IEEE 118](pglib_opf_case118_ieee.m) | 118 | 54 | 186 | 97,214 |
| [IEEE 300](pglib_opf_case300_ieee.m) | 300 | 69 | 411 | 565,220 |

表中成本来自上游 PowerModels.jl 0.19.9 与 Ipopt 的 Typical Operating Conditions 基线，可用于核对 UC 机组启停决策以外的连续 AC-OPF 算法。比较时使用同一数据版本、模型约束和成本定义，并考虑上游结果的舍入精度。RTS-24 文件提供单个稳态网络工况；可靠性分析另需停运率和持续时间等输入。[上游基线](https://github.com/power-grid-lib/pglib-opf/blob/dc6be4b2f85ca0e776952ec22cbd4c22396ea5a3/BASELINE.md) · [数据清单与指纹](manifest.json)

从仓库根目录用已安装的 MATPOWER 运行一个算例：

```matlab
casefile = fullfile(pwd, 'public', 'ieee', 'pglib-opf', 'pglib_opf_case14_ieee.m');
mpc = loadcase(casefile);
result = runopf(mpc);
assert(result.success);
fprintf('AC-OPF objective = %.2f USD/h\n', result.f);
```

每个文件均保留作者和许可声明，数据许可为 CC BY 4.0。IEEE 14、30、57、118、300 文件标注 Richard D. Christie（华盛顿大学电气工程系），RTS-24 文件标注 IEEE。引用时请注明 PGLib-OPF v23.07、所用算例及文件头原始文献。[上游许可原文](LICENSE) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [基准方法论文](https://arxiv.org/abs/1908.02788)
