"""Starting a 10 kV induction motor in an island fed by a current-limited grid-forming battery inverter.

Quasi-static (dynamic) motor-starting method of IEEE 3002.7-2018: the network is solved as phasors at each rotor
speed, the motor is a double-cage equivalent circuit, and the rotor follows 2H dw/dt = Te - TL. Frequency stays at
50 Hz and every source keeps the internal EMF it had before the start. The grid-forming PCS is a voltage source
behind its coupling impedance until its output current reaches the limit and a current source at the limit beyond;
constant-power loads can then leave no operating point at all.

Two independent solutions, standard library only:
  1. reference: t = integral of 2H dw / (Te - TL) over rotor speed, adaptive Simpson between mode breakpoints;
  2. check: RK4 in time with event location at every mode change and at the target speed.
--pandapower solves the locked-rotor and post-start operating points of the voltage-source cases as power flows.
--results compares the values another engine provides (a subset is allowed).

Usage: python verify.py [--results other-engine.json] [--pandapower]
"""
import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SQRT3 = math.sqrt(3)
SCAN = 0.005  # p.u. step when bracketing the highest voltage root


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def zpar(a, b):
    return a * b / (a + b)


def refine(f, lo, hi, flo, fhi):
    """Root of f in [lo, hi] with f(lo) <= 0 < f(hi), Illinois false position."""
    side = 0
    x = lo
    for _ in range(200):
        x = hi - fhi * (hi - lo) / (fhi - flo)
        if not lo < x < hi:
            x = 0.5 * (lo + hi)
        fx = f(x)
        if fx > 0:
            hi, fhi = x, fx
            if side == 1:
                flo *= 0.5
            side = 1
        else:
            lo, flo = x, fx
            if side == -1:
                fhi *= 0.5
            side = -1
        if hi - lo <= 4e-16 * hi or fx == 0:
            break
    return x


def highest_root(f, v_hi, v_lo=1e-3, step=SCAN):
    """Highest root of f below v_hi, where f > 0 above the root; None if f stays positive down to v_lo."""
    a, fa = v_hi, f(v_hi)
    if fa <= 0:
        raise ArithmeticError("the scan must start above the root")
    while a > v_lo:
        b = max(v_lo, a - step)
        fb = f(b)
        if fb <= 0:
            return refine(f, b, a, fb, fa)
        a, fa = b, fb
    return None


def golden_min(f, a, b, iterations=80):
    g = (math.sqrt(5) - 1) / 2
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(iterations):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = f(d)
    return (c, fc) if fc < fd else (d, fd)


class Motor:
    """Double-cage induction motor; impedances, currents and torque in p.u. of its own base."""

    def __init__(self, data):
        c = data["circuit_pu"]
        self.zs = complex(c["rs"], c["xs"])
        self.xm, self.r1, self.x1, self.r2, self.x2 = c["xm"], c["r1"], c["x1"], c["r2"], c["x2"]
        self.h = data["h_s"]
        self.t_r = self.torque(data["rated_slip"], 1.0)
        self.i_lr = abs(1 / self.z(1.0))

    def z(self, s):
        return self.zs + zpar(1j * self.xm, zpar(complex(self.r1 / s, self.x1), complex(self.r2 / s, self.x2)))

    def torque(self, s, vt):
        """Air-gap power = electromagnetic torque in p.u. of base power over synchronous speed."""
        em = abs(vt - self.zs * vt / self.z(s)) ** 2
        return em * (self.r1 / s / abs(complex(self.r1 / s, self.x1)) ** 2
                     + self.r2 / s / abs(complex(self.r2 / s, self.x2)) ** 2)

    def performance(self, data):
        s_r = data["rated_slip"]
        i_r, i_lr = 1 / self.z(s_r), 1 / self.z(1.0)
        s_b, t_b = golden_min(lambda s: -self.torque(s, 1.0), 1e-4, 0.5)
        p_mech = self.t_r * (1 - s_r)
        return {"rated_current_pu": abs(i_r), "rated_power_factor": i_r.real / abs(i_r),
                "rated_mechanical_power_mw": p_mech * data["s_base_mva"], "copper_loss_efficiency": p_mech / i_r.real,
                "rated_torque_pu": self.t_r, "locked_rotor_current_ratio": abs(i_lr) / abs(i_r),
                "locked_rotor_power_factor": i_lr.real / abs(i_lr),
                "locked_rotor_torque_ratio": self.torque(1.0, 1.0) / self.t_r,
                "breakdown_slip": s_b, "breakdown_torque_ratio": -t_b / self.t_r,
                "no_load_current_pu": 1 / abs(self.zs + 1j * self.xm)}


