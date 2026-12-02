"""TR4 典型设计七步流程入口。

用法：
  python run.py --scheme all            全部八套方案，全年 8760 h
  python run.py --scheme S1 --step 12   只跑 S1，每 12 h 取一点（调试用，结果不作依据）
输出在 results/<方案>/ 下；逐时明细在 runs/ 下（不入库）。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import pickle
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from mgflow import energy as EN, finalize as FN, model as M, modes as MD, protection as PR, qsts as Q, sc as SC  # noqa: E402

SCEN = ("base", "stress")
UPGRADES = [
    ("每段 10 kV 电容器增至 2 组（2×3 Mvar）", {"cap10": {"steps_per_section": 2}}),
    ("电容器改为 F 点就地补偿（每段 3 Mvar）", {"cap10": {"bus": "F", "steps_per_section": 1}}),
    ("L–F、F–X 馈线改双回（阻抗减半、载流量加倍）", {"feeder": {"LF": {"r_ohm": 0.02, "x_ohm": 0.035, "rated_a": 2400.0}, "FX": {"r_ohm": 0.025, "x_ohm": 0.0375, "rated_a": 1600.0}}}),
]


def _wcsv(path, rows, cols=None):
    if not rows:
        Path(path).write_text("", encoding="utf-8-sig")
        return
    cols = cols or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _json(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.bool_):
        return bool(o)
    return str(o)


def _qsts_task(args):
    sid, mode_id, scenario, step, overrides, keep = args
    cfg = M.load_scheme(sid, overrides)
    m = M.build(cfg)
    legal, _ = MD.enumerate_modes(m)
    rec = next(x for x in legal if x["id"] == mode_id)
    shapes = M.load_shapes()
    hours = None if step == 1 else np.arange(0, 8760, step)
    t = time.time()
    df, summ, il, ex = Q.run_mode(m, rec, scenario, shapes, hours=hours)
    summ["seconds"] = round(time.time() - t, 1)
    if keep:
        d = ROOT / "runs" / sid
        d.mkdir(parents=True, exist_ok=True)
        df.to_csv(d / f"hourly_{mode_id}_{scenario}.csv.gz", index=False, float_format="%.5f")
    return (sid, mode_id, scenario), {"summ": summ, "il": il, "ok": ex["ok"], "shed_net": ex["shed_net"], "sections": ex["sections"]}


def _scan_task(args):
    sid, mode_id = args
    cfg = M.load_scheme(sid)
    m = M.build(cfg)
    legal, _ = MD.enumerate_modes(m)
    rec = next(x for x in legal if x["id"] == mode_id)
    return (sid, mode_id), SC.scan_mode(m, rec["switches"], SC.theta_samples(cfg))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scheme", default="all")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--scan-only", action="store_true", help="时序潮流读缓存，只重做短路扫描和报表")
    ap.add_argument("--report-only", action="store_true", help="不重算，读 runs/ 下的缓存重新出报表")
    a = ap.parse_args()
    sids = [f"S{i}" for i in range(1, 9)] if a.scheme == "all" else a.scheme.split(",")
    shapes = M.load_shapes()
    ctx = {}
    tasks, scans = [], []
    t0 = time.time()
    for sid in sids:
        cfg = M.load_scheme(sid)
        m = M.build(cfg)
        legal, stats = MD.enumerate_modes(m)
        ctx[sid] = dict(cfg=cfg, m=m, legal=legal, stats=stats, n1=MD.n1_table(m, legal))
        for x in legal:
            if x["pf_rep"] == x["id"]:
                tasks += [(sid, x["id"], s, a.step, None, True) for s in SCEN]
            if x["sc_rep"] == x["id"]:
                scans.append((sid, x["id"]))
    print(f"方式枚举完成；时序潮流任务 {len(tasks)} 个，短路扫描任务 {len(scans)} 个", flush=True)
    runs, scan = {}, {}
    cache = ROOT / "runs" / f"cache_step{a.step}.pkl"
    if a.report_only or a.scan_only:
        allr, alls = pickle.loads(cache.read_bytes())
        runs = {k: v for k, v in allr.items() if k[0] in sids}
        tasks = []
        if a.report_only:
            scan = {k: v for k, v in alls.items() if k[0] in sids}
            scans = []
    with ProcessPoolExecutor(a.workers) as ex:
        for i, (k, v) in enumerate(ex.map(_qsts_task, tasks, chunksize=1), 1):
            runs[k] = v
            if i % 10 == 0 or i == len(tasks):
                print(f"  时序潮流 {i}/{len(tasks)}，已用 {time.time() - t0:.0f} s", flush=True)
        for k, v in ex.map(_scan_task, scans, chunksize=1):
            scan[k] = v
    print(f"短路扫描完成，已用 {time.time() - t0:.0f} s", flush=True)
    if not a.report_only:  # 只重算部分方案时并入已有缓存
        cache.parent.mkdir(exist_ok=True)
        allr, alls = pickle.loads(cache.read_bytes()) if cache.exists() and (a.scheme != "all" or a.scan_only) else ({}, {})
        if a.scan_only:
            runs = {}
        else:
            allr = {k: v for k, v in allr.items() if k[0] not in sids}
        alls = {k: v for k, v in alls.items() if k[0] not in sids}
        allr.update(runs)
        alls.update(scan)
        cache.write_bytes(pickle.dumps((allr, alls)))
        runs = {k: v for k, v in allr.items() if k[0] in sids}
    overview = []
    for sid in sids:
        overview.append(report(sid, ctx[sid], {k[1:]: v for k, v in runs.items() if k[0] == sid}, {k[1]: v for k, v in scan.items() if k[0] == sid}, shapes, a))
    _wcsv(ROOT / "results" / "overview.csv", overview)
    _wcsv(ROOT / "results" / "formula_catalogue.csv", [dict(zip(("id", "object", "function", "lower_condition", "upper_condition"), f)) for f in PR.FORMULAS])
    print(f"全部完成，用时 {time.time() - t0:.0f} s")


def report(sid, c, runs, scan, shapes, a):
    cfg, m, legal = c["cfg"], c["m"], c["legal"]
    out = ROOT / "results" / sid
    out.mkdir(parents=True, exist_ok=True)
    regimes = sorted({x["regime"] for x in legal})
    # 步骤 1
    en = {}
    for rg in regimes:
        for s in SCEN:
            en[f"{rg}/{s}"] = EN.summary(EN.run(cfg, rg, s, shapes), rg)
    (out / "01_energy.json").write_text(json.dumps({"scenarios": EN.SCENARIOS, "result": en}, ensure_ascii=False, indent=1, default=_json), encoding="utf-8")
    # 步骤 2
    sw_ids = [s["id"] for s in m.switches]
    _wcsv(out / "02_modes.csv", [{"mode": x["id"], "regime": x["regime"], "category": x["category"], **x["switches"], "pf_equivalent_to": x["pf_rep"],
                                  "sc_equivalent_to": x["sc_rep"]} for x in legal])
    _wcsv(out / "02_n1.csv", c["n1"])
    # 步骤 3、4
    srows = []
    for (mid, s), v in sorted(runs.items()):
        r = dict(v["summ"])
        r["closure_log"] = json.dumps(r["closure_log"], ensure_ascii=False)
        srows.append(r)
    _wcsv(out / "03_qsts_summary.csv", srows)
    il = {}
    for (mid, s), v in runs.items():
        for r in v["il"]:
            cur = il.setdefault(mid, {}).get(r["branch"])
            if cur is None or r["i_lmax_a"] > cur["i_lmax_a"]:
                il[mid][r["branch"]] = dict(r, scenario=s)
    succ = {}
    for r in c["n1"]:
        if r["successor"]:
            succ.setdefault(r["mode"], set()).add(r["successor"])
    ilrows, il_n1 = [], {}
    for mid, d in sorted(il.items()):
        il_n1[mid] = {}
        for br, r in d.items():
            cands = [(il[s2][br]["i_lmax_a"], s2) for s2 in succ.get(mid, ()) if s2 in il and br in il[s2] and s2[0] == mid[0]]
            best = max(cands, default=(0, ""))
            v = max(r["i_lmax_a"], best[0])
            il_n1[mid][br] = v
            ilrows.append({"mode": mid, "branch": br, "role": r["role"], "i_lmax_a": r["i_lmax_a"], "hour": r["hour"], "scenario": r["scenario"],
                           "i_lmax_incl_n1_a": v, "n1_from_mode": best[1] if best[0] > r["i_lmax_a"] else "", "rated_a": r["rated_a"],
                           "loading_incl_n1_pct": round(100 * v / r["rated_a"], 1)})
    _wcsv(out / "03_ilmax.csv", ilrows)
    # 步骤 5
    sel = FN.select_modes(m, legal, runs)
    chosen = [i for rg in sel.values() for i in rg["selected"]]
    upgrades = []
    for rg, v in sel.items():
        if v["uncovered_normal_hours"] > 0 and a.step == 1:
            norm = next(x["id"] for x in legal if x["regime"] == rg and x["category"] == "正常")
            for name, ov in UPGRADES:
                tot = 0
                for s in SCEN:
                    _, r = _qsts_task((sid, norm, s, a.step, ov, False))
                    tot += int((~(r["ok"] & ~r["shed_net"])).sum())
                upgrades.append({"regime": rg, "mode": norm, "option": name, "remaining_uncovered_hours": tot,
                                 "before": int(sum((~(runs[(norm, s)]["ok"] & ~runs[(norm, s)]["shed_net"])).sum() for s in SCEN))})
    (out / "05_mode_set.json").write_text(json.dumps({"operation_policy": cfg.get("operation_policy"), "selection": sel, "upgrade_trials": upgrades}, ensure_ascii=False, indent=1, default=_json), encoding="utf-8")
    _wcsv(out / "05_truth_table.csv", [{"mode": x["id"], "regime": x["regime"], "category": x["category"], **x["switches"],
                                        "condition": _condition(x), "grounding_alternatives": "、".join(y["id"] for y in legal if y["pf_rep"] == x["id"] and y["id"] != x["id"])}
                                       for x in legal if x["id"] in chosen])
    _wcsv(out / "05_switching.csv", FN.switching_paths(m, legal, chosen))
    secs = FN.pick_sections([s for v in runs.values() for s in v["sections"]], chosen)
    for s in secs:
        s["switches"] = next(x["switches"] for x in legal if x["id"] == s["mode"])
    (out / "05_sections.json").write_text(json.dumps({"scheme": sid, "network": _neutral(m), "sections": secs}, ensure_ascii=False, indent=1, default=_json), encoding="utf-8")
    # 步骤 6
    frows, erows = [], []
    eq = cfg["equipment"]
    nonconv = 0
    for mid, sc_ in sorted(scan.items()):
        F, buses = sc_["F"], sc_["buses"]
        nonconv += sc_["nonconv"]
        for bi, b in enumerate(buses):
            row = {"mode": mid, "bus": b, "kv": m.buses[b]}
            for ti, kind in enumerate(SC.FAULTS):
                row[f"{kind}_L1_max_ka"] = _f(F[0, bi, ti, 0]); row[f"{kind}_L1_min_ka"] = _f(F[1, bi, ti, 0])
                row[f"{kind}_L2_lo_ka"] = _f(np.nanmin(F[2:, bi, ti, 0])) if np.isfinite(F[2:, bi, ti, 0]).any() else ""
                row[f"{kind}_L2_hi_ka"] = _f(np.nanmax(F[2:, bi, ti, 0])) if np.isfinite(F[2:, bi, ti, 0]).any() else ""
            row["1ph_3I0_lo_a"] = _f(np.nanmin(F[2:, bi, 3, 1])); row["1ph_3I0_hi_a"] = _f(np.nanmax(F[2:, bi, 3, 1]))
            row["peak_factor"] = _f(F[0, bi, 0, 2]); row["ip_max_ka"] = _f(F[0, bi, 0, 2] * math.sqrt(2) * F[0, bi, 0, 0])
            frows.append(row)
    _wcsv(out / "06_fault_levels.csv", frows)
    for b in m.buses:
        rs = [r for r in frows if r["bus"] == b and r["3ph_L1_max_ka"] != ""]
        if not rs:
            continue
        ik = max(max(r["3ph_L1_max_ka"], r["3ph_L2_hi_ka"] or 0) for r in rs)
        ip = max(r["ip_max_ka"] for r in rs)
        erows.append({"bus": b, "kv": m.buses[b], "ik_max_ka": ik, "breaker_ka": eq["breaker_ka"], "ik_margin_pct": round(100 * (1 - ik / eq["breaker_ka"]), 1),
                      "ip_max_ka": ip, "peak_withstand_ka": eq["peak_ka"], "ok": "满足" if ik <= eq["breaker_ka"] and ip <= eq["peak_ka"] else "不满足"})
    _wcsv(out / "06_equipment_check.csv", erows)
    # 步骤 7
    win = {}
    for mid, sc_ in sorted(scan.items()):
        x = next(y for y in legal if y["id"] == mid)
        ilm = dict(il_n1.get(x["pf_rep"], {}))
        for b in m.branches:  # 支路号映射到保护号
            v = ilm.get(b["id"])
            if v is None:
                continue
            if b["role"].startswith("col"):
                ilm[b["t"]] = v
            elif b["role"] == "trafo":
                ilm[b["id"] + "H"] = v
                ilm[b["id"] + "L"] = v * b["vn_hv"] / b["vn_lv"]
        win[mid] = PR.windows_for_mode(m, sc_, ilm, x["regime"])
    groups, conflicts = PR.group_modes(win)
    rows = PR.settings_for_groups(win, groups, cfg)
    PR.time_grading(m, rows, cfg)
    _wcsv(out / "07_settings.csv", rows)
    ptab = PR.principle_table(rows, m)
    _wcsv(out / "07_protection_scheme.csv", ptab)
    _wcsv(out / "07_zones.csv", [{"zone": g, "mode": mid, "regime": next(y["regime"] for y in legal if y["id"] == mid),
                                  "category": next(y["category"] for y in legal if y["id"] == mid),
                                  "also_applies_to": "、".join(y["id"] for y in legal if y["sc_rep"] == mid and y["id"] != mid)} for mid, g in sorted(groups.items(), key=lambda kv: (kv[1], kv[0]))])
    tt = transient_tasks(sid, cfg, m, legal, runs, rows, sel)
    _wcsv(out / "07_transient_tasks.csv", tt)
    calc = [r for r in rows if r["function"] != "方向元件"]
    ov = {"scheme": sid, "name": cfg["name"], "switches": len(m.switches), "combinations": c["stats"]["total"], "legal_modes": len(legal),
          "pf_distinct": len({x["pf_rep"] for x in legal}), "sc_distinct": len({x["sc_rep"] for x in legal}),
          "selected_modes": " ".join(chosen), "uncovered_normal_hours": sum(v["uncovered_normal_hours"] for v in sel.values()),
          "sections": len(secs), "ik_max_ka": max((e["ik_max_ka"] for e in erows), default=""), "equipment_ok": all(e["ok"] == "满足" for e in erows),
          "sc_nonconverged": nonconv, "setting_zones": len(set(groups.values())), "settings": len(calc),
          "settings_feasible": sum(r["status"] == "有解" for r in calc), "settings_partly": sum(r["status"] == "部分方式无解" for r in calc),
          "settings_infeasible": sum(r["status"] == "无解" for r in calc), "transient_tasks": len(tt),
          "island_served_pct_base": en.get("island/base", {}).get("served_pct", "")}
    (out / "summary.json").write_text(json.dumps({"overview": ov, "mode_stats": c["stats"], "zone_conflicts": conflicts[:50]}, ensure_ascii=False, indent=1, default=_json), encoding="utf-8")
    print(f"{sid}: 合法方式 {len(legal)}，入选 {chosen}，定值 {len(calc)} 项（有解 {ov['settings_feasible']}），定值区 {ov['setting_zones']} 个", flush=True)
    return ov


def _f(x):
    return "" if not np.isfinite(x) else round(float(x), 3)


def _condition(x):
    c = ["并网（PCC 合）" if x["regime"] == "grid" else "孤网（PCC 分或无外网）"]
    c.append("全部主设备投入" if not x["out"] else "、".join(x["out"]) + " 退出时")
    return "；".join(c)


def _neutral(m):
    return {"buses": m.buses, "branches": m.branches, "ties": m.ties, "loads": m.loads, "caps": m.caps,
            "sources": [s for s in m.sources if s["kind"] in ("pv", "ess")], "slack_bus": m.sbus[1],
            "transformer": m.cfg["transformer"], "sequence": m.cfg["sequence"], "grid": m.cfg["grid"]}


def transient_tasks(sid, cfg, m, legal, runs, rows, sel):
    """列出时序潮流和稳态短路判不了、必须送 EMT/RMS 的工况及合格判据。"""
    tr, pcs, pvi = cfg["transient"], cfg["pcs"], cfg["pv_inverter"]
    lim_t, lvrt = M.interval(pcs["limit_duration_s"]), M.interval(pvi["lvrt_withstand_s"])
    T = []

    def add(kind, case, point, crit, tool, why):
        T.append({"id": f"{sid}-TR{len(T) + 1:02d}", "type": kind, "case": case, "operating_point": point, "criteria": crit, "tool": tool, "reason": why})

    fcrit = f"频率保持在 {tr['f_min_hz']}～{tr['f_max_hz']} Hz，越界不超过 {tr['f_out_s']} s；10 kV 母线电压 1 s 内恢复到 0.9 p.u. 以上；储能不持续限流"
    for rg, v in sel.items():
        for mid in v["selected"]:
            x = next(y for y in legal if y["id"] == mid)
            if rg == "grid":
                r = max((runs[(mid, s)] for s in SCEN), key=lambda r_: max((q["expect"]["slack_mw"] for q in r_["sections"] if q["tag"] == "最大购电"), default=0))
                sec = next((q for q in r["sections"] if q["tag"] == "最大购电"), None)
                if sec:
                    add("非计划孤岛", f"{mid} 方式 PCC 无故障跳开", f"{sec['scenario']} 第 {sec['hour']} h，购电 {sec['expect']['slack_mw']:.1f} MW、{sec['expect']['slack_mvar']:.1f} Mvar",
                        fcrit + "；不足功率由储能在限流内承担，否则核低频减载量", "RMS，控制模式切换另做 EMT", "时序潮流只给出孤岛前后的稳态点，判不了能否存活")
                    add("非计划孤岛", f"{mid} 方式外网侧三相故障后 PCC 跳开", "同上", fcrit + f"；故障清除时间小于储能限流持续时间 {lim_t[0]}～{lim_t[1]} s", "EMT", "故障期间构网储能已限流，清除后能否重建电压需时域验证")
    slow = [r for r in rows if r["status"] == "有解" and r["t_s"] not in ("", None) and isinstance(r["t_s"], (int, float)) and r["t_s"] + 0.1 > lim_t[0]
            and r["function"] in ("过流Ⅲ段", "复压闭锁过流（电流元件）", "低压侧过流", "高压侧复压过流（电流元件）", "充电/过流",
                              "低电压（电压型后备）", "负序过压（电压型后备）")]
    zones_island = {r["zone"] for r in rows if any(next((y["regime"] for y in legal if y["id"] == mo), "") == "island" for mo in r["modes"].split("、"))}
    worst = sorted([r for r in slow if r["zone"] in zones_island], key=lambda r: -r["t_s"])[:4]
    for r in worst:
        add("故障穿越", f"孤网，{r['bay']} 后备段（{r['function']}）动作", f"定值区 {r['zone']}，动作时间 {r['t_s']} s + 开关 0.1 s",
            f"切除时间须小于储能限流持续时间（{lim_t[0]}～{lim_t[1]} s，无厂家值）和光伏低穿耐受时间（{lvrt[0]}～{lvrt[1]} s）；否则故障电流在保护出口前消失",
            "EMT", "稳态短路电流不含时间信息，限流平台结束后电源可能闭锁")
    bad = [r for r in rows if r["status"] != "有解" and r["function"] in ("过流Ⅲ段", "过流Ⅰ段", "复压闭锁过流（电流元件）")]
    if bad:
        cls = sorted({r["cls"] for r in bad})
        add("保护原理验证", "过流类保护无解的间隔改用差动或电压型保护后的动作行为", "对象：" + "、".join(cls),
            "区内故障可靠动作、区外故障不误动；电压型保护的延时与低穿曲线配合", "EMT（含装置模型或硬件在环）", "稳态计算只能判定无解，替代方案的选择性要靠时域验证")
    add("电动机启动", "孤网最小电源方式下最大单台电动机直接启动", f"{cfg['load']['motor_mw_per_section']} MW 电动机，堵转倍数 {cfg['motor']['lrc']}，仅黑启动储能单元在线",
        "启动期间 10 kV 母线电压不低于 0.85 p.u.，储能不进入限流闭锁；启动时间内保护Ⅲ段不误动", "RMS", "自启动系数只是假设区间，实际电流和持续时间要靠动态计算")
    if cfg.get("trafo"):
        add("黑启动", "黑启动储能单元经集电线空充主变", f"{cfg['trafo']['sn_mva']} MVA 主变，励磁涌流 6～8 倍额定", "涌流期间储能不闭锁、差动保护二次谐波制动不误动；必要时零起升压",
            "EMT", "限流电源对励磁涌流的响应不是稳态问题")
    if cfg["grid_connected"]:
        add("同期并网", "孤网转并网，PCC 同期合闸", "孤网参考电压和外网电压差、频差、相角差取同期定值上限", "合闸冲击电流不超过储能限流值；合闸后 2 s 内功率平稳", "EMT", "同期定值与构网控制的配合")
    add("定值区切换", "方式切换期间定值区尚未切换时发生故障", "按 05_switching.csv 的每条路径取切换中间态", "任一中间态下保护不拒动；定值区切换判据（PCC、母联位置）不误判", "RMS + 逻辑校核", "多定值区带来的新增失效模式")
    return T


if __name__ == "__main__":
    main()
