"""Recalculate single-phase RMS phasors and compare them with the EPRI OpenDSS solution."""
import cmath
import json
from math import hypot, isclose, pi, radians
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def solve(case):
    output = {}
    for source in case["injection"]:
        h = source["order"]
        f = h * case["frequency_hz"]
        v_grid = case["source_voltage_v"] if h == 1 else 0.0
        z = complex(case["source_r_ohm"] + case["feeder_r_ohm"],
                    h * (case["source_x1_ohm"] + case["feeder_x1_ohm"]))
        y = complex(1 / case["load_r_ohm"], 2 * pi * f * case["shunt_capacitance_uf"] * 1e-6)
        i_inj = cmath.rect(source["rms_a"], radians(source["angle_deg"]))
        v_site = (v_grid / z + i_inj) / (1 / z + y)
        i_feeder = (v_grid - v_site) / z
        if abs(i_feeder + i_inj - y * v_site) > 1e-9:
            raise ArithmeticError(f"KCL residual at order {h}")
        output[h] = dict(site_v=v_site, feeder_a=i_feeder, injection_a=i_inj)
    return output


def main():
    case = json.loads((ROOT / "parameters.json").read_text(encoding="utf-8"))
    ref = json.loads((ROOT / "reference.json").read_text(encoding="utf-8"))
    calculated = solve(case)
    expected = {p["order"]: p for p in ref["phasors"]}
    if calculated.keys() != expected.keys():
        raise ValueError("Harmonic orders differ")
    for field, aggregate in ref["aggregate"].items():
        print(field)
        for h, row in calculated.items():
            if expected[h]["frequency_hz"] != h * case["frequency_hz"]:
                raise ValueError(f"Unexpected frequency at order {h}")
            v = row[field]
            delta = abs(v - complex(*expected[h][field]))
            if delta > ref["absolute_phasor_tolerance"]:
                raise ValueError(f"{field} h={h} complex deviation {delta:.3g}")
            print(f"  h={h}: {v.real:.7f} {v.imag:+.7f}j  |x|={abs(v):.7f}")
        fundamental = abs(calculated[1][field])
        harmonics = hypot(*(abs(row[field]) for h, row in calculated.items() if h != 1))
        metrics = {"fundamental_rms": fundamental, "total_rms": hypot(fundamental, harmonics),
                   "thd_percent": 100 * harmonics / fundamental}
        for key, value in metrics.items():
            if not isclose(value, aggregate[key], rel_tol=0.0, abs_tol=1e-5):
                raise ValueError(f"{field} {key} differs from reference")
        print(f"  RMS={metrics['total_rms']:.7f}  THD={metrics['thd_percent']:.7f}%")
    print("PASS: analytic phasors and aggregate metrics agree with EPRI OpenDSS.")


if __name__ == "__main__":
    main()
