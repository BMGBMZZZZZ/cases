"""由 TR4 方案 C 母本派生 T1～T4 四套拓扑输入（框架 README 第 2、5.1、5.2 节，P0）。

输入：解包后的 phase2 目录（默认 ../data/phase2），只读取 topology/tr4_network.json。
输出：topologies/<T>/ 下的 network.json、modes.csv、n1.csv、snapshot.json，以及 topologies/index.json。
  network.json  与母本同一 schema（1.1.0），另加 topology_variant 字段；"单母线"为真正的母线合并。
  modes.csv     方式变量（母联 + PCC 三态）的全部组合及闭锁判定，只标注不剔除。
  n1.csv        场景的事故维度：站间线路、主变、6 个母线故障点位（四套拓扑共用）。
  grid_availability.json 场景的外网可用状态维度及各状态允许的 PCC 方式。
  snapshot.json pandapower 网络快照（母本默认开关位、无注入），只表示拓扑。
闭锁阈值与口径取自 criteria.example.json 的 interlocks（可用 --criteria 换文件）。
用法：python build_topologies.py [--data DIR] [--criteria FILE]
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import itertools
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "solvers" / "tr4-phase2"))

# 合并规则：新母线 ID ← [保留段, 被合并段]；同时删除的母联
MERGES = {
    "NEW": {"new_id": "BUS_NEW_35", "name": "新能源站35KV母线", "keep": "BUS_NEW_35_I",
            "drop": "BUS_NEW_35_II", "tie": "SW_TIE_NEW_35"},
    "LOAD": {"new_id": "BUS_LOAD_35", "name": "负荷站35KV母线", "keep": "BUS_LOAD_35_I",
             "drop": "BUS_LOAD_35_II", "tie": "SW_TIE_LOAD_35"},
}
TOPOLOGIES = {
    "T1": {"merge": ["NEW", "LOAD"], "desc": "新能源站单母线 + 负荷站35 kV单母线 + 负荷站10 kV单母线分段"},
    "T2": {"merge": ["LOAD"], "desc": "新能源站单母线分段 + 负荷站35 kV单母线 + 负荷站10 kV单母线分段"},
    "T3": {"merge": ["NEW"], "desc": "新能源站单母线 + 负荷站35 kV单母线分段 + 负荷站10 kV单母线分段"},
    "T4": {"merge": [], "desc": "新能源站单母线分段 + 负荷站35 kV单母线分段 + 负荷站10 kV单母线分段（母本）"},
}
TIES = ["SW_TIE_NEW_35", "SW_TIE_LOAD_35", "SW_TIE_LOAD_10"]
PCC_STATES = {  # 双点一用一备：三态
    "MINE": {"SW_PCC_MINE_35": True, "SW_PCC_NEW_35": False},
    "NEW": {"SW_PCC_MINE_35": False, "SW_PCC_NEW_35": True},
    "ISLAND": {"SW_PCC_MINE_35": False, "SW_PCC_NEW_35": False},
}
STATION_LINES = ["LINE_STATION_I", "LINE_STATION_II"]
MAIN_TRAFOS = ["TR_MAIN_I", "TR_MAIN_II"]
STATION_BUS_PREFIX = ("BUS_NEW_35", "BUS_LOAD_35", "BUS_LOAD_10")

# 研究用更正（my-project docs/study/FRAMEWORK.md v1.6，2026-12-08 确认）。
# 母本（归档中的 tr4_network.json）和已发布断面不动，只改派生出的四套拓扑；每处更正的原值
# 记在 network.json 的 topology_variant.study_corrections 里。
GENERATOR_VN_KV = 10.5          # 两台柴发额定电压统一（母本 GEN_A 为 10.0 kV）
GENERATOR_XDSS_PU = 0.18        # 对柴发的订货要求（不低于），不是设备资料值；母本为 0.15
MAIN_TRAFO_TAP = {"side": "hv", "steps_each_side": 3, "step_percent": 2.5}  # 有载调压，典型值（假设）


def apply_study_corrections(model: dict) -> list[dict]:
    """就地更正 model，返回更正记录；在母线合并之前调用，使新增开关的母线随合并一起改名。"""
    log = []

    def record(element, field, source_value, value, basis):
        log.append({"element": element, "field": field, "source_value": source_value, "value": value, "basis": basis})

    for gen in model["generators"]:
        if gen["vn_kv"] != GENERATOR_VN_KV:
            record(gen["id"], "vn_kv", gen["vn_kv"], GENERATOR_VN_KV, "两台柴发额定电压统一为 10.5 kV；rdss_pu、xdss_pu 的标幺值不变")
            gen["vn_kv"] = GENERATOR_VN_KV
        if gen["xdss_pu"] != GENERATOR_XDSS_PU:
            record(gen["id"], "xdss_pu", gen["xdss_pu"], GENERATOR_XDSS_PU,
                   "对柴发的订货技术要求（x″d 不低于 0.18 p.u.，基准为机组额定容量和 10.5 kV），不是实测值或设备资料值")
            gen["xdss_pu"] = GENERATOR_XDSS_PU
    for tr in model["transformers"]:
        if tr["id"] not in MAIN_TRAFOS:
            continue
        record(tr["id"], "source_tap.oltc", tr["source_tap"]["oltc"], "有", "主变按有载调压计算，35 kV 侧 ±3×2.5%（典型值，假设）")
        tr["source_tap"] = {**tr["source_tap"], "oltc": "有"}
        tr["tap_changer"] = dict(MAIN_TRAFO_TAP)
        for side, bus_key, label in (("HV", "hv_bus", "高压侧"), ("LV", "lv_bus", "低压侧")):
            switch_id = f"SW_{tr['id']}_{side}"
            model["switches"].append({
                "id": switch_id, "name": f"{tr['name']}{label}断路器", "kind": "element", "bus": tr[bus_key],
                "default_closed": True, "original_switch_name": None, "source_number_confirmed": False, "source": None,
                "source_number_candidates": [], "dxf_reference": None, "element_id": tr["id"],
            })
            record(switch_id, "switches", None, "added", "主变两侧断路器，母本中没有；用于负荷站单独成岛时断开主变两侧")
    return log


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_refs(obj, old: str, new: str):
    """把 JSON 中等于 old 的字符串值全部替换为 new（母线 ID 只以完整值出现）。"""
    if isinstance(obj, dict):
        return {k: replace_refs(v, old, new) for k, v in obj.items()}
    if isinstance(obj, list):
        return [replace_refs(v, old, new) for v in obj]
    return new if obj == old else obj


def derive(mother: dict, topo: str, mother_sha: str) -> dict:
    spec = TOPOLOGIES[topo]
    model = copy.deepcopy(mother)
    corrections = apply_study_corrections(model)
    merged, removed = {}, []
    for key in spec["merge"]:
        m = MERGES[key]
        model["switches"] = [s for s in model["switches"] if s["id"] != m["tie"]]
        removed.append(m["tie"])
        model["buses"] = [b for b in model["buses"] if b["id"] != m["drop"]]
        body = {k: v for k, v in model.items() if k != "buses"}
        body = replace_refs(body, m["drop"], m["keep"])
        body = replace_refs(body, m["keep"], m["new_id"])
        model = {**body, "buses": replace_refs(model["buses"], m["keep"], m["new_id"])}
        for b in model["buses"]:
            if b["id"] == m["new_id"]:
                b["name"] = m["name"]
                b["merged_from"] = [m["keep"], m["drop"]]
        merged[m["new_id"]] = [m["keep"], m["drop"]]
    # 恢复母本的键顺序
    model = {k: model[k] for k in mother}
    model["model_counts"] = {
        "buses": len(model["buses"]),
        "ac_buses": sum(b["kind"] == "ac" for b in model["buses"]),
        "dc_buses": sum(b["kind"] == "dc" for b in model["buses"]),
        "switches": len(model["switches"]),
        "external_grids": len(model["external_grids"]),
    }
    ties = [t for t in TIES if t not in removed]
    model["topology_variant"] = {
        "id": topo,
        "description": spec["desc"],
        "derived_from": {"file": "phase2/topology/tr4_network.json", "sha256": mother_sha,
                         "model_id": mother["model_id"]},
        "merged_buses": merged,
        "removed_switches": removed,
        "added_switches": [c["element"] for c in corrections if c["field"] == "switches"],
        "study_corrections": corrections,
        "mode_variables": {"ties": ties, "pcc_states": list(PCC_STATES)},
        "framework": "topology-study/README.md v1.2",
    }
    model["model_id"] = f"{mother['model_id']}_{topo}"
    model["name"] = f"{mother['name']}｜{topo}：{spec['desc']}"
    return model


# ---------- 图与闭锁 ----------

def station_graph(model: dict, switch_state: dict, out_of_service=(), dead_buses=()):
    """站内交流母线连通图：母线为节点，线路/主变/母联/PCC 为边（受开关与停运影响）。

    集电线路与箱变不在图中，按母线挂接源荷；外网以虚拟节点 GRID:<id> 表示。"""
    import networkx as nx

    g = nx.MultiGraph()
    buses = [b["id"] for b in model["buses"] if b["id"].startswith(STATION_BUS_PREFIX)]
    g.add_nodes_from(b for b in buses if b not in dead_buses)
    closed = {s["id"]: switch_state.get(s["id"], s["default_closed"]) for s in model["switches"]}
    elem_sw = {s["element_id"]: s["id"] for s in model["switches"] if s["kind"] == "element"}
    for ln in model["lines"]:
        if ln["id"] in STATION_LINES and ln["id"] not in out_of_service:
            if closed.get(elem_sw.get(ln["id"]), True):
                g.add_edge(ln["from_bus"], ln["to_bus"], key=ln["id"])
    for tr in model["transformers"]:
        if tr["id"] in MAIN_TRAFOS and tr["id"] not in out_of_service:
            g.add_edge(tr["hv_bus"], tr["lv_bus"], key=tr["id"])
    for s in model["switches"]:
        if s["kind"] == "bus_bus" and s["id"] in TIES and closed[s["id"]]:
            g.add_edge(s["bus"], s["other_bus"], key=s["id"])
    for eg in model["external_grids"]:
        if closed[eg["switch_id"]] and eg["id"] not in out_of_service:
            g.add_edge(eg["pcc_bus"], f"GRID:{eg['id']}", key=eg["switch_id"])
    g.remove_nodes_from([n for n in list(g) if n in dead_buses])
    return g


def grid_forming_buses(model: dict) -> dict:
    """可构网电源挂接的站内母线：BESS（电压控制型）经集电线路落在 35 kV；发电机在 10 kV。"""
    line_to_station = {ln["from_bus"]: ln["to_bus"] for ln in model["lines"]}
    trafo_hv = {t["lv_bus"]: t["hv_bus"] for t in model["transformers"]}
    result = {}
    for c in model["converters"]:
        if c["kind"] == "bess":
            hv = trafo_hv[c["ac_bus"]]
            result.setdefault(line_to_station[hv], []).append(c["id"])
    for gen in model["generators"]:
        result.setdefault(gen["bus"], []).append(gen["id"])
    return result


def judge(model: dict, ties_state: dict, pcc: str, criteria: dict, out_of_service=(), dead_buses=()):
    """按框架 5.1 的闭锁规则判定一个方式；返回 (legal, violations, islands)。"""
    import networkx as nx

    il = criteria["interlocks"]
    state = {**ties_state, **PCC_STATES[pcc]}
    g = station_graph(model, state, out_of_service, dead_buses)
    gf = grid_forming_buses(model)
    violations = []
    islands = []
    for comp in nx.connected_components(g):
        buses = sorted(n for n in comp if not n.startswith("GRID:"))
        grids = sorted(n[5:] for n in comp if n.startswith("GRID:"))
        forming = sorted(x for b in buses for x in gf.get(b, []))
        bess = [x for x in forming if x.startswith("BESS")]
        basis = "grid" if grids else ("BESS" if bess else ("GEN_ONLY" if forming else "NONE"))
        islands.append({"buses": buses, "grid": grids, "grid_forming": forming, "basis": basis})
        # 无源孤岛与母线失电同义：岛内既无外网也无构网电源，则岛内母线全部失电
        if (il.get("forbid_dead_island", True) or il.get("forbid_deenergized_bus", True)) \
                and not grids and not forming:
            violations.append("DEAD_ISLAND")
        if il.get("forbid_parallel_pcc", True) and len(grids) > 1:
            violations.append("PARALLEL_PCC")
    if il.get("forbid_station_ring_via_both_ties", True):
        both_ties = all(t in ties_state and ties_state[t] for t in ("SW_TIE_NEW_35", "SW_TIE_LOAD_35"))
        lines_on = all(l not in out_of_service for l in STATION_LINES)
        if both_ties and lines_on:
            violations.append("STATION_RING_VIA_BOTH_TIES")
    if il.get("forbid_em_ring_35_10", False) and "EM_RING_35_10" in loop_flags(model, ties_state, out_of_service):
        violations.append("EM_RING_35_10")
    split = il.get("split_islands", {})
    if len(islands) > 1:
        if pcc != "ISLAND" and split.get("grid_connected", "forbid") == "forbid":
            violations.append("SPLIT_WHEN_GRID_CONNECTED")
        if pcc == "ISLAND" and split.get("island", "allow_if_each_island_grid_forming") == "forbid":
            violations.append("SPLIT_ISLANDS")
    if not il.get("allow_parallel_station_lines", True) and \
            "PARALLEL_STATION_LINES" in loop_flags(model, ties_state, out_of_service):
        violations.append("PARALLEL_STATION_LINES")
    return not violations, sorted(set(violations)), islands


def loop_flags(model: dict, ties_state: dict, out_of_service=()) -> list[str]:
    """标注方式中的闭环类型（只标注，闭锁与否由 judge 决定）。

    PARALLEL_STATION_LINES  两回站间线路两端都连通（并列运行，口径 (a) 允许）
    PARALLEL_MAIN_TRAFOS    两台主变高、低压侧都连通（主变并列）
    EM_RING_35_10           两回站间线路经 10 kV 母联闭环，35 kV 负荷站侧未连通（跨电压等级电磁环网）
    STATION_RING_VIA_BOTH_TIES 经两台 35 kV 母联的站内环网（2026-12-08 起允许，此前按口径 (a) 闭锁）"""
    removed = set(model["topology_variant"]["removed_switches"])

    def joined(tie):  # 母线已合并，或母联合位
        return tie in removed or bool(ties_state.get(tie))

    lines_on = all(l not in out_of_service for l in STATION_LINES)
    trafos_on = all(t not in out_of_service for t in MAIN_TRAFOS)
    new_j, load_j, ten_j = joined("SW_TIE_NEW_35"), joined("SW_TIE_LOAD_35"), joined("SW_TIE_LOAD_10")
    flags = []
    if lines_on and new_j and load_j:
        flags.append("PARALLEL_STATION_LINES")
        if not ({"SW_TIE_NEW_35", "SW_TIE_LOAD_35"} & removed):
            flags.append("STATION_RING_VIA_BOTH_TIES")
    if trafos_on and load_j and ten_j:
        flags.append("PARALLEL_MAIN_TRAFOS")
    if lines_on and trafos_on and new_j and not load_j and ten_j:
        flags.append("EM_RING_35_10")
    return flags


def enumerate_modes(model: dict, criteria: dict) -> list[dict]:
    ties = model["topology_variant"]["mode_variables"]["ties"]
    rows = []
    for k, (values, pcc) in enumerate(itertools.product(
            itertools.product([False, True], repeat=len(ties)), PCC_STATES)):
        ties_state = dict(zip(ties, values))
        legal, violations, islands = judge(model, ties_state, pcc, criteria)
        rows.append({
            "mode_id": f"{model['topology_variant']['id']}-M{k + 1:02d}",
            **{t: int(ties_state[t]) for t in TIES if t in ties},
            "pcc": pcc,
            "legal": int(legal),
            "violations": ";".join(violations),
            "loop_flags": ";".join(loop_flags(model, ties_state)),
            "n_islands": len(islands),
            "forming_basis": ";".join(i["basis"] for i in islands),
            "islands": " | ".join(
                "+".join(i["buses"]) + f" <{','.join(i['grid']) or '无外网'}; 构网:{','.join(i['grid_forming']) or '无'}>"
                for i in islands),
        })
    return rows


# 母线故障点位：四套拓扑共用 T4 的 6 个物理位置，合并母线上的故障点映射到合并后的母线，
# 保证各拓扑的事故集（分母）相同。
FAULT_LOCATIONS = ["BUS_NEW_35_I", "BUS_NEW_35_II", "BUS_LOAD_35_I", "BUS_LOAD_35_II",
                   "BUS_LOAD_10_I", "BUS_LOAD_10_II"]
# 外网可用状态：场景维度；每个状态下允许的 PCC 方式
GRID_AVAILABILITY = {
    "BOTH": ["MINE", "NEW", "ISLAND"],
    "MINE_ONLY": ["MINE", "ISLAND"],
    "NEW_ONLY": ["NEW", "ISLAND"],
    "NONE": ["ISLAND"],
}


def n1_list(model: dict) -> list[dict]:
    """事故维度（四套拓扑共用同一组事故 ID）。外网侧失去由"外网可用状态"维度表达，不在此列。"""
    to_topo = {}
    for new, olds in model["topology_variant"]["merged_buses"].items():
        for old in olds:
            to_topo[old] = new
    rows = [{"event_id": "NONE", "category": "正常", "kind": "none", "elements": "", "dead_bus": "",
             "note": "无事故"}]
    for ln in STATION_LINES:
        rows.append({"event_id": f"OUT_{ln}", "category": "元件N-1", "kind": "line", "elements": ln,
                     "dead_bus": "", "note": "站间线路停运"})
    for tr in MAIN_TRAFOS:
        rows.append({"event_id": f"OUT_{tr}", "category": "元件N-1", "kind": "transformer", "elements": tr,
                     "dead_bus": "", "note": "主变停运"})
    for loc in FAULT_LOCATIONS:
        bus = to_topo.get(loc, loc)
        attached = sorted(
            {ln["id"] for ln in model["lines"] if bus in (ln["from_bus"], ln["to_bus"])}
            | {t["id"] for t in model["transformers"] if bus in (t["hv_bus"], t["lv_bus"])}
            | {s["id"] for s in model["switches"] if bus in (s.get("bus"), s.get("other_bus"))})
        merged = "（单母线：整条母线停电）" if bus != loc else ""
        rows.append({"event_id": f"BUSFAULT_{loc}", "category": "母线故障", "kind": "bus", "elements": loc,
                     "dead_bus": bus,
                     "note": f"故障点在原 {loc} 位置{merged}，{bus} 上全部断路器跳开；挂接间隔：" + ",".join(attached)})
    return rows


def write_csv(path: Path, rows: list[dict]):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=HERE.parents[0] / "data" / "phase2")
    ap.add_argument("--criteria", type=Path, default=HERE / "criteria.example.json")
    ap.add_argument("--out", type=Path, default=HERE / "topologies")
    args = ap.parse_args()

    import pandapower as pp
    import build_pandapower as BUILDER

    mother_path = args.data / "topology" / "tr4_network.json"
    mother = json.loads(mother_path.read_text(encoding="utf-8-sig"))
    mother_sha = sha256(mother_path)
    criteria = json.loads(args.criteria.read_text(encoding="utf-8"))
    index = {"mother": {"file": "phase2/topology/tr4_network.json", "sha256": mother_sha},
             "criteria": args.criteria.name, "pandapower": pp.__version__, "topologies": {}}
    for topo in TOPOLOGIES:
        out = args.out / topo
        out.mkdir(parents=True, exist_ok=True)
        model = derive(mother, topo, mother_sha)
        (out / "network.json").write_text(json.dumps(model, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        modes = enumerate_modes(model, criteria)
        write_csv(out / "modes.csv", modes)
        events = n1_list(model)
        write_csv(out / "n1.csv", events)
        if topo == "T1":
            (args.out / "grid_availability.json").write_text(json.dumps({
                "description": "场景的外网可用状态维度（四套拓扑共用），值为该状态下允许的 PCC 方式",
                "states": GRID_AVAILABILITY}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        net = BUILDER.build_network(model, {})
        pp.to_json(net, str(out / "snapshot.json"))
        index["topologies"][topo] = {
            "description": TOPOLOGIES[topo]["desc"],
            "network_sha256": sha256(out / "network.json"),
            "ties": model["topology_variant"]["mode_variables"]["ties"],
            "modes_total": len(modes),
            "modes_legal": sum(r["legal"] for r in modes),
            "n1_events": len(events),
            "grid_availability_states": len(GRID_AVAILABILITY),
            "ac_buses": model["model_counts"]["ac_buses"],
            "switches": model["model_counts"]["switches"],
        }
        print(topo, index["topologies"][topo]["modes_legal"], "/", len(modes), "legal modes")
    (args.out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
