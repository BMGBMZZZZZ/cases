"""Check the AC injection Jacobian using independent branch-terminal differences."""
import cmath
import json
from pathlib import Path


def multiply(matrix, vector):
    return [sum(a * b for a, b in zip(row, vector)) for row in matrix]


def branch_model(case, transferred):
    ports = []
    for branch in case["branches"]:
        to = branch["to"]
        if transferred and branch["id"] == case["transfer"]["branch_id"]:
            to = case["transfer"]["new_to"]
        admittance = 1 / complex(branch["r_pu"], branch["x_pu"])
        tap = cmath.rect(branch["tap_magnitude"], branch["tap_angle_rad"])
        ports.append((branch["from"], to, admittance, 1j * branch["b_per_end_pu"], tap))
    return ports


def admittance_matrix(ports, n):
    matrix = [[0j] * n for _ in range(n)]
    for a, b, y, shunt, tap in ports:
        matrix[a][a] += (y + shunt) / abs(tap)**2
        matrix[b][b] += y + shunt
        matrix[a][b] -= y / tap.conjugate()
        matrix[b][a] -= y / tap
    return matrix


def terminal_powers(ports, voltage):
    current = [0j] * len(voltage)
    for a, b, y, shunt, tap in ports:
        primary = voltage[a] / tap
        through = (primary - voltage[b]) * y
        current[a] += (through + primary * shunt) / tap.conjugate()
        current[b] += -through + voltage[b] * shunt
    return [v * i.conjugate() for v, i in zip(voltage, current)]


def check_point(case, topology, point_index, reference):
    ports = branch_model(case, topology == "transferred")
    types = case["bus_types"]
    active = [i for i, role in enumerate(types) if role != "REF"]
    pq = [i for i, role in enumerate(types) if role == "PQ"]
    point = case["operating_points"][point_index]
    voltage = [cmath.rect(m, a) for m, a in zip(point["vm_pu"], point["angle_rad"])]
    matrix = admittance_matrix(ports, len(types))
    current = multiply(matrix, voltage)
    injection = [v * i.conjugate() for v, i in zip(voltage, current)]
    power_error = max(abs(s - t) for s, t in zip(injection, terminal_powers(ports, voltage)))

    def select(power):
        return [power[i].real for i in active] + [power[i].imag for i in pq]

    columns = [("angle", i) for i in active] + [("magnitude", i) for i in pq]
    step = case["difference_step"]
    derivative_error = 0.0
    pattern = []
    for kind, bus in columns:
        tangent = [0j] * len(voltage)
        tangent[bus] = 1j * voltage[bus] if kind == "angle" else voltage[bus] / abs(voltage[bus])
        di = multiply(matrix, tangent)
        analytic = select([dv * i.conjugate() + v * d.conjugate()
                           for dv, i, v, d in zip(tangent, current, voltage, di)])

        def bumped(delta):
            values = voltage.copy()
            if kind == "angle":
                values[bus] *= cmath.rect(1, delta)
            else:
                values[bus] += delta * tangent[bus]
            return select(terminal_powers(ports, values))

        plus, minus = bumped(step), bumped(-step)
        for predicted, a, b in zip(analytic, plus, minus):
            derivative_error = max(derivative_error, abs(predicted - (a - b) / (2 * step)))
        pattern.append([row for row, x in enumerate(analytic) if abs(x) > 1e-12])
    y_nnz = sum(x != 0 for row in matrix for x in row)
    if (derivative_error >= case["jacobian_abs_tolerance"]
            or power_error >= case["power_abs_tolerance_pu"]
            or y_nnz != reference["y_nnz"] or pattern != reference["rows_by_column"]):
        raise ValueError(f"{topology}/{point_index} failed the numeric or sparse-pattern check")
    return derivative_error, power_error, len(columns)**2


def main():
    folder = Path(__file__).resolve().parent
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    results = [check_point(case, topology, i, reference)
               for topology, reference in expected.items() for i in range(len(case["operating_points"]))]
    print(f"{len(results)} operating states, {sum(row[2] for row in results)} entries, "
          f"max |dS error| {max(row[0] for row in results):.3e}, "
          f"max |S error| {max(row[1] for row in results):.3e} pu")


if __name__ == "__main__":
    main()
