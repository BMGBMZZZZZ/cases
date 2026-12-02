"""步骤 7　保护判定与整定。

做法：对每个保护安装处、每个保护功能、每个运行方式，由“不误动”条件求动作值下限 L，
      由“灵敏度”条件求上限 U；L ≤ U 即该原理在该方式下有解，[L, U] 就是定值的合理区间。
      把窗口两两相容的方式并成一个定值区（区间族两两相交即有公共交集），区数取最少。
      无解的功能按“过流 → 复压过流 → 方向 → 差动 → 电压型”逐级找替代，并输出暂态复核任务单。
输入：短路扫描结果（区间）、各方式 I_L.max（含 N-1）、保护系数（cfg['protection']）。
输出：公式目录、逐项定值及区间、保护配置对照表、定值区、暂态复核任务单。
系数取值为行业常用值；DL/T 584-2017 的对应条款未逐条核对，定版前须由整定人员确认。
电流单位 A（一次值），电压为标幺值，时间 s。
"""
from __future__ import annotations

import math

import networkx as nx
import numpy as np

from . import model as M
from . import sc as SC

T3, T2, T2G, T1 = 0, 1, 2, 3  # 故障类型下标：三相、两相、两相接地、单相
QI, QI0, QVPP, QV2, QV0, QHEAD, QHEAD0 = range(7)

