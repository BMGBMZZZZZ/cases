"""Periodic AI-training load swings in a local area that oscillates against the main grid.

Linearized local-area model: 2H dw/dt = -(dP_load - P_bess) - K_s d - D w, dd/dt = w0 w, import = -K_s d.
K_s and D follow from the specified mode frequency and damping ratio. The BESS follows the load swing
through a first-order lag. References: exact phasors for sine swings; the exact half-wave-symmetric periodic
solution (matrix exponential) for square swings; closed forms for BESS power and energy. Independent check:
fixed-step RK4 from rest to periodic steady state. Standard library only.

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


class Area:
    def __init__(self, case):
        a = case["area"]
        self.f0 = case["frequency_hz"]
        self.w0 = 2 * math.pi * self.f0
        self.h, self.base = a["inertia_h_s"], a["base_mva"]
        self.wn = 2 * math.pi * a["mode_hz"]
        self.zeta = a["damping_ratio"]
        self.ks = 2 * self.h * self.wn ** 2 / self.w0
        self.d = 4 * self.h * self.zeta * self.wn
        self.tb = case["bess"]["response_time_constant_s"]

    def matrices(self, bess):
        """x = [delta (rad), w (pu), p_bess (pu)]; input u = load swing (pu)."""
        a = [[0.0, self.w0, 0.0],
             [-self.ks / (2 * self.h), -self.d / (2 * self.h), 1 / (2 * self.h) if bess else 0.0],
             [0.0, 0.0, -1 / self.tb]]
        b = [0.0, -1 / (2 * self.h), 1 / self.tb if bess else 0.0]
        return a, b

    def outputs(self, x, u):
        """Import (MW), rotor angle (deg), frequency deviation (mHz), BESS power (MW), net load swing (MW)."""
        return (-self.ks * x[0] * self.base, math.degrees(x[0]), x[1] * self.f0 * 1000,
                x[2] * self.base, (u - x[2]) * self.base)


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def mat_vec(a, v):
    return [sum(a[i][k] * v[k] for k in range(3)) for i in range(3)]


def expm(a, t):
    """exp(A t) for a 3 x 3 matrix by scaling and squaring of a Taylor series."""
    m = [[a[i][j] * t for j in range(3)] for i in range(3)]
    norm = max(sum(abs(v) for v in row) for row in m)
    s = max(0, int(math.ceil(math.log2(norm / 0.25))) if norm > 0.25 else 0)
    m = [[v / 2 ** s for v in row] for row in m]
    result = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    term = [row[:] for row in result]
    for k in range(1, 25):
        term = [[v / k for v in row] for row in mat_mul(term, m)]
        result = [[result[i][j] + term[i][j] for j in range(3)] for i in range(3)]
    for _ in range(s):
        result = mat_mul(result, result)
    return result


def solve3(a, b):
    """Solve a 3 x 3 linear system by Gaussian elimination with partial pivoting."""
    m = [row[:] + [v] for row, v in zip(a, b)]
    for i in range(3):
        p = max(range(i, 3), key=lambda r: abs(m[r][i]))
        m[i], m[p] = m[p], m[i]
        for r in range(3):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i])]
    return [m[i][3] / m[i][i] for i in range(3)]


def square_periodic(area, bess, amplitude_pu, period):
    """Exact half-wave symmetric periodic solution: x(t) = e^{At}(x0 + c) - c on the half with u = +U."""
    a, b = area.matrices(bess)
    if not bess:  # keep the matrix regular; the unused BESS state stays at zero
        a[2][2] = -1.0
    c = solve3(a, [v * amplitude_pu for v in b])
    e = expm(a, period / 2)
    i_plus_e = [[(1.0 if i == j else 0.0) + e[i][j] for j in range(3)] for i in range(3)]
    i_minus_e_c = [c[i] - sum(e[i][k] * c[k] for k in range(3)) for i in range(3)]
    x0 = solve3(i_plus_e, i_minus_e_c)
    shift = [x0[i] + c[i] for i in range(3)]

    def state(t):
        return [v - w for v, w in zip(mat_vec(expm(a, t), shift), c)]

    return state, (x0, c, a)


def golden(f, lo, hi):
    g = (math.sqrt(5) - 1) / 2
    x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
    for _ in range(80):
        if f(x1) > f(x2):
            hi = x2
        else:
            lo = x1
        x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
    return (lo + hi) / 2


def square_amplitudes(area, bess, amplitude_pu, period):
    """Max |y| over the half period (the other half is its negative), for import, angle, frequency, BESS power."""
    state, (x0, c, a) = square_periodic(area, bess, amplitude_pu, period)
    half, n = period / 2, 3000
    phi = expm(a, half / n)
    grid, x = [], x0[:]
    for k in range(n + 1):
        grid.append(area.outputs(x, amplitude_pu))
        x = [v - w for v, w in zip(mat_vec(phi, [x[i] + c[i] for i in range(3)]), c)]
    out = []
    for index in range(4):
        values = [abs(g[index]) for g in grid]
        k = max(range(n + 1), key=values.__getitem__)
        y = lambda t: abs(area.outputs(state(t), amplitude_pu)[index])
        lo, hi = half * max(0, k - 1) / n, half * min(n, k + 1) / n
        out.append(max(values[k], y(golden(y, lo, hi))))
    return out


def reference(case, area, spec):
    amp = case["load"]["swing_amplitude_mw"] / area.base
    period, bess = spec["period_s"], spec["bess"]
    omega = 2 * math.pi / period
    if spec["waveform"] == "sine":
        s = 1j * omega
        gb = 1 / (1 + s * area.tb) if bess else 0.0
        net = amp * (1 - gb)
        delta = -net * area.w0 / (2 * area.h * s * s + area.d * s + area.ks * area.w0)
        imp, ang, freq = abs(area.ks * delta) * area.base, math.degrees(abs(delta)), abs(s * delta / area.w0) * area.f0 * 1000
        p_bess = abs(amp * gb) * area.base
        energy = 2 * p_bess / omega
        net_peak = abs(net) * area.base
    else:
        imp, ang, freq, p_bess = square_amplitudes(area, bess, amp, period)
        # First-order lag of a +/-A square wave: p(t) = A + (p0 - A) e^(-t/Tb) on the positive half, p0 = -A tanh(a/2).
        # The energy swing integrates p between its zero crossings t* and t* + T/2 (half-wave symmetry).
        a_ratio = period / (2 * area.tb)
        mw = amp * area.base
        p0 = -mw * math.tanh(a_ratio / 2)
        t_zero = area.tb * math.log((mw - p0) / mw)
        energy = (mw * period / 2 + (p0 - mw) * area.tb * (1 - math.exp(-a_ratio))
                  - 2 * mw * t_zero - 2 * p0 * area.tb) if bess else 0.0
        if bess:
            p_bess = -p0
        net_peak = mw * (1 + math.tanh(a_ratio / 2)) if bess else mw
    load_mw = case["load"]["swing_amplitude_mw"]
    return {"import_amplitude_mw": imp, "amplification": imp / load_mw, "rotor_angle_amplitude_deg": ang,
            "frequency_amplitude_mhz": freq, "net_load_peak_mw": net_peak,
            "bess_power_amplitude_mw": p_bess if bess else 0.0, "bess_energy_swing_mj": energy if bess else 0.0}


def rk4(case, area, spec):
    amp = case["load"]["swing_amplitude_mw"] / area.base
    a, b = area.matrices(spec["bess"])
    h, horizon, period = case["integration"]["step_s"], case["integration"]["horizon_s"], spec["period_s"]
    n, per = int(round(horizon / h)), int(round(period / h))
    omega = 2 * math.pi / period

    def u_at(k, frac):
        if spec["waveform"] == "sine":
            return amp * math.sin(omega * (k + frac) * h)
        return amp if (k % per) < per // 2 else -amp  # square edges sit on the grid

    def f(x, u):
        return [sum(a[i][j] * x[j] for j in range(3)) + b[i] * u for i in range(3)]

    x, e = [0.0, 0.0, 0.0], 0.0
    window = []
    for k in range(n):
        u1, u2, u4 = u_at(k, 0), u_at(k, 0.5), u_at(k, 1.0 if spec["waveform"] == "sine" else 0)
        k1 = f(x, u1)
        k2 = f([x[i] + h / 2 * k1[i] for i in range(3)], u2)
        k3 = f([x[i] + h / 2 * k2[i] for i in range(3)], u2)
        k4 = f([x[i] + h * k3[i] for i in range(3)], u4)
        p_stages = (x[2], x[2] + h / 2 * k1[2], x[2] + h / 2 * k2[2], x[2] + h * k3[2])
        e += h / 6 * (p_stages[0] + 2 * p_stages[1] + 2 * p_stages[2] + p_stages[3])
        x = [x[i] + h / 6 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) for i in range(3)]
        if k >= n - per:
            window.append((area.outputs(x, u_at(k + 1, 0) if spec["waveform"] == "sine" else u_at(k, 0)), e))
    kinks = {i for i in range(len(window)) if spec["waveform"] == "square" and (n - per + i + 1) % (per // 2) == 0}

    def extreme(values, sign):
        """Parabolic refinement of the sampled extreme unless it sits on a square-wave edge (a kink)."""
        k = max(range(len(values)), key=lambda i: sign * values[i])
        if k in kinks or k == 0 or k == len(values) - 1:
            return values[k]
        y0, y1, y2 = values[k - 1], values[k], values[k + 1]
        denom = y0 - 2 * y1 + y2
        return y1 - (y2 - y0) ** 2 / (8 * denom) if denom else y1

    series = [[w[0][idx] for w in window] for idx in range(4)] + [[w[1] * area.base for w in window]]
    amp = [(extreme(v, 1) - extreme(v, -1)) / 2 for v in series[:4]]
    return {"import_amplitude_mw": amp[0], "rotor_angle_amplitude_deg": amp[1], "frequency_amplitude_mhz": amp[2],
            "bess_power_amplitude_mw": amp[3], "bess_energy_swing_mj": extreme(series[4], 1) - extreme(series[4], -1)}


def pcc_voltage(case):
    pcc, load = case["pcc"], case["load"]
    e = pcc["voltage_kv"]
    zabs = e ** 2 / pcc["short_circuit_mva"]
    x = zabs / math.sqrt(1 + pcc["r_over_x"] ** 2)
    z = complex(pcc["r_over_x"] * x, x)
    q_ratio = math.tan(math.acos(pcc["cos_phi"]))

    def voltage(p):
        c = z * complex(p, p * q_ratio).conjugate()
        bq = 2 * c.real - e * e
        return math.sqrt((-bq + math.sqrt(bq * bq - 4 * abs(c) ** 2)) / 2)

    low, high = voltage(load["mean_mw"] + load["swing_amplitude_mw"]), voltage(load["mean_mw"] - load["swing_amplitude_mw"])
    return {"voltage_low_load_kv": high, "voltage_high_load_kv": low, "change_percent": (high - low) / e * 100,
            "changes_per_hour": {name: 2 * 3600 / spec["period_s"] for name, spec in case["scenarios"].items()}}


def solve(case):
    area = Area(case)
    scenarios, worst = {}, 0.0
    for name, spec in case["scenarios"].items():
        ref = reference(case, area, spec)
        sim = rk4(case, area, spec)
        for key, value in sim.items():
            scale = max(1.0, abs(ref[key]))
            worst = max(worst, abs(value - ref[key]) / scale)
        scenarios[name] = ref
    model = {"synchronizing_coefficient_pu_per_rad": area.ks, "damping_pu": area.d,
             "resonant_amplification": 1 / (2 * area.zeta)}
    return {"model": model, "scenarios": scenarios, "pcc": pcc_voltage(case)}, worst


def compare(expected, actual, tol, path=()):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise ValueError(f"{'/'.join(path)}: result keys differ")
        for key in expected:
            compare(expected[key], actual[key], tol, path + (key,))
    else:
        key = path[-1] if path[-2] != "changes_per_hour" else "changes_per_hour"
        suffix = next((s for s in ("mw", "deg", "mhz", "mj", "kv", "percent") if key.endswith("_" + s)), None)
        limit = {"kv": tol["mw"], None: tol["ratio"]}.get(suffix, tol.get(suffix, tol["ratio"]))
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
        print("PASS: external results match oscillation amplitudes, BESS duty and PCC voltage change")
        return
    actual, worst = solve(case)
    compare(expected, actual, case["tolerance"])
    if worst > 5e-6:  # RK4 truncation with a 4 ms step against the 50 ms BESS lag
        raise ArithmeticError(f"reference and RK4 differ by {worst:.3g} (relative)")
    for name, r in actual["scenarios"].items():
        print(f"{name:28s} import {r['import_amplitude_mw']:8.2f} MW (x{r['amplification']:.3f}) "
              f"angle {r['rotor_angle_amplitude_deg']:6.3f} deg  df {r['frequency_amplitude_mhz']:7.2f} mHz  "
              f"BESS {r['bess_power_amplitude_mw']:6.1f} MW / {r['bess_energy_swing_mj']:6.1f} MJ")
    print(f"PCC voltage change {actual['pcc']['change_percent']:.4f} % | PASS: 5 scenarios; reference vs RK4 max "
          f"relative difference {worst:.2e}")


if __name__ == "__main__":
    main()
