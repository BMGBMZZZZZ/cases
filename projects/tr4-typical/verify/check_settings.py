"""验算 4：I_L.max 手算抽查 + 手算一组定值（S1，1 号二级馈线 FX1 与 1 号主变 T1）。

需先运行 run.py 生成 results/S1。
  电流抽查：取入选断面里正常并网方式 FX1 电流最大的一个，用该断面 X1 的负荷和电压手算 I = S/(√3·U)，
            与潮流结果比较（差值来自电缆充电电流）；并确认全年 I_L.max 不小于它。
  F-3 过流Ⅲ段下限 = K_rel·K_ss/K_re·I_L.max = 1.2×1.5/0.95×I_L.max
  F-4 复压过流下限 = K_rel/K_re·I_L.max = 1.2/0.95×I_L.max
  T-1 纵差最小动作电流下限 = 1.5×(0.1+0.075+0.05)·I_n，I_n = S_n/(√3·U_n)
  T-5 过负荷 = 1.05/0.95·I_n
另检查：所有给出推荐值的定值都落在 [下限, 上限] 内。
"""
import csv
import json
import math
import sys
from pathlib import Path

R = Path(__file__).resolve().parents[1] / "results" / "S1"
rd = lambda n: list(csv.DictReader(open(R / n, encoding="utf-8-sig")))
ok = True


def cmp(name, hand, code, tol=5e-3):
    global ok
    d = abs(code / hand - 1)
    ok &= d < tol
    print(f"{name}: 手算 {hand:.1f}，程序 {code:.1f}，偏差 {100 * d:.2f}%")


secs = [s for s in json.load(open(R / "05_sections.json", encoding="utf-8"))["sections"] if s["mode"] == "G01"]
s = max(secs, key=lambda x: x["expect"]["i_a"]["FX1"])
p, q, u = s["loads_mw"]["LD_X1"], s["loads_mvar"]["LD_X1"], s["expect"]["vm_pu"]["X1"]
i_hand = 1000 * math.hypot(p, q) / (math.sqrt(3) * 10.5 * u)
print(f"断面 {s['id']}（{s['scenario']} 第 {s['hour']} h）：X1 负荷 {p:.3f} MW + j{q:.3f} Mvar，电压 {u:.4f} p.u.")
cmp("FX1 该断面电流 (A)", i_hand, s["expect"]["i_a"]["FX1"], tol=1e-2)
il = next(float(r["i_lmax_a"]) for r in rd("03_ilmax.csv") if r["mode"] == "G01" and r["branch"] == "FX1")
print(f"G01 全年 FX1 的 I_L.max = {il:.1f} A（不小于上面抽查断面的电流）")
ok &= il >= s["expect"]["i_a"]["FX1"] - 0.1
st = rd("07_settings.csv")
zone = next(r["zone"] for r in rd("07_zones.csv") if r["mode"] == "G01")
get = lambda relay, func: next(r for r in st if r["zone"] == zone and r["relay"] == relay and r["function"] == func)
iln1 = max(float(r["i_lmax_incl_n1_a"]) for r in rd("03_ilmax.csv") if r["branch"] == "FX1" and r["mode"] in get("FX1", "过流Ⅲ段")["modes"].split("、"))
print(f"定值区 {zone} 内 FX1 的 I_L.max（含 N-1，区内各方式取大）= {iln1:.1f} A")
cmp("F-3 过流Ⅲ段下限 (A)", 1.2 * 1.5 / 0.95 * iln1, float(get("FX1", "过流Ⅲ段")["lo"]))
cmp("F-4 复压过流下限 (A)", 1.2 / 0.95 * iln1, float(get("FX1", "复压闭锁过流（电流元件）")["lo"]))
i_n = 25000 / (math.sqrt(3) * 35)
cmp("T-1 纵差最小动作电流下限 (A)", 1.5 * (0.1 + 0.075 + 0.05) * i_n, float(get("T1H", "纵差最小动作电流")["lo"]))
cmp("T-5 过负荷 (A)", 1.05 / 0.95 * i_n, float(get("T1H", "过负荷（信号）")["lo"]))
bad = [r for r in st if r["recommended"] not in ("", "投入", "退出") and r["hi"] not in ("", "∞")
       and not (float(r["lo"]) <= float(r["recommended"]) * (1 + 1e-9) and float(r["recommended"]) <= float(r["hi"]) * 1.01)]
print(f"推荐值落在区间外的定值：{len(bad)} 项")
ok &= not bad
print("结果:", "通过" if ok else "未通过")
sys.exit(0 if ok else 1)