# 公式目录：编号、保护对象、功能、下限条件、上限条件
FORMULAS = [
    ("L35-1", "35 kV 联络线路", "纵联电流差动（主保护）", "I_op ≥ K_rel·I_C（线路电容电流），且 ≥ 0.2·I_n", "I_op ≤ I_k.min(区内两相)/K_sen，K_sen=2"),
    ("L35-2", "35 kV 联络线路", "过流Ⅰ段（速断）", "I_op ≥ K_rel·I_k.max(线路末端三相)，K_rel=1.3", "I_op ≤ I_k.min(线路出口两相)/K_sen"),
    ("L35-3", "35 kV 联络线路", "过流Ⅱ段（限时速断）", "I_op ≥ K_rel·I_op.Ⅰ(下一级)，K_rel=1.1", "I_op ≤ I_k.min(线路末端两相)/K_sen，K_sen=1.3"),
    ("L35-4", "35 kV 联络线路", "过流Ⅲ段（定时限）", "I_op ≥ K_rel·K_ss/K_re·I_L.max", "I_op ≤ I_k.min(线路末端两相)/1.5；远后备 ≥1.2"),
    ("L35-5", "35 kV 联络线路", "复压闭锁过流", "I_op ≥ K_rel/K_re·I_L.max；U< 整定 ≤ 0.7 U_n", "I_op ≤ I_k.min(末端两相)/1.5；U< ≥ 1.3·故障残压"),
    ("L35-6", "35 kV 联络线路", "方向元件", "反向故障电流 ≥ 正向动作值下限时必须投入", "—"),
    ("L35-7", "35 kV 联络线路", "零序过流", "3I0_op ≥ K_rel·3I0(区外接地时本线电容电流)，K_rel=1.5", "3I0_op ≤ 3I0.min(线路末端单相)/K_sen，K_sen=1.5"),
    ("C-1", "集电线路", "过流Ⅰ段（速断）", "I_op ≥ K_rel·I_k.max(集电线末端三相，系统侧供给)", "I_op ≤ I_k.min(出口两相，系统侧供给)/K_sen"),
    ("C-2", "集电线路", "过流Ⅲ段（定时限）", "I_op ≥ K_rel/K_re·I_L.max", "I_op ≤ I_k.min(末端两相，系统侧供给)/1.5"),
    ("C-3", "集电线路", "复压闭锁过流", "I_op ≥ K_rel/K_re·I_L.max；U< ≤ 0.7 U_n", "同 C-2；U< ≥ 1.3·故障残压"),
    ("C-4", "集电线路", "方向元件", "母线或相邻元件故障时本线变流器反送电流 ≥ 动作值下限则必须投入", "—"),
    ("C-5", "集电线路", "零序过流", "3I0_op ≥ K_rel·3I0(区外接地时本线电容电流)", "3I0_op ≤ 3I0.min(末端单相)/K_sen"),
    ("C-6", "集电线路", "纵联电流差动（过流无解时的替代）", "I_op ≥ K_rel·I_C，且 ≥ 0.2·I_n", "I_op ≤ I_k.min(区内两相)/2"),
    ("T-1", "主变压器", "纵差保护最小动作电流", "I_op ≥ K_rel·(K_er+ΔU+Δm)·I_n = 1.5×(0.1+0.075+0.05)·I_n", "I_op ≤ I_k.min(低压侧两相，折算高压侧)/2"),
    ("T-2", "主变压器", "差动速断", "I_op ≥ K·I_n（躲励磁涌流，K=6），且 ≥ K_rel·I_k.max(低压侧三相穿越)", "I_op ≤ I_k.min(高压侧出口两相)/1.2"),
    ("T-3", "主变压器", "高压侧复压闭锁过流", "I_op ≥ K_rel/K_re·I_n；U< ≤ 0.7 U_n；U2 ≥ 0.06 U_n", "I_op ≤ I_k.min(低压母线两相，流过高压侧)/1.3"),
    ("T-4", "主变压器", "高压侧过流（不带复压）", "I_op ≥ K_rel·K_ss/K_re·I_L.max", "I_op ≤ I_k.min(低压母线两相)/1.3"),
    ("T-5", "主变压器", "过负荷（信号）", "I_op = 1.05/K_re·I_n", "—"),
    ("T-6", "主变低压侧", "低压侧过流（母线后备）", "I_op ≥ K_rel·K_ss/K_re·I_L.max", "I_op ≤ I_k.min(10 kV 母线两相)/1.5"),
    ("T-7", "主变低压侧", "低压侧复压闭锁过流", "I_op ≥ K_rel/K_re·I_n", "I_op ≤ I_k.min(10 kV 母线两相)/1.5"),
    ("B-1", "母联分段", "充电/过流保护", "I_op ≥ K_rel·K_ss/K_re·I_L.max(母联穿越)", "I_op ≤ I_k.min(对侧母线两相)/1.5"),
    ("B-2", "母联分段", "复压闭锁过流", "I_op ≥ K_rel/K_re·I_L.max", "I_op ≤ I_k.min(对侧母线两相)/1.5"),
    ("F-1", "10 kV 馈线", "过流Ⅰ段（速断）", "I_op ≥ K_rel·I_k.max(线路末端三相)", "I_op ≤ I_k.min(出口两相)/K_sen"),
    ("F-2", "10 kV 馈线", "过流Ⅱ段（限时速断）", "I_op ≥ K_rel·I_op.Ⅰ(下一级)", "I_op ≤ I_k.min(末端两相)/1.3"),
    ("F-3", "10 kV 馈线", "过流Ⅲ段（定时限）", "I_op ≥ K_rel·K_ss/K_re·I_L.max", "I_op ≤ I_k.min(末端两相)/1.5；远后备 ≥1.2"),
    ("F-4", "10 kV 馈线", "复压闭锁过流", "I_op ≥ K_rel/K_re·I_L.max；U< ≤ 0.7 U_n", "同 F-3；U< ≥ 1.3·故障残压"),
    ("F-5", "10 kV 馈线", "零序过流（消弧线圈接地系统）", "3I0_op ≥ K_rel·本线电容电流", "3I0_op ≤ 残流/K_sen"),
    ("F-6", "10 kV 馈线", "零序过压（接地告警或选线启动）", "3U0_op ≥ 0.15 U_n（躲不平衡）", "3U0_op ≤ 3U0.min(单相接地)/1.5"),
    ("P-1", "并网进线", "过流Ⅲ段（外网侧供给）", "I_op ≥ K_rel·K_ss/K_re·I_L.max(购电)", "I_op ≤ I_k.min(站内最远母线两相，外网供给)/1.2"),
    ("P-2", "并网进线", "方向元件", "外网侧故障时微电网反送电流 ≥ 动作值下限则必须投入", "—"),
    ("P-3", "并网进线", "频率电压解列", "f< 49.2 Hz、f> 50.2 Hz，延时 0.2 s（任务书 §2.2）", "与低穿耐受时间、重合闸时序配合"),
    ("P-4", "并网进线", "零序过压（外网接地时解列）", "3U0_op ≥ 0.15 U_n", "3U0_op ≤ 3U0.min/1.5"),
    ("VC-1", "电容器组", "限时速断", "I_op = 4·I_n（躲合闸涌流，K=3～5）", "I_op ≤ I_k.min(电容器端两相)/2"),
    ("VC-2", "电容器组", "过流", "I_op = 1.5·I_n（K=1.5～2）", "—"),
    ("VC-3", "电容器组", "过电压", "U_op = 1.1 U_n（串抗时按电抗率修正）", "—"),
    ("VC-4", "电容器组", "低电压", "U_op = 0.5 U_n，延时躲过备自投和重合闸", "—"),
    ("SVG-1", "SVG", "速断", "I_op ≥ 6·I_n（降压式躲连接变励磁涌流）", "I_op ≤ I_k.min(SVG 端两相)/2"),
    ("SVG-2", "SVG", "过流", "I_op ≥ K_rel/K_re·I_n", "I_op ≤ I_k.min(SVG 端两相)/1.5"),
    ("GS-1", "接地变兼站用变", "速断", "I_op ≥ 7·I_n（躲励磁涌流），且躲站用变低压侧故障", "I_op ≤ I_k.min(接地变端两相)/2"),
    ("GS-2", "接地变兼站用变", "过流", "I_op ≥ K_rel/K_re·I_n", "I_op ≤ I_k.min(接地变端两相)/1.5"),
    ("GS-3", "接地变兼站用变", "中性点零序过流（小电阻接地系统总后备）", "3I0_op ≥ 1.1·下级零序过流最大定值", "3I0_op ≤ 3I0.min(母线单相)/2"),
    ("GS-4", "接地变兼站用变", "零序过压（消弧线圈系统接地告警）", "3U0_op ≥ 0.15 U_n", "3U0_op ≤ 3U0.min/1.5"),
    ("DG-1", "柴油发电机", "纵差或速断", "I_op ≥ 0.3·I_n（差动）", "I_op ≤ I_k.min(机端两相)/2"),
    ("DG-2", "柴油发电机", "复压闭锁过流", "I_op ≥ K_rel/K_re·I_n", "I_op ≤ I_k.min(母线两相，发电机供给)/1.3"),
    ("DG-3", "柴油发电机", "定子接地（零序过压）", "3U0_op ≥ 0.15 U_n", "—"),
    ("F-7", "10 kV 馈线", "纵联电流差动（差动 + 电压型配置的主保护）", "I_op ≥ 1.5·I_C，且 ≥ 0.2·I_n(CT)", "I_op ≤ I_k.min(区内两相)/2"),
    ("BUS-1", "母线", "母线差动（比率制动，复压闭锁）", "I_op ≥ 0.2·I_n(母线上最大 CT)", "I_op ≤ I_k.min(母线两相)/2"),
    ("V-1", "线路、主变、母联", "低电压（电压型后备，按时间级差配合）", "U_op ≥ 1.2·U_res.max(区末故障时保护处残压)", "U_op ≤ U_min.运行/1.15 = 0.85/1.15"),
    ("V-2", "线路、主变、母联", "负序过压（电压型后备，不对称故障）", "U2_op ≥ 0.06 U_n（躲正常不平衡）", "U2_op ≤ U2.min(区末两相故障)/1.5"),
]


