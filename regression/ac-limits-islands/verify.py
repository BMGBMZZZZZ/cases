"""Verify six analytic golden cases with an independent Newton AC power flow.

Usage: python verify.py [--results <other-engine.json>]
Only Python 3.8+ standard library modules are needed.
"""
import argparse
import cmath
import json
import math
from pathlib import Path

TOLERANCE = {"vm_pu": 2e-7, "va_deg": 2e-5, "p_gen_mw": 2e-5,
             "q_gen_mvar": 2e-5, "pv_unconstrained_q_mvar": 2e-5,
             "p_from_mw": 2e-5, "q_from_mvar": 2e-5, "p_to_mw": 2e-5,
             "q_to_mvar": 2e-5, "unserved_load_mw": 2e-5}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def compare(expected, actual, path=()):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise ValueError(f"{path}: result keys differ")
        for key, value in expected.items():
            compare(value, actual[key], path + (key,))
    elif expected is None or isinstance(expected, str):
        if actual != expected:
            raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")
    elif (isinstance(actual, bool) or not isinstance(actual, (float, int))
          or not math.isfinite(actual) or abs(actual - expected) > TOLERANCE[path[-1]]):
        raise ValueError(f"{path}: expected {expected}, got {actual}")


def terminal_powers(line, voltage):
    start, end = line["from_bus"], line["to_bus"]
    y = 1 / complex(line["r_pu"], line["x_pu"])
    a = cmath.rect(line["tap_ratio"], math.radians(line["shift_deg"]))
    vf, vt = voltage[start], voltage[end]
    current_from = y / abs(a)**2 * vf - y / a.conjugate() * vt
    current_to = -y / a * vf + y * vt
    return vf * current_from.conjugate(), vt * current_to.conjugate()


def linear_step(jacobian, rhs):
    # Dense partial-pivot elimination. The benchmark has at most six unknowns.
    a = [list(row) + [b] for row, b in zip(jacobian, rhs)]
    n = len(a)
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(a[k][i]))
        a[i], a[pivot] = a[pivot], a[i]
        if abs(a[i][i]) < 1e-12:
            raise ValueError("singular benchmark Jacobian")
        for j in range(i+1, n):
            factor = a[j][i] / a[i][i]
            for k in range(i, n+1):
                a[j][k] -= factor * a[i][k]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (a[i][n] - sum(a[i][k] * x[k] for k in range(i+1, n))) / a[i][i]
    return x


def run_component(buses, lines, base):
    kind = {i: "PQ" if b["type"] == "REF" and not b["source_online"] else b["type"]
            for i, b in buses.items()}
    limits, required, fixed = {}, {}, {}
    for _outer in range(len(buses) + 1):
        unknown_angle = [i for i in buses if kind[i] != "REF"]
        unknown_vm = [i for i in buses if kind[i] == "PQ"]
        state = [0.] * len(unknown_angle) + [1.] * len(unknown_vm)

        def evaluate(x):
            theta = dict(zip(unknown_angle, x))
            vm = dict(zip(unknown_vm, x[len(unknown_angle):]))
            v = {i: cmath.rect(vm.get(i, b.get("vm_set_pu", 1.0)),
                               theta.get(i, math.radians(b.get("va_set_deg", 0.0))))
                 for i, b in buses.items()}
            net = {i: 0j for i in buses}
            for line in lines:
                f, t = terminal_powers(line, v)
                net[line["from_bus"]] += f
                net[line["to_bus"]] += t
            gen = {i: base * net[i] + complex(b["p_load_mw"], b["q_load_mvar"])
                   for i, b in buses.items()}
            mismatch = [(gen[i].real - buses[i].get("p_gen_mw", 0)) / base for i in unknown_angle]
            mismatch += [(gen[i].imag - fixed.get(i, 0)) / base for i in unknown_vm]
            return mismatch, gen, v

        for _iteration in range(25):
            mismatch, gen, voltage = evaluate(state)
            if max(map(abs, mismatch), default=0) < 1e-11:
                break
            cols = []
            for i in range(len(state)):
                shift = list(state)
                shift[i] += 1e-6
                residual = evaluate(shift)[0]
                cols.append([(b - a) / 1e-6 for a, b in zip(mismatch, residual)])
            delta = linear_step(zip(*cols), [-v for v in mismatch])
            state = [a + b for a, b in zip(state, delta)]
        else:
            raise ValueError("Newton iterations exceeded")
        for i, b in buses.items():
            if kind[i] == "PV":
                q = gen[i].imag
                required[i] = q
                if q < b["q_min_mvar"] or q > b["q_max_mvar"]:
                    limit = "min" if q < b["q_min_mvar"] else "max"
                    limits[i] = limit
                    fixed[i] = b[f"q_{limit}_mvar"]
                    kind[i] = "PQ"
                    break
        else:
            return {i: dict(status="energized", effective_type=kind[i], vm_pu=abs(voltage[i]),
                            va_deg=math.degrees(cmath.phase(voltage[i])), p_gen_mw=gen[i].real,
                            q_gen_mvar=gen[i].imag, q_limit=limits.get(i),
                            pv_unconstrained_q_mvar=required.get(i)) for i in buses}, voltage
    raise ValueError("Limit-switch loop exceeded")


def solve(case):
    buses = {b["id"]: b for b in case["buses"]}
    lines = case["branches"]
    online = [b for b in lines if b["in_service"]]
    adjacent = {i: set() for i in buses}
    for line in online:
        s, t = line["from_bus"], line["to_bus"]
        adjacent[s].add(t)
        adjacent[t].add(s)
    pending = set(buses)
    result, voltage = {}, {}
    unserved = 0
    while pending:
        first = min(pending)
        component, stack = {first}, [first]
        while stack:
            for neighbor in adjacent[stack.pop()] - component:
                component.add(neighbor)
                stack.append(neighbor)
        pending -= component
        sub = {i: b for i, b in buses.items() if i in component}
        if not any(b.get("source_online", False) and b["type"] == "REF" for b in sub.values()):
            unserved += sum(b["p_load_mw"] for b in sub.values())
            for i in sub:
                result[i] = dict(status="unsupplied", effective_type=None, vm_pu=None, va_deg=None,
                                 p_gen_mw=None, q_gen_mvar=None, q_limit=None,
                                 pv_unconstrained_q_mvar=None)
            continue
        active = [b for b in online if b["from_bus"] in component]
        local, v = run_component(sub, active, case["base_mva"])
        result.update(local)
        voltage.update(v)
    flows = {}
    for line in lines:
        if not line["in_service"]:
            status, f, t = "open", 0j, 0j
        elif line["from_bus"] not in voltage:
            status, f, t = "unsupplied", None, None
        else:
            f, t = [s * case["base_mva"] for s in terminal_powers(line, voltage)]
            status = "energized"
        flows[line["id"]] = dict(status=status,
            p_from_mw=f.real if f is not None else None, q_from_mvar=f.imag if f is not None else None,
            p_to_mw=t.real if t is not None else None, q_to_mvar=t.imag if t is not None else None)
    return dict(buses=result, branches=flows, unserved_load_mw=unserved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, help="Results matching the field layout in expected.json.")
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent
    expected = read(directory / "expected.json")
    cases = read(directory / "cases.json")
    actual = read(args.results) if args.results else {name: solve(case) for name, case in cases.items()}
    if cases.keys() != expected.keys() or actual.keys() != expected.keys():
        raise ValueError("Scenario IDs differ")
    for name in expected:
        compare(expected[name], actual[name], (name,))
        print(f"PASS {name}")


if __name__ == "__main__":
    main()

