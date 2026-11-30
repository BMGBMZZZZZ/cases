"""Current-limited inverter sources: short-circuit currents and overcurrent sensitivity in three modes.

Reference method: GB/T 15544.1-2023 / IEC 60909-0:2016 equivalent voltage source (Type A). Full-converter
units are current sources in the maximum case only. Where no voltage source exists, a current-limit rule
applies. Only the Python 3.8+ standard library is needed; --pandapower adds an independent cross-check.

Usage: python verify.py [--results other-engine.json] [--pandapower]
"""
import argparse
import cmath
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SQRT3 = math.sqrt(3)
BUSES = ("B1", "B2")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def clean(x):
    """Report round-off residues of exact zeros as 0.0."""
    return 0.0 if abs(x) < 1e-12 else x


def pair(z):
    return [clean(z.real), clean(z.imag)]


def rated_current_ka(s_mva, u_kv):
    return s_mva / (SQRT3 * u_kv)


def load_current_ka(case, buses):
    return rated_current_ka(sum(case["loads"][b]["p_mw"] / case["loads"][b]["cos_phi"] for b in buses),
                            case["nominal_kv"])


def generator_kg(case):
    g = case["generator"]
    sin_phi = math.sqrt(1 - g["cos_phi_r"] ** 2)
    return (case["nominal_kv"] / g["u_r_kv"]) * case["voltage_factor"]["max"] / (1 + g["xdss_pu"] * sin_phi)


def source_impedance(case, mode, which):
    """Shunt impedance of the mode's voltage source at B1 in ohm; None if the mode has none."""
    un = case["nominal_kv"]
    kind = case["modes"][mode]["voltage_source"]
    if kind == "grid":
        grid = case["grid"]
        z = case["voltage_factor"][which] * un ** 2 / grid["s_sc_mva"][which]
        x = z / math.sqrt(1 + grid["r_over_x"] ** 2)
        return complex(grid["r_over_x"] * x, x)
    if kind == "generator":
        g = case["generator"]
        xd = g["xdss_pu"] * g["u_r_kv"] ** 2 / g["s_r_mva"]
        return generator_kg(case) * complex(g["r_over_xdss"] * xd, xd)
    return None


def feeder_impedance(case, which):
    f = case["feeder"]
    r = f["r20_ohm_per_km"]
    if which == "min":
        r *= 1 + f["alpha_per_k"] * (f["end_temperature_c"] - 20)
    return f["length_km"] * complex(r, f["x_ohm_per_km"])


def invert(matrix):
    """Gauss-Jordan inverse of a small complex matrix."""
    n = len(matrix)
    a = [list(row) + [1 if i == j else 0 for j in range(n)] for i, row in enumerate(matrix)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(a[k][i]))
        if abs(a[pivot][i]) < 1e-15:
            raise ZeroDivisionError("singular nodal admittance matrix")
        a[i], a[pivot] = a[pivot], a[i]
        scale = a[i][i]
        a[i] = [v / scale for v in a[i]]
        for k in range(n):
            if k != i:
                factor = a[k][i]
                a[k] = [v - factor * w for v, w in zip(a[k], a[i])]
    return [row[n:] for row in a]


def converter_injections(case, mode, which):
    """Current-source phasors (kA) by bus index. GB/T 15544.1 / IEC 60909-0 neglect them in the minimum case."""
    injections = [0j, 0j]
    if which == "max":
        for name in case["modes"][mode]["converters"]:
            conv = case["converters"][name]
            magnitude = conv["k_max"] * rated_current_ka(conv["s_r_mva"], case["nominal_kv"])
            injections[BUSES.index(conv["bus"])] += cmath.rect(magnitude, math.radians(conv["angle_deg"]))
    return injections


def iec_fault(case, mode, which, bus):
    e = case["voltage_factor"][which] * case["nominal_kv"] / SQRT3
    zs, zl = source_impedance(case, mode, which), feeder_impedance(case, which)
    z = invert([[1 / zs + 1 / zl, -1 / zl], [-1 / zl, 1 / zl]])
    i = BUSES.index(bus)
    inj = converter_injections(case, mode, which)
    ikv = e / z[i][i]
    ikcs = sum(z[i][j] * inj[j] for j in range(2)) / z[i][i]
    total = ikv + ikcs
    v = [e + sum(z[n][j] * inj[j] for j in range(2)) - z[n][i] * total for n in range(2)]
    kappa = 1.02 + 0.98 * math.exp(-3 * z[i][i].real / z[i][i].imag)
    record = {"status": "iec_type_a", "ikv_ka": pair(ikv), "ikcs_ka": pair(ikcs),
              "ikss_iec_ka": abs(ikv) + abs(ikcs), "ikss_phasor_ka": abs(total),
              "kappa": kappa if which == "max" else None,
              "ip_ka": math.sqrt(2) * (kappa * abs(ikv) + abs(ikcs)) if which == "max" else None,
              "i_rf_ka": pair((v[0] - v[1]) / zl), "i_rs_ka": pair((e - v[0]) / zs)}
    return record, (zs, zl, inj, e)


def closed_form(case, mode, which, bus, inj):
    """Independent radial formulas: Z11 = Z12 = Zs, Z22 = Zs + ZL."""
    e = case["voltage_factor"][which] * case["nominal_kv"] / SQRT3
    zs, zl = source_impedance(case, mode, which), feeder_impedance(case, which)
    if bus == "B1":
        # B2 feeds the fault only through the feeder, so the feeder carries the B2 injection backwards.
        ikv, ikcs = e / zs, inj[0] + inj[1]
        i_rf, i_rs = -inj[1], ikv
    else:
        ikv = e / (zs + zl)
        ikcs = (zs * inj[0] + (zs + zl) * inj[1]) / (zs + zl)
        i_rf = ikv + ikcs - inj[1]
        i_rs = i_rf - inj[0]
    return ikv, ikcs, i_rf, i_rs


