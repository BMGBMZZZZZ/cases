"""步骤 5　方式定稿与断面抽取。

最少方式集：需求为（a）每个 regime、每个场景、每个小时的正常运行；（b）每个主元件退出检修。
            一个方式覆盖某小时的条件是该时刻没有未解决越限、没有不收敛、没有网络约束引起的切负荷；
            覆盖某元件检修的条件是该元件断开且全年没有未解决越限（允许切负荷，另行报告）。
            方式数量少，按集合大小从小到大穷举，得到的是精确最小集合。
切换路径：在开关状态图上做广度优先搜索，每步操作一台开关；中间状态必须保持单岛不失电，
          35 kV 不失去接地点；短时合环、短时两点接地允许但会标记。
断面抽取：从入选方式的时序结果里取极值时刻，去重后保留 15～30 个。
"""
from __future__ import annotations

import itertools
from collections import deque

import networkx as nx
import numpy as np

from . import modes as MD


def select_modes(m, legal, runs):
    """runs[(mode_id, scenario)] = {'ok': bool[8760], 'shed_net': bool[8760], 'summ': {...}}。"""
    reps = [x for x in legal if x["pf_rep"] == x["id"]]
    scen = sorted({k[1] for k in runs})
    main_el = [s["id"] for s in m.switches if s["kind"] in ("line", "trafo", "tie")]
    result = {}
    for regime in sorted({x["regime"] for x in reps}):
        P = [x for x in reps if x["regime"] == regime and all((x["id"], s) in runs for s in scen)]
        cover_h, cover_o = {}, {}
        for x in P:
            cover_h[x["id"]] = np.concatenate([runs[(x["id"], s)]["ok"] & ~runs[(x["id"], s)]["shed_net"] for s in scen])
            clean = all(runs[(x["id"], s)]["ok"].all() for s in scen)
            cover_o[x["id"]] = {e for e in main_el if not x["switches"][e]} if clean else set()
        nh = len(next(iter(cover_h.values()))) if cover_h else 0
        any_h = np.zeros(nh, bool)
        for v in cover_h.values():
            any_h |= v
        req_o = [e for e in main_el if any(not x["switches"][e] for x in P)]
        coverable_o = {e for e in req_o if any(e in cover_o[x["id"]] for x in P)}
        no_mode_o = [e for e in main_el if e not in req_o]
        chosen = None
        ids = [x["id"] for x in P]
        rank = {x["id"]: (x["category"] != "正常", len(x["out"]), sum(runs[(x["id"], s)]["summ"]["net_shed_mwh"] for s in scen)) for x in P}
        for k in range(1, len(ids) + 1):
            best = None
            for comb in itertools.combinations(ids, k):
                h = np.zeros(nh, bool)
                o = set()
                for i in comb:
                    h |= cover_h[i]
                    o |= cover_o[i]
                if (h | ~any_h).all() and coverable_o <= o:
                    key = tuple(sorted(rank[i] for i in comb))
                    if best is None or key < best[0]:
                        best = (key, comb)
            if best:
                chosen = list(best[1])
                break
        role = {}
        for i in chosen or []:
            x = next(y for y in P if y["id"] == i)
            role[i] = {"category": x["category"], "hours_covered": int(cover_h[i].sum()), "outages_covered": sorted(cover_o[i]),
                       "equivalents": [y["id"] for y in legal if y["pf_rep"] == i and y["id"] != i]}
        result[regime] = {
            "candidates": len(P), "selected": chosen or [], "roles": role,
            "uncovered_normal_hours": int((~any_h).sum()), "uncovered_by_scenario": {s: int((~any_h[j * (nh // len(scen)):(j + 1) * (nh // len(scen))]).sum()) for j, s in enumerate(scen)},
            "outage_without_feasible_mode": sorted(set(req_o) - coverable_o), "outage_without_legal_mode": no_mode_o}
    return result


def _state_ok(m, mode):
    """切换中间状态：必须单岛且有构网电源；接地点每片至少一个。返回 (可用, 标记)。"""
    bad = MD.check(m, mode)
    if "R1" in bad:
        return False, ""
    flags = []
    if "R2" in bad:
        flags.append("短时合环")
    if "R3" in bad:
        flags.append("短时空充")
    lv_edges = {b["id"] for b in m.branches if b["kind"] == "trafo"}
    gv = MD._graph(m, mode, kinds=lambda e: e not in lv_edges)
    for kind, name in (("ngr", "35 kV"), ("coil", "10 kV")):
        gs = [x for x in m.grounds if x["kind"] == kind]
        seen = set()
        for x in gs:
            c = frozenset(nx.node_connected_component(gv, x["bus"]))
            if c in seen:
                continue
            seen.add(c)
            n = sum(mode.get(y["sw"], 0) for y in gs if y["bus"] in c)
            if n == 0:
                return False, ""
            if n > 1:
                flags.append(f"{name} 短时两点接地")
    return True, "、".join(dict.fromkeys(flags))


def switching_paths(m, legal, selected_ids, max_steps=10):
    ids = [s["id"] for s in m.switches]
    sel = [x for x in legal if x["id"] in selected_ids]
    cache = {}

    def ok(state):
        if state not in cache:
            cache[state] = _state_ok(m, dict(zip(ids, state)))
        return cache[state]

    rows = []
    for a in sel:
        for b in sel:
            if a["id"] == b["id"]:
                continue
            s0 = tuple(a["switches"][i] for i in ids)
            s1 = tuple(b["switches"][i] for i in ids)
            prev = {s0: None}
            dq = deque([s0])
            while dq:
                cur = dq.popleft()
                if cur == s1:
                    break
                depth = 0
                x = cur
                while prev[x] is not None:
                    x = prev[x][0]
                    depth += 1
                if depth >= max_steps:
                    continue
                for j in range(len(ids)):
                    if cur[j] == s1[j] and ids[j] not in ("BC35", "BC10", "BCH"):
                        continue  # 只动需要变位的开关，母联可临时合上
                    nx_ = cur[:j] + (1 - cur[j],) + cur[j + 1:]
                    if nx_ in prev or not ok(nx_)[0]:
                        continue
                    prev[nx_] = (cur, j)
                    dq.append(nx_)
            if s1 not in prev:
                rows.append({"from": a["id"], "to": b["id"], "steps": "", "n_steps": "", "flags": "", "result": "无不失电路径，需停电倒闸"})
                continue
            seq, flags, x = [], [], s1
            while prev[x] is not None:
                p, j = prev[x]
                seq.append(("合 " if x[j] else "分 ") + ids[j])
                if x != s1 and ok(x)[1]:
                    flags.append(ok(x)[1])
                x = p
            seq.reverse()
            fl = list(dict.fromkeys("、".join(flags).split("、"))) if flags else []
            if a["regime"] != b["regime"]:
                fl.append("并离网切换，须暂态复核" + ("（同期合闸）" if b["regime"] == "grid" else "（计划孤岛）"))
            rows.append({"from": a["id"], "to": b["id"], "steps": " → ".join(seq), "n_steps": len(seq), "flags": "；".join(x for x in fl if x), "result": "可不停电切换"})
    return rows


def pick_sections(all_sections, selected_ids, lo=15, hi=30):
    prio = ["最低电压", "最高电压", "最大负载率", "最大负荷", "最大购电", "最大光伏", "最小负荷", "最大充电", "最大放电", "最大无功交换"]
    pool = [s for s in all_sections if s["mode"] in selected_ids]
    merged = {}
    for s in pool:
        k = (s["mode"], s["scenario"], s["hour"])
        if k in merged:
            merged[k]["tag"] += "、" + s["tag"]
        else:
            merged[k] = dict(s)
    items = list(merged.values())
    items.sort(key=lambda s: (min(prio.index(t) for t in s["tag"].split("、")), s["scenario"] != "stress", s["mode"]))
    out = items[:hi]
    for i, s in enumerate(out, 1):
        s["id"] = f"SEC-{i:02d}"
    return out