class Island:
    """One scenario: source, static ZIP loads at the 10 kV bus and the motor branch, in p.u. of the system base."""

    def __init__(self, case, name):
        sc, base = case["scenarios"][name], case["base"]
        self.case, self.name, self.spec = case, name, sc
        self.sb = base["s_mva"]
        self.i_base_ka = self.sb / (SQRT3 * base["u_kv"])
        z_base = base["u_kv"] ** 2 / self.sb
        kind = sc["source"]
        src = case["sources"][kind]
        if kind == "grid":
            z = self.sb / src["s_sc_mva"]
            x = z / math.sqrt(1 + src["r_over_x"] ** 2)
            self.zs, self.i_rated = complex(src["r_over_x"] * x, x), None
        else:
            self.zs = complex(src["r_pu"], src["x_pu"]) * self.sb / src["s_r_mva"]
            self.i_rated = src["s_r_mva"] / self.sb
        self.i_lim = sc["current_limit_pu"] * self.i_rated if "current_limit_pu" in sc else None
        loads = sc.get("loads", case["loads"])
        self.p0, self.q0 = loads["p_mw"] / self.sb, loads["q_mvar"] / self.sb
        self.zip_p, self.zip_q = loads["zip_p"], loads["zip_q"]
        m = case["motor"]
        if m["u_r_kv"] != base["u_kv"]:
            raise ValueError("the motor rated voltage must equal the base voltage")
        self.motor = Motor(m)
        self.km = self.sb / m["s_base_mva"]  # motor-p.u. impedance -> system p.u.; system-p.u. current -> motor p.u.
        self.zf = complex(*m["feeder_ohm"]) / z_base
        self.starter = sc["starter"]
        self.i_ss = self.starter["current_limit_pu"] / self.km if self.starter["kind"] == "soft" else None
        self.torque_spec = case["load_torque"][sc["load_torque"]]
        i0 = self.i_load(1.0)
        if self.i_lim is not None and abs(i0) > self.i_lim:
            raise ValueError(f"{name}: the loads exceed the current limit before the start")
        self.e = abs(1.0 + self.zs * i0)  # internal EMF that holds the bus at 1.0 p.u. before the start

    def i_load(self, v, extra=0j):
        a, b, c = self.zip_p
        p = self.p0 * (a * v * v + b * v + c) + extra.real
        a, b, c = self.zip_q
        q = self.q0 * (a * v * v + b * v + c) + extra.imag
        return complex(p, -q) / v

    def load_torque(self, omega):
        spec = self.torque_spec
        if spec["kind"] == "quadratic":
            ratio = spec["breakaway"] + (spec["at_synchronous_speed"] - spec["breakaway"]) * omega * omega
        else:
            ratio = spec["value"]
        return ratio * self.motor.t_r

    def currents(self, v, s):
        """Source current, motor-branch current (system p.u.) and whether the soft starter is limiting."""
        y = 1 / (self.zf + self.motor.z(s) * self.km)
        im, limiting = v * y, False
        if self.i_ss is not None and abs(im) > self.i_ss:
            im, limiting = im * (self.i_ss / abs(im)), True
        return self.i_load(v) + im, im, limiting

    def point(self, v, s, mode):
        it, im, limiting = self.currents(v, s)
        vt = abs(im * self.motor.z(s) * self.km)
        return {"v": v, "mode": mode, "it": it, "i_motor": abs(im) * self.km, "vt": vt, "soft": limiting,
                "te": self.motor.torque(s, vt), "p": v * it.real,
                "over": self.i_rated is not None and abs(it) > self.i_rated * (1 + 1e-12)}

    def f_voltage(self, s):
        return lambda v: abs(v + self.zs * self.currents(v, s)[0]) - self.e

    def f_limit(self, s):
        return lambda v: abs(self.currents(v, s)[0]) - self.i_lim

    def solve(self, omega):
        """Operating point at rotor speed omega, or None when no operating point exists."""
        s = 1.0 - omega
        vv = highest_root(self.f_voltage(s), self.e + 0.1)
        if vv is None:
            return None
        if self.i_lim is None or abs(self.currents(vv, s)[0]) <= self.i_lim:
            return self.point(vv, s, "voltage")
        vc = highest_root(self.f_limit(s), vv)
        return None if vc is None else self.point(vc, s, "limit")

    def solve_near(self, omega, previous):
        """Same operating point, bracketed from the previous one (used by the time-domain check)."""
        s = 1.0 - omega
        f = self.f_limit(s) if previous["mode"] == "limit" else self.f_voltage(s)
        hi = previous["v"] + 0.01
        if f(hi) > 0:
            v = highest_root(f, hi, v_lo=max(1e-3, previous["v"] - 0.2), step=0.002)
            if v is not None:
                if previous["mode"] == "voltage" and (self.i_lim is None or abs(self.currents(v, s)[0]) <= self.i_lim):
                    return self.point(v, s, "voltage")
                if previous["mode"] == "limit" and abs(v + self.zs * self.currents(v, s)[0]) <= self.e:
                    return self.point(v, s, "limit")
        return self.solve(omega)

    def net_torque(self, op, omega):
        return op["te"] - self.load_torque(omega)

    @staticmethod
    def flags(op):
        return op["mode"], op["soft"], op["over"]