def _nanmax(a):
    a = np.asarray(a, float)
    return float(np.nanmax(a)) if np.isfinite(a).any() else float("nan")


def _nanmin(a):
    a = np.asarray(a, float)
    return float(np.nanmin(a)) if np.isfinite(a).any() else float("nan")


def windows_for_mode(m: M.Model, scan: dict, ilmax: dict, regime: str) -> list:
    """一个方式下各保护功能的 [L, U]。ilmax：支路或间隔 -> I_L.max（A，含 N-1）。"""
    cfg, P = m.cfg, m.cfg["protection"]
    kss = M.val(cfg["motor"]["kss"])
    F, Q, buses, rel, fwd, active = scan["F"], scan["Q"], scan["buses"], scan["relays"], scan["fwd"], scan["active"]
    L2 = slice(2, None)  # 第二层样本
    DV = P.get("philosophy") == "diff_voltage"
    bi = {b: i for i, b in enumerate(buses)}
    ids = [r["id"] for r in rel]
    out = []

    def add(r, fid, func, lo, hi, unit="A", note="", t=None, basis_lo="", basis_hi=""):
        ok = (np.isfinite(lo) and np.isfinite(hi) and lo <= hi) if hi is not None else True
        out.append({"relay": r["id"], "bay": r["bay"], "cls": r["cls"], "formula": fid, "function": func, "lo": lo,
                    "hi": hi if hi is not None else float("inf"), "unit": unit, "feasible": bool(ok), "note": note, "t_s": t,
                    "basis_lo": basis_lo, "basis_hi": basis_hi})

    # 各保护的下一级（用于Ⅱ段配合和远后备）
    nxt = {}
    for r in rel:
        if r["meas"][0] == "branch" and r["end"]:
            nxt[r["id"]] = [x for x in rel if x["meas"][0] == "branch" and x["bus"] == r["end"] and x["id"] != r["id"] and not x.get("lv_backup")]
    stage1 = {}
    order = sorted([r for r in rel if r["meas"][0] == "branch"], key=lambda r: -_depth(m, r))
    for ri_r in order:
        r = ri_r
        ri = ids.index(r["id"])
        if not active[ri] or r["bus"] not in bi:
            continue
        b0 = bi[r["bus"]]
        kA = 1000.0
        il = ilmax.get(r["id"], float("nan"))
        cls = r["cls"]
        if cls in ("35 kV 联络线路", "10 kV 馈线", "光伏集电线路", "储能集电线路", "母联分段"):
            e = bi.get(r["end"])
            if e is None:
                continue
            pre = {"35 kV 联络线路": "L35", "10 kV 馈线": "F", "光伏集电线路": "C", "储能集电线路": "C", "母联分段": "B"}[cls]
            i_ext_max = kA * max(_nanmax(Q[:, e, T3, ri, QI]), 0)
            i_end_min = kA * _nanmin(Q[L2, e, T2, ri, QI])
            i_head_min = kA * _nanmin(Q[L2, b0, T2, ri, QHEAD])
            rev = [k for k in range(len(buses)) if not fwd[ri, k]]
            i_rev_max = kA * _nanmax(Q[:, rev, :, ri, QI][:, :, [T3, T2, T2G]]) if rev else 0.0
            vres = _nanmax(Q[L2, e, T2, ri, QVPP])
            v2min = _nanmin(Q[L2, e, T2, ri, QV2])
            far = [bi[x["end"]] for x in nxt.get(r["id"], []) if x["end"] in bi]
            i_far_min = kA * min([_nanmin(Q[L2, k, T2, ri, QI]) for k in far], default=float("nan"))
            lo3 = P["k_rel_III"] * (kss if cls != "光伏集电线路" and cls != "储能集电线路" else 1.0) / P["k_re"] * il
            if pre in ("L35", "F", "C"):
                lo1 = P["k_rel_I"] * i_ext_max
                add(r, f"{pre}-{'2' if pre == 'L35' else '1'}", "过流Ⅰ段", lo1, i_head_min / P["k_sen_I"], t=0.0,
                    basis_lo=f"1.3×末端三相最大 {i_ext_max:.0f} A", basis_hi=f"出口两相最小 {i_head_min:.0f} A")
                stage1[r["id"]] = lo1
            if pre in ("L35", "F"):
                dn = [stage1[x["id"]] for x in nxt.get(r["id"], []) if x["id"] in stage1]
                lo2 = P["k_rel_II"] * max(dn) if dn else lo3
                add(r, f"{pre}-{'3' if pre == 'L35' else '2'}", "过流Ⅱ段", lo2, i_end_min / 1.3, t=P["dt_s"],
                    basis_lo=("1.1×下一级Ⅰ段" if dn else "无下一级，取Ⅲ段下限"), basis_hi=f"末端两相最小 {i_end_min:.0f} A / 1.3")
            f3 = {"L35": "L35-4", "F": "F-3", "C": "C-2", "B": "B-1"}[pre]
            note = "" if not np.isfinite(i_far_min) else f"远后备灵敏度（下限处）{i_far_min / lo3:.2f}"
            add(r, f3, "过流Ⅲ段" if pre != "B" else "充电/过流", lo3, i_end_min / P["k_sen_main"], note=note,
                basis_lo=f"I_L.max {il:.0f} A", basis_hi=f"末端两相最小 {i_end_min:.0f} A / 1.5")
            f4 = {"L35": "L35-5", "F": "F-4", "C": "C-3", "B": "B-2"}[pre]
            lo4 = P["k_rel_51v"] / P["k_re"] * il
            add(r, f4, "复压闭锁过流（电流元件）", lo4, i_end_min / P["k_sen_main"], basis_lo=f"I_L.max {il:.0f} A，不乘自启动系数",
                basis_hi=f"末端两相最小 {i_end_min:.0f} A / 1.5")
            add(r, f4, "复压闭锁过流（低电压元件）", 1.3 * vres, P["u_lv_block_pu"], unit="p.u.",
                basis_lo=f"末端两相故障保护处最高残压 {vres:.3f}", basis_hi="0.7 U_n",
                note=f"负序电压最小 {v2min:.3f} p.u.，负序元件{'可用' if v2min >= 1.3 * P['u2_block_pu'] else '灵敏度不足'}")
            if pre in ("L35", "C", "B"):
                need = np.isfinite(i_rev_max) and i_rev_max * 1.1 > min(lo3, lo4)
                out.append({"relay": r["id"], "bay": r["bay"], "cls": cls, "formula": {"L35": "L35-6", "C": "C-4", "B": "B-1"}[pre], "function": "方向元件",
                            "lo": i_rev_max, "hi": float("inf"), "unit": "A", "feasible": True, "t_s": None,
                            "note": "必须投入" if need else "可不投", "basis_lo": f"反向故障最大电流 {i_rev_max:.0f} A", "basis_hi": ""})
            if DV:
                vmax_end = _nanmax(Q[L2, e, :, ri, QVPP][:, [T3, T2, T2G]])
                nx_v = [_nanmax(Q[L2, bi[x["end"]], :, ri, QVPP][:, [T3, T2, T2G]]) for x in nxt.get(r["id"], []) if x["end"] in bi]
                sel = "" if not nx_v else f"；下一级末端故障时本处残压最高 {max(nx_v):.3f}，{'幅值上可区分' if max(nx_v) > 1.2 * vmax_end * 1.1 else '幅值上不可区分，只靠时间级差'}"
                add(r, "V-1", "低电压（电压型后备）", P["k_sen_27"] * vmax_end, P["u_min_operate_pu"] / P["k_rel_27"], unit="p.u.",
                    basis_lo=f"区末故障保护处最高残压 {vmax_end:.3f}", basis_hi="最低运行电压 0.85 / 1.15", note="无选择性幅值判据，按时间级差配合" + sel)
                add(r, "V-2", "负序过压（电压型后备）", P["u2_block_pu"], v2min / P["k_sen_47"], unit="p.u.",
                    basis_lo="0.06 U_n", basis_hi=f"区末两相故障负序电压最小 {v2min:.3f} / 1.5")
                if pre == "F":
                    ic = _line_ic(m, r, cfg)
                    i_int_min = kA * _nanmin(F[L2, e, T2, 0])
                    add(r, "F-7", "纵联电流差动", max(1.5 * ic, P["diff_pickup_ct_frac"] * r["ct"]), i_int_min / P["k_sen_87"], t=0.0,
                        basis_lo=f"电容电流 {ic:.1f} A；0.2×CT 一次 {r['ct']} A", basis_hi=f"区内两相最小 {i_int_min:.0f} A / 2")
            # 接地
            i0_rev = _nanmax(Q[L2, rev, T1, ri, QI0]) if rev else 0.0
            i0_end = _nanmin(Q[L2, e, T1, ri, QI0])
            if pre in ("L35", "C"):
                add(r, f"{'L35-7' if pre == 'L35' else 'C-5'}", "零序过流", P["k_rel_0"] * i0_rev, i0_end / P["k_sen_0"],
                    basis_lo=f"区外接地时流过本保护的 3I0 最大 {i0_rev:.1f} A", basis_hi=f"末端单相 3I0 最小 {i0_end:.1f} A")
            if pre == "F":
                add(r, "F-5", "零序过流", P["k_rel_0"] * i0_rev, i0_end / P["k_sen_0"],
                    basis_lo=f"区外接地 3I0 最大 {i0_rev:.1f} A", basis_hi=f"末端单相 3I0 最小 {i0_end:.1f} A")
                v0 = _nanmin(Q[L2, e, T1, ri, QV0])
                add(r, "F-6", "零序过压", P["u0_59n_pu"] * 3, v0 / 1.5, unit="p.u.(3U0/U_ph)", basis_lo="0.15 U_n（开口三角 100 V 的 15%）",
                    basis_hi=f"单相接地 3U0 最小 {v0:.2f}")
            if pre in ("L35", "C"):
                ic = _line_ic(m, r, cfg)
                i_int_min = kA * _nanmin(F[L2, e, T2, 0])
                i_n = r["ct"]
                add(r, "L35-1" if pre == "L35" else "C-6", "纵联电流差动", max(1.5 * ic, 0.2 * i_n), i_int_min / P["k_sen_87"],
                    basis_lo=f"电容电流 {ic:.1f} A；0.2×CT 一次 {i_n} A", basis_hi=f"区内两相最小 {i_int_min:.0f} A / 2")
        elif cls == "主变压器":
            e = bi.get(r["end"])
            if e is None:
                continue
            i_n = 1000 * r["sn"] / (math.sqrt(3) * r["kv"])
            ratio = 10.5 / r["kv"]
            i_lv_min = kA * _nanmin(Q[L2, e, T2, ri, QI])
            i_lv_max = kA * _nanmax(Q[:, e, T3, ri, QI])
            i_head_min = kA * _nanmin(Q[L2, b0, T2, ri, QHEAD])
            i_int_min = kA * _nanmin(F[L2, e, T2, 0]) * ratio
            add(r, "T-1", "纵差最小动作电流", 1.5 * (0.1 + 0.075 + 0.05) * i_n, i_int_min / P["k_sen_87"], basis_lo=f"I_n {i_n:.0f} A",
                basis_hi=f"低压侧两相最小（折算）{i_int_min:.0f} A / 2", t=0.0)
            add(r, "T-2", "差动速断", max(6 * i_n, P["k_rel_I"] * i_lv_max), i_head_min / 1.2, t=0.0,
                basis_lo=f"6·I_n 与 1.3×低压侧三相穿越 {i_lv_max:.0f} A 取大", basis_hi=f"高压侧出口两相最小 {i_head_min:.0f} A / 1.2")
            add(r, "T-3", "高压侧复压过流（电流元件）", P["k_rel_51v"] / P["k_re"] * i_n, i_lv_min / 1.3, basis_lo=f"I_n {i_n:.0f} A",
                basis_hi=f"低压母线两相流过高压侧最小 {i_lv_min:.0f} A / 1.3")
            vres = _nanmax(Q[L2, e, T2, ri, QVPP])
            add(r, "T-3", "高压侧复压过流（低电压元件，取高压侧 PT）", 1.3 * vres, P["u_lv_block_pu"], unit="p.u.",
                basis_lo=f"低压母线故障时高压侧最高残压 {vres:.3f}", basis_hi="0.7 U_n", note="无解时改取低压侧 PT")
            add(r, "T-4", "高压侧过流（不带复压）", P["k_rel_III"] * kss / P["k_re"] * il, i_lv_min / 1.3, basis_lo=f"I_L.max {il:.0f} A",
                basis_hi=f"{i_lv_min:.0f} A / 1.3")
            if DV:
                vmax_end = _nanmax(Q[L2, e, :, ri, QVPP][:, [T3, T2, T2G]])
                v2m = _nanmin(Q[L2, e, T2, ri, QV2])
                add(r, "V-1", "低电压（电压型后备）", P["k_sen_27"] * vmax_end, P["u_min_operate_pu"] / P["k_rel_27"], unit="p.u.",
                    basis_lo=f"低压母线故障时高压侧最高残压 {vmax_end:.3f}", basis_hi="最低运行电压 0.85 / 1.15", note="高压侧 PT 无解时改取低压侧 PT")
                add(r, "V-2", "负序过压（电压型后备）", P["u2_block_pu"], v2m / P["k_sen_47"], unit="p.u.",
                    basis_lo="0.06 U_n", basis_hi=f"低压母线两相故障负序电压最小 {v2m:.3f} / 1.5")
            add(r, "T-5", "过负荷（信号）", 1.05 / P["k_re"] * i_n, None, basis_lo=f"I_n {i_n:.0f} A", t=9.0)
        elif cls == "主变低压侧":
            i_n = 1000 * r["sn"] / (math.sqrt(3) * r["kv"])
            i_bus_min = kA * _nanmin(Q[L2, b0, T2, ri, QI])
            il_lv = il
            add(r, "T-6", "低压侧过流", P["k_rel_III"] * kss / P["k_re"] * il_lv, i_bus_min / P["k_sen_main"], basis_lo=f"I_L.max {il_lv:.0f} A",
                basis_hi=f"10 kV 母线两相流过本侧最小 {i_bus_min:.0f} A / 1.5")
            add(r, "T-7", "低压侧复压过流（电流元件）", P["k_rel_51v"] / P["k_re"] * i_n, i_bus_min / P["k_sen_main"], basis_lo=f"I_n {i_n:.0f} A",
                basis_hi=f"{i_bus_min:.0f} A / 1.5")
    # 电源进线
    for r in rel:
        ri = ids.index(r["id"])
        if not active[ri] or r["bus"] not in bi:
            continue
        b0 = bi[r["bus"]]
        cls = r["cls"]
        i_bus_min = 1000 * _nanmin(F[L2, b0, T2, 0])
        if cls == "并网进线":
            il = ilmax.get("IN1", float("nan"))
            lbs = [bi[b] for b in buses if b.startswith(("L", "F"))]
            i_far = 1000 * min(_nanmin(Q[L2, k, T2, ri, QI]) for k in lbs) if lbs else float("nan")
            add(r, "P-1", "过流Ⅲ段（外网侧供给）", P["k_rel_III"] * kss / P["k_re"] * il, i_far / P["k_sen_backup"], basis_lo=f"I_L.max {il:.0f} A",
                basis_hi=f"10 kV 侧两相故障外网供给最小 {i_far:.0f} A / 1.2")
            # 外网侧故障时微电网反送：取 PCC 母线故障时除外网以外的电流
            rev = 1000 * _nanmax(F[:, b0, T3, 0] - Q[:, b0, T3, ri, QI])
            out.append({"relay": r["id"], "bay": r["bay"], "cls": cls, "formula": "P-2", "function": "方向元件", "lo": rev, "hi": float("inf"), "unit": "A",
                        "feasible": True, "t_s": None, "note": "必须投入" if rev * 1.1 > P["k_rel_III"] * kss / P["k_re"] * il else "可不投",
                        "basis_lo": f"外网侧故障时微电网反送最大约 {rev:.0f} A", "basis_hi": ""})
            out.append({"relay": r["id"], "bay": r["bay"], "cls": cls, "formula": "P-3", "function": "频率电压解列", "lo": 49.2, "hi": 50.2, "unit": "Hz",
                        "feasible": True, "t_s": 0.2, "note": "取任务书 §2.2，不由短路计算得出", "basis_lo": "f<", "basis_hi": "f>"})
            v0 = _nanmin(F[L2, b0, T1, 1]) * 0 + _nanmin(Q[L2, b0, T1, ri, QV0])
            add(r, "P-4", "零序过压", P["u0_59n_pu"] * 3, v0 / 1.5, unit="p.u.(3U0/U_ph)", basis_lo="0.15 U_n", basis_hi=f"母线单相接地 3U0 最小 {v0:.2f}")
        elif cls == "电容器组":
            add(r, "VC-1", "限时速断", 4 * r["in_a"], i_bus_min / 2, basis_lo=f"4·I_n，I_n {r['in_a']:.0f} A", basis_hi=f"端部两相最小 {i_bus_min:.0f} A / 2", t=0.2)
            add(r, "VC-2", "过流", 1.5 * r["in_a"], i_bus_min / 2, basis_lo="1.5·I_n", basis_hi="", t=0.5)
            out.append(_fixed(r, "VC-3", "过电压", 1.1, "p.u.", 60.0, "1.1 U_n；串抗时按电抗率修正"))
            out.append(_fixed(r, "VC-4", "低电压", 0.5, "p.u.", 0.5 + 2 * P["dt_s"], "0.5 U_n；延时躲备自投"))
        elif cls == "SVG":
            add(r, "SVG-1", "速断", 6 * r["in_a"], i_bus_min / 2, basis_lo=f"6·I_n，I_n {r['in_a']:.0f} A", basis_hi=f"端部两相最小 {i_bus_min:.0f} A / 2", t=0.0)
            add(r, "SVG-2", "过流", P["k_rel_51v"] / P["k_re"] * r["in_a"], i_bus_min / 1.5, basis_lo="1.2/0.95·I_n", basis_hi=f"{i_bus_min:.0f} A / 1.5", t=0.5)
        elif cls == "接地变兼站用变":
            sn_gs = 0.2 if r["ground"] == "ngr" else 0.2  # 站用变 200 kVA（一次方案）
            i_n = 1000 * sn_gs / (math.sqrt(3) * r["kv"])
            add(r, "GS-1", "速断", 7 * i_n * 5, i_bus_min / 2, basis_lo=f"7×接地变额定（按 5 倍站用容量估）{5 * i_n:.1f} A", basis_hi=f"端部两相最小 {i_bus_min:.0f} A / 2", t=0.0)
            add(r, "GS-2", "过流", P["k_rel_51v"] / P["k_re"] * i_n * 5, i_bus_min / 1.5, basis_lo="1.2/0.95·I_n", basis_hi=f"{i_bus_min:.0f} A / 1.5", t=1.5)
            if r["ground"] == "ngr":
                dn = [x["lo"] for x in out if x["function"] == "零序过流" and x["feasible"]]
                i0min = _nanmin(F[L2, b0, T1, 1])
                add(r, "GS-3", "中性点零序过流", 1.1 * max(dn) if dn else float("nan"), i0min / 2, basis_lo="1.1×下级零序过流下限的最大值",
                    basis_hi=f"母线单相 3I0 最小 {i0min:.0f} A / 2", t=2.0)
            else:
                v0 = _nanmin(Q[L2, b0, T1, ri, QV0])
                add(r, "GS-4", "零序过压（接地告警）", P["u0_59n_pu"] * 3, v0 / 1.5, unit="p.u.(3U0/U_ph)", basis_lo="0.15 U_n", basis_hi=f"3U0 最小 {v0:.2f}", t=5.0)
        elif cls == "柴油发电机":
            add(r, "DG-1", "纵差", 0.3 * r["in_a"], i_bus_min / 2, basis_lo="0.3·I_n", basis_hi=f"机端两相最小 {i_bus_min:.0f} A / 2", t=0.0)
            i_g = 1000 * _nanmin(Q[L2, b0, T2, ri, QI])
            add(r, "DG-2", "复压过流（电流元件）", P["k_rel_51v"] / P["k_re"] * r["in_a"], i_g / 1.3, basis_lo="1.2/0.95·I_n", basis_hi=f"母线两相发电机供给最小 {i_g:.0f} A / 1.3")
            out.append(_fixed(r, "DG-3", "定子接地（零序过压）", 0.45, "p.u.(3U0/U_ph)", 1.0, "0.15 U_n"))
    if DV:
        # 母线差动：每段开关柜母线一套
        for b in buses:
            if b[0] not in "SHLF":
                continue
            k = bi[b]
            cts = [r["ct"] for r, on in zip(rel, active) if on and (r["bus"] == b or r.get("end") == b) and r["meas"][0] != "bus"]
            if not cts:
                continue
            imin = 1000 * _nanmin(F[L2, k, T2, 0])
            rb = {"id": f"BUS_{b}", "bay": f"{b} 母线", "cls": "母线"}
            add(rb, "BUS-1", "母线差动", P["diff_pickup_ct_frac"] * max(cts), imin / P["k_sen_87"], t=0.0,
                basis_lo=f"0.2×母线上最大 CT 一次 {max(cts)} A", basis_hi=f"母线两相最小 {imin:.0f} A / 2", note="CT 断线靠闭锁，不靠抬高定值")
        drop = ("过流Ⅰ段", "过流Ⅱ段", "过流Ⅲ段", "充电/过流", "复压闭锁过流（电流元件）", "复压闭锁过流（低电压元件）", "方向元件", "差动速断",
                "高压侧复压过流（电流元件）", "高压侧复压过流（低电压元件，取高压侧 PT）", "高压侧过流（不带复压）", "低压侧过流", "低压侧复压过流（电流元件）")
        out = [w for w in out if not (w["function"] in drop and w["cls"] in ("35 kV 联络线路", "10 kV 馈线", "光伏集电线路", "储能集电线路", "母联分段", "主变压器", "主变低压侧"))]
    return out


