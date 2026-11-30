"""PV-storage microgrid up to 35 kV: unbalanced short circuits through vector groups and neutral earthing, and
breaker and thermal duties (Ib, Idc, Ith) per GB/T 15544.1-2023 / IEC 60909-0:2016.

Sequence networks are built in ohms referred to the fault location with rated transformer ratios; Z(2) = Z(1).
Standard library only. --pandapower cross-checks k3/k2, ip and Ith with pandapower 3.5.6; --opendss solves every
fault in the phase domain with DSS-Extensions (dss-python 0.15.7), including the Dyn11 current transfer.
--results compares the quantities another engine provides (a subset is allowed) within external_tolerance.

Usage: python verify.py [--results other-engine.json] [--pandapower] [--opendss]
"""
import argparse
import cmath
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
SQRT3 = math.sqrt(3)
A = cmath.rect(1, 2 * math.pi / 3)
F_C = 20.0  # equivalent frequency of kappa method C for 50 Hz
# IEC 60909-0:2016 decay factors: mu = a + b exp(-c I''kG/IrG); q = a + b ln(m), m in MW per pole pair.
MU = {0.02: (0.84, 0.26, 0.26), 0.05: (0.71, 0.51, 0.30), 0.10: (0.62, 0.72, 0.32), 0.25: (0.56, 0.94, 0.38)}
Q = {0.02: (1.03, 0.12), 0.05: (0.79, 0.12), 0.10: (0.57, 0.12), 0.25: (0.26, 0.10)}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pair(z):
    return [z.real, z.imag]


def vector_group(code):
    hv, lv, clock = re.fullmatch(r"(YN|Y|D)(yn|y|d)(\d+)", code).groups()
    return hv, lv, int(clock)


def mu_factor(ratio, t_min):
    a, b, c = MU[t_min]
    return 1.0 if ratio <= 2 else min(1.0, a + b * math.exp(-c * ratio))


def q_factor(m_mw_per_pole_pair, t_min):
    a, b = Q[t_min]
    return min(1.0, a + b * math.log(m_mw_per_pole_pair))


