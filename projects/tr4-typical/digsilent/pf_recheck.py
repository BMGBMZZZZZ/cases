"""DIgSILENT PowerFactory 独立复算脚本（步骤 5 的断面复算、步骤 6 的第一层短路复算）。

状态：本脚本未在 PowerFactory 中运行过（开发环境没有 PowerFactory）。对象类名和属性名按
      PowerFactory 2022 及以后版本的 Python 接口书写，首次使用时请逐段核对，尤其是标 [核对] 的行。
用法：在 PowerFactory 中新建并激活一个空工程，在 Python 脚本对象里把 RESULTS 指到
      results/<方案> 目录后执行。脚本建网、逐断面跑潮流、跑 IEC 60909 最大三相短路，
      并把与 pandapower 结果的偏差写到 results/<方案>/digsilent_compare.csv。
合格判据（建议）：母线电压偏差 ≤ 0.002 p.u.，支路电流偏差 ≤ 1%，三相短路电流偏差 ≤ 2%。
已知差异来源：
  1. 孤网断面用站端母线上的理想电压源代替构网储能群，储能有功按“注入 + 平衡量”还原；
  2. 第一层短路中变流器按 k·I_n 电流源，PowerFactory 的静态发电机须选“全功率变流器”模型并填同一倍数；
  3. 电容器在 pandapower 中是并联电纳（无功随电压平方变化），PowerFactory 的 ElmShnt 相同。
"""
import csv
import json
import math
import os

RESULTS = r"C:\tr4-typical\results\S1"   # 改成实际路径
K_CONV = 1.5                               # 第一层最大值用的限流倍数（base.json 区间上限）

import powerfactory as pf  # noqa: E402

app = pf.GetApplication()
app.ClearOutputWindow()
prj = app.GetActiveProject()
netdat = app.GetProjectFolder("netdat")
lib = app.GetProjectFolder("equip")
data = json.load(open(os.path.join(RESULTS, "05_sections.json"), encoding="utf-8"))
N = data["network"]
grid = netdat.CreateObject("ElmNet", "TR4_" + data["scheme"])


def cubicle(term, name):
    cub = term.CreateObject("StaCubic", name)
    return cub


term = {}
for b, kv in N["buses"].items():
    t = grid.CreateObject("ElmTerm", b)
    t.uknom = kv
    t.iUsage = 0
    term[b] = t

lines, trafos, ties, loads, gens, shunts = {}, {}, {}, {}, {}, {}
sq = N["sequence"]
for br in N["branches"]:
    if br["kind"] == "line":
        ty = lib.CreateObject("TypLne", "TL_" + br["id"])
        ln = max(br["len"], 1e-3)
        ty.uline = N["buses"][br["f"]]
        ty.sline = br["rated_a"] / 1000.0
        ty.rline, ty.xline = br["r"] / ln, br["x"] / ln
        ty.cline = br["c_nf"] / ln / 1000.0                       # μF/km
        ty.rline0 = ty.rline * sq["line_r0_over_r1"]["value"]
        ty.xline0 = ty.xline * sq["line_x0_over_x1"]["value"]
        ty.cline0 = ty.cline * sq["line_c0_over_c1"]["value"]
        e = grid.CreateObject("ElmLne", br["id"])
        e.typ_id, e.dline = ty, ln
        e.bus1, e.bus2 = cubicle(term[br["f"]], "c_" + br["id"]), cubicle(term[br["t"]], "c_" + br["id"])
        lines[br["id"]] = e
    else:
        tc = N["transformer"]
        ty = lib.CreateObject("TypTr2", "TT_" + br["id"])
        ty.strn, ty.utrn_h, ty.utrn_l = br["sn"], br["vn_hv"], br["vn_lv"]
        ty.uktr, ty.uktrr = br["vk"], br["vkr"]
        ty.tr2cn_h, ty.tr2cn_l, ty.nt2ag = "YN", "D", 11
        ty.tap_side, ty.dutap = 0, tc["tap_step_percent"]
        ty.nntap0, ty.ntpmn, ty.ntpmx = 0, tc["tap_min"], tc["tap_max"]
        e = grid.CreateObject("ElmTr2", br["id"])
        e.typ_id = ty
        e.bushv, e.buslv = cubicle(term[br["f"]], "c_" + br["id"]), cubicle(term[br["t"]], "c_" + br["id"])
        trafos[br["id"]] = e
for tid, a, b in N["ties"]:
    e = grid.CreateObject("ElmCoup", tid)
    e.bus1, e.bus2 = cubicle(term[a], "c_" + tid), cubicle(term[b], "c_" + tid)
    ties[tid] = e
