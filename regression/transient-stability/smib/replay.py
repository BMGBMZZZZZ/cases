"""Classical lossless SMIB: equal-area solution versus RK4 first-swing replay."""
import argparse
import json
from math import acos, asin, cos, degrees, pi, sin, sqrt
from pathlib import Path


def analytic(p):
    pm, post = p["mechanical_power_pu"], p["post_fault_pmax_pu"]
    if p["damping_pu"] != 0 or p["fault_pmax_pu"] != 0:
        raise ValueError("This closed-form reference requires zero damping and zero fault transfer")
    d0 = asin(pm / p["pre_fault_pmax_pu"])
    du = pi - asin(pm / post)
    a = (2 * pi * p["frequency_hz"]) * pm / (2 * p["inertia_h_s"])
    dc = acos(cos(du) + pm * (du - d0) / post)
    return d0, du, a, dc, sqrt(2 * (dc - d0) / a)


def exact_response(p, duration):
    d0, du, acceleration, dc, _ = analytic(p)
    pm, post = p["mechanical_power_pu"], p["post_fault_pmax_pu"]
    omega0 = 2 * pi * p["frequency_hz"]
    m = 2 * p["inertia_h_s"] / omega0
    theta = d0 + acceleration * duration**2 / 2
    speed = acceleration * duration

    def kinetic(target):
        return 0.5 * m * speed**2 + pm * (target-theta) + post * (cos(target)-cos(theta))

    if theta < dc:
        lo, hi = max(theta, asin(pm/post)), du
        for _ in range(70):
            mid = (lo + hi) / 2
            if kinetic(mid) > 0:
                lo = mid
            else:
                hi = mid
        return "stable", degrees((lo+hi)/2), 0.0
    return "unstable", degrees(du), sqrt(2 * kinetic(du) / m) / omega0


def rk4(angle, speed, h, k, pm, pmax):
    def acc(delta):
        return k * (pm - pmax * sin(delta))
    a1 = acc(angle)
    v2 = speed + h * a1/2
    a2 = acc(angle + h*speed/2)
    v3 = speed + h * a2/2
    a3 = acc(angle + h*v2/2)
    v4 = speed + h * a3
    a4 = acc(angle + h*v3)
    return (angle + h*(speed + 2*v2 + 2*v3 + v4)/6,
            speed + h*(a1 + 2*a2 + 2*a3 + a4)/6)


def simulate(p, clearing):
    angle, du, _, _, _ = analytic(p)
    pm = p["mechanical_power_pu"]
    omega0 = 2 * pi * p["frequency_hz"]
    k = omega0 / (2*p["inertia_h_s"])
    speed = time = 0.0
    for stop, pmax in [(clearing, p["fault_pmax_pu"]), (p["window_s"], p["post_fault_pmax_pu"])]:
        while time < stop:
            h = min(stop-time, p["step_s"])
            a, v = rk4(angle, speed, h, k, pm, pmax)
            if time >= clearing:
                if speed > 0 >= v:
                    frac = speed / (speed - v)
                    return "stable", degrees(angle + frac*(a-angle)), 0.0
                if angle < du <= a and v > 0:
                    frac = (du-angle) / (a-angle)
                    return "unstable", degrees(du), (speed + frac*(v-speed))/omega0
            time, angle, speed = time+h, a, v
    return "unresolved", degrees(angle), speed/omega0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional new JSON result file")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    p = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    d0, du, _, dc, cct = analytic(p)
    if abs(cct - expected["critical_clearing_s"]) > 1e-10 or abs(degrees(dc) - expected["critical_angle_deg"]) > 1e-9:
        raise ValueError("Analytic critical limit differs from reference")
    rows = []
    for duration, ref in zip(p["clearing_durations_s"], expected["cases"], strict=True):
        analytic_state, analytic_angle, analytic_speed = exact_response(p, duration)
        state, angle, speed = simulate(p, duration)
        if (state != analytic_state or state != ref["state"]
                or duration != ref["clearing_s"]
                or max(abs(angle-analytic_angle), abs(angle-ref["event_angle_deg"])) > p["angle_tolerance_deg"]
                or max(abs(speed-analytic_speed), abs(speed-ref["event_speed_deviation_pu"])) > p["speed_tolerance_pu"]):
            raise ValueError(f"State/angle/speed mismatch for {duration} s")
        rows.append({"clearing_s": duration, "state": state,
                     "event_angle_deg": angle, "event_speed_deviation_pu": speed})
    lo, hi = p["cct_bracket_s"]
    if simulate(p, lo)[0] != "stable" or simulate(p, hi)[0] != "unstable":
        raise ValueError("Numerical CCT bracket must cover stable and unstable clearings")
    while hi - lo > p["cct_tolerance_s"]:
        mid = (lo + hi) / 2
        state = simulate(p, mid)[0]
        if state == "unresolved":
            raise ValueError("Increase the first-swing observation horizon")
        if state == "stable":
            lo = mid
        else:
            hi = mid
    if not lo <= cct <= hi:
        raise ValueError("Numerical CCT bracket excludes the equal-area CCT")
    report = {"initial_angle_deg": degrees(d0), "post_unstable_angle_deg": degrees(du),
              "critical_angle_deg": degrees(dc), "critical_clearing_s": cct,
              "numerical_cct_bracket_s": [lo, hi], "cases": rows}
    print(json.dumps(report, indent=2))
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
