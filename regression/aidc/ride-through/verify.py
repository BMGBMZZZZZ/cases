"""AIDC facilities in a reclosing dip sequence: UPS ride-through or transfer, and the system frequency response.

Load behaviour follows explicit per-facility rules: disturbance counter, return delay and UPS walk-in ramp.
Frequency follows a low-order system frequency response model with a reheat turbine (Anderson-Mirheydar
structure). It is solved in closed form by residues and independently by fixed-step RK4. Standard library only.

Usage: python verify.py [--results other-engine.json]
"""
import argparse
import cmath
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def clean(x):
    return 0.0 if abs(x) < 1e-12 else x


def facility_inputs(case, scenario):
    """Per-facility events and the aggregate load change as steps (t, dP) and ramps (t, slope), in MW."""
    rules, spec = case["facility_rules"], case["scenarios"][scenario]
    dips = [d for d in sorted(case["dips"], key=lambda d: d["start_s"])
            if d["voltage_pu"] < rules["disturbance_voltage_pu"] and d["duration_s"] >= rules["disturbance_min_duration_s"]]
    steps, ramps, report = [], [], {}
    for name, fac in spec["facilities"].items():
        p, limit = fac["p_mw"], fac["transfer_after_count"]
        level_at = lambda t, ramp: 0.0 if ramp is None or t <= ramp[0] else min(p, (t - ramp[0]) * p / spec["walk_in_s"])
        history, ramp, transfer, level = [], None, None, p
        for dip in dips:
            ts, te = dip["start_s"], dip["start_s"] + dip["duration_s"]
            if transfer is not None:
                continue
            history.append(ts)
            count = sum(1 for h in history if ts - h <= rules["count_window_s"])
            if ramp is not None:
                level = level_at(ts, ramp)
                if ts > ramp[0]:  # stop the ramp where it is; the scheduled end is cancelled by an opposite ramp
                    slope = p / spec["walk_in_s"]
                    ramps += [(ramp[0], slope), (min(ts, ramp[1]), -slope)]
                ramp = None
            if level > 0:
                steps.append((ts, -level))
            level = 0.0
            if limit is not None and count >= limit:
                transfer = ts
                continue
            ramp = (te + spec["return_delay_s"], te + spec["return_delay_s"] + spec["walk_in_s"])
        if ramp is not None:
            slope = p / spec["walk_in_s"]
            ramps += [(ramp[0], slope), (ramp[1], -slope)]
        report[name] = {"disturbances": len(history), "transfer_s": transfer,
                        "final_mw": 0.0 if transfer is not None else p}
    return steps, ramps, report


class SFR:
    """Delta omega (pu) for a load change dP (pu, + = more load): -R(1 + T_R s) / Q(s)."""

    def __init__(self, s):
        self.h, self.r, self.d = s["inertia_h_s"], s["droop_r_pu"], s["damping_d_pu"]
        self.km, self.fh, self.tr = s["mechanical_gain_km"], s["hp_fraction_fh"], s["reheat_time_constant_s"]
        self.a2 = 2 * self.h * self.r * self.tr
        self.a1 = 2 * self.h * self.r + self.d * self.r * self.tr + self.km * self.fh * self.tr
        self.a0 = self.d * self.r + self.km
        root = cmath.sqrt(self.a1 ** 2 - 4 * self.a2 * self.a0)
        self.poles = [(-self.a1 + root) / (2 * self.a2), (-self.a1 - root) / (2 * self.a2)]

    def step(self, t):
        if t <= 0:
            return 0.0
        total = 1 / self.a0 + sum((1 + self.tr * p) * cmath.exp(p * t) / (p * (2 * self.a2 * p + self.a1)) for p in self.poles)
        return -self.r * total.real

    def ramp(self, t):
        if t <= 0:
            return 0.0
        total = (self.tr / self.a0 - self.a1 / self.a0 ** 2 + t / self.a0
                 + sum((1 + self.tr * p) * cmath.exp(p * t) / (p * p * (2 * self.a2 * p + self.a1)) for p in self.poles))
        return -self.r * total.real

    def derivatives(self, w, z, load):
        dw = (-(self.km / self.r) * (self.fh * w + (1 - self.fh) * z) - load - self.d * w) / (2 * self.h)
        return dw, (w - z) / self.tr


def closed_form(model, steps, ramps, base, f0):
    def df(t):
        return f0 * (sum(dp / base * model.step(t - ts) for ts, dp in steps)
                     + sum(slope / base * model.ramp(t - ts) for ts, slope in ramps))
    return df


def rk4(model, steps, ramps, base, f0, horizon, h):
    """Fixed-step RK4. Steps act from the start of the interval in which they occur (integer-ms bookkeeping)."""
    n = int(round(horizon / h))
    step_index = [(int(round(ts / h)), dp / base) for ts, dp in steps]
    w = z = 0.0
    trace = [0.0]
    for k in range(n):
        t0 = k * h
        jump = sum(dp for i, dp in step_index if i <= k)

        def load(t):
            return jump + sum(slope / base * max(0.0, t - ts) for ts, slope in ramps)

        k1 = model.derivatives(w, z, load(t0))
        k2 = model.derivatives(w + h / 2 * k1[0], z + h / 2 * k1[1], load(t0 + h / 2))
        k3 = model.derivatives(w + h / 2 * k2[0], z + h / 2 * k2[1], load(t0 + h / 2))
        k4 = model.derivatives(w + h * k3[0], z + h * k3[1], load(t0 + h))
        w += h / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
        z += h / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
        trace.append(f0 * w)
    return trace


