"""参数化主接线模板：由方案参数生成中性网络模型，并转换为 pandapower 网络。

输入：schemes/base.json 与 schemes/S*.json 合并后的参数字典。
输出：Model（母线、支路、母联、方式开关、电源、负荷、接地点）及 pandapower 网络。
假设：八回或四回集电线各自建模到站端母线；变流器直接挂在集电线末端（箱变阻抗不单列）；
      负荷按 R2 的 L→F→X 两级馈线布置；两段镜像。
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def val(x):
    """取参数基准值：{'value':…, 'interval':…} 取 value，其余原样返回。"""
    return x["value"] if isinstance(x, dict) and "value" in x else x


def interval(x):
    if isinstance(x, dict) and "interval" in x:
        return tuple(x["interval"])
    if isinstance(x, dict) and "options" in x:
        return tuple(x["options"])
    v = val(x)
    return (v, v)


def _merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _merge(a[k], v)
        else:
            a[k] = copy.deepcopy(v)
    return a


def load_scheme(sid: str, overrides: dict | None = None) -> dict:
    base = json.loads((ROOT / "schemes" / "base.json").read_text(encoding="utf-8"))
    sch = json.loads((ROOT / "schemes" / f"{sid}.json").read_text(encoding="utf-8"))
    cfg = _merge(base, sch)
    for k in [k for k in cfg if k.endswith("_override")]:
        _merge(cfg[k[: -len("_override")]], cfg.pop(k))
    if overrides:
        _merge(cfg, overrides)
    return cfg


def load_shapes() -> pd.DataFrame:
    df = pd.read_csv(ROOT / "profiles" / "tr4_shapes_8760.csv")
    for c in ("pv_pu", "pv_aged_pu"):
        df[c] = df[c] / df["pv_pu"].max()
    return df


@dataclass
class Model:
    cfg: dict
    buses: dict = field(default_factory=dict)        # 名称 -> 额定电压 kV
    branches: list = field(default_factory=list)     # 线路、主变
    ties: list = field(default_factory=list)         # 母联 (id, a, b)
    switches: list = field(default_factory=list)     # 决定运行方式的开关
    sources: list = field(default_factory=list)
    loads: list = field(default_factory=list)
    caps: list = field(default_factory=list)
    grounds: list = field(default_factory=list)
    sbus: dict = field(default_factory=dict)         # 段号 -> 站端母线
    lbus: dict = field(default_factory=dict)         # 段号 -> 10 kV 母线

    def branch(self, bid):
        return next(b for b in self.branches if b["id"] == bid)

    def closed_edges(self, mode: dict):
        """给定方式下带电连通的边 (a, b, id)。"""
        out = []
        for b in self.branches:
            if b.get("sw") is None or mode.get(b["sw"], 1):
                out.append((b["f"], b["t"], b["id"]))
        for tid, a, b in self.ties:
            if mode.get(tid, 1):
                out.append((a, b, tid))
        return out


def build(cfg: dict) -> Model:
    m = Model(cfg)
    kvs = float(cfg["kv_station"])
    kvl = 10.5
    has_tr = cfg.get("trafo") is not None
    link = cfg.get("link35") if has_tr else None
    secs = (1, 2)
    for s in secs:
        if has_tr:
            m.buses[f"S{s}"] = kvs
            m.sbus[s] = f"S{s}"
        m.buses[f"L{s}"] = kvl
        m.lbus[s] = f"L{s}"
        if not has_tr:
            m.sbus[s] = f"L{s}"
        m.buses[f"F{s}"] = kvl
        m.buses[f"X{s}"] = kvl
    sw = m.switches
    if cfg["grid_connected"]:
        sw.append({"id": "PCC", "kind": "pcc", "name": "电源进线 IN1"})
    if has_tr:
        m.ties.append(("BC35", "S1", "S2"))
        sw.append({"id": "BC35", "kind": "tie", "name": "35 kV 母联"})
        # 站端到主变高压侧
        hv = {}
        if link:
            single_h = link.get("single_h", False)
            hbuses = ["H1"] if single_h else ["H1", "H2"]
            for h in hbuses:
                m.buses[h] = kvs
            for k in range(1, link["count"] + 1):
                to = "H1" if single_h else f"H{k}"
                m.branches.append({"id": f"TL{k}", "kind": "line", "f": f"S{k}", "t": to, "sw": f"TL{k}",
                                   "r": link["r_ohm"], "x": link["x_ohm"], "len": link["length_km"],
                                   "c_nf": link["c_nf_per_km"] * link["length_km"], "rated_a": link["rated_a"],
                                   "role": "tl", "section": k})
                sw.append({"id": f"TL{k}", "kind": "line", "name": f"{k}#电源出线/进线"})
            if link.get("h_tie") and not single_h:
                m.ties.append(("BCH", "H1", "H2"))
                sw.append({"id": "BCH", "kind": "tie", "name": "负荷侧 35 kV 分段"})
            hv = {1: "H1", 2: "H1" if single_h else "H2"}
        else:
            hv = {1: "S1", 2: "S2"}
        tr = cfg["trafo"]
        tc = cfg["transformer"]
        for k in range(1, tr["count"] + 1):
            m.branches.append({"id": f"T{k}", "kind": "trafo", "f": hv[k], "t": f"L{k}", "sw": f"T{k}",
                               "sn": tr["sn_mva"], "vk": tc["vk_percent"], "vkr": tc["vkr_percent"],
                               "vn_hv": kvs, "vn_lv": kvl, "role": "trafo", "section": k})
            sw.append({"id": f"T{k}", "kind": "trafo", "name": f"{k}#主变"})
    m.ties.append(("BC10", "L1", "L2"))
    sw.append({"id": "BC10", "kind": "tie", "name": "10 kV 母联"})
    # 接地点
    if has_tr:
        for s in secs:
            m.grounds.append({"id": f"GS35_{s}", "kind": "ngr", "bus": f"S{s}", "sw": f"GS35_{s}"})
            sw.append({"id": f"GS35_{s}", "kind": "ground35", "name": f"{s}#小电阻接地兼站用变"})
    for s in secs:
        m.grounds.append({"id": f"GS10_{s}", "kind": "coil", "bus": f"L{s}", "sw": f"GS10_{s}"})
        sw.append({"id": f"GS10_{s}", "kind": "ground10", "name": f"{s}#消弧线圈接地兼站用变"})
    # 集电线与电源
    for kind, n, total in (("pv", cfg["n_pv"], cfg["pv_mw"]), ("ess", cfg["n_ess"], cfg["ess_mw"])):
        c = cfg["collector"][kind]
        for k in range(1, n + 1):
            s = 1 if k <= n / 2 else 2
            bus = f"{kind.upper()}{k}"
            m.buses[bus] = kvs if has_tr else kvl
            m.branches.append({"id": f"C_{bus}", "kind": "line", "f": m.sbus[s], "t": bus, "sw": None,
                               "r": c["r_ohm_per_km"] * c["length_km"], "x": c["x_ohm_per_km"] * c["length_km"],
                               "len": c["length_km"], "c_nf": c["c_nf_per_km"] * c["length_km"],
                               "rated_a": c["rated_a"], "role": f"col_{kind}", "section": s})
            src = {"id": bus, "kind": kind, "bus": bus, "sn": total / n, "section": s}
            if kind == "ess":
                src["blackstart"] = k in cfg.get("ess_blackstart", [])
            m.sources.append(src)
    for s in secs:
        m.sources.append({"id": f"SVG{s}", "kind": "svg", "bus": m.sbus[s], "sn": cfg["svg"]["q_mvar_per_section"], "section": s})
        if cfg["diesel"]["enabled"]:
            m.sources.append({"id": f"DG{s}", "kind": "dg", "bus": f"L{s}", "sn": cfg["diesel"]["sn_mva"], "section": s})
    if cfg["grid_connected"]:
        m.sources.append({"id": "GRID", "kind": "grid", "bus": m.sbus[1], "sn": cfg["grid"]["sk_max_mva"], "section": 1, "sw": "PCC"})
    # 负荷与馈线
    fd, ld = cfg["feeder"], cfg["load"]
    for s in secs:
        for bid, f, t, p in ((f"LF{s}", f"L{s}", f"F{s}", fd["LF"]), (f"FX{s}", f"F{s}", f"X{s}", fd["FX"])):
            m.branches.append({"id": bid, "kind": "line", "f": f, "t": t, "sw": None, "r": p["r_ohm"], "x": p["x_ohm"],
                               "len": p["length_km"], "c_nf": p["c_nf_per_km"] * p["length_km"], "rated_a": p["rated_a"],
                               "role": "feeder", "section": s})
        m.loads.append({"id": f"LD_F{s}", "bus": f"F{s}", "share": ld["share_F"], "pf": ld["pf_F"], "section": s, "cls": ld["class_F"]})
        m.loads.append({"id": f"LD_X{s}", "bus": f"X{s}", "share": 1 - ld["share_F"], "pf": ld["pf_X"], "section": s, "cls": ld["class_X"]})
        c = cfg["cap10"]
        if c["steps_per_section"] > 0:
            m.caps.append({"id": f"VC{s}", "bus": f"{c['bus']}{s}", "step_mvar": c["step_mvar"], "steps": c["steps_per_section"], "section": s})
    return m


def normal_mode(m: Model, regime: str = "grid") -> dict:
    """图册正常方式：全部主设备投入，10 kV 母联按方案约定，每个接地系统一个接地点。"""
    cfg = m.cfg
    mode = {s["id"]: 1 for s in m.switches}
    if "PCC" in mode:
        mode["PCC"] = 1 if regime == "grid" else 0
    mode["BC10"] = 1 if cfg.get("bus10_tie_normal") == "closed" else 0
    if "GS35_2" in mode:
        mode["GS35_2"] = 0
    if mode["BC10"]:
        mode["GS10_2"] = 0
    return mode


def to_pandapower(m: Model, mode: dict, regime: str):
    """生成 pandapower 网络。regime 为 'grid'（外网为平衡节点）或 'island'（站端母线为构网参考）。"""
    import pandapower as pp

    cfg = m.cfg
    net = pp.create_empty_network(sn_mva=100.0)
    idx = {"bus": {}, "line": {}, "trafo": {}, "load": {}, "sgen": {}, "shunt": {}, "sw": {}}
    for b, kv in m.buses.items():
        idx["bus"][b] = pp.create_bus(net, vn_kv=kv, name=b)
    for b in m.branches:
        on = b.get("sw") is None or bool(mode.get(b["sw"], 1))
        if b["kind"] == "line":
            ln = max(b["len"], 1e-3)
            idx["line"][b["id"]] = pp.create_line_from_parameters(
                net, idx["bus"][b["f"]], idx["bus"][b["t"]], length_km=ln, r_ohm_per_km=b["r"] / ln,
                x_ohm_per_km=b["x"] / ln, c_nf_per_km=b["c_nf"] / ln if cfg.get("pf_with_capacitance", True) else 0.0,
                max_i_ka=b["rated_a"] / 1000, name=b["id"], in_service=on)
        else:
            tc = cfg["transformer"]
            idx["trafo"][b["id"]] = pp.create_transformer_from_parameters(
                net, idx["bus"][b["f"]], idx["bus"][b["t"]], sn_mva=b["sn"], vn_hv_kv=b["vn_hv"], vn_lv_kv=b["vn_lv"],
                vk_percent=b["vk"], vkr_percent=b["vkr"], pfe_kw=0.0, i0_percent=0.0, shift_degree=330.0,
                tap_side="hv", tap_neutral=0, tap_min=tc["tap_min"], tap_max=tc["tap_max"],
                tap_step_percent=tc["tap_step_percent"], tap_pos=0, tap_changer_type="Ratio", name=b["id"], in_service=on)
    for tid, a, b in m.ties:
        idx["sw"][tid] = pp.create_switch(net, idx["bus"][a], idx["bus"][b], et="b", closed=bool(mode.get(tid, 1)), name=tid)
    for ld in m.loads:
        idx["load"][ld["id"]] = pp.create_load(net, idx["bus"][ld["bus"]], p_mw=0.0, q_mvar=0.0, name=ld["id"])
    for s in m.sources:
        if s["kind"] in ("pv", "ess", "dg"):
            idx["sgen"][s["id"]] = pp.create_sgen(net, idx["bus"][s["bus"]], p_mw=0.0, q_mvar=0.0, sn_mva=s["sn"], name=s["id"])
    for c in m.caps:
        if cfg["cap10"].get("model", "shunt") == "shunt":
            idx["shunt"][c["id"]] = pp.create_shunt(net, idx["bus"][c["bus"]], q_mvar=-c["step_mvar"], p_mw=0.0,
                                                    vn_kv=m.buses[c["bus"]], step=0, max_step=c["steps"], name=c["id"])
        else:
            idx["sgen"][c["id"]] = pp.create_sgen(net, idx["bus"][c["bus"]], p_mw=0.0, q_mvar=0.0, name=c["id"])
    st = cfg["station"]
    if regime == "grid":
        pp.create_ext_grid(net, idx["bus"][m.sbus[1]], vm_pu=st["vref_grid_pu"], name="GRID")
    else:
        pp.create_ext_grid(net, idx["bus"][m.sbus[1]], vm_pu=st["vref_island_pu"], name="GFM_REF")
    net["_idx"] = idx
    return net


def set_injections(m: Model, net, p_load_sec: dict, p_pv: float, p_ess: float, shed_x: dict | None = None):
    """写入一个时刻的功率：各段负荷 MW、光伏总出力、储能总出力（放电为正）。"""
    idx = net["_idx"]
    for ld in m.loads:
        p = p_load_sec[ld["section"]] * ld["share"]
        if shed_x and ld["bus"].startswith("X"):
            p = max(p - shed_x.get(ld["section"], 0.0), 0.0)
        i = idx["load"][ld["id"]]
        net.load.at[i, "p_mw"] = p
        net.load.at[i, "q_mvar"] = p * math.tan(math.acos(ld["pf"]))
    npv = sum(1 for s in m.sources if s["kind"] == "pv")
    ness = sum(1 for s in m.sources if s["kind"] == "ess")
    for s in m.sources:
        if s["kind"] == "pv":
            net.sgen.at[idx["sgen"][s["id"]], "p_mw"] = p_pv / npv
        elif s["kind"] == "ess":
            net.sgen.at[idx["sgen"][s["id"]], "p_mw"] = p_ess / ness


def set_controls(m: Model, net, tap: dict, cap: dict):
    idx = net["_idx"]
    for tid, i in idx["trafo"].items():
        net.trafo.at[i, "tap_pos"] = tap.get(tid, 0)
    for c in m.caps:
        n = cap.get(c["id"], 0)
        if c["id"] in idx["shunt"]:
            net.shunt.at[idx["shunt"][c["id"]], "step"] = n
        else:
            net.sgen.at[idx["sgen"][c["id"]], "q_mvar"] = n * c["step_mvar"]
