"""Verify original feeder fault phasors using only the Python standard library."""
import argparse
import cmath
import csv
from itertools import product
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
A = cmath.rect(1, 2 * math.pi / 3)
CHANNELS = ("Ia", "Ib", "Ic", "I0", "3I0")
TOPOLOGY = {
    # Columns form branch currents: for BC current flows B -> C.
    "ABC": [(1, 0, 0), (0, 1, 0), (0, 0, 1)],
    "BC": [(0, 1, -1)],
    "AG": [(1, 0, 0)],
    "BCG": [(0, 1, 0), (0, 0, 1)],
}


def solve_dense(matrix, rhs):
    """Solve the 1–3 branch fault circuit by Gaussian elimination with pivoting."""
    n = len(rhs)
    aug = [list(row) + [value] for row, value in zip(matrix, rhs)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(aug[k][i]))
        aug[i], aug[pivot] = aug[pivot], aug[i]
        scale = aug[i][i]
        if abs(scale) < 1e-14:
            raise ValueError("Singular fault circuit")
        aug[i] = [entry / scale for entry in aug[i]]
        for k in range(n):
            if k != i:
                weight = aug[k][i]
                aug[k] = [x - weight * y for x, y in zip(aug[k], aug[i])]
    return [row[-1] for row in aug]


def phase_solution(v, zs, zm, zn, fault, zf):
    # Apply phase-domain KVL. Every phase sees the common neutral voltage Zn * sum(I).
    z = [[(zs if p == q else zm) + zn for q in range(3)] for p in range(3)]
    e = [v, cmath.rect(v, -2*math.pi/3), cmath.rect(v, 2*math.pi/3)]
    columns = TOPOLOGY[fault]
    matrix = []
    for i, u in enumerate(columns):
        row = []
        for j, w in enumerate(columns):
            path_z = sum(u[p] * z[p][q] * w[q] for p in range(3) for q in range(3))
            # BCG has a single common return impedance carrying Ib + Ic.
            fault_z = zf if fault == "BCG" or i == j else 0j
            row.append(path_z + fault_z)
        matrix.append(row)
    drives = [sum(u[p]*e[p] for p in range(3)) for u in columns]
    currents = solve_dense(matrix, drives)
    return tuple(sum(u[p]*i for u, i in zip(columns, currents)) for p in range(3))


def sequence_solution(v, zs, zm, zn, fault, zf):
    z1 = z2 = zs - zm
    z0 = zs + 2*zm + 3*zn
    if fault == "ABC":
        i0, i1, i2 = 0j, v / (z1 + zf), 0j
    elif fault == "BC":
        i1 = v / (z1 + z2 + zf)
        i0, i2 = 0j, -i1
    elif fault == "AG":
        i0 = i1 = i2 = v / (z1 + z2 + z0 + 3*zf)
    elif fault == "BCG":
        zg = z0 + 3*zf
        i1 = v / (z1 + z2*zg / (z2+zg))
        i2, i0 = -i1*zg/(z2+zg), -i1*z2/(z2+zg)
    else:
        raise ValueError(f"Unknown fault {fault}")
    return i0+i1+i2, i0+A**2*i1+A*i2, i0+A*i1+A**2*i2, i0, 3*i0


def make_scenarios(model):
    if model["phase_order"] != "ABC":
        raise ValueError("Expected ABC positive sequence.")
    length = model["feeder"]["length_km"]
    zs = complex(*model["source"]["phase_self_ohm"]) + length * complex(*model["feeder"]["phase_self_ohm_per_km"])
    zm = complex(*model["source"]["phase_mutual_ohm"]) + length * complex(*model["feeder"]["phase_mutual_ohm_per_km"])
    v = model["positive_voltage_factor"] * model["nominal_ll_kv"] / math.sqrt(3)
    for n, f, fault in product(model["neutral_grounding_ohm"], model["fault_impedance_ohm"], model["faults"]):
        zn = complex(*model["neutral_grounding_ohm"][n])
        zf = complex(*model["fault_impedance_ohm"][f])
        yield f"{n}-{f}-{fault}", (v, zs, zm, zn, fault, zf)


def load_expected():
    expected = {}
    with (HERE / "golden.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["scenario_id"]
            if key in expected:
                raise ValueError(f"Duplicate golden row {key}")
            expected[key] = tuple(complex(float(row[c+"_re_ka"]), float(row[c+"_im_ka"])) for c in CHANNELS)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="print one case, e.g. impedance-impedance-BCG")
    parser.add_argument("--pandapower", action="store_true", help="also verify supported current magnitudes")
    args = parser.parse_args()
    model = json.loads((HERE / "case.json").read_text(encoding="utf-8"))
    scenarios = dict(make_scenarios(model))
    expected = load_expected()
    tol = model["absolute_tolerance_ka"]
    if set(expected) != set(scenarios):
        parser.exit(1, "Golden rows do not match input scenarios.\n")
    if args.case not in (None, *scenarios):
        parser.error("unknown case; available: " + ", ".join(scenarios))

    max_phase_error = max_golden_error = max_engine_error = 0.0
    count = engine_count = 0
    for key, params in scenarios.items():
        if args.case and key != args.case:
            continue
        phase = phase_solution(*params)
        result = sequence_solution(*params)
        phase_values = (*phase, sum(phase)/3, sum(phase))
        if params[4] == "BC" and (abs(sum(phase)) > tol or abs(phase[0]) > tol):
            parser.exit(1, f"{key}: BC must have zero earth return and zero phase-A current.\n")
        if params[4] == "BCG" and (abs(sum(phase)) <= tol or abs(phase[0]) > tol):
            parser.exit(1, f"{key}: BCG requires earth return through B and C only.\n")
        phase_error = max(abs(a-b) for a,b in zip(phase_values, result))
        golden_error = max(abs(a-b) for a,b in zip(expected[key], result))
        if not (phase_error <= tol and golden_error <= tol):
            parser.exit(1, f"{key}: phase {phase_error:.4g}, golden {golden_error:.4g} kA\n")
        max_phase_error = max(max_phase_error, phase_error)
        max_golden_error = max(max_golden_error, golden_error)
        count += 1
        if args.case:
            for name, value in zip(CHANNELS, result):
                print(f"{name:>3} = {value.real:+.9f} {value.imag:+.9f}j kA; magnitude {abs(value):.9f} kA")
        if args.pandapower and params[4] != "BCG":
            from check_pandapower import calculate

            value = calculate(model, params[3], params[4], params[5])
            error = abs(value - max(abs(i) for i in phase))
            if not error <= tol:
                parser.exit(1, f"{key}: pandapower error {error:.4g} kA\n")
            max_engine_error = max(max_engine_error, error)
            engine_count += 1
    print(f"{count} cases. Maximum absolute errors [kA]: phase/sequence {max_phase_error:.3g}, golden {max_golden_error:.3g}")
    if args.pandapower:
        print(f"pandapower: {engine_count} magnitudes compared, {count-engine_count} BCG skipped; max error {max_engine_error:.3g} kA")
    if not args.case:
        from check_ports import main as check_ports

        check_ports(with_engine=args.pandapower)


if __name__ == "__main__":
    main()
