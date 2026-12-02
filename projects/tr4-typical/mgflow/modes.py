"""步骤 2　方式枚举：对决定运行方式的开关做全枚举，按图论和电气闭锁规则筛出全部合法拓扑。

输入：Model。输出：合法方式表（真值表）、各规则剔除数、N-1 后继表。
规则（均可在 cfg['mode_rules'] 关闭）：
  R1 单岛：站端母线、10 kV 母线全部连通，且岛内有构网电源（外网或构网储能）。
  R2 辐射运行：闭合元件不成环（不并列主变、不合电磁环网）。
  R3 无空充元件：每个闭合的方式开关都在供电路径上。
  R4 35 kV 每个连通片恰有一个小电阻接地点。
  R5 10 kV 每个连通片恰有一个消弧线圈。
适用范围：单岛、两段镜像的模板；多岛运行不在枚举范围内。
"""
from __future__ import annotations

import itertools

import networkx as nx

from . import model as M

RULES = {"R1": "单岛且有构网电源", "R2": "辐射运行不成环", "R3": "无空充元件", "R4": "35 kV 接地点唯一", "R5": "10 kV 消弧线圈唯一"}


def _graph(m, mode, kinds=None):
    g = nx.MultiGraph()
    g.add_nodes_from(m.buses)
    for a, b, eid in m.closed_edges(mode):
        if kinds is None or kinds(eid):
            g.add_edge(a, b, key=eid)
    return g


def check(m, mode) -> list:
    """返回违反的规则编号列表，空列表为合法。"""
    bad = []
    g = _graph(m, mode)
    req = [b for b in m.buses if b[0] in "SLFX" or b.startswith(("PV", "ESS"))]
    comp = nx.node_connected_component(g, req[0])
    forming = bool(mode.get("PCC", 0)) or m.cfg["pcs"]["gfm"]
    if not all(b in comp for b in req) or not forming:
        bad.append("R1")
    if len(nx.cycle_basis(nx.Graph(g))) > 0 or any(g.number_of_edges(a, b) > 1 for a, b in nx.Graph(g).edges):
        bad.append("R2")
    ctl = {s["id"] for s in m.switches if s["kind"] in ("tie", "line", "trafo")}
    if "R1" not in bad:
        for a, b, eid in m.closed_edges(mode):
            if eid in ctl:
                h = g.copy()
                h.remove_edge(a, b, key=eid)
                c2 = nx.node_connected_component(h, req[0])
                if all(x in c2 for x in req):
                    bad.append("R3")
                    break
    lv_edges = {b["id"] for b in m.branches if b["kind"] == "trafo"}
    gv = _graph(m, mode, kinds=lambda e: e not in lv_edges)
    for rule, kind in (("R4", "ngr"), ("R5", "coil")):
        gs = [x for x in m.grounds if x["kind"] == kind]
        if not gs:
            continue
        seen = set()
        for x in gs:
            c = frozenset(nx.node_connected_component(gv, x["bus"]))
            if c in seen:
                continue
            seen.add(c)
            if sum(mode.get(y["sw"], 0) for y in gs if y["bus"] in c) != 1:
                bad.append(rule)
                break
    return bad


def signature(m, mode, with_ground=False):
    """电气去重签名：潮流只看主回路开关；短路还要看接地点所在母线片。"""
    main = tuple((s["id"], mode[s["id"]]) for s in m.switches if not s["kind"].startswith("ground"))
    if not with_ground:
        return main
    lv_edges = {b["id"] for b in m.branches if b["kind"] == "trafo"}
    gv = _graph(m, mode, kinds=lambda e: e not in lv_edges)
    gsig = tuple(sorted(tuple(sorted(nx.node_connected_component(gv, x["bus"]))) for x in m.grounds if mode.get(x["sw"], 0)))
    return main + (gsig,)


