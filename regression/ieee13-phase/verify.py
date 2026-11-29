"""Compare a phase-resolved IEEE 13-bus candidate with the EPRI control-enabled solution."""
import argparse
import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PHASES = {1: "A", 2: "B", 3: "C"}


def keyed(rows, key):
    indexed = {}
    for row in rows:
        identity = key(row)
        if identity in indexed:
            raise ValueError(f"Duplicate object {identity}")
        indexed[identity] = row
    return indexed


def same_members(actual, expected):
    if actual.keys() != expected.keys():
        raise ValueError(f"Missing {sorted(expected.keys()-actual.keys())}, extra {sorted(actual.keys()-expected.keys())}")


def compare(actual, expected):
    if actual["bus_count"] != expected["bus_count"] or actual["phase_node_count"] != expected["phase_node_count"]:
        raise ValueError("Bus or electrical node counts differ")
    identity = lambda x: (x["bus"].lower(), x["node"])
    actual_v = keyed(actual["voltages"], identity)
    expected_v = keyed(expected["voltages"], identity)
    same_members(actual_v, expected_v)
    for (_, node), row in actual_v.items():
        if row["phase"] != PHASES[node]:
            raise ValueError(f"Incorrect phase label {row['bus']}.{node}")
        ref = expected_v[identity(row)]
        angle_error = abs((row["angle_deg"] - ref["angle_deg"] + 180) % 360 - 180)
        if not (math.isclose(row["v_ln_v"], ref["v_ln_v"], abs_tol=0.01, rel_tol=0)
                and math.isclose(row["v_ln_pu"], ref["v_ln_pu"], abs_tol=1e-6, rel_tol=0)
                and angle_error <= 1e-4):
            raise ValueError(f"Voltage mismatch at {row['bus']}.{node}: {row}")
    control = lambda x: x["control"].lower()
    actual_t = keyed(actual["regulators"], control)
    expected_t = keyed(expected["regulators"], control)
    same_members(actual_t, expected_t)
    for name, row in actual_t.items():
        ref = expected_t[name]
        if (row["transformer"].lower() != ref["transformer"].lower()
                or row["winding"] != ref["winding"] or row["position"] != ref["position"]
                or not math.isclose(row["ratio"], ref["ratio"], rel_tol=0, abs_tol=1e-8)):
            raise ValueError(f"Regulator mismatch at {name}")
    print(f"PASS: {len(actual_v)} phase voltages, {len(actual_t)} regulator tap positions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="JSON output from solve.ps1 or another solver")
    args = parser.parse_args()
    compare(json.loads(args.candidate.read_text(encoding="utf-8-sig")),
            json.loads((ROOT / "reference.json").read_text(encoding="utf-8-sig")))