class Model:
    """Elements of one case; ohmic impedances are defined at the rated-ratio voltage level of their own bus."""

    def __init__(self, case, which):
        self.case, self.which = case, which
        self.buses = list(case["nominal_kv"])
        spec, un = case["cases"][which], case["nominal_kv"]
        self.level = {}
        for t in case["transformers"].values():
            for side in ("hv", "lv"):
                if self.level.setdefault(t[side], t[f"u_{side}_kv"]) != t[f"u_{side}_kv"]:
                    raise ValueError(f"inconsistent rated voltages at {t[side]}")
        els = []  # (name, kind, buses, z1, z0, level_kv)
        grid = case["grid"]
        zq = self.c(grid["bus"]) * un[grid["bus"]] ** 2 / grid["s_sc_mva"][spec["grid"]]
        xq = zq / math.sqrt(1 + grid["r_over_x"] ** 2)
        els.append(("grid", "shunt", (grid["bus"],), complex(grid["r_over_x"] * xq, xq), None, self.level[grid["bus"]]))
        e = case["earthing_transformer"]
        els.append(("earthing", "shunt", (e["bus"],), None, complex(*e["z0_ohm"]) + 3 * e["neutral_resistance_ohm"],
                    self.level[e["bus"]]))
        cab = case["cable"]
        warm = 1 + cab["alpha_per_k"] * (cab["end_temperature_c"] - 20) if which == "min" else 1.0
        z1 = cab["length_km"] * complex(cab["z1_ohm_per_km"][0] * warm, cab["z1_ohm_per_km"][1])
        z0 = cab["length_km"] * complex(cab["z0_ohm_per_km"][0] * warm, cab["z0_ohm_per_km"][1])
        els.append(("cable", "series", (cab["from"], cab["to"]), z1, z0, self.level[cab["from"]]))
        self.kt = {}
        for name, t in case["transformers"].items():
            base = t["u_lv_kv"] ** 2 / t["s_r_mva"]
            z, r = t["uk_percent"] / 100 * base, t["ur_percent"] / 100 * base
            zt = complex(r, math.sqrt(z * z - r * r))
            # K_T for the maximum case only, with c_max of the low-voltage side (IEC 60909-0:2016, 6.3.3)
            self.kt[name] = 0.95 * self.c(t["lv"], "max") / (1 + 0.6 * zt.imag / base) if which == "max" else 1.0
            zt *= self.kt[name]
            z0t = zt * t["z0_over_z1"]
            hv_w, lv_w, _ = vector_group(t["vector_group"])
            els.append((name, "series", (t["hv"], t["lv"]), zt, None, t["u_lv_kv"]))
            if hv_w == "YN" and lv_w == "yn":
                els.append((name + "-0", "series", (t["hv"], t["lv"]), None, z0t, t["u_lv_kv"]))
            elif hv_w == "YN" and lv_w == "d":
                els.append((name + "-0", "shunt", (t["hv"],), None, z0t, t["u_lv_kv"]))
            elif hv_w == "D" and lv_w == "yn":
                els.append((name + "-0", "shunt", (t["lv"],), None, z0t, t["u_lv_kv"]))
        self.kg = None
        if spec["generator"]:
            g = case["generator"]
            zb = g["u_r_kv"] ** 2 / g["s_r_mva"]
            sin_phi = math.sqrt(1 - g["cos_phi_r"] ** 2)
            self.kg = un[g["bus"]] / g["u_r_kv"] * self.c(g["bus"], "max") / (1 + g["xdss_pu"] * sin_phi)
            xd, x0 = g["xdss_pu"] * zb, g["x0_pu"] * zb
            z1 = self.kg * complex(g["r_over_x"] * xd, xd)
            # the neutral resistor enters the zero sequence as 3 R_N without K_G
            z0 = self.kg * complex(g["r_over_x"] * x0, x0) + 3 * g["neutral_resistance_ohm"]
            els.append(("generator", "shunt", (g["bus"],), z1, z0, self.level[g["bus"]]))
        if spec["motors"]:
            m = case["motors"]
            zm = 1 / m["ilr_over_ir"] * m["u_r_kv"] ** 2 / (m["p_mw"] / (m["efficiency"] * m["cos_phi"]))
            xm = zm / math.sqrt(1 + m["r_over_x"] ** 2)
            for k in range(m["count"]):
                els.append((f"motor-{k + 1}", "shunt", (m["bus"],), complex(m["r_over_x"] * xm, xm), None,
                            self.level[m["bus"]]))
        self.elements = els

    def c(self, bus, which=None):
        return self.case["voltage_factor"]["lv" if self.case["nominal_kv"][bus] <= 1.0 else "mv"][which or self.which]

    def source(self, bus):
        return self.c(bus) * self.case["nominal_kv"][bus] / SQRT3

    def referred(self, element, seq, fault, scale=1.0):
        z = element[3] if seq == 1 else element[4]
        if z is None:
            return None
        z = z * (self.level[fault] / element[5]) ** 2
        return complex(z.real, z.imag * scale)

    def zbus(self, fault, seq, scale=1.0):
        """Bus impedance matrix of the fault bus's connected component, or None without a path to earth."""
        adjacency, has_shunt = {b: set() for b in self.buses}, set()
        for el in self.elements:
            if self.referred(el, seq, fault) is None:
                continue
            if el[1] == "series":
                adjacency[el[2][0]].add(el[2][1])
                adjacency[el[2][1]].add(el[2][0])
            else:
                has_shunt.add(el[2][0])
        comp, stack = {fault}, [fault]
        while stack:
            for nxt in adjacency[stack.pop()] - comp:
                comp.add(nxt)
                stack.append(nxt)
        if not comp & has_shunt:
            return None
        order = [b for b in self.buses if b in comp]
        index = {b: i for i, b in enumerate(order)}
        y = [[0j] * len(order) for _ in order]
        for el in self.elements:
            z = self.referred(el, seq, fault, scale)
            if z is None or el[2][0] not in comp:
                continue
            if el[1] == "shunt":
                i = index[el[2][0]]
                y[i][i] += 1 / z
            else:
                i, j = index[el[2][0]], index[el[2][1]]
                y[i][i] += 1 / z
                y[j][j] += 1 / z
                y[i][j] -= 1 / z
                y[j][i] -= 1 / z
        return index, invert(y)

    def thevenin(self, fault, seq, scale=1.0):
        result = self.zbus(fault, seq, scale)
        if result is None:
            return None
        index, z = result
        return z[index[fault]][index[fault]]

    def kappa(self, fault):
        """Method C: R/X from the network at fc = 20 Hz, multiplied by fc/f."""
        ratio = F_C / self.case["frequency_hz"]
        zc = self.thevenin(fault, 1, ratio)
        return 1.02 + 0.98 * math.exp(-3 * zc.real / zc.imag * ratio)

    def fault(self, bus, kind):
        e, z1 = self.source(bus), self.thevenin(bus, 1)
        z2, z0 = z1, self.thevenin(bus, 0)
        if kind == "k3":
            ik = abs(e / z1)
            if self.which == "max":
                kappa = self.kappa(bus)
                return {"ikss_ka": ik, "kappa": kappa, "ip_ka": kappa * math.sqrt(2) * ik}
            return {"ikss_ka": ik}
        if kind == "k2":
            return {"ikss_ka": abs(SQRT3 * e / (z1 + z2))}
        if kind == "k1":
            if z0 is None:
                return {"status": "no_zero_sequence_path"}
            return {"ikss_ka": abs(3 * e / (z1 + z2 + z0))}
        if z0 is None:  # two-phase-to-earth without an earth path behaves as a two-phase fault
            i1 = e / (z1 + z2)
            i0, i2 = 0j, -i1
        else:
            i1 = e / (z1 + z2 * z0 / (z2 + z0))
            i2, i0 = -i1 * z0 / (z2 + z0), -i1 * z2 / (z2 + z0)
        return {"i_l2_ka": abs(i0 + A * A * i1 + A * i2), "i_l3_ka": abs(i0 + A * i1 + A * A * i2),
                "i_earth_ka": abs(3 * i0)}