def _fixed(r, fid, func, v, unit, t, note):
    return {"relay": r["id"], "bay": r["bay"], "cls": r["cls"], "formula": fid, "function": func, "lo": v, "hi": v, "unit": unit, "feasible": True,
            "t_s": t, "note": note, "basis_lo": "", "basis_hi": ""}


def _depth(m, r):
    """离电源的层级，越大越靠近负荷。"""
    return {"X": 6, "F": 5, "L": 4, "H": 3, "S": 2}.get((r["end"] or r["bus"])[0], 2)


def _line_ic(m, r, cfg):
    b = m.branch(r["meas"][1]) if r["meas"][1] in [x["id"] for x in m.branches] else None
    if b is None:
        return 0.0
    return SC.W * b["c_nf"] * 1e-9 * (m.buses[b["f"]] * 1000 / math.sqrt(3))


def group_modes(win_by_mode: dict) -> tuple[dict, list]:
    """定值区归并。只对“在该方式下单独有解”的功能要求同区内窗口相交；区间族两两相交即有公共交集。"""
    modes = list(win_by_mode)
    key = lambda w: (w["relay"], w["formula"], w["function"])
    W = {mo: {key(w): w for w in ws if w["function"] != "方向元件" and np.isfinite(w["lo"])} for mo, ws in win_by_mode.items()}
    g = nx.Graph()
    g.add_nodes_from(modes)
    conflicts = []

    def clash(x, y):
        # 无解的窗口只保留“不误动”下限（上限视为无穷）：它不能把别的方式的有效定值挤掉，但定值仍不得低于它的下限
        if not x["feasible"] and not y["feasible"]:
            return False
        hx = x["hi"] if x["feasible"] else float("inf")
        hy = y["hi"] if y["feasible"] else float("inf")
        return max(x["lo"], y["lo"]) > min(hx, hy) * (1 + 1e-9)

    for i, a in enumerate(modes):
        for b in modes[i + 1:]:
            bad = [k for k in W[a].keys() & W[b].keys() if clash(W[a][k], W[b][k])]
            if bad:
                g.add_edge(a, b)
                conflicts.append((a, b, len(bad), bad[0]))
    best = None
    for strat in ("largest_first", "saturation_largest_first", "smallest_last", "DSATUR"):
        col = nx.coloring.greedy_color(g, strategy=strat)
        if best is None or max(col.values(), default=0) < max(best.values(), default=0):
            best = col
    # 区号按首个方式出现顺序重排
    remap, out = {}, {}
    for mo in modes:
        out[mo] = remap.setdefault(best[mo], len(remap) + 1)
    return out, conflicts


