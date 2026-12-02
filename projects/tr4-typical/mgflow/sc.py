"""步骤 6　短路扫描：序网法，含三相、两相、两相接地、单相接地。

第一层（包络）：线性网络，按 IEC 60909-0:2016 的等效电压源思路——电压系数 c、忽略负荷和正负序线路电容、
        网络变压器乘修正系数 K_T；变流器作正序电流源（k·I_n，纯无功），构网储能和同步机作电抗后电压源。
第二层（细扫）：非线性迭代。跟网变流器按端电压注入无功电流并限幅；构网储能在限流后转为电流源；
        负序按“抑制”或“等效导纳”两种假设；缺资料的参数在区间端点取样，结果给出区间。
输入：Model、运行方式、参数样本 theta。输出：各故障点电流、各保护安装处电流电压。
单位：标幺基准 100 MVA、各母线额定电压；输出电流 kA（3I0 为 A）。
适用范围：辐射状单岛；负荷不计入故障计算；变流器故障特性无厂家数据时结果只能当区间用。
"""
from __future__ import annotations

import cmath
import math

import networkx as nx
import numpy as np
from scipy.linalg import lu_factor, lu_solve

from . import model as M

SB = 100.0
W = 2 * math.pi * 50
a = cmath.exp(2j * math.pi / 3)
A = np.array([[1, 1, 1], [1, a * a, a], [1, a, a * a]])
Ainv = np.linalg.inv(A)
FAULTS = ("3ph", "2ph", "2phg", "1ph")
G_BOLT = 1e6


def fault_y012(kind: str, g: float = G_BOLT) -> np.ndarray:
    if kind == "3ph":
        y = np.eye(3) * g
    elif kind == "1ph":
        y = np.diag([g, 0, 0])
    elif kind == "2ph":
        y = g * np.array([[0, 0, 0], [0, 1, -1], [0, -1, 1]])
    elif kind == "2phg":
        y = np.diag([0, g, g])
    else:
        raise ValueError(kind)
    return Ainv @ y.astype(complex) @ A


def theta_anchor(cfg: dict, which: str) -> dict:
    """最大（max）、最小（min）两个锚点样本；base 取基准值。"""
    g = M.interval
    v = M.val
    sq, gr, pvi, pcs, dg, mo = cfg["sequence"], cfg["grounding"], cfg["pv_inverter"], cfg["pcs"], cfg["diesel"], cfg["motor"]
    hi = which == "max"
    pick = (lambda x: g(x)[1] if hi else g(x)[0])
    pick_inv = (lambda x: g(x)[0] if hi else g(x)[1])
    if which == "base":
        pick = pick_inv = v
    return {
        "name": which, "grid_sk": cfg["grid"]["sk_max_mva"] if which != "min" else cfg["grid"]["sk_min_mva"],
        "c": 1.0 if which == "min" else 1.1,
        "k_pv": pick(pvi["k_limit"]), "k_pcs": pick(pcs["k_limit"]), "k_q": pick(pvi["k_q"]),
        "neg": "y2" if hi else "suppressed",
        "neg_pcs": "y2" if (hi or pcs["neg_seq"].get("required") == "y2") else "suppressed", "pv_on": which != "min", "ess_units": "all" if which != "min" else "min",
        "motors": which != "min", "dg": cfg["diesel"]["enabled"] and which != "min",
        "r0r1": pick_inv(sq["line_r0_over_r1"]), "x0x1": pick_inv(sq["line_x0_over_x1"]), "c0c1": pick(sq["line_c0_over_c1"]),
        "ngr_r": pick_inv(gr["ngr35"]["r_ohm"]), "x0zig": pick_inv(gr["ngr35"]["x0_zig_ohm"]),
        "coil_v": v(gr["coil10"]["detuning"]), "c_extra_nf": pick(gr["c_extra_10kv_nf"]),
        "load_frac": {"max": 1.0, "min": 0.25, "base": 0.6}[which],
        "r_temp": 1.0 if which != "min" else 1.2, "xd2": pick_inv(dg["xd2_pu"]), "x2r": pick_inv(dg["x2_over_xd2"]),
    }