def simpson(f, a, b, tol, fa=None, fm=None, fb=None, depth=0):
    """Adaptive Simpson integration of a vector-valued f (returns a list)."""
    m = 0.5 * (a + b)
    fa = f(a) if fa is None else fa
    fb = f(b) if fb is None else fb
    fm = f(m) if fm is None else fm
    whole = [(b - a) / 6 * (x + 4 * y + z) for x, y, z in zip(fa, fm, fb)]
    lm, rm = 0.5 * (a + m), 0.5 * (m + b)
    flm, frm = f(lm), f(rm)
    left = [(m - a) / 6 * (x + 4 * y + z) for x, y, z in zip(fa, flm, fm)]
    right = [(b - m) / 6 * (x + 4 * y + z) for x, y, z in zip(fm, frm, fb)]
    error = max(abs(l + r - w) for l, r, w in zip(left, right, whole))
    if depth > 40 or error <= 15 * tol:
        return [l + r + (l + r - w) / 15 for l, r, w in zip(left, right, whole)]
    return [x + y for x, y in zip(simpson(f, a, m, tol / 2, fa, flm, fm, depth + 1),
                                  simpson(f, m, b, tol / 2, fm, frm, fb, depth + 1))]


def breakpoints(island, lo, hi, grid=400):
    """Speeds in (lo, hi) where the source mode, the soft-starter limit or the over-rated flag changes."""
    points = []
    omegas = [lo + (hi - lo) * k / grid for k in range(grid + 1)]
    flags = [Island.flags(island.solve(w)) for w in omegas]
    for a, b, fa, fb in zip(omegas, omegas[1:], flags, flags[1:]):
        if fa != fb:
            for _ in range(60):
                m = 0.5 * (a + b)
                if Island.flags(island.solve(m)) == fa:
                    a = m
                else:
                    b = m
            points.append(0.5 * (a + b))
    return points


def stall_speed(island, target, grid=400):
    """Lowest speed below the target where the net torque vanishes, or None."""
    if island.net_torque(island.solve(0.0), 0.0) <= 0:
        return 0.0
    omegas = [target * k / grid for k in range(grid + 1)]
    for a, b in zip(omegas, omegas[1:]):
        if island.net_torque(island.solve(b), b) <= 0:
            for _ in range(60):
                m = 0.5 * (a + b)
                if island.net_torque(island.solve(m), m) > 0:
                    a = m
                else:
                    b = m
            return 0.5 * (a + b)
    return None