def limited_fault(case, mode, which, bus):
    """No voltage source: a bolted fault drives the grid-forming converter to its current limit."""
    forming = [n for n in case["modes"][mode]["converters"] if case["converters"][n]["grid_forming"]]
    if len(forming) != 1 or len(case["modes"][mode]["converters"]) != 1:
        raise ValueError(f"{mode}: the current-limit rule expects exactly one grid-forming converter")
    conv = case["converters"][forming[0]]
    ik = conv[f"k_{which}"] * rated_current_ka(conv["s_r_mva"], case["nominal_kv"])
    return {"status": "no_voltage_source", "ikss_limited_ka": ik,
            "i_rf_ka": ik if bus == "B2" and conv["bus"] == "B1" else 0.0, "i_rs_ka": ik}


def relay_current(record, relay):
    key = "i_rf_ka" if relay == "R_F" else "i_rs_ka"
    value = record[key]
    return abs(complex(*value)) if isinstance(value, list) else value


def solve(case):
    tol = case["tolerance"]
    faults, worst_check = {}, 0.0
    for mode, spec in case["modes"].items():
        faults[mode] = {}
        for which in ("max", "min"):
            faults[mode][which] = {}
            for fault, bus in case["faults"].items():
                if spec["voltage_source"] is None:
                    faults[mode][which][fault] = limited_fault(case, mode, which, bus)
                    continue
                record, (_, _, inj, _) = iec_fault(case, mode, which, bus)
                for a, b in zip(closed_form(case, mode, which, bus, inj),
                                [record[k] for k in ("ikv_ka", "ikcs_ka", "i_rf_ka", "i_rs_ka")]):
                    worst_check = max(worst_check, abs(a - complex(*b)))
                faults[mode][which][fault] = record
    if worst_check > tol["current_ka"]:
        raise ArithmeticError(f"nodal and closed-form solutions differ by {worst_check:.3g} kA")
    p = case["protection"]
    factor = p["k_rel"] * p["k_ss"] / p["k_re"]
    protection = {}
    for mode in case["modes"]:
        protection[mode] = {}
        for relay, spec in case["relays"].items():
            load = load_current_ka(case, spec["load_buses"])
            pickup = factor * load
            fault_min = relay_current(faults[mode]["min"][spec["fault"]], relay)
            protection[mode][relay] = {"load_ka": load, "pickup_ka": pickup, "fault_min_ka": fault_min,
                                       "k_sen": fault_min / pickup,
                                       "meets_k_sen": fault_min / pickup >= p["k_sen_required"]}
        reverse = relay_current(faults[mode]["max"]["F1"], "R_F")
        r_f_pickup = protection[mode]["R_F"]["pickup_ka"]
        protection[mode]["R_F_reverse_for_F1"] = {"current_ka": reverse, "ratio_to_pickup": reverse / r_f_pickup,
                                                  "picks_up": reverse >= r_f_pickup}
    g = case["generator"]
    derived = {
        "rated_current_ka": {n: rated_current_ka(c["s_r_mva"], case["nominal_kv"]) for n, c in case["converters"].items()},
        "grid_impedance_ohm": {w: pair(source_impedance(case, "grid", w)) for w in ("max", "min")},
        "generator_kg": generator_kg(case),
        "generator_impedance_ohm": pair(source_impedance(case, "island-gen", "max")),
        "generator_xdss_ohm": g["xdss_pu"] * g["u_r_kv"] ** 2 / g["s_r_mva"],
        "feeder_impedance_ohm": {w: pair(feeder_impedance(case, w)) for w in ("max", "min")},
    }
    return {"derived": derived, "faults": faults, "protection": protection}, worst_check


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
        if names[-1] in ("k_sen", "ratio_to_pickup", "kappa", "generator_kg"):
            limit = tol["ratio"]
        elif any(n.endswith("_ohm") for n in names):
            limit = tol["impedance_ohm"]
        else:
            limit = tol["current_ka"]
        if (isinstance(actual, bool) or not isinstance(actual, (int, float))
                or not math.isfinite(actual) or abs(actual - expected) > limit):
            raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="compare another engine's JSON laid out like expected.json")
    parser.add_argument("--pandapower", action="store_true", help="cross-check the IEC modes with pandapower 3.5.6")
    args = parser.parse_args()
    case, expected = read(HERE / "case.json"), read(HERE / "expected.json")
    if args.results:
        compare(expected, read(args.results), case["tolerance"])
        print("PASS: external results match all fault, relay and sensitivity values")
        return
    actual, worst = solve(case)
    compare(expected, actual, case["tolerance"])
    for mode, rows in actual["protection"].items():
        flags = ", ".join(f"{r} K_sen={rows[r]['k_sen']:.3f}{'' if rows[r]['meets_k_sen'] else ' FAIL'}"
                          for r in case["relays"])
        rev = rows["R_F_reverse_for_F1"]
        print(f"{mode:12s} F1 max {_ik(actual['faults'][mode]['max']['F1']):7.3f} kA | {flags} | "
              f"R_F reverse {rev['current_ka']:.4f} kA ({rev['ratio_to_pickup']:.3f} x pickup)")
    print(f"PASS: 3 modes x 2 cases x 2 faults; nodal vs closed-form max difference {worst:.2e} kA")
    if args.pandapower:
        from check_pandapower import cross_check

        cross_check(case, actual)


def _ik(record):
    return record.get("ikss_iec_ka", record.get("ikss_limited_ka"))


if __name__ == "__main__":
    main()