def invert(matrix):
    n = len(matrix)
    a = [list(row) + [1 if i == j else 0 for j in range(n)] for i, row in enumerate(matrix)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(a[k][i]))
        a[i], a[pivot] = a[pivot], a[i]
        scale = a[i][i]
        a[i] = [v / scale for v in a[i]]
        for k in range(n):
            if k != i:
                factor = a[k][i]
                a[k] = [v - factor * w for v, w in zip(a[k], a[i])]
    return [row[n:] for row in a]


def duty(case, model):
    """Breaking and thermal duties at one bus fed by independent sources (multiple single-fed short circuit)."""
    spec = case["duty"]
    bus, t_min, tk, f = spec["bus"], spec["t_min_s"], spec["tk_s"], case["frequency_hz"]
    g, m = case["generator"], case["motors"]
    rated = {"generator": g["s_r_mva"] / (SQRT3 * g["u_r_kv"]),
             "motor": m["p_mw"] / (m["efficiency"] * m["cos_phi"] * SQRT3 * m["u_r_kv"])}
    e = model.source(bus)
    index, z = model.zbus(bus, 1)
    zii = z[index[bus]][index[bus]]
    phasor, sources = {}, {}
    for el in model.elements:
        zk = model.referred(el, 1, bus)
        if el[1] != "shunt" or zk is None:
            continue
        name = el[0]
        kind = "motor" if name.startswith("motor") else name
        current = e * z[index[el[2][0]]][index[bus]] / (zii * zk)
        branch = e / current
        ratio = abs(current) / rated[kind] if kind in rated else None
        mu = mu_factor(ratio, t_min) if ratio is not None else 1.0
        q = q_factor(m["p_mw"] / m["pole_pairs"], t_min) if kind == "motor" else 1.0
        # R_Gf serves ip only; the DC component of the generator decays with its armature time constant
        r_over_x = 1 / (2 * math.pi * f * g["t_a_s"]) if kind == "generator" else branch.real / branch.imag
        phasor[name] = current
        sources[name] = {"ikss_ka": abs(current), "ikss_over_ir": ratio, "mu": mu, "q": q,
                         "ib_ka": mu * q * abs(current), "dc_r_over_x": r_over_x,
                         "idc_ka": math.sqrt(2) * abs(current) * math.exp(-2 * math.pi * f * t_min * r_over_x)}
    if abs(sum(phasor.values()) - e / zii) > 1e-12:
        raise ArithmeticError("partial short-circuit currents do not add up")

    def through(names):
        ib = sum(sources[n]["ib_ka"] for n in names)
        idc = sum(sources[n]["idc_ka"] for n in names)
        return {"ikss_ka": abs(sum(phasor[n] for n in names)), "ib_ka": ib, "idc_ka": idc,
                "ib_asym_ka": math.hypot(ib, idc), "dc_percent": 100 * idc / (math.sqrt(2) * ib)}

    feeder = through(list(phasor))
    kappa = model.kappa(bus)
    lk = math.log(kappa - 1)
    m_heat = (math.exp(4 * f * tk * lk) - 1) / (2 * f * tk * lk)
    feeder.update({"kappa": kappa, "ip_ka": kappa * math.sqrt(2) * feeder["ikss_ka"], "m_heat": m_heat,
                   "n_heat": 1.0, "ith_ka": feeder["ikss_ka"] * math.sqrt(m_heat + 1.0)})
    return {"sources": sources, "feeder_breaker": feeder,
            "generator_breaker": {"fault_on_bus_side": through(["generator"]),
                                  "fault_on_generator_side": through([n for n in phasor if n != "generator"])},
            "dc_percent_standard": 100 * math.exp(-t_min / spec["standard_dc_time_constant_s"])}