def pcs_multiples(island, targets):
    """PCS current multiples at locked rotor for a bus voltage target, for an operating point to exist, and for
    breakaway; None when the coupling impedance alone already keeps the bus below the target."""
    s, rated = 1.0, island.i_rated
    current = lambda v: abs(island.currents(v, s)[0])
    vv = highest_root(island.f_voltage(s), island.e + 0.1)
    v_min, i_min = golden_min(current, 1e-3, vv)
    out = {"operating_point": i_min / rated}
    for target in targets:
        out[f"bus_{target:.2f}_pu"] = (max(current(target), i_min) / rated) if target <= vv else None
    # breakaway: terminal voltage at which locked-rotor torque equals the breakaway load torque
    vt_needed = math.sqrt(island.load_torque(0.0) / island.motor.torque(1.0, 1.0))
    ratio = abs(island.motor.z(1.0) * island.km / (island.zf + island.motor.z(1.0) * island.km))
    v_needed = vt_needed / ratio
    out["breakaway"] = (max(current(v_needed), i_min) / rated) if v_needed <= vv else None
    return out


def reference(island, crit):
    """Speed-domain solution of one scenario."""
    target = crit["acceleration_speed_pu"]
    rated_i, h = island.i_rated, island.motor.h
    op0 = island.solve(0.0)
    out = {"status": None, "locked_rotor": None, "v_bus_min_pu": None, "v_motor_min_pu": None,
           "acceleration_time_s": None, "limit_time_s": None, "over_rated_time_s": None, "source_current_max_ka": None,
           "source_current_max_pu": None, "source_p_max_mw": None, "motor_i2t_ratio": None, "final_slip": None,
           "stall_speed_pu": None, "pcs_trip_s": None, "motor_thermal_trip_s": None}
    if op0 is None:
        out["status"] = "no_operating_point"
        return out
    out["locked_rotor"] = {"mode": op0["mode"], "v_bus_pu": op0["v"], "v_motor_pu": op0["vt"],
                           "source_current_ka": abs(op0["it"]) * island.i_base_ka,
                           "source_current_pu": abs(op0["it"]) / rated_i if rated_i else None,
                           "motor_current_pu": op0["i_motor"], "torque_ratio": op0["te"] / island.motor.t_r,
                           "load_torque_ratio": island.load_torque(0.0) / island.motor.t_r}
    stall = stall_speed(island, target)
    end = target if stall is None else stall
    cuts = [0.0] + (breakpoints(island, 0.0, end) if end > 0 else []) + [end]
    # extremes over the speed range: grid, breakpoints and a golden-section refinement inside each segment
    samples = sorted(set(cuts + [end * k / 400 for k in range(401)]))
    ops = {w: island.solve(w) for w in samples}

    def extreme(key, sign):
        best_w = min(samples, key=lambda w: sign * key(ops[w]))
        best = key(ops[best_w])
        k = samples.index(best_w)
        lo, hi = samples[max(0, k - 1)], samples[min(len(samples) - 1, k + 1)]
        if hi > lo:
            w, val = golden_min(lambda x: sign * key(island.solve(x)), lo, hi)
            best = min(best * sign, val) * sign
        return best

    out["v_bus_min_pu"] = extreme(lambda o: o["v"], 1)
    out["v_motor_min_pu"] = extreme(lambda o: o["vt"], 1)
    i_max = extreme(lambda o: abs(o["it"]), -1)
    out["source_current_max_ka"] = i_max * island.i_base_ka
    out["source_current_max_pu"] = i_max / rated_i if rated_i else None
    out["source_p_max_mw"] = extreme(lambda o: o["p"], -1) * island.sb
    if stall is not None:
        out["status"] = "stall"
        out["stall_speed_pu"] = stall
        op = island.solve(stall)
        if op["mode"] == "limit" and all(island.solve(w)["mode"] == "limit" for w in samples):
            out["pcs_trip_s"] = island.spec["overload_s"]
        if stall == 0.0:
            out["motor_thermal_trip_s"] = (island.motor.i_lr ** 2 * island.case["motor"]["locked_rotor_time_s"]
                                           / op["i_motor"] ** 2)
        return out

    def integrand(w):
        op = island.solve(w)
        dt = 2 * h / island.net_torque(op, w)
        return [dt, dt * (op["mode"] == "limit"), dt * op["over"], dt * op["i_motor"] ** 2]

    totals = [0.0, 0.0, 0.0, 0.0]
    for a, b in zip(cuts, cuts[1:]):
        eps = 1e-12 * max(1.0, b)
        part = simpson(integrand, a + eps if a > 0 else a, b - eps if b < end else b, 1e-11)
        totals = [x + y for x, y in zip(totals, part)]
    t_acc, t_lim, t_over, i2t = totals
    out["status"] = "started"
    out["acceleration_time_s"] = t_acc
    out["limit_time_s"] = t_lim if island.i_lim is not None else None
    out["over_rated_time_s"] = t_over if rated_i is not None else None
    out["motor_i2t_ratio"] = i2t / (island.motor.i_lr ** 2 * island.case["motor"]["locked_rotor_time_s"])
    lo, hi = target, 1.0 - 1e-9
    for _ in range(80):
        m = 0.5 * (lo + hi)
        if island.net_torque(island.solve(m), m) > 0:
            lo = m
        else:
            hi = m
    out["final_slip"] = 1.0 - 0.5 * (lo + hi)
    return out