def settings_for_groups(win_by_mode: dict, groups: dict, cfg: dict) -> list:
    """按定值区求各功能的公共窗口和推荐值。推荐值取下限并向上取整到三位有效数字。"""
    key = lambda w: (w["relay"], w["formula"], w["function"])
    rows = []
    for gid in sorted(set(groups.values())):
        ms = [mo for mo, g_ in groups.items() if g_ == gid]
        keys = []
        for mo in ms:
            for w in win_by_mode[mo]:
                if key(w) not in keys:
                    keys.append(key(w))
        for k in keys:
            ws = [(mo, w) for mo in ms for w in win_by_mode[mo] if key(w) == k]
            w0 = ws[0][1]
            feas_modes = [mo for mo, w in ws if w["feasible"]]
            infeas = [mo for mo, w in ws if not w["feasible"]]
            lo = max(w["lo"] for _, w in ws if np.isfinite(w["lo"])) if any(np.isfinite(w["lo"]) for _, w in ws) else float("nan")
            hi = min([w["hi"] for _, w in ws if w["feasible"]], default=min(w["hi"] for _, w in ws))
            if w0["function"] == "方向元件":
                need = any(w["note"] == "必须投入" for _, w in ws)
                rows.append({"zone": gid, **{x: w0[x] for x in ("relay", "bay", "cls", "formula", "function", "unit")}, "lo": lo, "hi": "", "recommended": "投入" if need else "退出",
                             "margin": "", "status": "必须投入" if need else "可不投", "t_s": "", "modes": "、".join(ms), "infeasible_modes": "",
                             "basis_lo": max((w["basis_lo"] for _, w in ws), key=len), "basis_hi": "", "note": ""})
                continue
            fit = bool(np.isfinite(lo) and lo <= hi and feas_modes)
            ok = fit and not infeas
            rec = _round_up(lo) if fit else float("nan")
            status = "有解" if ok else ("部分方式无解" if fit else "无解")
            worst = max(ws, key=lambda x: x[1]["lo"] if np.isfinite(x[1]["lo"]) else -1)[1]
            tight = min(ws, key=lambda x: x[1]["hi"])[1]
            rows.append({"zone": gid, **{x: w0[x] for x in ("relay", "bay", "cls", "formula", "function", "unit")},
                         "lo": _r(lo), "hi": _r(hi), "recommended": _r(rec), "margin": _r(hi / lo) if fit and lo > 0 and np.isfinite(hi) else "",
                         "status": status, "t_s": "" if w0["t_s"] is None else w0["t_s"], "modes": "、".join(ms), "infeasible_modes": "、".join(infeas),
                         "basis_lo": worst["basis_lo"], "basis_hi": tight["basis_hi"], "note": (("无解方式下灵敏度不足，该方式须由替代原理承担；" if fit and infeas else "") + "；".join(sorted({w["note"] for _, w in ws if w["note"]})[:2]))[:160]})
    return rows