def theta_samples(cfg: dict) -> list:
    """区间取样：max、min 两个锚点，再对方向不确定的参数逐个翻转。"""
    out = [theta_anchor(cfg, "base"), theta_anchor(cfg, "max"), theta_anchor(cfg, "min")]
    g = M.interval
    flips = {
        "k_q": g(cfg["pv_inverter"]["k_q"]), "neg": ("suppressed", "y2"),
        "ngr_r": g(cfg["grounding"]["ngr35"]["r_ohm"]), "x0x1": g(cfg["sequence"]["line_x0_over_x1"]),
        "c_extra_nf": g(cfg["grounding"]["c_extra_10kv_nf"]), "k_pcs": g(cfg["pcs"]["k_limit"]),
    }
    for anchor in ("max", "min"):
        base = theta_anchor(cfg, anchor)
        for key, (lo, hi) in flips.items():
            alt = hi if base[key] == lo else lo
            if alt == base[key]:
                continue
            extra = {"neg_pcs": alt} if key == "neg" and cfg["pcs"]["neg_seq"].get("required") != "y2" else {}
            out.append(dict(base, **{key: alt, "name": f"{anchor}|{key}={alt}"}, **extra))
    return out


class SeqNet:
    """给定方式和样本的三序网络。"""

    def __init__(self, m: M.Model, mode: dict, th: dict, linear: bool):
        self.m, self.mode, self.th, self.linear = m, mode, th, linear
        cfg = m.cfg
        self.cfg = cfg
        has_tr = cfg.get("trafo") is not None
        # 带电母线
        g = nx.Graph()
        g.add_nodes_from(m.buses)
        for x, y, _ in m.closed_edges(mode):
            g.add_edge(x, y)
        src_bus = m.sbus[1]
        live = nx.node_connected_component(g, src_bus)
        self.buses = [b for b in m.buses if b in live]
        self.ix = {b: i for i, b in enumerate(self.buses)}
        n = len(self.buses)
        self.n = n
        self.kv = np.array([m.buses[b] for b in self.buses])
        self.ibase = SB / (math.sqrt(3) * self.kv)  # kA
        zb = self.kv ** 2 / SB
        Y = [np.zeros((n, n), complex) for _ in range(3)]  # 0, 1, 2
        self.branches = []  # (id, i, j, [blk0, blk1, blk2])
        phi = math.radians(30.0)
        self.ang0 = np.array([phi if (has_tr and m.buses[b] < cfg["kv_station"]) else 0.0 for b in self.buses])

        def stamp(bid, i, j, blks):
            for s in range(3):
                b = blks[s]
                if b is None:
                    continue
                Y[s][i, i] += b[0, 0]; Y[s][i, j] += b[0, 1]; Y[s][j, i] += b[1, 0]; Y[s][j, j] += b[1, 1]
            self.branches.append((bid, i, j, blks))

        for b in m.branches:
            if not (b.get("sw") is None or mode.get(b["sw"], 1)) or b["f"] not in self.ix or b["t"] not in self.ix:
                continue
            i, j = self.ix[b["f"]], self.ix[b["t"]]
            if b["kind"] == "line":
                z1 = complex(b["r"] * th["r_temp"], b["x"]) / zb[i]
                z0 = complex(b["r"] * th["r_temp"] * th["r0r1"], b["x"] * th["x0x1"]) / zb[i]
                bc0 = W * b["c_nf"] * 1e-9 * th["c0c1"] * zb[i]
                y1, y0 = 1 / z1, 1 / z0
                blk1 = np.array([[y1, -y1], [-y1, y1]])
                blk0 = np.array([[y0 + 1j * bc0 / 2, -y0], [-y0, y0 + 1j * bc0 / 2]])
                stamp(b["id"], i, j, [blk0, blk1, blk1])
            else:
                xt = math.sqrt((b["vk"] / 100) ** 2 - (b["vkr"] / 100) ** 2)
                z = complex(b["vkr"] / 100, xt) * SB / b["sn"]
                if linear:
                    z *= 0.95 * 1.1 / (1 + 0.6 * xt)  # K_T
                y = 1 / z
                e = cmath.exp(1j * phi)
                blk1 = np.array([[y, -y / e], [-y * e, y]])
                blk2 = np.array([[y, -y * e], [-y / e, y]])
                blk0 = None
                if cfg["transformer"]["hv_neutral_grounded"]:
                    blk0 = np.array([[y, 0], [0, 0]], complex)
                stamp(b["id"], i, j, [blk0, blk1, blk2])
        yt = 1e5
        for tid, x, y_ in m.ties:
            if mode.get(tid, 1) and x in self.ix and y_ in self.ix:
                blk = np.array([[yt, -yt], [-yt, yt]], complex)
                stamp(tid, self.ix[x], self.ix[y_], [blk, blk, blk])
        # 10 kV 侧附加电缆电容
        lv_buses = [b for b in self.buses if b.startswith("L")]
        for b in lv_buses:
            i = self.ix[b]
            Y[0][i, i] += 1j * W * th["c_extra_nf"] * 1e-9 * zb[i]
        # 接地点
        self.ground_info = {}
        lvl = nx.Graph()
        lvl.add_nodes_from(self.buses)
        tr_ids = {b["id"] for b in m.branches if b["kind"] == "trafo"}
        for bid, i, j, _ in self.branches:
            if bid not in tr_ids:
                lvl.add_edge(self.buses[i], self.buses[j])
        for gnd in m.grounds:
            if not mode.get(gnd["sw"], 0) or gnd["bus"] not in self.ix:
                continue
            i = self.ix[gnd["bus"]]
            if gnd["kind"] == "ngr":
                z0 = complex(3 * th["ngr_r"], th["x0zig"]) / zb[i]
                Y[0][i, i] += 1 / z0
            else:
                comp = [self.ix[x] for x in nx.node_connected_component(lvl, gnd["bus"])]
                b0 = sum(Y[0][k, :].sum().imag for k in comp)  # 该片对地电容电纳合计
                k_comp = 1 - th["coil_v"]
                Y[0][i, i] += b0 * (cfg["grounding"]["coil10"]["damping"] - 1j * k_comp)
                self.ground_info[gnd["id"]] = {"ic_a": 3 * b0 * self.ibase[i] * 1000}
        for i in range(n):
            for s_ in range(3):
                Y[s_][i, i] += 1e-9j
        self.Y = Y
        # 负荷：第二层按恒阻抗计入正、负序（纯变流器孤网里它是负序电流的主要通路）；第一层不计
        if not linear:
            mo_mw = cfg["load"]["motor_mw_per_section"] if th["motors"] else 0.0
            for ld in m.loads:
                if ld["bus"] not in self.ix:
                    continue
                p = cfg["load_mw_per_section"] * ld["share"] * th["load_frac"]
                if ld["bus"].startswith("F"):
                    p = max(p - mo_mw, 0.0)
                yl = complex(p, -p * math.tan(math.acos(ld["pf"]))) / SB
                i = self.ix[ld["bus"]]
                Y[1][i, i] += yl
                Y[2][i, i] += yl
        # 电源
        self.lin_src = []    # (id, bus, y1, E)
        self.conv = []       # 变流器
        I1 = np.zeros(n, complex)
        c = th["c"]
        ess_all = [s for s in m.sources if s["kind"] == "ess"]
        ess_on = ess_all if th["ess_units"] == "all" else ([s for s in ess_all if s.get("blackstart")] or ess_all[:1])
        self.src_stamps = []  # (id, bus, y1, y2, y0, E) 供保护取电源支路电流
        for s in m.sources:
            if s["bus"] not in self.ix:
                continue
            i = self.ix[s["bus"]]
            if s["kind"] == "grid":
                if not mode.get("PCC", 0):
                    continue
                zmag = c * SB / th["grid_sk"]
                rx = cfg["grid"]["rx"]
                z = zmag / math.sqrt(1 + rx * rx) * complex(rx, 1)
                y = 1 / z
                y0 = 0 if cfg["grid"]["z0_over_z1"] is None else y / cfg["grid"]["z0_over_z1"]
                self._lin(s["id"], i, y, y, y0, c * cmath.exp(1j * self.ang0[i]))
            elif s["kind"] == "dg":
                if not th["dg"]:
                    continue
                dg = cfg["diesel"]
                x1 = th["xd2"] * SB / s["sn"]
                y1 = 1 / complex(dg["rx"] * x1, x1)
                y2 = 1 / complex(dg["rx"] * x1, x1 * th["x2r"])
                y0 = 0 if dg["rn_ohm"] is None else 1 / (complex(0, dg["x0_pu"] * SB / s["sn"]) + 3 * dg["rn_ohm"] / zb[i])
                self._lin(s["id"], i, y1, y2, y0, c * cmath.exp(1j * self.ang0[i]))
            elif s["kind"] == "pv":
                if th["pv_on"]:
                    self.conv.append({"id": s["id"], "bus": i, "in": s["sn"] / SB, "kind": "gfl", "k": th["k_pv"], "id0": 1.0})
            elif s["kind"] == "ess":
                if s in ess_on:
                    gfm = cfg["pcs"]["gfm"]
                    self.conv.append({"id": s["id"], "bus": i, "in": s["sn"] / SB, "kind": "gfm" if gfm else "gfl", "k": th["k_pcs"],
                                      "id0": 0.0, "z": 1j * cfg["pcs"]["xv_pu"] * SB / s["sn"]})
        if th["motors"]:
            mo = cfg["motor"]
            for sec, lb in m.lbus.items():
                if lb not in self.ix:
                    continue
                i = self.ix[lb]
                srm = cfg["load"]["motor_mw_per_section"] / (mo["eff"] * mo["cos_phi"])
                if srm <= 0:
                    continue
                zmag = (1 / mo["lrc"]) * SB / srm
                z = zmag / math.sqrt(1 + mo["rx"] ** 2) * complex(mo["rx"], 1)
                self._lin(f"M{sec}", i, 1 / z, 1 / z, 0, c * cmath.exp(1j * self.ang0[i]))

    def _lin(self, sid, i, y1, y2, y0, E):
        self.Y[1][i, i] += y1
        self.Y[2][i, i] += y2
        self.Y[0][i, i] += y0
        self.src_stamps.append((sid, i, y1, y2, y0, E))

    # ---- 求解 ----
    def has_voltage_source(self):
        return bool(self.src_stamps and any(abs(s[2]) > 0 and abs(s[5]) > 0 and not s[0].startswith("M") for s in self.src_stamps))

    def solve(self, fault_bus: str | None, kind: str = "3ph", max_it: int = 1200):
        """构网单元始终按“电抗后电压源 + 修正电流源”列写：未限流时修正量为零，限流时修正量把电流压回限值。
        跟网单元为电流源，无功电流随端电压连续变化。对修正量做阻尼不动点迭代。"""
        n = self.n
        k = self.ix[fault_bus] if fault_bus else None
        yf = fault_y012(kind) if fault_bus else None
        c = self.th["c"]
        neg_y2 = (not self.linear) and self.th["neg"] == "y2"                       # 光伏逆变器
        neg_pcs = (not self.linear) and self.th.get("neg_pcs", self.th["neg"]) == "y2"  # 储能变流器
        Ybig = np.zeros((3 * n, 3 * n), complex)
        for s in range(3):
            Ybig[s * n:(s + 1) * n, s * n:(s + 1) * n] = self.Y[s]
        rhs0 = np.zeros(3 * n, complex)
        for sid, i, y1, y2, y0, E in self.src_stamps:
            rhs0[n + i] += y1 * E
        J1 = {cv["id"]: 0j for cv in self.conv}   # 正序电流源（跟网：全电流；构网：修正量）
        J2 = {cv["id"]: 0j for cv in self.conv}
        for cv in self.conv:
            i = cv["bus"]
            if self.linear:
                J1[cv["id"]] = -1j * cv["k"] * cv["in"] * cmath.exp(1j * self.ang0[i])
            elif cv["kind"] == "gfm":
                y = 1 / cv["z"]
                Ybig[n + i, n + i] += y
                rhs0[n + i] += y * c * cmath.exp(1j * self.ang0[i])
                if neg_pcs:
                    Ybig[2 * n + i, 2 * n + i] += y
        if k is not None:
            for p_ in range(3):
                for q_ in range(3):
                    Ybig[p_ * n + k, q_ * n + k] += yf[p_, q_]
        lu = lu_factor(Ybig)
        ids = [cv["id"] for cv in self.conv]
        ang_prev = {cv["id"]: self.ang0[cv["bus"]] for cv in self.conv}
        sat = {cv["id"]: False for cv in self.conv}

        def targets(J1, J2):
            rhs = rhs0.copy()
            for cv in self.conv:
                rhs[n + cv["bus"]] += J1[cv["id"]]
                rhs[2 * n + cv["bus"]] += J2[cv["id"]]
            V = lu_solve(lu, rhs)
            V1, V2 = V[n:2 * n], V[2 * n:]
            T1, T2 = {}, {}
            for cv in self.conv:
                i = cv["bus"]
                lim = cv["k"] * cv["in"]
                if cv["kind"] == "gfm":
                    y = 1 / cv["z"]
                    i2u = -y * V2[i] if neg_pcs else 0j
                    i2 = i2u if abs(i2u) <= 0.5 * lim else 0.5 * lim * i2u / abs(i2u)
                    lim1 = max(lim - abs(i2), 0.2 * lim)
                    iun = y * (c * cmath.exp(1j * self.ang0[i]) - V1[i])
                    isat = iun if abs(iun) <= lim1 else lim1 * iun / abs(iun)
                    sat[cv["id"]] = abs(iun) > lim1
                    T1[cv["id"]], T2[cv["id"]] = isat - iun, i2 - i2u
                else:
                    i2 = 0j
                    if neg_y2:
                        i2u = -self.cfg["pv_inverter"]["y2_pu"] * cv["in"] * V2[i]
                        i2 = i2u if abs(i2u) <= 0.5 * lim else 0.5 * lim * i2u / abs(i2u)
                    lim1 = max(lim - abs(i2), 0.2 * lim)
                    vm = abs(V1[i])
                    ang = cmath.phase(V1[i]) if vm > 0.02 else ang_prev[cv["id"]]
                    ang_prev[cv["id"]] = ang
                    vth = self.cfg["pv_inverter"]["v_lvrt_pu"]
                    iq = min(self.th["k_q"] * max(vth - vm, 0.0), cv["k"])
                    idd = min(cv["id0"], math.sqrt(max(cv["k"] ** 2 - iq ** 2, 0)))
                    t1 = complex(idd, -iq) * cv["in"] * cmath.exp(1j * ang)
                    if abs(t1) > lim1:
                        t1 *= lim1 / abs(t1)
                    sat[cv["id"]] = abs(t1) >= lim1 * 0.999
                    T1[cv["id"]], T2[cv["id"]] = t1, i2
            return V, T1, T2

        ok, V, it = False, None, 0
        if self.linear:
            V, _, _ = targets(J1, J2)
            ok = True
        else:
            for it in range(160):
                V, T1, T2 = targets(J1, J2)
                dmax = max([abs(T1[i] - J1[i]) for i in ids] + [abs(T2[i] - J2[i]) for i in ids] + [0.0])
                if dmax < 1e-5:
                    ok = True
                    break
                al = 0.5 if it < 60 else 0.2
                for i in ids:
                    J1[i] += al * (T1[i] - J1[i])
                    J2[i] += al * (T2[i] - J2[i])
            if not ok:
                # 阻尼迭代不收敛时改用牛顿类求根（hybr）
                from scipy.optimize import root

                def pack(a1, a2):
                    return np.array([f(a[i]) for a in (a1, a2) for i in ids for f in (np.real, np.imag)])

                def unpack(x):
                    m_ = len(ids)
                    z = x[0::2] + 1j * x[1::2]
                    return dict(zip(ids, z[:m_])), dict(zip(ids, z[m_:]))

                def F(x):
                    a1, a2 = unpack(x)
                    _, T1, T2 = targets(a1, a2)
                    return pack(T1, T2) - x

                sol = root(F, pack(J1, J2), method="hybr", tol=1e-10)
                J1, J2 = unpack(sol.x)
                V, T1, T2 = targets(J1, J2)
                dmax = max([abs(T1[i] - J1[i]) for i in ids] + [abs(T2[i] - J2[i]) for i in ids] + [0.0])
                ok = dmax < 1e-4
                it = 160 + sol.nfev
        self.last = dict(V=V, J1=J1, J2=J2, sat=sat, ok=ok, iters=it + 1, neg_y2=neg_y2, neg_pcs=neg_pcs)
        return self._collect(V, k, yf, ok)

    def _collect(self, V, k, yf, ok):
        n = self.n
        V012 = np.vstack([V[:n], V[n:2 * n], V[2 * n:]])  # 3 × n
        out = {"ok": ok, "V012": V012}
        if k is not None:
            If012 = yf @ V012[:, k]
            Iabc = A @ If012
            out["ik_ka"] = float(np.abs(Iabc).max() * self.ibase[k])
            out["i0x3_a"] = float(3 * abs(If012[0]) * self.ibase[k] * 1000)
            out["i1_ka"] = float(abs(If012[1]) * self.ibase[k])
        return out

    def branch_current(self, V012, bid, end="f"):
        """支路首端或末端流入支路的三序电流（标幺）。"""
        for b, i, j, blks in self.branches:
            if b == bid:
                I = np.zeros(3, complex)
                for s in range(3):
                    if blks[s] is None:
                        continue
                    if end == "f":
                        I[s] = blks[s][0, 0] * V012[s, i] + blks[s][0, 1] * V012[s, j]
                    else:
                        I[s] = blks[s][1, 0] * V012[s, i] + blks[s][1, 1] * V012[s, j]
                return I, (i if end == "f" else j)
        return None, None

    def source_current(self, V012, sid):
        """电源注入母线的三序电流（标幺）。"""
        for s, i, y1, y2, y0, E in self.src_stamps:
            if s == sid:
                return np.array([-y0 * V012[0, i], y1 * (E - V012[1, i]), -y2 * V012[2, i]]), i
        for cv in self.conv:
            if cv["id"] == sid:
                i = cv["bus"]
                j1, j2 = self.last["J1"][sid], self.last["J2"][sid]
                if cv["kind"] == "gfm" and not self.linear:
                    y = 1 / cv["z"]
                    E = self.th["c"] * cmath.exp(1j * self.ang0[i])
                    return np.array([0, y * (E - V012[1, i]) + j1, (-y * V012[2, i] if self.last["neg_pcs"] else 0) + j2]), i
                return np.array([0, j1, j2]), i
        return None, None

    def phase_quantities(self, I012, V012_bus, i):
        Iabc = A @ I012
        Vabc = A @ V012_bus
        vpp = min(abs(Vabc[0] - Vabc[1]), abs(Vabc[1] - Vabc[2]), abs(Vabc[2] - Vabc[0])) / math.sqrt(3)
        return {"i_ka": float(np.abs(Iabc).max() * self.ibase[i]), "i0x3_a": float(3 * abs(I012[0]) * self.ibase[i] * 1000),
                "i2_ka": float(abs(I012[2]) * self.ibase[i]), "vpp_pu": float(vpp), "v2_pu": float(abs(V012_bus[2])),
                "v0x3_pu": float(3 * abs(V012_bus[0])), "p1": float((V012_bus[1] * np.conj(I012[1])).real)}

    def zkk(self, bus):
        """故障点正序戴维南阻抗（线性层用于求峰值系数）。"""
        n = self.n
        Y1 = self.Y[1].copy()
        e = np.zeros(n, complex)
        e[self.ix[bus]] = 1
        try:
            return np.linalg.solve(Y1, e)[self.ix[bus]]
        except np.linalg.LinAlgError:
            return complex("nan")


