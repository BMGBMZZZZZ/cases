"""验算 1：用 S1 模板复现 1 号 R2 的 13 个调压断面。

R2 把八回集电聚合在站端，且不计线路电容；这里关闭电容、把补偿放在 F 点，其余用 S1 模板原样。
参考值取自 Notion“1 号方案 R2｜模型输入、13 个调压断面与复算”。容差 1e-5 p.u.。
"""
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
warnings.filterwarnings("ignore")
import pandapower as pp

from mgflow import model as M

REF = [  # 序号, 方式, 负荷系数, 参考电压, 分接, 站端Mvar, F点每段Mvar, U末, Umin, Umax, 最高负载率, 越限项
    (1, "grid", 1.0, 1.00, 0, 0, 0, 0.944632, 0.944632, 1.000000, 93.60, 2),
    (2, "grid", 1.0, 1.00, -1, 0, 0, 0.971710, 0.971710, 1.000000, 91.01, 0),
    (3, "grid", 1.0, 1.00, -2, 0, 0, 1.000108, 0.995527, 1.017470, 88.45, 0),
    (4, "grid", 1.0, 1.00, 0, 10, 0, 0.944632, 0.944632, 1.000000, 93.60, 2),
    (5, "grid", 1.0, 1.00, 0, 0, 3, 0.957756, 0.957756, 1.000000, 88.03, 0),
    (6, "grid", 1.0, 1.00, -1, 0, 3, 0.984480, 0.984480, 1.000206, 85.66, 0),
    (7, "island", 1.0, 0.98, -1, 0, 0, 0.949856, 0.949856, 0.980000, 93.09, 2),
    (8, "island", 1.0, 0.98, -1, 0, 3, 0.962939, 0.962939, 0.980000, 87.56, 0),
    (9, "island", 1.0, 0.98, -1, 0, 0, 0.949856, 0.949856, 0.980000, 93.09, 2),
    (10, "island", 0.25, 1.04, -1, 0, 3, 1.066074, 1.039584, 1.068360, 20.01, 6),
    (11, "island", 0.25, 1.04, -1, 0, 0, 1.054646, 1.038993, 1.058758, 21.03, 6),
    (12, "island", 0.25, 1.04, 0, 0, 0, 1.027711, 1.027711, 1.040000, 21.58, 0),
    (13, "island", 0.25, 1.04, 0, 0, 3, 1.039405, 1.039405, 1.041750, 20.52, 0),
]


def run(cap_model):
    rows, worst = [], 0.0
    for no, regime, k, vref, tap, _svg, capf, u_end, umin, umax, load_ref, nvio in REF:
        cfg = M.load_scheme("S1", {"pf_with_capacitance": False,
                                   "cap10": {"bus": "F", "model": cap_model},
                                   "feeder": {"LF": {"r_ohm": 0.04, "x_ohm": 0.07, "rated_a": 1200.0}},  # R2 原值（S1 现已加大截面）
                                   "station": {"vref_grid_pu": vref, "vref_island_pu": vref}})
        m = M.build(cfg)
        mode = M.normal_mode(m, regime)
        net = M.to_pandapower(m, mode, regime)
        M.set_injections(m, net, {1: 18.0 * k, 2: 18.0 * k}, 0.0, 0.0)
        M.set_controls(m, net, {"T1": tap, "T2": tap}, {"VC1": 1 if capf else 0, "VC2": 1 if capf else 0})
        pp.runpp(net, tolerance_mva=1e-10)
        v = net.res_bus.vm_pu
        ue = v[net["_idx"]["bus"]["X1"]]
        core = [net["_idx"]["bus"][b] for b in ("S1", "H1", "L1", "F1", "X1")]
        lo, hi = v[core].min(), v[core].max()
        n_v = int(((v[[net["_idx"]["bus"][b] for b in ("S1", "H1", "L1", "F1", "X1", "S2", "H2", "L2", "F2", "X2")]] < 0.95)
                   | (v[[net["_idx"]["bus"][b] for b in ("S1", "H1", "L1", "F1", "X1", "S2", "H2", "L2", "F2", "X2")]] > 1.05)).sum())
        d = max(abs(ue - u_end), abs(lo - umin), abs(hi - umax))
        worst = max(worst, d)
        rows.append((no, round(ue, 6), u_end, round(lo, 6), round(hi, 6), n_v, nvio, f"{d:.1e}"))
    return rows, worst


if __name__ == "__main__":
    best = None
    for cm in ("shunt", "const_q"):
        rows, worst = run(cm)
        print(f"补偿模型 {cm}: 最大偏差 {worst:.2e} p.u.")
        if best is None or worst < best[1]:
            best = (cm, worst, rows)
    print("序号  U末(本次)  U末(R2)   Umin      Umax     越限(本次/R2)  偏差")
    for r in best[2]:
        print(f"{r[0]:>3}  {r[1]:.6f}  {r[2]:.6f}  {r[3]:.6f}  {r[4]:.6f}   {r[5]}/{r[6]}   {r[7]}")
    ok = best[1] < 1e-5 and all(r[5] == r[6] for r in best[2])
    print("结果:", "通过" if ok else "未通过", f"(采用补偿模型 {best[0]})")
    sys.exit(0 if ok else 1)