def vfd(island):
    """Linear speed ramp by a drive: the bus sees the drive input power instead of the motor impedance."""
    st, m = island.starter, island.motor
    t_acc = 2 * m.h / st["ramp_s"]
    tan_phi = math.tan(math.acos(st["power_factor"]))
    torque_max = island.load_torque(1.0) + t_acc

    def solve(omega):
        p = (island.load_torque(omega) + t_acc) * omega / island.km / st["efficiency"]
        drive = complex(p, p * tan_phi)
        f = lambda v: abs(v + island.zs * island.i_load(v, drive)) - island.e
        v = highest_root(f, island.e + 0.1)
        it = island.i_load(v, drive)
        if island.i_lim is not None and abs(it) > island.i_lim:
            raise ArithmeticError("the drive case is meant to stay below the PCS current limit")
        return v, it

    v_end, i_end = solve(1.0)  # drive input power is largest at the end of the ramp
    return {"status": "started", "v_bus_min_pu": v_end, "source_current_max_pu": abs(i_end) / island.i_rated,
            "source_p_max_mw": v_end * i_end.real * island.sb,
            "drive_input_p_mw": torque_max / island.km / st["efficiency"] * island.sb,
            "torque_margin": st["torque_limit_pu"] * m.t_r / torque_max,
            "acceleration_time_s": st["ramp_s"] * island.case["criteria"]["acceleration_speed_pu"]}


def energy_balance(motor):
    """Air-gap power from the rotor currents must equal input power minus stator copper loss."""
    worst = 0.0
    for k in range(1, 41):
        s = k / 40
        i = 1.0 / motor.z(s)
        balance = (i.conjugate()).real - abs(i) ** 2 * motor.zs.real
        worst = max(worst, abs(motor.torque(s, 1.0) - balance))
    if worst > 1e-12:
        raise ArithmeticError(f"motor torque and power balance differ by {worst}")
    return worst


def checks(island, result, crit):
    v = result["v_bus_min_pu"]
    started = result["status"] == "started"
    out = {"started": started,
           "bus_sensitive_loads": v is not None and v >= crit["bus_sensitive_loads_pu"],
           "bus_other_loads": v is not None and v >= crit["bus_other_loads_pu"],
           "above_contactor_dropout": v is not None and v >= crit["contactor_dropout_pu"]}
    if island.i_rated is not None and island.spec["source"] == "bess":
        t_over = result.get("over_rated_time_s")
        out["pcs_overload"] = started and (t_over is None or t_over <= island.spec["overload_s"])
    if result.get("motor_i2t_ratio") is not None:
        out["motor_thermal"] = result["motor_i2t_ratio"] <= 1.0
    return out


def solve(case):
    crit = case["criteria"]
    motor = Motor(case["motor"])
    out = {"motor": motor.performance(case["motor"]), "scenarios": {}, "pcs_multiple_required": {}}
    for name, spec in case["scenarios"].items():
        island = Island(case, name)
        result = vfd(island) if spec["starter"]["kind"] == "vfd" else reference(island, crit)
        result["checks"] = checks(island, result, crit)
        out["scenarios"][name] = result
    for name in case["sizing"]:
        out["pcs_multiple_required"][name] = pcs_multiples(Island(case, name), crit["voltage_targets_pu"])
    return out


