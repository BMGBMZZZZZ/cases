"""AIDC 110/10 kV substation: N-1 loading and voltage, bus-tie paralleling short circuit, ATS timeline.

Reference: closed-form power flow (constant-power load behind the transformer), GB/T 15544.1-2023 /
IEC 60909-0:2016 equivalent voltage source with K_T, motor contributions and kappa method C, and a
deterministic automatic bus-transfer timeline. Standard library only; --pandapower cross-checks the
power flow and Ik''/ip with pandapower 3.5.6.

Usage: python verify.py [--results other-engine.json] [--pandapower]
"""
import argparse
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SQRT3 = math.sqrt(3)
F_C = 20.0  # equivalent frequency of kappa method C for 50 Hz systems


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pair(z):
    return [z.real, z.imag]


def section_load(case, set_name):
    s = case["load_sets"][set_name]
    other = s["mech_mw"] + s["aux_mw"]
    return (complex(s["it_mw"], s["it_mw"] * math.tan(math.acos(s["it_cos_phi"])))
            + complex(other, other * math.tan(math.acos(s["other_cos_phi"]))))


def transformer_z(case):
    t = case["transformer"]
    base = t["u_lv_kv"] ** 2 / t["s_r_mva"]
    z, r = t["uk_percent"] / 100 * base, t["ur_percent"] / 100 * base
    return complex(r, math.sqrt(z * z - r * r))


def feed(case, s_mva):
    """LV voltage and loading of one transformer fed from an ideal 110 kV source, load S at the LV bus."""
    t = case["transformer"]
    e = t["u_lv_kv"] * case["hv_kv"] / t["u_hv_kv"]
    z = transformer_z(case)
    c = z * s_mva.conjugate()
    b = 2 * c.real - e * e
    w = (-b + math.sqrt(b * b - 4 * abs(c) ** 2)) / 2
    v = (w + c.conjugate()) / e
    i_ka = abs(s_mva) / (SQRT3 * abs(v))
    rated_ka = t["s_r_mva"] / (SQRT3 * t["u_lv_kv"])
    lim = case["limits"]
    v_pu = abs(v) / case["lv_kv"]
    return {"load_mva": pair(s_mva), "v_kv": abs(v), "v_pu": v_pu, "v_angle_deg": math.degrees(math.atan2(v.imag, v.real)),
            "loading_pu": i_ka / rated_ka, "s_over_sr": abs(s_mva) / t["s_r_mva"], "loss_mw": 3 * i_ka ** 2 * z.real,
            "voltage_ok": lim["voltage_pu"][0] <= v_pu <= lim["voltage_pu"][1], "loading_ok": i_ka / rated_ka <= lim["loading_pu"]}


def power_flow(case):
    out = {}
    for set_name in case["load_sets"]:
        for state, spec in case["power_flow_states"].items():
            # Bus tie open: each transformer feeds its own section. One transformer with the tie closed: both.
            out[f"{set_name}/{state}"] = feed(case, section_load(case, set_name) * (2 / len(spec["transformers"])))
    return out


def sc_elements(case):
    c, t = case["voltage_factor_max"], case["transformer"]
    ratio = t["u_hv_kv"] / t["u_lv_kv"]
    sources = {}
    for name, s in case["sources"].items():
        z = c * case["hv_kv"] ** 2 / s["s_sc_max_mva"] / ratio ** 2
        x = z / math.sqrt(1 + s["r_over_x"] ** 2)
        sources[name] = complex(s["r_over_x"] * x, x)
    zt = transformer_z(case)
    kt = 0.95 * c / (1 + 0.6 * zt.imag / (t["u_lv_kv"] ** 2 / t["s_r_mva"]))
    m = case["motors"]
    zm = 1 / m["ilr_over_ir"] * m["u_r_kv"] ** 2 / (m["p_mw"] / (m["efficiency"] * m["cos_phi"]))
    xm = zm / math.sqrt(1 + m["r_over_x"] ** 2)
    return sources, zt, kt, complex(m["r_over_x"] * xm, xm)


def short_circuit(case):
    sources, zt, kt, zm = sc_elements(case)
    f = case["frequency_hz"]
    sw = case["switchgear"]
    out = {"elements": {"source_ohm": {k: pair(v) for k, v in sources.items()}, "transformer_ohm": pair(zt),
                        "k_t": kt, "motor_ohm": pair(zm)}}
    for state, spec in case["short_circuit_states"].items():
        branches = [sources["S" + name[1]] + kt * zt for name in spec["transformers"]]
        motors = [zm] * case["motors"]["per_section"] * len(spec["motor_sections"])

        def equivalent(elements, scale=1.0):
            return 1 / sum(1 / complex(z.real, z.imag * scale) for z in elements)

        zk, zk_grid = equivalent(branches + motors), equivalent(branches)
        e = case["voltage_factor_max"] * case["lv_kv"] / SQRT3
        zc = equivalent(branches + motors, F_C / f)
        kappa = 1.02 + 0.98 * math.exp(-3 * zc.real / zc.imag * F_C / f)
        ikss = e / abs(zk)
        out[state] = {"z_k_ohm": pair(zk), "ikss_ka": ikss, "ikss_without_motors_ka": e / abs(zk_grid),
                      "kappa": kappa, "ip_ka": kappa * math.sqrt(2) * ikss,
                      "breaking_ok": ikss <= sw["breaking_ka"], "making_ok": kappa * math.sqrt(2) * ikss <= sw["making_ka"]}
    return out


