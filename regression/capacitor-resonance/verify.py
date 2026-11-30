"""Shunt capacitor resonance against system strength and series reactor ratio, with harmonic and duty checks.

Each harmonic order is solved separately on a balanced positive-sequence equivalent. Only the Python 3.8+
standard library is needed; --opendss adds an independent DSS-Extensions (OpenDSS language) cross-check.

Usage: python verify.py [--results other-engine.json] [--opendss]
"""
import argparse
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SQRT3 = math.sqrt(3)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Network:
    """Two-bus network for one source level and one reactor ratio; impedances in ohm per phase."""

    def __init__(self, case, level, ratio_id):
        un = case["nominal_kv"]
        self.u_phase_v = un / SQRT3 * 1000
        src = case["source"]
        zsc = un ** 2 / src["short_circuit_mva"][level]
        self.xs = zsc / math.sqrt(1 + src["r_over_x_fundamental"] ** 2)
        self.rs = src["r_over_x_fundamental"] * self.xs
        cap = case["capacitor"]
        self.p = cap["reactor_ratio"][ratio_id]
        self.xc = cap["x_c_ohm"]
        self.xl = self.p * self.xc
        self.rl = self.xl / cap["reactor_quality_factor"]
        self.rated_phase_v = cap["rated_kv"][ratio_id] / SQRT3 * 1000
        self.r_load = un ** 2 / case["linear_load"]["p_mw"]
        cable = case["cable"]
        self.rcab = cable["length_km"] * cable["r_ohm_per_km"]
        self.xcab = cable["length_km"] * cable["x_ohm_per_km"]

    def z_source(self, h):
        return complex(self.rs, h * self.xs)

    def z_branch(self, h):
        return complex(self.rl, h * self.xl - self.xc / h)

    def z_cable(self, h):
        return complex(self.rcab, h * self.xcab)

    def y11(self, h, capacitor=True):
        y = 1 / self.z_source(h) + 1 / self.r_load
        return y + 1 / self.z_branch(h) if capacitor else y

    def z11(self, h, capacitor=True):
        return 1 / self.y11(h, capacitor)

    def nodal(self, h, injection_b2):
        """Bus voltages from the 2 x 2 nodal equations with a current injection at B2."""
        yc = 1 / self.z_cable(h)
        a, b, d = self.y11(h) + yc, -yc, yc
        det = a * d - b * b
        return (-b * injection_b2) / det, (a * injection_b2) / det


def golden_max(f, lo, hi, iterations=80):
    g = (math.sqrt(5) - 1) / 2
    c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    for _ in range(iterations):
        if f(c) > f(d):
            hi = d
        else:
            lo = c
        c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    return (lo + hi) / 2


def resonance(net, scan):
    upper = min(scan[1], 1 / math.sqrt(net.p) - 1e-6) if net.p > 0 else scan[1]
    magnitude = lambda h: abs(net.z11(h))
    step = 0.0005
    grid = [scan[0] + k * step for k in range(int((upper - scan[0]) / step) + 1)]
    best = max(grid, key=magnitude)
    peak = golden_max(magnitude, max(scan[0], best - step), min(upper, best + step))
    lo, hi = scan[0], upper
    for _ in range(200):
        mid = (lo + hi) / 2
        if net.y11(mid).imag < 0:
            lo = mid
        else:
            hi = mid
    return {"h_parallel_lossless": math.sqrt(net.xc / (net.xs + net.p * net.xc)),
            "h_parallel_zero_susceptance": (lo + hi) / 2,
            "h_parallel_peak": peak, "z_peak_ohm": magnitude(peak),
            "h_series_branch": 1 / math.sqrt(net.p) if net.p > 0 else None}