def _round_up(x):
    if not np.isfinite(x) or x <= 0:
        return x
    p = 10 ** (math.floor(math.log10(x)) - 2)
    return math.ceil(x / p - 1e-9) * p


def _r(x):
    if isinstance(x, str):
        return x
    if not np.isfinite(x):
        return "" if np.isnan(x) else "∞"
    return float(f"{x:.4g}")


def time_grading(m: M.Model, rows: list, cfg: dict):
    """定时限段按离负荷的层级配时间级差；返回各保护后备段动作时间。"""
    dt = cfg["protection"]["dt_s"]
    lvl = {"10 kV 馈线": None, "母联分段": None}
    t = {}
    for r in SC.relay_points(m):
        cls = r["cls"]
        if cls == "10 kV 馈线":
            t[r["id"]] = dt * (1 if r["id"].startswith("FX") else 2)
        elif cls == "母联分段":
            t[r["id"]] = dt * (3 if r["kv"] < 11 else 6)
        elif cls == "主变低压侧":
            t[r["id"]] = dt * 4
        elif cls == "主变压器":
            t[r["id"]] = dt * 5
        elif cls == "35 kV 联络线路":
            t[r["id"]] = dt * 6
        elif cls in ("光伏集电线路", "储能集电线路"):
            t[r["id"]] = dt * (2 if cfg.get("trafo") else 4)
        elif cls == "并网进线":
            t[r["id"]] = dt * (7 if cfg.get("trafo") else 5)
    for row in rows:
        if row["t_s"] == "" and row["function"] in ("过流Ⅲ段", "充电/过流", "复压闭锁过流（电流元件）", "高压侧复压过流（电流元件）", "高压侧过流（不带复压）",
                                                   "低压侧过流", "低压侧复压过流（电流元件）", "过流Ⅲ段（外网侧供给）", "零序过流",
                                                   "低电压（电压型后备）", "负序过压（电压型后备）"):
            row["t_s"] = round(t.get(row["relay"], dt), 2)
    return t


