"""验算 2：方式枚举结果与手工列出的方式逐一比对（S1），并核对 S7、S8 的数量。

S1 手工推导（每个 regime 相同）：
  主回路只有 4 种合法组合——
    A 全部投入、35 kV 母联合、10 kV 母联分（合上则成环）
    B 全部投入、35 kV 母联分、10 kV 母联合（两段经 10 kV 连通，仍是辐射）
    C 2 号线路和 2 号主变退出、两个母联都合；D 1 号侧退出，同理
    （线路与主变只退一个会留下空充元件；一侧退出而 35 kV 母联分开会使该段电源成孤岛）
  接地点：35 kV 连成一片时两个小电阻二选一，分成两片时各投一个；10 kV 同理。
    A: 2×1  B: 1×2  C: 2×2  D: 2×2  合计 12；并网、孤网各 12，共 24。
S7：无主变，10 kV 母联必须合（否则两段各自成岛），消弧线圈二选一 → 每个 regime 2 个，共 4。S8 纯离网 → 2。
"""
import itertools
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mgflow import model as M, modes as MD

KEYS = ("BC35", "TL1", "TL2", "T1", "T2", "BC10", "GS35_1", "GS35_2", "GS10_1", "GS10_2")
ONE = [(1, 0), (0, 1)]
hand = set()
for main, g35, g10 in (((1, 1, 1, 1, 1, 0), ONE, [(1, 1)]), ((0, 1, 1, 1, 1, 1), [(1, 1)], ONE),
                       ((1, 1, 0, 1, 0, 1), ONE, ONE), ((1, 0, 1, 0, 1, 1), ONE, ONE)):
    for a, b in itertools.product(g35, g10):
        for pcc in (0, 1):
            hand.add((pcc,) + main + a + b)

ok = True
m = M.build(M.load_scheme("S1"))
legal, stats = MD.enumerate_modes(m)
code = {tuple(x["switches"][k] for k in ("PCC",) + KEYS) for x in legal}
print(f"S1: 开关 {len(m.switches)} 台，组合 {stats['total']}，程序合法 {len(code)}，手工 {len(hand)}，差集 {len(code ^ hand)}")
ok &= code == hand
for sid, n in (("S7", 4), ("S8", 2)):
    legal, stats = MD.enumerate_modes(M.build(M.load_scheme(sid)))
    print(f"{sid}: 程序合法 {len(legal)}，手工 {n}")
    ok &= len(legal) == n
print("结果:", "通过" if ok else "未通过")
sys.exit(0 if ok else 1)