def enumerate_modes(m) -> tuple[list, dict]:
    ids = [s["id"] for s in m.switches]
    rej = {r: 0 for r in RULES}
    legal = []
    normal = {r: M.normal_mode(m, r) for r in (("grid", "island") if m.cfg["grid_connected"] else ("island",))}
    main_ids = [s["id"] for s in m.switches if s["kind"] in ("line", "trafo")]
    for bits in itertools.product((0, 1), repeat=len(ids)):
        mode = dict(zip(ids, bits))
        bad = check(m, mode)
        if bad:
            rej[bad[0]] += 1
            continue
        regime = "grid" if mode.get("PCC", 0) else "island"
        out = [i for i in main_ids if not mode[i]]
        n = normal[regime]
        if all(mode[i] == n[i] for i in ids if not i.startswith("GS")):
            cat = "正常"
        elif out:
            cat = "检修或N-1：" + "、".join(out) + " 退出"
        else:
            cat = "非正常联络"
        legal.append({"switches": mode, "regime": regime, "category": cat, "out": out})
    # 排序并编号：正常方式在前
    legal.sort(key=lambda x: (x["regime"] != "grid", x["category"] != "正常", len(x["out"]), tuple(-v for v in x["switches"].values())))
    # 图册“全部合上”的接线在带双联络的方案里本身成环、不合法；此时把全部主设备投入的方式都算作正常方式（编号不变）
    for rg in {x["regime"] for x in legal}:
        if not any(x["category"] == "正常" for x in legal if x["regime"] == rg):
            for x in legal:
                if x["regime"] == rg and not x["out"]:
                    x["category"] = "正常"
    cnt = {"grid": 0, "island": 0}
    pf_seen = {}
    for x in legal:
        cnt[x["regime"]] += 1
        x["id"] = f"{'G' if x['regime'] == 'grid' else 'I'}{cnt[x['regime']]:02d}"
        sig = signature(m, x["switches"])
        x["pf_rep"] = pf_seen.setdefault(sig, x["id"])
        x["sc_sig"] = signature(m, x["switches"], True)
    sc_seen = {}
    for x in legal:
        x["sc_rep"] = sc_seen.setdefault(x["sc_sig"], x["id"])
    # 工程师给定的候选方式并入
    for i, cand in enumerate(m.cfg.get("candidate_modes", []), 1):
        hit = next((x for x in legal if x["switches"] == cand), None)
        if hit:
            hit["candidate"] = True
        else:
            rej.setdefault("候选方式不合法", 0)
            rej["候选方式不合法"] += 1
    return legal, {"total": 2 ** len(ids), "legal": len(legal), "rejected_first_rule": rej}


def n1_table(m, legal) -> list:
    """N-1 后继：元件退出后，允许备自投合一台母联并重选接地点，找可达的合法方式。"""
    by_main = {}
    for x in legal:
        by_main.setdefault(tuple(v for k, v in x["switches"].items() if not k.startswith("GS")), x)
    ids = [s["id"] for s in m.switches if not s["kind"].startswith("ground")]
    ties = [s["id"] for s in m.switches if s["kind"] in ("tie", "line")]
    rows = []
    for x in legal:
        if x["pf_rep"] != x["id"]:
            continue
        for el in [s["id"] for s in m.switches if s["kind"] in ("line", "trafo", "tie", "pcc")]:
            if not x["switches"][el]:
                continue
            base = dict(x["switches"], **{el: 0})
            succ, action = None, ""
            for close in [None] + [t for t in ties if t != el and not base[t]]:
                trial = dict(base)
                if close:
                    trial[close] = 1
                # 串联元件随主元件一起退出（例如线路退出后同回主变空充）
                for _ in range(3):
                    hit = by_main.get(tuple(trial[i] for i in ids))
                    if hit:
                        break
                    dead = [i for i in ids if trial[i] and i != close and _dead_end(m, trial, i)]
                    if not dead:
                        break
                    for i in dead:
                        trial[i] = 0
                hit = by_main.get(tuple(trial[i] for i in ids))
                if hit:
                    succ, action = hit["id"], (f"合 {close}" if close else "无需操作")
                    break
            note = ""
            if el == "PCC":
                note = "非计划孤岛，须暂态复核"
            rows.append({"mode": x["id"], "outage": el, "successor": succ or "", "transfer": action,
                         "result": "可转供" if succ else "失去单岛供电（部分或全部负荷失电）", "note": note})
    return rows


def _dead_end(m, mode, eid):
    g = _graph(m, mode)
    req = [b for b in m.buses if b[0] in "SLFX"]
    for a, b, e in m.closed_edges(mode):
        if e == eid:
            h = g.copy()
            h.remove_edge(a, b, key=e)
            comp_a = nx.node_connected_component(h, a)
            comp_b = nx.node_connected_component(h, b)
            return not (any(r in comp_a for r in req) and any(r in comp_b for r in req)) or (comp_a == comp_b)
    return False