def principle_table(rows: list, m: M.Model) -> list:
    """保护配置对照表：每个间隔的主保护、后备保护及各原理的有解情况。"""
    out = []
    by = {}
    for r in rows:
        by.setdefault((r["zone"], r["relay"]), []).append(r)
    for (zone, rid), rs in by.items():
        st = {r["function"]: r["status"] for r in rs}
        cls = rs[0]["cls"]

        def has(*names):
            return any(st.get(n) == "有解" for n in names)

        def part(*names):
            return any(st.get(n) == "部分方式无解" and r_["recommended"] != "" for r_ in rs for n in names if r_["function"] == n)

        def lab(text, *names):
            return text if has(*names) else (text + "（部分方式灵敏度不足）" if part(*names) else None)
        N_OC = ("过流Ⅲ段", "充电/过流", "高压侧过流（不带复压）", "低压侧过流", "过流Ⅲ段（外网侧供给）")
        N_OCV = ("复压闭锁过流（电流元件）", "高压侧复压过流（电流元件）", "低压侧复压过流（电流元件）")
        N_87 = ("纵联电流差动", "纵差最小动作电流")
        oc = has(*N_OC)
        ocv = has(*N_OCV) and (st.get("复压闭锁过流（低电压元件）", "有解") == "有解" or cls in ("主变低压侧", "主变压器"))
        d87 = has(*N_87)
        dirn = st.get("方向元件", "")
        e0 = has("零序过流", "中性点零序过流")
        v0 = has("零序过压", "零序过压（接地告警）")
        dv = any(f in st for f in ("低电压（电压型后备）", "母线差动")) or (m.cfg["protection"].get("philosophy") == "diff_voltage" and cls in ("主变低压侧",))
        if dv:
            N_V = ("低电压（电压型后备）", "负序过压（电压型后备）")
            if cls == "母线":
                main = lab("母线差动", "母线差动") or "母线差动无解"
            elif cls in ("母联分段", "主变低压侧"):
                main = "—（在母线差动、主变差动范围内）"
            else:
                main = lab("纵联差动", *N_87) or "差动无解"
            v27 = st.get("低电压（电压型后备）")
            v47 = st.get("负序过压（电压型后备）")
            parts = [n for n, v in (("低电压", v27), ("负序过压", v47)) if v == "有解"]
            backup = (" + ".join(parts) if parts else ("电压型后备无解" if v27 or v47 else "—")) + ("（按时间级差）" if parts else "")
            gnd = "零序过流" if has("零序过流", "中性点零序过流") else ("零序过压（不具选择性）" if has("零序过压", "零序过压（接地告警）") else "—")
            out.append({"zone": zone, "relay": rid, "bay": rs[0]["bay"], "cls": cls, "main": main, "backup": backup, "ground": gnd,
                        "overcurrent": "不配置", "ocv_51V": "不配置", "dir_67": "",
                        "diff_87": "有解" if has(*N_87, "母线差动") else ("部分方式无解" if part(*N_87, "母线差动") else ("无解" if any("差动" in f for f in st) else "未配置")),
                        "modes": rs[0]["modes"]})
            continue
        if cls in ("35 kV 联络线路", "主变压器"):
            main = lab("纵联差动", *N_87) or "差动无解"
        elif cls in ("光伏集电线路", "储能集电线路"):
            main = "过流Ⅰ段" if has("过流Ⅰ段") else (lab("纵联差动（过流Ⅰ段无解）", *N_87) or "无可用主保护")
        elif cls == "10 kV 馈线":
            main = "过流Ⅰ段/Ⅱ段" if has("过流Ⅰ段") or has("过流Ⅱ段") else "过流速断无解，需差动或电压型"
        else:
            main = "—"
        backup = "过流Ⅲ段" if oc else ("复压闭锁过流" if ocv else (lab("过流Ⅲ段", *N_OC) or lab("复压闭锁过流", *N_OCV) or "过流类后备无解，需电压型或差动后备"))
        if dirn == "必须投入":
            backup += " + 方向"
        gnd = "零序过流" if e0 else ("零序过压（不具选择性）" if v0 else "—")
        out.append({"zone": zone, "relay": rid, "bay": rs[0]["bay"], "cls": cls, "main": main, "backup": backup, "ground": gnd,
                    "overcurrent": "有解" if oc else "无解", "ocv_51V": "有解" if ocv else "无解", "dir_67": dirn,
                    "diff_87": "有解" if d87 else ("无解" if any("差动" in f for f in st) else "未配置"), "modes": rs[0]["modes"]})
    return out