def peak_factor(z: complex) -> float:
    """IEC 60909-0 方法 b：ip = 1.15·κ·√2·Ik″，1.15κ 在高压不超过 2.0。"""
    if not np.isfinite(z.real) or z.imag <= 0:
        return 2.0
    kappa = 1.02 + 0.98 * math.exp(-3 * z.real / z.imag)
    return min(1.15 * kappa, 2.0)


# ---------------------------------------------------------------------------
# 扫描：对一个方式、全部样本、全部故障点和故障类型，记录故障电流和各保护安装处的量
# ---------------------------------------------------------------------------
QN = ("i_ka", "i0x3_a", "vpp_pu", "v2_pu", "v0x3_pu", "i_head_ka", "i0x3_head_a")


def relay_points(m: M.Model) -> list:
    """保护安装处：id、间隔名、设备类别、所在母线、量测对象、被保护元件末端母线。"""
    cfg, ct = m.cfg, m.cfg["equipment"]["ct"]
    kvs = cfg["kv_station"] if cfg.get("trafo") else 10.5
    R = []
    if cfg["grid_connected"]:
        R.append({"id": "IN1", "bay": "电源进线 IN1", "cls": "并网进线", "bus": m.sbus[1], "meas": ("source", "GRID"), "end": None, "ct": ct["pcc"], "kv": kvs, "sw": "PCC"})
    for b in m.branches:
        if b["role"].startswith("col"):
            kind = "光伏集电线路" if b["role"] == "col_pv" else "储能集电线路"
            R.append({"id": b["t"], "bay": f"{b['t'][-1]}#{kind} {b['t']}", "cls": kind, "bus": b["f"], "meas": ("branch", b["id"], "f"),
                      "end": b["t"], "ct": ct["collector"], "kv": kvs, "sw": None, "src": b["t"]})
        elif b["role"] == "tl":
            R.append({"id": b["id"], "bay": f"{b['id'][-1]}#电源出线 TL-O{b['id'][-1]}", "cls": "35 kV 联络线路", "bus": b["f"], "meas": ("branch", b["id"], "f"),
                      "end": b["t"], "ct": ct["tl"], "kv": kvs, "sw": b["sw"]})
        elif b["role"] == "trafo":
            R.append({"id": b["id"] + "H", "bay": f"{b['id'][-1]}#主变进线 TR-I{b['id'][-1]}（高压侧）", "cls": "主变压器", "bus": b["f"], "meas": ("branch", b["id"], "f"),
                      "end": b["t"], "ct": ct["trafo_hv"], "kv": b["vn_hv"], "sw": b["sw"], "sn": b["sn"]})
            R.append({"id": b["id"] + "L", "bay": f"{b['id'][-1]}#主变出线 TR-O{b['id'][-1]}（低压侧）", "cls": "主变低压侧", "bus": b["t"], "meas": ("branch", b["id"], "t"),
                      "end": b["t"], "ct": ct["trafo_lv"], "kv": b["vn_lv"], "sw": b["sw"], "sn": b["sn"], "lv_backup": True})
        elif b["role"] == "feeder":
            lvl = "一级" if b["id"].startswith("LF") else "二级"
            R.append({"id": b["id"], "bay": f"{b['id'][-1]}#负荷馈线（{b['f']}→{b['t']}）", "cls": "10 kV 馈线", "bus": b["f"], "meas": ("branch", b["id"], "f"),
                      "end": b["t"], "ct": ct["feeder10"], "kv": 10.5, "sw": None})
    for tid, x, y in m.ties:
        R.append({"id": tid, "bay": {"BC35": "35 kV 母联 BC", "BCH": "负荷侧 35 kV 分段 BS", "BC10": "10 kV 母联 BC"}[tid], "cls": "母联分段",
                  "bus": x, "meas": ("branch", tid, "f"), "end": y, "ct": ct["tie35"] if m.buses[x] > 11 else ct["tie10"], "kv": m.buses[x], "sw": tid})
    for c in m.caps:
        R.append({"id": c["id"], "bay": f"{c['section']}#电容器 {c['id']}", "cls": "电容器组", "bus": c["bus"], "meas": ("bus",), "end": None, "ct": ct["cap"], "kv": 10.5,
                  "sw": None, "in_a": 1000 * c["step_mvar"] * c["steps"] / (math.sqrt(3) * 10.5)})
    for s in m.sources:
        if s["kind"] == "svg":
            R.append({"id": s["id"], "bay": f"{s['section']}#SVG VC{s['section']}", "cls": "SVG", "bus": s["bus"], "meas": ("bus",), "end": None, "ct": ct["svg"], "kv": kvs,
                      "sw": None, "in_a": 1000 * s["sn"] / (math.sqrt(3) * kvs)})
        elif s["kind"] == "dg":
            R.append({"id": s["id"], "bay": f"{s['section']}#柴油发电机组 DG{s['section']}", "cls": "柴油发电机", "bus": s["bus"], "meas": ("source", s["id"]), "end": None,
                      "ct": ct["dg"], "kv": 10.5, "sw": None, "in_a": 1000 * s["sn"] / (math.sqrt(3) * 10.5)})
    for g in m.grounds:
        kv = m.buses[g["bus"]]
        nm = "小电阻接地兼站用变" if g["kind"] == "ngr" else "消弧线圈接地兼站用变"
        R.append({"id": g["id"], "bay": f"{g['id'][-1]}#{nm} GS{g['id'][-1]}", "cls": "接地变兼站用变", "bus": g["bus"], "meas": ("bus",), "end": None, "ct": ct["gs"],
                  "kv": kv, "sw": g["sw"], "ground": g["kind"]})
    return R


