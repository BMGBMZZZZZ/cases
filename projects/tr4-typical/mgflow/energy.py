"""步骤 1　能量层：逐时状态机电力电量平衡（铜板，不含网络）。

输入：方案参数、regime（'grid' 并网 / 'island' 孤网）、场景、8760 h 源荷标幺曲线、
      网络层回写的逐时约束 caps = {'pv_cap', 'shed_forced', 'ess_cap'}（均为 MW 数组）。
输出：逐时 DataFrame（状态、负荷、切负荷、光伏、弃光、储能、SOC、购电、柴发）及状态统计。
假设：步长 1 h；并网为自发自用、不上网；储能在并网时保留孤岛备用 SOC；
      切负荷先切三级（X 点），再切二级及以上（F 点）。功率正方向：购电、储能放电为正。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

STATES = {
    "grid": ["G_PV_CHARGE", "G_PV_EXPORT", "G_PV_CURTAIL", "G_ESS_DISCHARGE", "G_IMPORT", "G_RESERVE_USED", "G_SHED"],
    "island": ["I_PV_CHARGE", "I_PV_CURTAIL", "I_ESS_DISCHARGE", "I_DIESEL", "I_SHED_L3", "I_SHED_L2"],
}

SCENARIOS = {
    "base": {"load_factor": 1.0, "pv_shape": "pv_pu", "cloudy_weeks": [], "desc": "首年基准"},
    "stress": {"load_factor": 1.15, "pv_shape": "pv_aged_pu", "cloudy_weeks": [(336, 504), (4704, 4872)], "cloudy_factor": 0.2,
               "desc": "压力场景：负荷增长 15%、光伏老化、冬夏各一周阴雨（光伏按 20%）；系数为假设"},
}


def run(cfg: dict, regime: str, scenario: str, shapes: pd.DataFrame, caps: dict | None = None) -> pd.DataFrame:
    sc = SCENARIOS[scenario]
    n = len(shapes)
    load_req = 2 * cfg["load_mw_per_section"] * shapes["load_pu"].to_numpy() * sc["load_factor"]
    pv_av = cfg["pv_mw"] * shapes[sc["pv_shape"]].to_numpy().copy()
    for a, b in sc["cloudy_weeks"]:
        pv_av[a:b] *= sc["cloudy_factor"]
    caps = caps or {}
    pv_cap = caps.get("pv_cap", np.full(n, np.inf))
    shed_forced = caps.get("shed_forced", np.zeros(n))
    ess_cap = caps.get("ess_cap", np.full(n, np.inf))
    pcs, g, dg = cfg["pcs"], cfg["grid"], cfg["diesel"]
    E, pmax0 = cfg["ess_mwh"], cfg["ess_mw"]
    ec, ed = pcs["eff_charge"], pcs["eff_discharge"]
    smin, smax, sres = pcs["soc_min"], pcs["soc_max"], pcs["soc_island_reserve"]
    dg_cap = 2 * dg["sn_mva"] * dg["cos_phi"] if dg["enabled"] else 0.0
    x_share = 1 - cfg["load"]["share_F"]
    soc = pcs["soc_init"]
    rows = []
    for t in range(n):
        req = load_req[t]
        pmax = min(pmax0, ess_cap[t])
        shed = min(shed_forced[t], req)
        load = req - shed
        pv = min(pv_av[t], pv_cap[t])
        ess = grid = dgp = 0.0
        if pv >= load:
            sur = pv - load
            ch = min(sur, pmax, (smax - soc) * E / ec)
            ess = -ch
            exp = min(sur - ch, g["export_cap_mw"]) if regime == "grid" else 0.0
            grid = -exp
            pv = load + ch + exp
            if regime == "grid":
                state = "G_PV_CURTAIL" if pv < min(pv_av[t], pv_cap[t]) - 1e-9 else ("G_PV_EXPORT" if exp > 1e-9 else "G_PV_CHARGE")
            else:
                state = "I_PV_CURTAIL" if pv < min(pv_av[t], pv_cap[t]) - 1e-9 else "I_PV_CHARGE"
        else:
            need = load - pv
            if regime == "grid":
                dis = min(need, pmax, max(soc - sres, 0.0) * E * ed)
                imp = min(need - dis, g["import_cap_mw"])
                state = "G_IMPORT" if imp > 1e-9 else "G_ESS_DISCHARGE"
                rem = need - dis - imp
                if rem > 1e-9:
                    extra = min(rem, pmax - dis, max(soc - smin, 0.0) * E * ed - dis)
                    extra = max(extra, 0.0)
                    dis += extra
                    rem -= extra
                    state = "G_RESERVE_USED"
                    if rem > 1e-9:
                        shed += rem
                        load -= rem
                        state = "G_SHED"
                ess, grid = dis, imp
            else:
                dis = min(need, pmax, max(soc - smin, 0.0) * E * ed)
                rem = need - dis
                state = "I_ESS_DISCHARGE"
                if rem > 1e-9 and dg_cap > 0:
                    dgp = min(rem, dg_cap)
                    rem -= dgp
                    state = "I_DIESEL"
                if rem > 1e-9:
                    shed += rem
                    load -= rem
                    state = "I_SHED_L3" if shed <= req * x_share + 1e-9 else "I_SHED_L2"
                ess = dis
        soc += (-ess * ec if ess < 0 else -ess / ed) / E
        soc = min(max(soc, 0.0), 1.0)
        rows.append((t, state, req, load, shed, pv_av[t], pv, ess, soc, grid, dgp))
    df = pd.DataFrame(rows, columns=["hour", "state", "load_req_mw", "load_mw", "shed_mw", "pv_avail_mw", "pv_mw", "ess_mw", "soc", "grid_mw", "dg_mw"])
    df["curtail_mw"] = df["pv_avail_mw"] - df["pv_mw"]
    return df


def summary(df: pd.DataFrame, regime: str) -> dict:
    cnt = df["state"].value_counts().to_dict()
    return {
        "demand_mwh": round(df.load_req_mw.sum(), 1), "served_pct": round(100 * df.load_mw.sum() / df.load_req_mw.sum(), 3),
        "shed_mwh": round(df.shed_mw.sum(), 1), "shed_hours": int((df.shed_mw > 1e-6).sum()),
        "pv_used_pct": round(100 * df.pv_mw.sum() / max(df.pv_avail_mw.sum(), 1e-9), 2),
        "import_mwh": round(df.grid_mw.clip(lower=0).sum(), 1), "dg_mwh": round(df.dg_mw.sum(), 1),
        "soc_min": round(df.soc.min(), 3),
        "states_triggered": {s: int(cnt.get(s, 0)) for s in STATES[regime] if cnt.get(s, 0) > 0},
        "states_removed": [s for s in STATES[regime] if cnt.get(s, 0) == 0],
    }
