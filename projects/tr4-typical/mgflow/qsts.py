"""步骤 3、4　全量时序潮流与越限处置闭环。

步骤 3：对一个运行方式的 8760 h 逐时算交流潮流。导纳矩阵由 pandapower 按（分接、电容器组）
        状态生成并缓存，逐时调用 pandapower 的牛顿法内核 newtonpf；每隔若干小时用完整的
        pandapower.runpp 抽查，偏差超限即报错。
步骤 4：逐时按“控制 → 回写能量层”处置：
        电压越限：先投切 10 kV 电容器，再调主变分接，孤网时最后调构网参考电压；
        支路过载：负荷侧过载折算成切负荷量，电源侧过载折算成光伏限功率，回写状态机重算，
        只重算运行点变化的时刻，直到约束不再增加。
        控制用尽仍越限的时刻记为“未解决”，交给步骤 5 换方式或改一次设备。
假设：两段负荷对称；并网时 PCC 母线电压恒定（未计 SVG 对电压的抬升，偏保守）；
      孤网时站端母线为构网参考，平衡功率按台数平均计入各储能集电线。
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from . import energy as EN
from . import model as M

warnings.filterwarnings("ignore")


class Engine:
    def __init__(self, m: M.Model, mode: dict, regime: str):
        import pandapower as pp
        self.pp = pp
        self.m, self.mode, self.regime = m, mode, regime
        self.net = M.to_pandapower(m, mode, regime)
        self.idx = self.net["_idx"]
        self.cache = {}
        self.bus_names = list(m.buses)
        self.br_ids = [b["id"] for b in m.branches]
        self.loads = m.loads
        self.tan = np.array([math.tan(math.acos(l["pf"])) for l in m.loads])
        self.pv_ids = [s["id"] for s in m.sources if s["kind"] == "pv"]
        self.ess_ids = [s["id"] for s in m.sources if s["kind"] == "ess"]
        self.n_checks = 0
        self.max_check_dev = 0.0

    def _prep(self, tap: tuple, cap: tuple):
        key = (tap, cap)
        if key in self.cache:
            return self.cache[key]
        pp, net, m = self.pp, self.net, self.m
        tr_ids = list(self.idx["trafo"])
        M.set_controls(m, net, dict(zip(tr_ids, tap)), dict(zip([c["id"] for c in m.caps], cap)))
        net.load["p_mw"] = 1.0
        net.load["q_mvar"] = 0.3
        pp.runpp(net, tolerance_mva=1e-8, numba=True)
        from pandapower.pd2ppc import _pd2ppc
        from pandapower.pypower.bustypes import bustypes
        from pandapower.pypower.makeYbus import makeYbus
        ppc, ppci = _pd2ppc(net)
        Ybus, Yf, Yt = makeYbus(ppci["baseMVA"], ppci["bus"], ppci["branch"])
        ref, pvb, pqb = bustypes(ppci["bus"], ppci["gen"])
        lk = net._pd2ppc_lookups["bus"]
        nb = Ybus.shape[0]
        base = ppci["baseMVA"]
        raw = np.array([lk[self.idx["bus"][b]] for b in self.bus_names])
        live = (raw >= 0) & (raw < nb) & np.array([not np.isnan(net.res_bus.vm_pu.at[self.idx["bus"][b]]) for b in self.bus_names])
        bus_i = np.where(live, raw, 0)
        A_load = np.zeros((nb, len(self.loads)))
        for j, l in enumerate(self.loads):
            A_load[lk[self.idx["bus"][l["bus"]]], j] = 1
        sg = self.pv_ids + self.ess_ids
        A_sg = np.zeros((nb, len(sg)))
        for j, s in enumerate(sg):
            A_sg[lk[net.sgen.bus.at[self.idx["sgen"][s]]], j] = 1
        # 支路在内部编号中的位置
        br_lk = net._pd2ppc_lookups["branch"]
        is_mask = ppc["branch"][:, 10].real.astype(int) == 1  # BR_STATUS
        assert is_mask.sum() == ppci["branch"].shape[0]
        pos = np.cumsum(is_mask) - 1
        rows = []
        for b in m.branches:
            if b["kind"] == "line":
                k = br_lk["line"][0] + list(net.line.index).index(self.idx["line"][b["id"]])
                on = bool(net.line.in_service.at[self.idx["line"][b["id"]]])
            else:
                k = br_lk["trafo"][0] + list(net.trafo.index).index(self.idx["trafo"][b["id"]])
                on = bool(net.trafo.in_service.at[self.idx["trafo"][b["id"]]])
            rows.append(pos[k] if (on and is_mask[k]) else -1)
        rows = np.array(rows)
        kv_f = np.array([m.buses[b["f"]] for b in m.branches])
        kv_t = np.array([m.buses[b["t"]] for b in m.branches])
        rate = np.array([b["rated_a"] / 1000 if b["kind"] == "line" else b["sn"] / (math.sqrt(3) * b["vn_hv"]) for b in m.branches])
        d = dict(Ybus=Ybus.tocsr(), Yf=Yf.tocsr(), Yt=Yt.tocsr(), ref=ref, pv=pvb, pq=pqb,
                 ppci=ppci, options=dict(net._options), base=base, bus_i=bus_i, live=live, A_load=A_load, A_sg=A_sg,
                 rows=rows, kv_f=kv_f, kv_t=kv_t, rate=rate, fbus=ppci["branch"][:, 0].real.astype(int), tbus=ppci["branch"][:, 1].real.astype(int))
        self.cache[key] = d
        return d

    def solve(self, p_load: np.ndarray, p_sg: np.ndarray, q_sg: np.ndarray, tap: tuple, cap: tuple, vref: float, check=False):
        """p_load：各负荷 MW；p_sg/q_sg：光伏和储能集电线末端注入。返回电压、支路电流等。"""
        from pandapower.pypower.newtonpf import newtonpf
        d = self._prep(tap, cap)
        S = (d["A_sg"] @ (p_sg + 1j * q_sg) - d["A_load"] @ (p_load * (1 + 1j * self.tan))) / d["base"]
        V0 = np.ones(len(S), complex)
        V0[d["ref"]] = vref
        out = newtonpf(d["Ybus"], S, V0, d["ref"], d["pv"], d["pq"], d["ppci"], d["options"])
        V, ok = out[0], out[1]
        Ibus = d["Ybus"] @ V
        s_slack = ((V[d["ref"]] * np.conj(Ibus[d["ref"]])).sum() - S[d["ref"]].sum()) * d["base"]
        i_ka = np.zeros(len(d["rows"]))
        sel = d["rows"] >= 0
        If_all = np.abs(d["Yf"] @ V)
        It_all = np.abs(d["Yt"] @ V)
        i_ka[sel] = np.maximum(If_all[d["rows"][sel]] * d["base"] / (math.sqrt(3) * d["kv_f"][sel]),
                               It_all[d["rows"][sel]] * d["base"] / (math.sqrt(3) * d["kv_t"][sel]) * (d["kv_t"][sel] / d["kv_f"][sel]))
        p_from = np.zeros(len(d["rows"]))
        Sf = V[d["fbus"]] * np.conj(d["Yf"] @ V) * d["base"]
        p_from[sel] = Sf[d["rows"][sel]].real
        St = V[d["tbus"]] * np.conj(d["Yt"] @ V) * d["base"]
        s_f = np.zeros(len(d["rows"]), complex); s_t = np.zeros(len(d["rows"]), complex)
        s_f[sel] = Sf[d["rows"][sel]]; s_t[sel] = St[d["rows"][sel]]
        vm = np.where(d["live"], np.abs(V[d["bus_i"]]), np.nan)
        if not ok or not np.isfinite(vm[d["live"]]).all() or np.nanmin(vm) < 0.5:
            return dict(ok=False, vm=np.where(d["live"], 0.0, np.nan), i_ka=i_ka * 0, loading=i_ka * 0, s_slack=0j, loss=0.0, p_from=p_from * 0, s_f=p_from * 0j, s_t=p_from * 0j)
        loss = float((V * np.conj(Ibus)).real.sum() * d["base"])
        if check:
            self._check(p_load, p_sg, q_sg, tap, cap, vref, vm)
        return dict(ok=True, vm=vm, i_ka=i_ka, loading=100 * i_ka / d["rate"], s_slack=complex(s_slack), loss=loss, p_from=p_from, s_f=s_f, s_t=s_t)

    def _check(self, p_load, p_sg, q_sg, tap, cap, vref, vm):
        pp, net, m = self.pp, self.net, self.m
        M.set_controls(m, net, dict(zip(list(self.idx["trafo"]), tap)), dict(zip([c["id"] for c in m.caps], cap)))
        for j, l in enumerate(self.loads):
            net.load.at[self.idx["load"][l["id"]], "p_mw"] = p_load[j]
            net.load.at[self.idx["load"][l["id"]], "q_mvar"] = p_load[j] * self.tan[j]
        for j, s in enumerate(self.pv_ids + self.ess_ids):
            net.sgen.at[self.idx["sgen"][s], "p_mw"] = p_sg[j]
            net.sgen.at[self.idx["sgen"][s], "q_mvar"] = q_sg[j]
        net.ext_grid["vm_pu"] = vref
        pp.runpp(net, tolerance_mva=1e-8)
        ref = np.array([net.res_bus.vm_pu.at[self.idx["bus"][b]] for b in self.bus_names])
        dev = np.nanmax(np.abs(ref - vm))
        self.n_checks += 1
        self.max_check_dev = max(self.max_check_dev, float(dev))
        if dev > 1e-6:
            raise RuntimeError(f"newtonpf 与 runpp 偏差 {dev:.2e} p.u.")


def _sec_bus_index(m):
    names = list(m.buses)
    return {s: [names.index(b) for b in (f"L{s}", f"F{s}", f"X{s}")] for s in (1, 2)}


def run_mode(m: M.Model, mode_rec: dict, scenario: str, shapes: pd.DataFrame, hours=None, check_every=400, max_outer=8):
    """对一个方式跑全年时序潮流和处置闭环。返回 (逐时表, 汇总, 支路最大电流表)。"""
    cfg, regime, mode = m.cfg, mode_rec["regime"], mode_rec["switches"]
    lim = cfg["limits"]
    eng = Engine(m, mode, regime)
    n = len(shapes)
    hours = np.arange(n) if hours is None else np.asarray(hours)
    caps = {"pv_cap": np.full(n, np.inf), "shed_forced": np.zeros(n), "ess_cap": np.full(n, np.inf)}
    traj0 = EN.run(cfg, regime, scenario, shapes, None)
    traj = traj0
    tr_ids = list(eng.idx["trafo"])
    tr_on = [bool(mode.get(t, 1)) for t in tr_ids]
    cap_ids = [c["id"] for c in m.caps]
    tc = cfg["transformer"]
    secb = _sec_bus_index(m)
    names = list(m.buses)
    # 每段 10 kV 母线由哪台主变供电
    feeder_tr = {}
    for s in (1, 2):
        if not tr_ids:
            feeder_tr[s] = None
        elif mode.get(f"T{s}", 0) and f"T{s}" in tr_ids:
            feeder_tr[s] = tr_ids.index(f"T{s}")
        else:
            feeder_tr[s] = next((i for i, on in enumerate(tr_on) if on), None)
    cap_of = {s: [i for i, c in enumerate(m.caps) if c["section"] == s] for s in (1, 2)}
    vopts = cfg["station"]["vref_island_options_pu"]
    vref0 = cfg["station"]["vref_grid_pu" if regime == "grid" else "vref_island_pu"]
    x_share = 1 - cfg["load"]["share_F"]
    n_pv, n_ess = len(eng.pv_ids), len(eng.ess_ids)
    roles = [b["role"] for b in m.branches]
    ess_rows = [i for i, r in enumerate(roles) if r == "col_ess"]
    kv_s = cfg["kv_station"] if cfg.get("trafo") else 10.5

    tie_defs = []
    for tid, ta, tb in m.ties:
        if mode.get(tid, 0):
            tie_defs.append((tid, names.index(tb), m.buses[tb],
                             [(j, "f") for j, b in enumerate(m.branches) if b["f"] == tb] + [(j, "t") for j, b in enumerate(m.branches) if b["t"] == tb],
                             [j for j, l in enumerate(m.loads) if l["bus"] == tb]))
    tie_hist = np.zeros((n, max(len(tie_defs), 1)), dtype=np.float32)
    sect = {}
    N = n
    res = {k: np.full(N, np.nan) for k in ("vmin", "vmax", "load_max", "loss", "p_slack", "q_slack", "vref")}
    res_i = {k: np.zeros(N, dtype=np.int16) for k in ("vmin_bus", "load_max_br", "actions", "unres_v", "unres_ol", "pre_viol", "nonconv")}
    tap_hist = np.zeros((N, max(len(tr_ids), 1)), dtype=np.int8)
    cap_hist = np.zeros((N, max(len(cap_ids), 1)), dtype=np.int8)
    i_hist = np.zeros((N, len(m.branches)), dtype=np.float32)
    v_hist = np.zeros((N, len(names)), dtype=np.float32)
    done = np.zeros(N, bool)
    n_pf = 0
    todo = hours
    outer_log = []
    for outer in range(max_outer):
        new_shed = caps["shed_forced"].copy()
        new_pvcap = caps["pv_cap"].copy()
        new_esscap = caps["ess_cap"].copy()
        tap = [0] * len(tr_ids)
        cap = [0] * len(cap_ids)
        vref = vref0
        todo_set = set(int(h) for h in todo)
        for t in hours:
            t = int(t)
            if t not in todo_set:
                if done[t]:
                    tap = list(tap_hist[t][: len(tr_ids)])
                    cap = list(cap_hist[t][: len(cap_ids)])
                    vref = float(res["vref"][t])
                continue
            row = traj.iloc[t]
            shed = row.shed_mw
            req = row.load_req_mw
            shed_x = min(shed, req * x_share)
            shed_f = shed - shed_x
            p_load = np.array([(req * l["share"] - (shed_f if l["bus"][0] == "F" else shed_x)) / 2 for l in m.loads]).clip(min=0)
            p_sg = np.array([row.pv_mw / n_pv] * n_pv + [row.ess_mw / n_ess] * n_ess)
            q_sg = np.zeros_like(p_sg)
            acts, unres_v, pre = 0, 0, 0
            for it in range(12):
                r = eng.solve(p_load, p_sg, q_sg, tuple(int(x) for x in tap), tuple(int(x) for x in cap), vref,
                              check=(it == 0 and check_every and t % check_every == 0))
                n_pf += 1
                if not r["ok"]:
                    break
                changed = False
                stuck = False
                for s in (1, 2):
                    v = r["vm"][secb[s]]
                    lo, hi = np.nanmin(v), np.nanmax(v)
                    under, over = lo < lim["v_min_pu"] - 1e-9, hi > lim["v_max_pu"] + 1e-9
                    if not (under or over):
                        continue
                    if it == 0:
                        pre = 1
                    if under and over:
                        stuck = True
                        continue
                    ci = cap_of[s] if not mode.get("BC10", 0) else cap_of[1] + cap_of[2]
                    ti = feeder_tr[s]
                    if under:
                        c_ok = [i for i in ci if cap[i] < m.caps[i]["steps"]]
                        if c_ok:
                            cap[c_ok[0]] += 1; changed = True
                        elif ti is not None and tap[ti] > tc["tap_min"]:
                            tap[ti] -= 1; changed = True
                        else:
                            stuck = True
                    else:
                        c_ok = [i for i in ci if cap[i] > 0]
                        if c_ok:
                            cap[c_ok[0]] -= 1; changed = True
                        elif ti is not None and tap[ti] < tc["tap_max"]:
                            tap[ti] += 1; changed = True
                        else:
                            stuck = True
                    if changed:
                        break
                if changed:
                    acts += 1
                    continue
                if stuck and regime == "island":
                    vall = np.concatenate([r["vm"][secb[1]], r["vm"][secb[2]]])
                    lo, hi = np.nanmin(vall), np.nanmax(vall)
                    if lo < lim["v_min_pu"] and hi <= lim["v_max_pu"] and vref < max(vopts) - 1e-9:
                        vref = min(v for v in vopts if v > vref + 1e-9); acts += 1; continue
                    if hi > lim["v_max_pu"] and lo >= lim["v_min_pu"] and vref > min(vopts) + 1e-9:
                        vref = max(v for v in vopts if v < vref - 1e-9); acts += 1; continue
                unres_v = int(stuck)
                break
            else:
                unres_v = 1
            nonconv = 0
            unres_ol = 0
            if not r["ok"]:
                # 不收敛：按功率主导方向削减后回写
                nonconv = 1
                if row.pv_mw > row.load_mw:
                    new_pvcap[t] = min(new_pvcap[t], row.pv_mw * 0.7)
                elif abs(row.ess_mw) > row.load_mw:
                    new_esscap[t] = min(new_esscap[t], abs(row.ess_mw) * 0.7)
                else:
                    new_shed[t] = max(new_shed[t], req - (req - shed) * 0.7)
            else:
                # 孤网：平衡功率分摊到储能集电线
                if regime == "island" and ess_rows:
                    u = np.nanmean(r["vm"][[names.index(b) for b in m.sbus.values()]])
                    s_each = abs(complex(row.ess_mw, 0) / n_ess + r["s_slack"] / n_ess)
                    r["i_ka"][ess_rows] = s_each / (math.sqrt(3) * kv_s * u)
                    r["loading"][ess_rows] = 100 * r["i_ka"][ess_rows] / np.array([m.branches[i]["rated_a"] / 1000 for i in ess_rows])
                # 过载折算：按有功方向区分负荷侧和电源侧
                ol = np.where(r["loading"] > lim["loading_max_pct"] + 1e-6)[0]
                w_load = max((r["loading"][i] for i in ol if roles[i] == "feeder" or (roles[i] in ("trafo", "tl") and r["p_from"][i] >= 0)), default=0)
                w_gen = max((r["loading"][i] for i in ol if roles[i].startswith("col") or (roles[i] in ("trafo", "tl") and r["p_from"][i] < 0)), default=0)
                k = lim["loading_max_pct"] * 0.995
                if w_load > 0:
                    new_shed[t] = max(new_shed[t], req - (req - shed) * k / w_load)
                if w_gen > 0:
                    if row.pv_mw > 1e-6:
                        new_pvcap[t] = min(new_pvcap[t], row.pv_mw * k / w_gen)
                    elif abs(row.ess_mw) > 1e-6:
                        new_esscap[t] = min(new_esscap[t], abs(row.ess_mw) * k / w_gen)
                    else:
                        unres_ol = 1
            res["vmin"][t] = np.nanmin(r["vm"]) if r["ok"] else np.nan; res["vmax"][t] = np.nanmax(r["vm"]) if r["ok"] else np.nan
            res_i["vmin_bus"][t] = int(np.nanargmin(r["vm"]))
            res["load_max"][t] = r["loading"].max(); res_i["load_max_br"][t] = int(r["loading"].argmax())
            res["loss"][t] = r["loss"]; res["p_slack"][t] = r["s_slack"].real; res["q_slack"][t] = r["s_slack"].imag
            res["vref"][t] = vref
            res_i["actions"][t] = acts; res_i["unres_v"][t] = unres_v; res_i["unres_ol"][t] = unres_ol; res_i["nonconv"][t] = nonconv
            if outer == 0:
                res_i["pre_viol"][t] = pre
            if r["ok"]:
                for q, (tid, bix, kvb, brs, lds) in enumerate(tie_defs):
                    sx = sum(r["s_f"][j] if e == "f" else r["s_t"][j] for j, e in brs) + sum(p_load[j] * (1 + 1j * eng.tan[j]) for j in lds)
                    tie_hist[t, q] = abs(sx) / (math.sqrt(3) * kvb * max(r["vm"][bix], 0.5))
            sect[t] = (p_load, p_sg, tuple(int(x) for x in tap), tuple(int(x) for x in cap), vref, r["s_slack"], r["loss"])
            tap_hist[t][: len(tr_ids)] = tap; cap_hist[t][: len(cap_ids)] = cap
            i_hist[t] = r["i_ka"]; v_hist[t] = np.nan_to_num(r["vm"])
            done[t] = True
        d_shed = float((new_shed - caps["shed_forced"]).clip(min=0).sum())
        d_pv = int((new_pvcap < caps["pv_cap"] - 1e-9).sum()) + int((new_esscap < caps["ess_cap"] - 1e-9).sum())
        outer_log.append({"iter": outer, "pf_hours": len(todo_set), "added_shed_mwh": round(d_shed, 2), "source_capped_hours": d_pv})
        if d_shed < 1e-6 and d_pv == 0:
            break
        caps = {"pv_cap": new_pvcap, "shed_forced": new_shed, "ess_cap": new_esscap}
        new_traj = EN.run(cfg, regime, scenario, shapes, caps)
        diff = (np.abs(new_traj[["load_mw", "pv_mw", "ess_mw"]].to_numpy() - traj[["load_mw", "pv_mw", "ess_mw"]].to_numpy()).max(axis=1) > 1e-6)
        traj = new_traj
        todo = np.array([h for h in hours if diff[h]])
        if len(todo) == 0:
            break
    hh = hours
    df = pd.DataFrame({"hour": hh, "state": traj.state.to_numpy()[hh], "load_mw": traj.load_mw.to_numpy()[hh], "shed_mw": traj.shed_mw.to_numpy()[hh],
                       "pv_mw": traj.pv_mw.to_numpy()[hh], "ess_mw": traj.ess_mw.to_numpy()[hh], "soc": traj.soc.to_numpy()[hh],
                       "grid_mw": traj.grid_mw.to_numpy()[hh],
                       **{k: v[hh] for k, v in res.items()}, **{k: v[hh] for k, v in res_i.items()}})
    for j, tname in enumerate(tr_ids):
        df[f"tap_{tname}"] = tap_hist[hh, j]
    for j, cname in enumerate(cap_ids):
        df[f"cap_{cname}"] = cap_hist[hh, j]
    df["vmin_bus"] = [names[i] for i in df.vmin_bus]
    df["load_max_br"] = [eng.br_ids[i] for i in df.load_max_br]
    df["shed_net_mw"] = (traj.shed_mw.to_numpy() - traj0.shed_mw.to_numpy())[hh]
    df["pv_cut_net_mw"] = (traj0.pv_mw.to_numpy() - traj.pv_mw.to_numpy()).clip(min=0)[hh]
    kmin, kmax = int(df.vmin.fillna(9).idxmin()), int(df.vmax.fillna(-9).idxmax())
    # 支路最大电流
    ih = i_hist[hh]
    il = []
    for j, b in enumerate(m.branches):
        k = int(ih[:, j].argmax())
        rate = b["rated_a"] if b["kind"] == "line" else 1000 * b["sn"] / (math.sqrt(3) * b["vn_hv"])
        il.append({"branch": b["id"], "role": b["role"], "i_lmax_a": round(1000 * float(ih[k, j]), 1), "hour": int(hh[k]),
                   "rated_a": round(rate, 1), "loading_pct": round(100 * 1000 * float(ih[k, j]) / rate, 1)})
    for q, (tid, bix, kvb, brs, lds) in enumerate(tie_defs):
        k = int(tie_hist[hh, q].argmax())
        il.append({"branch": tid, "role": "tie", "i_lmax_a": round(1000 * float(tie_hist[hh, q][k]), 1), "hour": int(hh[k]), "rated_a": 1250.0,
                   "loading_pct": round(100 * 1000 * float(tie_hist[hh, q][k]) / 1250.0, 1)})
    if regime == "grid":
        sabs = np.hypot(df.p_slack.fillna(0), df.q_slack.fillna(0)).to_numpy()
        k = int(sabs.argmax())
        ia = 1000 * sabs[k] / (math.sqrt(3) * kv_s * vref0)
        il.append({"branch": "IN1", "role": "pcc", "i_lmax_a": round(float(ia), 1), "hour": int(hh[k]), "rated_a": 1250.0, "loading_pct": round(100 * ia / 1250.0, 1)})
    # 极限断面：供第二个工具复算
    tags = {"最大负荷": int(df.load_mw.idxmax()), "最小负荷": int(df.load_mw.idxmin()), "最低电压": kmin, "最高电压": kmax,
            "最大负载率": int(df.load_max.fillna(-1).idxmax()), "最大光伏": int(df.pv_mw.idxmax()), "最大充电": int(df.ess_mw.idxmin()),
            "最大放电": int(df.ess_mw.idxmax())}
    if regime == "grid":
        tags["最大购电"] = int(df.p_slack.fillna(-9e9).idxmax())
        tags["最大无功交换"] = int(df.q_slack.abs().fillna(-1).idxmax())
    sections = []
    for tag, k in tags.items():
        t = int(hh[k])
        if t not in sect or df.nonconv[k]:
            continue
        pl, ps, tp, cp, vr, ss, ls = sect[t]
        sections.append({"tag": tag, "mode": mode_rec["id"], "regime": regime, "scenario": scenario, "hour": t,
                         "loads_mw": {l["id"]: round(float(pl[j]), 5) for j, l in enumerate(m.loads)},
                         "loads_mvar": {l["id"]: round(float(pl[j] * eng.tan[j]), 5) for j, l in enumerate(m.loads)},
                         "sources_mw": {sid_: round(float(ps[j]), 5) for j, sid_ in enumerate(eng.pv_ids + eng.ess_ids)},
                         "tap": dict(zip(tr_ids, tp)), "cap_steps": dict(zip(cap_ids, cp)), "vref_pu": vr,
                         "expect": {"slack_mw": round(ss.real, 4), "slack_mvar": round(ss.imag, 4), "loss_mw": round(ls, 4),
                                    "vm_pu": {b: round(float(v_hist[t][j]), 6) for j, b in enumerate(names) if v_hist[t][j] > 0},
                                    "i_a": {b["id"]: round(1000 * float(i_hist[t][j]), 2) for j, b in enumerate(m.branches) if i_hist[t][j] > 0}}})
    tapops = int(np.abs(np.diff(tap_hist[hh].astype(int), axis=0)).sum()) if len(hh) > 1 else 0
    capops = int(np.abs(np.diff(cap_hist[hh].astype(int), axis=0)).sum()) if len(hh) > 1 else 0
    summ = {"mode": mode_rec["id"], "regime": regime, "scenario": scenario, "hours": int(len(hh)), "pf_runs": n_pf,
            "nonconverged_h": int(df.nonconv.sum()),
            "pre_control_violation_h": int(df.pre_viol.sum()), "control_actions": int(df.actions.sum()),
            "unresolved_v_h": int(df.unres_v.sum()), "unresolved_overload_h": int(df.unres_ol.sum()),
            "net_shed_mwh": round(float(df.shed_net_mw.clip(lower=0).sum()), 1), "net_shed_h": int((df.shed_net_mw > 1e-6).sum()),
            "net_pv_cut_mwh": round(float(df.pv_cut_net_mw.sum()), 1),
            "loss_mwh": round(float(df.loss.sum()), 1), "loss_pct_of_load": round(100 * float(df.loss.sum()) / max(float(df.load_mw.sum()), 1e-9), 3),
            "vmin_pu": round(float(df.vmin[kmin]), 5), "vmin_bus": df.vmin_bus[kmin], "vmin_hour": int(df.hour[kmin]),
            "vmax_pu": round(float(df.vmax[kmax]), 5), "vmax_hour": int(df.hour[kmax]),
            "loading_max_pct": round(float(df.load_max.max()), 2), "loading_max_branch": df.load_max_br[int(df.load_max.fillna(-1).idxmax())],
            "tap_ops": tapops, "cap_ops": capops, "closure_iters": len(outer_log), "closure_log": outer_log,
            "runpp_checks": eng.n_checks, "runpp_max_dev_pu": eng.max_check_dev}
    extra = {"sections": sections, "ok": ((df.unres_v == 0) & (df.unres_ol == 0) & (df.nonconv == 0)).to_numpy(),
             "shed_net": (df.shed_net_mw > 1e-6).to_numpy()}
    return df, summ, il, extra
