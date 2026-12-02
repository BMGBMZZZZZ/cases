"""验算 3：短路。S1 正常并网方式（G01），第一层（IEC 60909-0:2016 等效电压源法）最大值。

(a) 手算一条馈线：只计外网，故障点 X1（10 kV 二级馈线末端）三相短路；另算 S1 母线单相接地。
(b) 与 pandapower calc_sc 对拍：只计外网；外网 + 变流器（全功率变流器按 k·I_n 电流源）。
电动机反馈在 (a)(b) 中都关闭，以便手算。
"""
import cmath
import math
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
warnings.filterwarnings("ignore")
import pandapower as pp
import pandapower.shortcircuit as psc

from mgflow import model as M, sc as SC

cfg = M.load_scheme("S1")
m = M.build(cfg)
mode = M.normal_mode(m, "grid")
th = SC.theta_anchor(cfg, "max")
ok = True

# ---------- (a) 手算 ----------
c, Un, Ul = 1.1, 35.0, 10.5
Sk, rx = cfg["grid"]["sk_max_mva"], cfg["grid"]["rx"]
zq = c * Un ** 2 / Sk                                # Ω，35 kV 侧
Zq = zq / math.sqrt(1 + rx ** 2) * complex(rx, 1)
Ztl = complex(0.18, 0.25)
uk, ur, Sn = 0.08, 0.008, cfg["trafo"]["sn_mva"]
xt = math.sqrt(uk ** 2 - ur ** 2)
KT = 0.95 * c / (1 + 0.6 * xt)
Zt = complex(ur, xt) * Ul ** 2 / Sn * KT             # Ω，10.5 kV 侧
t2 = (Ul / Un) ** 2
fd = cfg["feeder"]
Zk = (Zq + Ztl) * t2 + Zt + complex(fd["LF"]["r_ohm"], fd["LF"]["x_ohm"]) + complex(fd["FX"]["r_ohm"], fd["FX"]["x_ohm"])
ik_hand = c * Ul / (math.sqrt(3) * abs(Zk))
th0 = dict(th, pv_on=False, k_pcs=0.0, motors=False)
net0 = SC.SeqNet(m, mode, th0, True)
ik_code = net0.solve("X1", "3ph")["ik_ka"]
print(f"(a1) X1 三相，只计外网：Zk = {Zk.real:.4f}+j{Zk.imag:.4f} Ω（10.5 kV 侧），K_T = {KT:.4f}")
print(f"     手算 {ik_hand:.4f} kA，程序 {ik_code:.4f} kA，偏差 {100 * (ik_code / ik_hand - 1):+.3f}%")
ok &= abs(ik_code / ik_hand - 1) < 1e-3
kap = 1.02 + 0.98 * math.exp(-3 * Zk.real / Zk.imag)
print(f"     峰值：κ = {kap:.3f}，方法 b 取 1.15κ = {min(1.15 * kap, 2):.3f}，ip = {min(1.15 * kap, 2) * math.sqrt(2) * ik_hand:.2f} kA")

rn, x0 = th0["ngr_r"], th0["x0zig"]
Z0 = complex(3 * rn, x0)
i1_hand = 3 * c * Un / math.sqrt(3) / abs(2 * Zq + Z0)
r1 = net0.solve("S1", "1ph")
print(f"(a2) S1 单相接地，只计外网：Z0 = 3×{rn}+j{x0} Ω，手算（不计电缆电容）{i1_hand * 1000:.1f} A，程序 3I0 = {r1['i0x3_a']:.1f} A，"
      f"偏差 {100 * (r1['i0x3_a'] / 1000 / i1_hand - 1):+.2f}%（差值来自 35 kV 电缆零序电容）")
ok &= abs(r1["i0x3_a"] / 1000 / i1_hand - 1) < 0.05

# ---------- (b) pandapower ----------
def pp_net(with_conv):
    net = M.to_pandapower(m, mode, "grid")
    net.ext_grid["s_sc_max_mva"] = Sk
    net.ext_grid["rx_max"] = rx
    net.ext_grid["s_sc_min_mva"] = cfg["grid"]["sk_min_mva"]
    net.ext_grid["rx_min"] = rx
    net.line["endtemp_degree"] = 20.0
    net.sgen["k"] = 0.0
    net.sgen["rx"] = 0.1
    for s in m.sources:
        if s["kind"] in ("pv", "ess"):
            i = net["_idx"]["sgen"][s["id"]]
            net.sgen.at[i, "sn_mva"] = s["sn"]
            net.sgen.at[i, "k"] = (th["k_pv"] if s["kind"] == "pv" else th["k_pcs"]) if with_conv else 0.0
            net.sgen.at[i, "in_service"] = with_conv
    net.sgen["current_source"] = True
    net.shunt["in_service"] = False
    return net

for label, with_conv, thx in (("只计外网", False, th0), ("外网 + 变流器", True, dict(th, motors=False))):
    net = pp_net(with_conv)
    psc.calc_sc(net, fault="3ph", case="max", ip=False, ith=False)
    sn = SC.SeqNet(m, mode, thx, True)
    worst, rows = 0.0, []
    for b in ("S1", "H1", "L1", "F1", "X1", "PV1", "ESS1"):
        a = sn.solve(b, "3ph")["ik_ka"]
        p = float(net.res_bus_sc.ikss_ka[net["_idx"]["bus"][b]])
        worst = max(worst, abs(a / p - 1))
        rows.append(f"{b}: {a:.3f}/{p:.3f}")
    print(f"(b) {label}：程序/pandapower（kA） " + "，".join(rows) + f"；最大偏差 {100 * worst:.2f}%")
    ok &= worst < (2e-3 if not with_conv else 0.03)
print("结果:", "通过" if ok else "未通过")
sys.exit(0 if ok else 1)