def time_domain(island, crit, integ, horizon):
    """RK4 with event location; returns the quantities the speed-domain reference also gives."""
    h, dt, target = island.motor.h, integ["rk4_step_s"], crit["acceleration_speed_pu"]
    op = island.solve(0.0)

    def rate(w, prev):
        o = island.solve_near(w, prev)
        net = island.net_torque(o, w)
        return (0.0 if w <= 0.0 and net <= 0 else net / (2 * h)), o

    def advance(w, prev, step):
        k1, o1 = rate(w, prev)
        k2, o2 = rate(w + 0.5 * step * k1, o1)
        k3, o3 = rate(w + 0.5 * step * k2, o2)
        k4, o4 = rate(w + step * k3, o3)
        i2 = (o1["i_motor"] ** 2 + 2 * o2["i_motor"] ** 2 + 2 * o3["i_motor"] ** 2 + o4["i_motor"] ** 2) / 6
        w_new = max(0.0, w + step / 6 * (k1 + 2 * k2 + 2 * k3 + k4))
        return w_new, i2 * step, min(o1["v"], o2["v"], o3["v"], o4["v"]), min(o1["vt"], o2["vt"], o3["vt"], o4["vt"])

    t, w, i2t, t_lim, t_over = 0.0, 0.0, 0.0, 0.0, 0.0
    v_min, vt_min, t_acc = op["v"], op["vt"], None
    while t < horizon:
        f0 = Island.flags(op)
        w1, di2, v1, vt1 = advance(w, op, dt)
        op1 = island.solve_near(w1, op)
        step = dt
        crossed = t_acc is None and w1 >= target
        if Island.flags(op1) != f0 or crossed:  # locate the event inside the step
            lo, hi = 0.0, dt
            for _ in range(50):
                mid = 0.5 * (lo + hi)
                wm = advance(w, op, mid)[0]
                if Island.flags(island.solve_near(wm, op)) == f0 and not (t_acc is None and wm >= target):
                    lo = mid
                else:
                    hi = mid
            step = hi if hi < dt else dt
            w1, di2, v1, vt1 = advance(w, op, step)
            op1 = island.solve_near(w1, op)
        if t_acc is None:
            i2t += di2
        t_lim += step * (f0[0] == "limit")
        t_over += step * f0[2]
        v_min, vt_min = min(v_min, v1, op1["v"]), min(vt_min, vt1, op1["vt"])
        t, w, op = t + step, w1, op1
        if t_acc is None and w >= target * (1 - 1e-12):
            t_acc = t
            horizon = min(horizon, t + 2.0)  # settle to the post-start operating point
    return {"acceleration_time_s": t_acc, "limit_time_s": t_lim, "over_rated_time_s": t_over,
            "motor_i2t": i2t, "v_bus_min_pu": v_min, "v_motor_min_pu": vt_min, "omega_end": w, "t_end": t}


def cross_check_time_domain(case, ref):
    crit, integ = case["criteria"], case["integration"]
    tol = case["tolerance"]["time_domain"]
    worst = {"s": 0.0, "pu": 0.0, "ratio": 0.0}

    def check(kind, got, want, label):
        err = abs(got - want) / (max(1.0, abs(want)) if kind != "s" else 1.0)
        if err > tol[kind]:
            raise ValueError(f"time domain {label}: {got} vs reference {want}")
        worst[kind] = max(worst[kind], err)

    for name, spec in case["scenarios"].items():
        r = ref["scenarios"][name]
        if spec["starter"]["kind"] == "vfd" or r["status"] == "no_operating_point":
            continue
        island = Island(case, name)
        horizon = integ["stall_window_s"] if r["status"] == "stall" else 600.0
        td = time_domain(island, crit, integ, horizon)
        if r["status"] == "stall":
            if td["acceleration_time_s"] is not None or abs(td["omega_end"] - r["stall_speed_pu"]) > 1e-6:
                raise ValueError(f"time domain {name}: no stall at {r['stall_speed_pu']}")
            if r["motor_thermal_trip_s"] is not None:
                allowed = island.motor.i_lr ** 2 * case["motor"]["locked_rotor_time_s"]
                check("ratio", allowed / (td["motor_i2t"] / td["t_end"]), r["motor_thermal_trip_s"],
                      f"{name}/thermal trip")
            continue
        check("s", td["acceleration_time_s"], r["acceleration_time_s"], f"{name}/acceleration")
        if r["limit_time_s"] is not None:
            check("s", td["limit_time_s"], r["limit_time_s"], f"{name}/limit time")
        if r["over_rated_time_s"] is not None:
            check("s", td["over_rated_time_s"], r["over_rated_time_s"], f"{name}/over-rated time")
        allowed = island.motor.i_lr ** 2 * case["motor"]["locked_rotor_time_s"]
        check("ratio", td["motor_i2t"] / allowed, r["motor_i2t_ratio"], f"{name}/I2t")
        check("pu", td["v_bus_min_pu"], r["v_bus_min_pu"], f"{name}/bus minimum")
        check("pu", td["v_motor_min_pu"], r["v_motor_min_pu"], f"{name}/motor minimum")
        check("pu", 1 - td["omega_end"], r["final_slip"], f"{name}/final slip")
    return worst