def scan_mode(m: M.Model, mode: dict, samples: list):
    """返回 dict：fault 总量数组 F[sample, bus, type, (ik, 3I0, ok)]、保护处数组 Q[sample, bus, type, relay, q]、
    以及 buses、relay ids、forward 关系。sample 0、1 为第一层的最大、最小，其后为第二层各样本。"""
    cfg = m.cfg
    rel = relay_points(m)
    layers = [(theta_anchor(cfg, "max"), True), (theta_anchor(cfg, "min"), True)] + [(th, False) for th in samples]
    nets = [SeqNet(m, mode, th, lin) for th, lin in layers]
    buses = nets[0].buses
    nb, nt, nr, ns = len(buses), len(FAULTS), len(rel), len(layers)
    F = np.full((ns, nb, nt, 4), np.nan, dtype=np.float32)
    Q = np.full((ns, nb, nt, nr, len(QN)), np.nan, dtype=np.float32)
    # 正向关系：故障点是否在保护的被保护元件一侧
    g = nx.Graph()
    g.add_nodes_from(buses)
    for bid, i, j, _ in nets[0].branches:
        g.add_edge(buses[i], buses[j], key=bid)
    fwd = np.zeros((nr, nb), dtype=bool)
    active = np.zeros(nr, dtype=bool)
    for ri, r in enumerate(rel):
        if r["bus"] not in nets[0].ix:
            continue
        if r["meas"][0] == "source":
            active[ri] = any(s[0] == r["meas"][1] for s in nets[0].src_stamps) or any(s[0] == r["meas"][1] for s in nets[1].src_stamps)
            fwd[ri, :] = True
        elif r["meas"][0] == "bus":
            active[ri] = (r["sw"] is None) or bool(mode.get(r["sw"], 0))
        else:
            bid = r["meas"][1]
            e = next(((buses[i], buses[j]) for b_, i, j, _ in nets[0].branches if b_ == bid), None)
            if e is None:
                continue
            active[ri] = True
            h = g.copy()
            h.remove_edge(*e)
            far = e[1] if e[0] == r["bus"] else e[0]
            comp = nx.node_connected_component(h, far)
            for bi, b in enumerate(buses):
                fwd[ri, bi] = b in comp and b != r["bus"]
    nonconv = 0
    for si, net in enumerate(nets):
        vs = net.has_voltage_source()
        for bi, fb in enumerate(buses):
            for ti, kind in enumerate(FAULTS):
                if net.linear and not vs and kind != "3ph":
                    continue  # 无电压源的线性网络，不对称故障没有定义
                r0 = net.solve(fb, kind)
                if not r0["ok"]:
                    nonconv += 1
                    continue
                zk = net.zkk(fb) if (si == 0 and kind == "3ph") else 0j
                F[si, bi, ti] = (r0["ik_ka"], r0["i0x3_a"], peak_factor(zk) if si == 0 and kind == "3ph" else np.nan, r0["i1_ka"])
                V012 = r0["V012"]
                k = net.ix[fb]
                If012 = fault_y012(kind) @ V012[:, k]
                for ri, r in enumerate(rel):
                    if not active[ri]:
                        continue
                    if r["meas"][0] == "branch":
                        I, i = net.branch_current(V012, r["meas"][1], r["meas"][2])
                    elif r["meas"][0] == "source":
                        I, i = net.source_current(V012, r["meas"][1])
                        if I is not None:
                            I = -I  # 统一为“由母线流向电源”为正，故障时电源侧电流为负向流入
                    else:
                        I, i = np.zeros(3, complex), net.ix[r["bus"]]
                    if I is None:
                        continue
                    pq = net.phase_quantities(I, V012[:, i], i)
                    head = head0 = np.nan
                    if r["bus"] == fb and r["meas"][0] != "bus":
                        Ih = If012 + I  # 故障在出口处时流过保护的电流 = 故障电流 − 本元件侧注入
                        head = float(np.abs(A @ Ih).max() * net.ibase[i])
                        head0 = float(3 * abs(Ih[0]) * net.ibase[i] * 1000)
                    Q[si, bi, ti, ri] = (pq["i_ka"], pq["i0x3_a"], pq["vpp_pu"], pq["v2_pu"], pq["v0x3_pu"], head, head0)
    return {"F": F, "Q": Q, "buses": buses, "relays": rel, "fwd": fwd, "active": active, "nonconv": nonconv,
            "sample_names": ["L1-max", "L1-min"] + [th["name"] for th in samples],
            "ground_info": nets[2].ground_info if len(nets) > 2 else {}}