def transfer(case, model):
    """HV line currents of a D-yn transformer for an LV phase-L1 earth fault (clock number: LV lags HV by 30 k deg)."""
    spec = case["transfer"]
    t = case["transformers"][spec["transformer"]]
    _, _, clock = vector_group(t["vector_group"])
    bus = spec["fault_bus"]
    e, z1, z0 = model.source(bus), model.thevenin(bus, 1), model.thevenin(bus, 0)
    i_seq = e / (2 * z1 + z0)
    n = t["u_lv_kv"] / t["u_hv_kv"]
    shift = cmath.rect(1, math.radians(30 * clock))  # HV positive-sequence current = n * LV current * shift
    i1, i2 = n * i_seq * shift, n * i_seq / shift
    phases = [abs(i1 + i2), abs(A * A * i1 + A * i2), abs(A * i1 + A * A * i2)]
    return {"lv_fault_ka": abs(3 * i_seq), "hv_phase_ka": [v if v > 1e-12 else 0.0 for v in phases],
            "hv_phase_ka_for_lv_k3": n * abs(e / z1)}


def solve(case):
    out = {"correction": {}, "impedances": {}, "faults": {}}
    for which in case["cases"]:
        model = Model(case, which)
        out["correction"][which] = {"k_t": model.kt, "k_g": model.kg}
        out["impedances"][which] = {}
        out["faults"][which] = {}
        for bus, kinds in case["faults"].items():
            z1, z0 = model.thevenin(bus, 1), model.thevenin(bus, 0)
            out["impedances"][which][bus] = {"z1_ohm": pair(z1), "z0_ohm": pair(z0) if z0 is not None else None}
            out["faults"][which][bus] = {kind: model.fault(bus, kind) for kind in kinds}
    out["duty"] = duty(case, Model(case, "max"))
    out["transfer"] = transfer(case, Model(case, case["transfer"]["case"]))
    return out


def quantity(path):
    names = [p for p in path if not p.isdigit()]
    if any(n.endswith("_ohm") for n in names):
        return "ohm"
    return "ka" if any(n.endswith("_ka") for n in names[-2:]) else "ratio"