def golden_extreme(f, lo, hi, sign, iterations=90):
    g = (math.sqrt(5) - 1) / 2
    c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    for _ in range(iterations):
        if sign * f(c) > sign * f(d):
            hi = d
        else:
            lo = c
        c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    return (lo + hi) / 2


def solve(case):
    model, s = SFR(case["system"]), case["system"]
    base, f0, h, horizon = s["base_mw"], case["frequency_hz"], case["integration_step_s"], case["horizon_s"]
    out, worst = {}, 0.0
    for scenario in case["scenarios"]:
        steps, ramps, report = facility_inputs(case, scenario)
        df = closed_form(model, steps, ramps, base, f0)
        trace = rk4(model, steps, ramps, base, f0, horizon, h)
        samples = {}
        for t in case["sample_times_s"]:
            value = df(t)
            worst = max(worst, abs(value - trace[int(round(t / h))]))
            samples[f"{t:g}"] = clean(value)
        k_peak = max(range(len(trace)), key=lambda k: trace[k])
        t_peak = golden_extreme(df, max(0.0, (k_peak - 1) * h), min(horizon, (k_peak + 1) * h), 1)
        if not 0 <= df(t_peak) - trace[k_peak] < 1e-6:  # the 1 ms grid can only undershoot the true peak slightly
            raise ArithmeticError(f"{scenario}: closed-form peak and RK4 grid peak disagree")
        band = case["limits"]["frequency_deviation_hz"]
        above = 0.0
        for k in range(len(trace) - 1):
            if (trace[k] > band) != (trace[k + 1] > band):
                lo, hi = k * h, (k + 1) * h
                for _ in range(60):
                    mid = (lo + hi) / 2
                    if (df(mid) > band) == (trace[k] > band):
                        lo = mid
                    else:
                        hi = mid
                above += -(lo + hi) / 2 if trace[k + 1] > band else (lo + hi) / 2
        first = min(ts for ts, _ in steps)
        initial = sum(dp for ts, dp in steps if ts == first) / base
        final_mw = sum(dp for _, dp in steps) + sum(
            slope * (end - start) for (start, slope), (end, _) in zip(ramps[::2], ramps[1::2]))
        load_change = lambda t: sum(dp for ts, dp in steps if ts <= t) + sum(sl * max(0.0, t - ts) for ts, sl in ramps)
        out[scenario] = {
            "facilities": report,
            "load_change_mw": {f"{t:g}": clean(load_change(t)) for t in case["sample_times_s"]},
            "final_load_change_mw": final_mw,
            "frequency_deviation_hz": samples,
            "peak_hz": df(t_peak), "peak_time_s": t_peak,
            "initial_rocof_hz_per_s": -initial / (2 * model.h) * f0,
            "steady_state_hz": clean(-model.r * (final_mw / base) / model.a0 * f0),
            "above_reference_band_s": above}
    model_info = {"natural_frequency_rad_s": math.sqrt(model.a0 / model.a2),
                  "damping_ratio": model.a1 / (2 * math.sqrt(model.a0 * model.a2)),
                  "steady_state_gain_hz_per_mw": -model.r / model.a0 / base * f0}
    return {"model": model_info, "scenarios": out}, worst


def compare(expected, actual, tol, path=()):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise ValueError(f"{'/'.join(path)}: result keys differ")
        for key in expected:
            compare(expected[key], actual[key], tol, path + (key,))
    elif expected is None or isinstance(expected, (str, bool)):
        if actual != expected or type(actual) is not type(expected):
            raise ValueError(f"{'/'.join(path)}: expected {expected!r}, got {actual!r}")
    else:
        names = list(path)
        if any(n.endswith("_hz") or n.endswith("_hz_per_s") for n in names[-2:]):
            limit = tol["hz"]
        elif any(n.endswith("_mw") for n in names[-2:]):
            limit = tol["mw"]
        elif names[-1].endswith("_s"):
            limit = tol["s"]
        else:
            limit = tol["ratio"]
        if (isinstance(actual, bool) or not isinstance(actual, (int, float))
                or not math.isfinite(actual) or abs(actual - expected) > limit):
            raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="compare another engine's JSON laid out like expected.json")
    args = parser.parse_args()
    case, expected = read(HERE / "case.json"), read(HERE / "expected.json")
    if args.results:
        compare(expected, read(args.results), case["tolerance"])
        print("PASS: external results match facility events and frequency response")
        return
    actual, worst = solve(case)
    compare(expected, actual, case["tolerance"])
    if worst > case["tolerance"]["hz"]:
        raise ArithmeticError(f"closed form and RK4 differ by {worst:.3g} Hz")
    for name, r in actual["scenarios"].items():
        transfers = ", ".join(f"{k}@{v['transfer_s']:g}s" for k, v in r["facilities"].items() if v["transfer_s"] is not None)
        print(f"{name:12s} peak {r['peak_hz']:+.4f} Hz at {r['peak_time_s']:.2f} s, final {r['final_load_change_mw']:+.0f} MW "
              f"-> {r['steady_state_hz']:+.4f} Hz | above {case['limits']['frequency_deviation_hz']} Hz for "
              f"{r['above_reference_band_s']:.2f} s | transfers: {transfers or 'none'}")
    print(f"PASS: {len(actual['scenarios'])} scenarios; closed form vs RK4 max difference {worst:.2e} Hz")


if __name__ == "__main__":
    main()
