"""T1～T4 拓扑输入自检（框架 README 第 2.2 节）。

C1  T4 与母本：除 topology_variant、model_id、name、model_counts 外，与"母本 + 研究用更正"（build_topologies.apply_study_corrections：
    柴发额定电压与 x″d、主变有载调压、主变两侧断路器）逐字段相同；用 T4 复算 TR4 已发布的 54 个
    获准断面，各母线电压与发布值的偏差不超过 1e-6 p.u.，摘要指标按 phase2 replay 的容差。
C2  等效性：同一断面、两台 35 kV 母联合位且 10 kV 母联分位（即发布断面的开关位）时，T1～T3 与 T4 的潮流一致：
    逐母线电压（合并母线对应 T4 的Ⅰ、Ⅱ两段）偏差不超过 1e-6 p.u.，PCC 交换功率和网损偏差不超过 1e-6 MW。
C3  外网单源三相短路（IEC 60909，最大方式，开关位同 C2）：T1～T3 与 T4 各站内母线 Ik" 偏差不超过 1e-6 kA。
C4  元件计数守恒：只少被合并的母线和被删除的母联。
发布断面两台 35 kV 母联均为合位，在 T4 中是标注为站内环网的方式（2026-12-08 起允许）；这里只用来校验拓扑等效，不代表推荐方式。
用法：python check_topologies.py [--data DIR]；结果写入 topologies/checks.json，任一项不通过则退出码为 1。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("NUMBA_DISABLE_JIT", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "solvers" / "tr4-phase2"))

TOL_V = 1e-6
TOL_P = 1e-6
TOL_IK = 1e-6
SUMMARY_TOL = {"pcc_import_mw": 1e-5, "pcc_q_mvar": 1e-5, "served_load_mw": 1e-5,
               "unserved_load_mw": 1e-5, "loss_mw": 1e-5, "min_vm_pu": 1e-6,
               "max_vm_pu": 1e-6, "min_load_10kv_vm_pu": 1e-6, "max_loading_percent": 1e-4}
STATION_BUS_PREFIX = ("BUS_NEW_35", "BUS_LOAD_35", "BUS_LOAD_10")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def bus_map(model: dict) -> dict:
    """T4 母线 ID → 本拓扑母线 ID。"""
    m = {}
    for new, olds in model["topology_variant"]["merged_buses"].items():
        for old in olds:
            m[old] = new
    return m


def adapt(scenario: dict, model: dict) -> dict:
    removed = set(model["topology_variant"]["removed_switches"])
    sc = json.loads(json.dumps(scenario))
    sc["switches"] = {k: v for k, v in sc.get("switches", {}).items() if k not in removed}
    return sc


def ext_grid_sc(model: dict, scenario_switches: dict):
    import pandapower as pp  # noqa: F401
    from pandapower.shortcircuit import calc_sc
    import build_pandapower as B

    net = B.build_network(model, {"switches": scenario_switches})
    calc_sc(net, fault="3ph", case="max", ip=False, ith=False, kappa_method="C", lv_tol_percent=10)
    return {name: float(net.res_bus_sc.at[idx, "ikss_ka"]) for name, idx in zip(net.bus.name, net.bus.index)
            if name.startswith(STATION_BUS_PREFIX)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=HERE.parents[0] / "data" / "phase2")
    args = ap.parse_args()

    import pandapower as pp
    from power_flow import solve

    topo_dir = HERE / "topologies"
    mother = read_json(args.data / "topology" / "tr4_network.json")
    models = {t: read_json(topo_dir / t / "network.json") for t in ("T1", "T2", "T3", "T4")}
    cases = [c for c in read_json(args.data / "mapped_inputs" / "cases.json")["cases"]
             if c["availability"] == "READY_SCREENING"]
    with (args.data / "power_flow" / "buses_results.csv").open(encoding="utf-8-sig") as f:
        pub_bus = {(r["case_id"], r["id"]): r for r in csv.DictReader(f)}
    with (args.data / "power_flow" / "load_flow_summary.csv").open(encoding="utf-8-sig") as f:
        pub_sum = {r["case_id"]: r for r in csv.DictReader(f)}

    report = {"pandapower": pp.__version__, "cases": len(cases), "checks": {}}
    ok_all = True

    # C1 —— 结构 + 对发布结果复算
    from build_topologies import apply_study_corrections

    t4 = models["T4"]
    corrected = json.loads(json.dumps(mother))
    corrections = apply_study_corrections(corrected)
    diff_keys = sorted(k for k in set(corrected) | set(t4)
                       if k not in ("topology_variant", "model_id", "name", "model_counts") and corrected.get(k) != t4.get(k))
    if corrections != t4["topology_variant"]["study_corrections"]:
        diff_keys.append("topology_variant.study_corrections")
    c1_dv, t4_results = 0.0, {}
    c1_fail = []
    for c in cases:
        res = solve(t4, c["scenario"])
        t4_results[c["case_id"]] = res
        for bus, v in res["buses"].items():
            ref = pub_bus[(c["case_id"], bus)]["vm_pu"]
            if ref in ("", None) and v["vm_pu"] is None:
                continue
            d = abs(float(ref) - v["vm_pu"])
            c1_dv = max(c1_dv, d)
        for k, tol in SUMMARY_TOL.items():
            ref, val = pub_sum[c["case_id"]][k], res["summary"][k]
            if ref in ("", None) and val is None:
                continue
            d = abs(float(ref) - val)
            if d > tol:
                c1_fail.append(f"{c['case_id']}/{k}")
    c1_ok = not diff_keys and c1_dv <= TOL_V and not c1_fail
    report["checks"]["C1_T4_vs_published"] = {"pass": c1_ok, "structural_diff_keys": diff_keys,
                                              "study_corrections": len(corrections),
                                              "max_bus_dv_pu": c1_dv, "summary_failures": c1_fail}
    ok_all &= c1_ok

    # C2 —— T1～T3 与 T4 潮流等效
    for t in ("T1", "T2", "T3"):
        model, bm = models[t], bus_map(models[t])
        max_dv, max_dp, fails = 0.0, 0.0, []
        for c in cases:
            r4 = t4_results[c["case_id"]]
            rt = solve(model, adapt(c["scenario"], model))
            if rt["status"] != r4["status"]:
                fails.append(f"{c['case_id']}/status {rt['status']}≠{r4['status']}")
                continue
            for bus4, v4 in r4["buses"].items():
                vt = rt["buses"][bm.get(bus4, bus4)]
                if v4["vm_pu"] is None and vt["vm_pu"] is None:
                    continue
                max_dv = max(max_dv, abs(v4["vm_pu"] - vt["vm_pu"]))
            for k in ("pcc_import_mw", "loss_mw", "served_load_mw"):
                a, b = r4["summary"][k], rt["summary"][k]
                if a is None and b is None:
                    continue
                max_dp = max(max_dp, abs(a - b))
        ok = not fails and max_dv <= TOL_V and max_dp <= TOL_P
        report["checks"][f"C2_{t}_vs_T4_loadflow"] = {"pass": ok, "max_bus_dv_pu": max_dv,
                                                      "max_dP_mw": max_dp, "failures": fails}
        ok_all &= ok

    # C3 —— 外网单源三相短路等效（两种主供）
    base_sw = cases[0]["scenario"]["switches"]
    for pcc in ("SW_PCC_MINE_35", "SW_PCC_NEW_35"):
        sw = {**base_sw, "SW_PCC_MINE_35": pcc == "SW_PCC_MINE_35", "SW_PCC_NEW_35": pcc == "SW_PCC_NEW_35"}
        ik4 = ext_grid_sc(t4, sw)
        for t in ("T1", "T2", "T3"):
            model, bm = models[t], bus_map(models[t])
            ikt = ext_grid_sc(model, adapt({"switches": sw}, model)["switches"])
            d = max(abs(v - ikt[bm.get(b, b)]) for b, v in ik4.items())
            ok = d <= TOL_IK and all(math.isfinite(v) for v in ikt.values())
            report["checks"][f"C3_{t}_vs_T4_ikss_{pcc}"] = {"pass": ok, "max_dIk_ka": d,
                                                            "T4_ikss_ka": {b: round(v, 6) for b, v in ik4.items()}}
            ok_all &= ok

    # C4 —— 元件计数守恒
    tables = ("lines", "transformers", "loads", "motors", "generators", "converters", "capacitors",
              "grounding_transformers", "batteries", "pv_arrays", "external_grids")
    for t, model in models.items():
        tv = model["topology_variant"]
        same = all(len(model[k]) == len(mother[k]) for k in tables)
        buses_ok = len(model["buses"]) == len(mother["buses"]) - len(tv["merged_buses"])
        sw_ok = len(model["switches"]) == len(mother["switches"]) - len(tv["removed_switches"]) + len(tv["added_switches"])
        ids_ok = all({x["id"] for x in model[k]} == {x["id"] for x in mother[k]} for k in tables)
        ok = same and buses_ok and sw_ok and ids_ok
        report["checks"][f"C4_{t}_element_count"] = {"pass": ok, "buses": len(model["buses"]),
                                                     "switches": len(model["switches"])}
        ok_all &= ok

    report["all_pass"] = bool(ok_all)
    (topo_dir / "checks.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n",
                                          encoding="utf-8")
    for k, v in report["checks"].items():
        print(("PASS" if v["pass"] else "FAIL"), k,
              {x: v[x] for x in v if x.startswith("max")})
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