for ld in N["loads"]:
    e = grid.CreateObject("ElmLod", ld["id"])
    e.bus1 = cubicle(term[ld["bus"]], "c_" + ld["id"])
    loads[ld["id"]] = e
for s in N["sources"]:
    e = grid.CreateObject("ElmGenstat", s["id"])
    e.bus1 = cubicle(term[s["bus"]], "c_" + s["id"])
    e.sgn = s["sn"]
    e.iSimModel = 1          # [核对] 短路模型：全功率变流器
    e.Kfactor = K_CONV       # [核对] 属性名随版本不同
    gens[s["id"]] = e
for c in N["caps"]:
    e = grid.CreateObject("ElmShnt", c["id"])
    e.bus1 = cubicle(term[c["bus"]], "c_" + c["id"])
    e.shtype, e.ushnm = 2, N["buses"][c["bus"]]
    e.qcapn, e.ncapx, e.ncapa = c["step_mvar"], c["steps"], 0
    shunts[c["id"]] = e
xnet = grid.CreateObject("ElmXnet", "REF")
xnet.bus1 = cubicle(term[N["slack_bus"]], "c_REF")
xnet.bustp = "SL"
xnet.snss, xnet.snssmin = N["grid"]["sk_max_mva"], N["grid"]["sk_min_mva"]
xnet.rntxn = xnet.rntxnmin = N["grid"]["rx"]

ldf = app.GetFromStudyCase("ComLdf")
ldf.iopt_net = 0             # 交流平衡潮流
ldf.iopt_at = 0              # 分接不自动调，按断面给定
ldf.iopt_asht = 0
rows = []
for sec in data["sections"]:
    sw = sec["switches"]
    for bid, e in list(lines.items()) + list(trafos.items()):
        e.outserv = 0 if sw.get(bid, 1) else 1
    for tid, e in ties.items():
        e.on_off = 1 if sw.get(tid, 1) else 0
    for k, e in loads.items():
        e.plini, e.qlini = sec["loads_mw"][k], sec["loads_mvar"][k]
    for k, e in gens.items():
        e.pgini, e.qgini = sec["sources_mw"].get(k, 0.0), 0.0
    for k, e in trafos.items():
        e.nntap = sec["tap"].get(k, 0)
    for k, e in shunts.items():
        e.ncapa = sec["cap_steps"].get(k, 0)
    xnet.usetp = sec["vref_pu"]
    err = ldf.Execute()
    for b, v in sec["expect"]["vm_pu"].items():
        u = term[b].GetAttribute("m:u") if not err and term[b].HasResults() else float("nan")
        rows.append({"section": sec["id"], "quantity": "u_pu", "object": b, "pandapower": v, "powerfactory": u, "diff": u - v})
    for k, i_a in sec["expect"]["i_a"].items():
        e = lines.get(k) or trafos.get(k)
        if e is None or e.outserv or err:
            continue
        i = e.GetAttribute("m:I:bus1" if k in lines else "m:I:bushv") * 1000.0
        rows.append({"section": sec["id"], "quantity": "i_a", "object": k, "pandapower": i_a, "powerfactory": i,
                     "diff": (i / i_a - 1) if i_a > 1 else ""})

# 第一层短路：取第一个并网断面的开关状态
ref = next((s for s in data["sections"] if s["regime"] == "grid"), None)
if ref is not None:
    for bid, e in list(lines.items()) + list(trafos.items()):
        e.outserv = 0 if ref["switches"].get(bid, 1) else 1
    for tid, e in ties.items():
        e.on_off = 1 if ref["switches"].get(tid, 1) else 0
    shc = app.GetFromStudyCase("ComShc")
    shc.iopt_mde = 1         # [核对] IEC 60909
    shc.iopt_shc = "3psc"
    shc.iopt_cur = 0         # 最大短路电流
    shc.iopt_allbus = 2      # 全部母线
    shc.Execute()
    exp = {}
    with open(os.path.join(RESULTS, "06_fault_levels.csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["mode"] == ref["mode"]:
                exp[r["bus"]] = float(r["3ph_L1_max_ka"])
    for b, v in exp.items():
        ik = term[b].GetAttribute("m:Ikss")
        rows.append({"section": "SC-" + ref["mode"], "quantity": "ikss_ka", "object": b, "pandapower": v, "powerfactory": ik, "diff": ik / v - 1})
    app.PrintInfo("注意：06_fault_levels.csv 的第一层最大值含电动机反馈；本脚本未建电动机，10 kV 母线预计偏低，可据此分离电动机贡献。")

with open(os.path.join(RESULTS, "digsilent_compare.csv"), "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=["section", "quantity", "object", "pandapower", "powerfactory", "diff"])
    w.writeheader()
    w.writerows(rows)
app.PrintInfo("复算完成，共 %d 行" % len(rows))