def quantity(path):
    names = [p for p in path if not p.isdigit()]
    leaf = names[-1] if names else ""
    for suffix, kind in (("_s", "s"), ("_pu", "pu"), ("_ka", "ka"), ("_mw", "mw")):
        if leaf.endswith(suffix):
            return kind
    return "ratio"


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
    elif (isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual)
          or abs(actual - expected) > tol * max(1.0, abs(expected))):
        raise ValueError(f"{'/'.join(path)}: expected {expected}, got {actual}")


def compare_external(expected, actual, tol):
    """Check every leaf another engine provides; leaves it leaves out are counted, not failed."""
    report = {"checked": 0, "missing": 0, "failures": [], "worst": (0.0, "")}

    def count(value):
        if isinstance(value, dict):
            return sum(count(v) for v in value.values())
        if isinstance(value, list):
            return sum(count(v) for v in value)
        return 1

    def walk(exp, act, path):
        label = "/".join(path)
        if act is None and exp is not None:
            report["missing"] += count(exp)
            return
        if isinstance(exp, (dict, list)):
            if isinstance(exp, dict) != isinstance(act, dict) or not isinstance(act, (dict, list)):
                report["failures"].append(f"{label}: structure differs")
                return
            if isinstance(exp, dict):
                report["failures"] += [f"{label}/{k}: not in expected.json" for k in act.keys() - exp.keys()]
                for k, v in exp.items():
                    if k in act:
                        walk(v, act[k], path + (k,))
                    else:
                        report["missing"] += count(v)
            elif len(act) != len(exp):
                report["failures"].append(f"{label}: list length differs")
            else:
                for k, (v, a) in enumerate(zip(exp, act)):
                    walk(v, a, path + (str(k),))
            return
        report["checked"] += 1
        if exp is None or isinstance(exp, (str, bool)):
            if act != exp:
                report["failures"].append(f"{label}: expected {exp!r}, got {act!r}")
            return
        if isinstance(act, bool) or not isinstance(act, (int, float)) or not math.isfinite(act):
            report["failures"].append(f"{label}: expected a number, got {act!r}")
            return
        limit = tol[quantity(path)] + tol["relative"] * abs(exp)
        error = abs(act - exp)
        if error / limit > report["worst"][0]:
            report["worst"] = (error / limit, f"{label}: expected {exp:.6g}, got {act:.6g}")
        if error > limit:
            report["failures"].append(f"{label}: expected {exp:.6g}, got {act:.6g}")

    walk(expected, actual, ())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, help="JSON laid out like expected.json; a subset of leaves is allowed")
    parser.add_argument("--pandapower", action="store_true", help="power-flow check of the voltage-source points")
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
    energy_balance(Motor(case["motor"]))
    actual = solve(case)
    compare(expected, actual, case["tolerance"]["reference"])
    for name, r in actual["scenarios"].items():
        lr = r.get("locked_rotor") or {}
        t = r.get("acceleration_time_s")
        print(f"{name:25s} {r['status']:18s} V0+ {lr.get('v_bus_pu', r.get('v_bus_min_pu')) or 0:.4f}  "
              f"Vmin {r['v_bus_min_pu'] or 0:.4f}  t_acc {'-' if t is None else f'{t:.3f} s'}")
    print("PASS: speed-domain reference matches expected.json")
    worst = cross_check_time_domain(case, actual)
    print(f"PASS: RK4 with event location agrees; largest differences {worst['s']:.1e} s, {worst['pu']:.1e} p.u., "
          f"{worst['ratio']:.1e} relative")
    if args.pandapower:
        from check_pandapower import cross_check

        cross_check(case, actual)


if __name__ == "__main__":
    main()
