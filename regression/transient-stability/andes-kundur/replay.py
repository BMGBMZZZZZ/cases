"""ANDES Kundur four-machine benchmark, bus 5 three-phase fault."""
import argparse
import csv
import hashlib
from importlib.metadata import version
import json
import math
from pathlib import Path


def solve(case):
    import andes
    import numpy as np
    if version("andes") != case["solver_version"]:
        raise ValueError("Install the pinned ANDES version to compare with this reference")
    model = Path(andes.get_case(case["bundled_input"]))
    if hashlib.sha256(model.read_bytes()).hexdigest() != case["input_sha256"]:
        raise ValueError("Kundur workbook digest mismatch")
    system = andes.load(str(model), setup=False, no_output=True)
    system.Toggle.set("u", 1, 0)
    system.add("Fault", bus=case["fault_bus"], tf=case["fault_s"], tc=case["clear_s"])
    system.setup()
    if not system.PFlow.run():
        raise RuntimeError("Power flow failed")
    system.TDS.config.tf = case["end_s"]
    system.TDS.run()
    time = np.asarray(system.dae.ts.t)
    if not math.isclose(time[-1], case["end_s"], abs_tol=1e-7) or system.exit_code:
        raise RuntimeError(f"Simulation stopped at {time[-1]} s")
    trajectory = system.dae.ts.x
    omega = trajectory[:, system.GENROU.omega.a]
    angles = trajectory[:, system.GENROU.delta.a]
    if not (np.isfinite(omega).all() and np.isfinite(angles).all()):
        raise ValueError("Non-finite rotor state")
    rows = []
    for k, machine in enumerate(system.GENROU.idx.v):
        rel = np.rad2deg(angles[:, k] - angles[:, 0])
        for t in case["sample_times_s"]:
            rows.append({"time_s": t, "machine": str(machine),
                         "omega_pu": float(np.interp(t, time, omega[:, k])),
                         "delta_rel_to_g1_deg": float(np.interp(t, time, rel))})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional new sample trajectory CSV")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    params = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    values = solve(params)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(values[0]))
            writer.writeheader()
            writer.writerows(values)
    with (folder / "expected.csv").open(encoding="utf-8", newline="") as f:
        expected = {(row["machine"], float(row["time_s"])): row for row in csv.DictReader(f)}
    if len(expected) != len(values):
        raise ValueError("Sample count differs")
    for row in values:
        ref = expected[(row["machine"], row["time_s"])]
        for field, tol in params["absolute_tolerances"].items():
            if not math.isclose(row[field], float(ref[field]), rel_tol=0, abs_tol=tol):
                raise ValueError(f'{row["machine"]} at t={row["time_s"]}: {field} differs')
    print(f"PASS: {len(values)} machine/time samples checked")


if __name__ == "__main__":
    main()