def compare(expected, actual, tol, path=()):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise ValueError(f"{'/'.join(path)}: result keys differ")
        for key in expected:
            compare(expected[key], actual[key], tol, path + (key,))
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            raise ValueError(f"{'/'.join(path)}: list length differs")
        for k, (a, b) in enumerate(zip(expected, actual)):
            compare(a, b, tol, path + (str(k),))
    elif expected is None or isinstance(expected, (str, bool)):
        if actual != expected or type(actual) is not type(expected):
            raise ValueError(f"{'/'.join(path)}: expected {expected!r}, got {actual!r}")
    elif (isinstance(actual, bool) or not isinstance(actual, (int, float))
          or not math.isfinite(actual) or abs(actual - expected) > tol[quantity(path)]):
        raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def compare_external(expected, actual, tol):
    """Check every leaf another engine provides; leaves it leaves out are counted, not failed."""
    report = {"checked": 0, "missing": 0, "failures": [], "worst": (0.0, "")}

    def walk(exp, act, path):
        if act is None and not (exp is None):
            report["missing"] += sum(1 for _ in leaves(exp))
            return
        if isinstance(exp, dict) or isinstance(exp, list):
            keys = list(exp) if isinstance(exp, dict) else list(range(len(exp)))
            if isinstance(exp, dict) != isinstance(act, dict) or not isinstance(act, (dict, list)):
                report["failures"].append(f"{'/'.join(path)}: structure differs")
                return
            if isinstance(exp, dict):
                report["failures"] += [f"{'/'.join(path + (k,))}: not in expected.json"
                                       for k in act.keys() - exp.keys()]
            elif len(act) != len(exp):
                report["failures"].append(f"{'/'.join(path)}: list length differs")
                return
            for k in keys:
                if isinstance(exp, dict) and k not in act:
                    report["missing"] += sum(1 for _ in leaves(exp[k]))
                else:
                    walk(exp[k], act[k], path + (str(k),))
            return
        report["checked"] += 1
        if exp is None or isinstance(exp, (str, bool)):
            if act != exp:
                report["failures"].append(f"{'/'.join(path)}: expected {exp!r}, got {act!r}")
            return
        if isinstance(act, bool) or not isinstance(act, (int, float)) or not math.isfinite(act):
            report["failures"].append(f"{'/'.join(path)}: expected a number, got {act!r}")
            return
        limit = tol[quantity(path)] + tol["relative"] * abs(exp)
        error = abs(act - exp)
        if error / limit > report["worst"][0]:
            report["worst"] = (error / limit, f"{'/'.join(path)}: expected {exp:.6g}, got {act:.6g}")
        if error > limit:
            report["failures"].append(f"{'/'.join(path)}: expected {exp:.6g}, got {act:.6g}")

    walk(expected, actual, ())
    return report


def leaves(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from leaves(v)
    elif isinstance(value, list):
        for v in value:
            yield from leaves(v)
    else:
        yield value


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="JSON laid out like expected.json; a subset of leaves is allowed")
    parser.add_argument("--pandapower", action="store_true", help="cross-check k3/k2, ip and Ith with pandapower")
    parser.add_argument("--opendss", action="store_true", help="phase-domain cross-check with DSS-Extensions")
    args = parser.parse_args()
    case, expected = read(HERE / "case.json"), read(HERE / "expected.json")
    if args.results:
        report = compare_external(expected, read(args.results), case["external_tolerance"])
        print(f"checked {report['checked']} values, {report['missing']} not provided; "
              f"largest error {report['worst'][0]:.3f} of the allowance ({report['worst'][1] or 'none'})")
        for line in report["failures"]:
            print("FAIL:", line)
        if report["failures"] or not report["checked"]:
            sys.exit(1)
        print("PASS: every value provided is within external_tolerance")
        return
    actual = solve(case)
    compare(expected, actual, case["tolerance"])
    for which, buses in actual["faults"].items():
        for bus, kinds in buses.items():
            text = "  ".join(f"{k}={v['ikss_ka']:.4f}" if "ikss_ka" in v
                             else f"{k}=L2 {v['i_l2_ka']:.4f}/E {v['i_earth_ka']:.4f}" if "i_l2_ka" in v
                             else f"{k}=no path" for k, v in kinds.items())
            print(f"{which:3s} {bus:4s} kA  {text}")
    d, gb = actual["duty"]["feeder_breaker"], actual["duty"]["generator_breaker"]
    print(f"B10 feeder breaker: Ik''={d['ikss_ka']:.4f} Ib={d['ib_ka']:.4f} Idc={d['idc_ka']:.4f} "
          f"Ib,asym={d['ib_asym_ka']:.4f} kA, DC {d['dc_percent']:.1f}%, ip={d['ip_ka']:.4f} Ith={d['ith_ka']:.4f} kA")
    print(f"generator breaker: bus-side fault DC {gb['fault_on_bus_side']['dc_percent']:.1f}%, generator-side fault "
          f"Ib={gb['fault_on_generator_side']['ib_ka']:.4f} kA; "
          f"DC at tau 45 ms {actual['duty']['dc_percent_standard']:.1f}%")
    print("Dyn11 HV currents for the LV L1-E fault: "
          + ", ".join(f"{v:.5f}" for v in actual["transfer"]["hv_phase_ka"]) + " kA")
    print("PASS: sequence-network reference matches expected.json")
    if args.pandapower:
        from check_pandapower import cross_check

        cross_check(case, actual)
    if args.opendss:
        from check_opendss import cross_check as dss_check

        dss_check(case, actual)


if __name__ == "__main__":
    main()