def timeline(case, variant):
    x = case["transfer"]
    t_iso, tau, v0 = x["fault_clear_s"], x["residual_time_constant_s"], x["residual_voltage_start_pu"]
    t_uv = t_iso + tau * math.log(v0 / x["undervoltage_pickup_pu"])
    t_res = t_iso + tau * math.log(v0 / x["residual_close_limit_pu"])
    t_open = t_uv + x["ats_delay_s"][variant] + x["breaker_open_s"]
    t_close = max(t_open, t_res) + x["breaker_close_s"]
    ups, chiller = x["ups"], x["chiller"]
    battery_mj = ups["section_it_mw"] * (t_close + ups["walk_in_s"] / 2)
    trips = t_close > chiller["ride_through_s"]
    outage = t_close + chiller["restart_s"] if trips else 0.0
    recharge = feed(case, section_load(case, "design") * 2 + ups["rating_mw"] * ups["recharge_fraction"])
    return {"undervoltage_detected_s": t_uv, "residual_below_limit_s": t_res, "incomer_open_s": t_open,
            "tie_closed_s": t_close, "isolated_s": t_close - t_iso,
            "residual_check_binding": t_res > t_open,
            "waits_for_upstream_reclose": t_uv + x["ats_delay_s"][variant] > t_iso + x["upstream_reclose_dead_time_s"],
            "ups_battery_mj": battery_mj, "ups_battery_fraction": battery_mj / (ups["section_it_mw"] * ups["autonomy_s"]),
            "chiller_trips": trips, "cooling_outage_s": outage, "thermal_storage_ok": outage <= x["thermal_storage_s"],
            "loading_with_recharge_pu": recharge["loading_pu"], "recharge_loading_ok": recharge["loading_ok"]}


def solve(case):
    return {"power_flow": power_flow(case), "short_circuit": short_circuit(case),
            "transfer": {v: timeline(case, v) for v in case["transfer"]["ats_delay_s"]}}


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
        suffix = next((s for s in ("kv", "ka", "ohm", "mj", "mw", "mva", "s") if any(
            n.endswith("_" + s) for n in names[-2:])), None)
        limit = tol.get(suffix, tol["ratio"]) if suffix != "mva" else tol["mw"]
        if (isinstance(actual, bool) or not isinstance(actual, (int, float))
                or not math.isfinite(actual) or abs(actual - expected) > limit):
            raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="compare another engine's JSON laid out like expected.json")
    parser.add_argument("--pandapower", action="store_true", help="cross-check with pandapower 3.5.6")
    args = parser.parse_args()
    case, expected = read(HERE / "case.json"), read(HERE / "expected.json")
    if args.results:
        compare(expected, read(args.results), case["tolerance"])
        print("PASS: external results match power flow, short-circuit and transfer values")
        return
    actual = solve(case)
    compare(expected, actual, case["tolerance"])
    for name, r in actual["power_flow"].items():
        print(f"PF {name:18s} V={r['v_kv']:.4f} kV ({r['v_pu']:.4f} pu)  loading {r['loading_pu'] * 100:6.2f} %"
              f"{'' if r['voltage_ok'] and r['loading_ok'] else '  LIMIT'}")
    for name, r in actual["short_circuit"].items():
        if name != "elements":
            print(f"SC {name:18s} Ik''={r['ikss_ka']:.3f} kA ip={r['ip_ka']:.3f} kA"
                  f"{'' if r['breaking_ok'] and r['making_ok'] else '  EXCEEDS SWITCHGEAR'}")
    for name, r in actual["transfer"].items():
        print(f"ATS {name:17s} tie closed {r['tie_closed_s']:.3f} s, residual check binding {r['residual_check_binding']}, "
              f"waits for reclose {r['waits_for_upstream_reclose']}, T2 with recharge {r['loading_with_recharge_pu'] * 100:.2f} %")
    print("PASS: power flow, short circuit and transfer timeline match expected.json")
    if args.pandapower:
        from check_pandapower import cross_check

        cross_check(case, actual)


if __name__ == "__main__":
    main()
