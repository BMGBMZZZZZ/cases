"""Two-source, two-bus, balanced three-phase fault; protection-port polarity check."""
import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUANTITIES = ("I_source_left", "I_source_right", "I_bus_fault", "I_P0_left_to_right")


def compute(v, zl, zr, line, zf, site):
    # Fault-point equivalent: two source paths feed the same shunt.
    paths = (zl, zr + line) if site == "left" else (zl + line, zr)
    z_th = 1 / (1/paths[0] + 1/paths[1])
    total = v / (z_th + zf)
    vf = total*zf
    left, right = [(v-vf)/z for z in paths]
    segment = -right if site == "left" else left
    return left, right, total, segment


def nodal(v, zl, zr, line, zf, site):
    # Independent bus-admittance solution, built in the fixed left/right frame.
    yl, yr, y = 1/zl, 1/zr, 1/line
    fl = site == "left"
    if zf == 0:
        vl, vr = (0j, v*yr/(yr+y)) if fl else (v*yl/(yl+y), 0j)
    else:
        a = yl + y + (1/zf if fl else 0)
        b = yr + y + (0 if fl else 1/zf)
        det = a*b - y*y
        vl = (v*yl*b+y*v*yr) / det
        vr = (v*yr*a+y*v*yl) / det
    left, right, segment = (v-vl)*yl, (v-vr)*yr, (vl-vr)*y
    total = (left-segment) if fl else (right+segment)
    return left, right, total, segment


def inputs():
    m = json.loads((HERE / "ports.json").read_text(encoding="utf-8"))
    if m["port_positive_direction"] != "left_to_right":
        raise ValueError("Unknown P0 current orientation")
    v = m["positive_voltage_factor"]*m["nominal_ll_kv"]/math.sqrt(3)
    fixed = [complex(*m[k]) for k in ("left_source_z1_ohm","right_source_z1_ohm","line_z1_ohm")]
    for place in m["fault_sites"]:
        for fault, z in m["fault_impedance_ohm"].items():
            yield f"{place}-{fault}", (v, *fixed, complex(*z), place), m["absolute_tolerance_ka"]


def main(with_engine=False):
    with (HERE / "ports.golden.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    expected = {row["scenario_id"]: row for row in rows}
    scenarios = list(inputs())
    if len(rows) != len(expected) or set(expected) != {s[0] for s in scenarios}:
        raise ValueError("Golden scenario IDs do not match the two-source cases")
    max_error = max_engine_error = 0.0
    for key, params, tol in scenarios:
        calculated = compute(*params)
        independent = nodal(*params)
        reference = [complex(float(expected[key][c+"_re_ka"]), float(expected[key][c+"_im_ka"]))
                     for c in QUANTITIES]
        left, right, fault, relay = calculated
        if abs(left+right-fault) > tol or abs(relay-fault) <= tol:
            raise ValueError(f"{key}: source/relay/fault KCL mismatch")
        for a, b, c in zip(calculated, independent, reference):
            err = max(abs(a-b), abs(a-c))
            if not err <= tol:
                raise ValueError(f"{key}: error {err} kA")
            max_error = max(max_error, err)
        if with_engine:
            from check_pandapower import calculate_ports

            model = json.loads((HERE / "ports.json").read_text(encoding="utf-8"))
            bus_mag, pp_port = calculate_ports(model, *params[1:])
            error = max(abs(bus_mag-abs(fault)), abs(pp_port-relay))
            if not error <= tol:
                raise ValueError(f"{key}: pandapower bus/port error {error:.3g} kA")
            max_engine_error = max(max_engine_error, error)
        print(f"{key}: fault {abs(fault):.6f} kA, P0 {relay.real:+.6f} {relay.imag:+.6f}j kA")
    print(f"{len(scenarios)} two-source cases passed; maximum absolute error {max_error:.3g} kA")
    if with_engine:
        print(f"pandapower: {len(scenarios)} bus magnitudes and signed P0 phasors matched; max error {max_engine_error:.3g} kA")


if __name__ == "__main__":
    main()