def solve_config(case, level, ratio_id):
    net = Network(case, level, ratio_id)
    src = case["harmonic_source"]
    i1 = src["p_mw"] / (SQRT3 * case["nominal_kv"] * src["cos_phi"]) * 1000
    impedance = {str(h): {"z11_ohm": abs(net.z11(h)), "amplification": abs(net.z11(h)) / abs(net.z11(h, False))}
                 for h in case["report_orders"]}
    harmonics, worst = {}, 0.0
    cap_i2 = (net.u_phase_v / abs(net.z_branch(1))) ** 2
    cap_u1 = net.u_phase_v / abs(net.z_branch(1)) * net.xc
    cap_u2, cap_peak, cap_q = cap_u1 ** 2, cap_u1, 3 * cap_u1 ** 2 / net.xc
    for h in src["orders"]:
        current = i1 / h
        v1, v2 = net.nodal(h, current)
        closed1, closed2 = net.z11(h) * current, (net.z11(h) + net.z_cable(h)) * current
        worst = max(worst, abs(v1 - closed1), abs(v2 - closed2))
        ic = abs(v1 / net.z_branch(h))
        uc = ic * net.xc / h
        cap_i2, cap_u2, cap_peak, cap_q = cap_i2 + ic ** 2, cap_u2 + uc ** 2, cap_peak + uc, cap_q + 3 * uc * ic
        harmonics[str(h)] = {"current_a": current, "b1_percent": abs(v1) / net.u_phase_v * 100,
                             "b2_percent": abs(v2) / net.u_phase_v * 100, "capacitor_current_a": ic}
    thd = {bus: math.sqrt(sum(row[f"{bus}_percent"] ** 2 for row in harmonics.values())) for bus in ("b1", "b2")}
    worst_b1 = max(row["b1_percent"] for row in harmonics.values())
    limits = case["limits"]
    gb, ieee = limits["gb_t_14549_1993_10kv"], limits["ieee_519_2022_1_to_69kv"]
    rated_i = net.rated_phase_v / net.xc
    duty = {"fundamental_output_mvar": 3 * net.u_phase_v ** 2 * (1 / net.z_branch(1)).imag / 1e6,
            "fundamental_voltage_rise": cap_u1 / net.u_phase_v,
            "current_ratio": math.sqrt(cap_i2) / rated_i,
            "rms_voltage_ratio": math.sqrt(cap_u2) / net.rated_phase_v,
            "peak_voltage_ratio": cap_peak / net.rated_phase_v,
            "reactive_power_ratio": cap_q / (3 * net.rated_phase_v ** 2 / net.xc)}
    iec, us = limits["capacitor_iec_60871_1"], limits["capacitor_ieee_18_2012"]
    record = {
        "source_ohm": [net.rs, net.xs], "branch_ohm": [net.rl, net.xl, net.xc],
        "resonance": resonance(net, case["scan_orders"]), "impedance": impedance, "harmonics": harmonics,
        "thd_percent": thd,
        "checks": {
            "gb_t_14549_b1": thd["b1"] <= gb["thd_percent"] and worst_b1 <= gb["odd_percent"],
            "ieee_519_b1": thd["b1"] <= ieee["thd_percent"] and worst_b1 <= ieee["individual_percent"],
            "capacitor_iec_60871_1": duty["current_ratio"] <= iec["current"] and duty["rms_voltage_ratio"] <= iec["rms_voltage"],
            "capacitor_ieee_18": (duty["current_ratio"] <= us["current"] and duty["rms_voltage_ratio"] <= us["rms_voltage"]
                                  and duty["peak_voltage_ratio"] <= us["peak_voltage"]
                                  and duty["reactive_power_ratio"] <= us["reactive_power"]),
            "third_order_amplified": impedance["3"]["amplification"] > 1},
        "capacitor_duty": duty}
    return record, worst


def solve(case):
    results, worst = {}, 0.0
    for level in case["source"]["short_circuit_mva"]:
        for ratio_id in case["capacitor"]["reactor_ratio"]:
            record, err = solve_config(case, level, ratio_id)
            results[f"{level}/{ratio_id}"] = record
            worst = max(worst, err)
    if worst > 1e-9:
        raise ArithmeticError(f"nodal and closed-form harmonic voltages differ by {worst:.3g} V")
    return results, worst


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
    else:
        names = [p for p in path if not p.isdigit()]
        key = names[-1]
        if key.startswith("h_"):
            limit = tol["order"]
        elif key.endswith("_ohm"):
            limit = tol["impedance_ohm"]
        elif key.endswith("_a"):
            limit = tol["current_a"]
        elif key.endswith("_percent") or key in ("b1", "b2"):
            limit = tol["percent"]
        else:
            limit = tol["ratio"]
        if (isinstance(actual, bool) or not isinstance(actual, (int, float))
                or not math.isfinite(actual) or abs(actual - expected) > limit):
            raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="compare another engine's JSON laid out like expected.json")
    parser.add_argument("--opendss", action="store_true", help="cross-check with DSS-Extensions (dss-python)")
    args = parser.parse_args()
    case, expected = read(HERE / "case.json"), read(HERE / "expected.json")
    if args.results:
        compare(expected, read(args.results), case["tolerance"])
        print("PASS: external results match all resonance, harmonic and duty values")
        return
    actual, worst = solve(case)
    compare(expected, actual, case["tolerance"])
    print(f"{'config':20s} {'h_peak':>7s} {'h_ser':>6s} {'AF3':>5s} {'AF5':>5s} {'AF7':>5s} "
          f"{'U7 %':>6s} {'THD %':>6s}  GB  IEEE  I_C/I_N  checks")
    for name, r in actual.items():
        res, af = r["resonance"], r["impedance"]
        h_ser = f"{res['h_series_branch']:.3f}" if res["h_series_branch"] else "  —  "
        c = r["checks"]
        print(f"{name:20s} {res['h_parallel_peak']:7.3f} {h_ser:>6s} {af['3']['amplification']:5.2f} "
              f"{af['5']['amplification']:5.2f} {af['7']['amplification']:5.2f} {r['harmonics']['7']['b1_percent']:6.3f} "
              f"{r['thd_percent']['b1']:6.3f}  {'ok' if c['gb_t_14549_b1'] else 'X ':2s}  "
              f"{'ok' if c['ieee_519_b1'] else 'X ':4s} {r['capacitor_duty']['current_ratio']:7.3f}  "
              f"{'3rd amplified' if c['third_order_amplified'] else ''}")
    print(f"PASS: 9 configurations; nodal vs closed-form max difference {worst:.2e} V")
    if args.opendss:
        from check_opendss import cross_check

        cross_check(case, actual)


if __name__ == "__main__":
    main()
