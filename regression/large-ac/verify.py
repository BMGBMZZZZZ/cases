"""Check a cold start and two warm starts on the fixed 9,241-bus PEGASE model."""
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import pandapower as pp
import pandapower.networks as pn


HERE = Path(__file__).resolve().parent


def run():
    case = json.loads((HERE / "case.json").read_text(encoding="utf-8"))
    if pp.__version__ != case["version"]:
        raise RuntimeError(f"Expected pandapower 3.5.6, found {pp.__version__}")
    source = Path(pn.__file__).parent / case["model_file"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != case["sha256"]:
        raise ValueError("Installed network file differs from the pinned source")
    network = pn.case9241pegase()
    if len(network.bus) != 9241:
        raise ValueError("Unexpected PEGASE network size")
    initial_scale = network.load.scaling.copy()
    for step in case["steps"]:
        name = step["id"]
        network.load["scaling"] = initial_scale * step["load_scaling"]
        start = perf_counter()
        pp.runpp(network, algorithm="nr", init=step["init"], calculate_voltage_angles=True,
                 enforce_q_lims=False, tolerance_mva=1e-8, max_iteration=25,
                 numba=False, lightsim2grid=False)
        elapsed = perf_counter() - start
        vm = network.res_bus.vm_pu.to_numpy(copy=True)
        va = network.res_bus.va_degree.to_numpy(copy=True)
        if not network.converged or not np.isfinite([vm, va]).all():
            raise ValueError(f"{name}: unconverged or invalid bus voltage")
        losses = network.res_line.pl_mw.sum() + network.res_trafo.pl_mw.sum()
        stats = {"external_grid_mw":float(network.res_ext_grid.p_mw.sum()),
                 "branch_losses_mw":float(losses), "min_vm_pu":float(vm.min()), "max_vm_pu":float(vm.max())}
        print(f"{name}: {len(vm)} buses, NR iterations {network._ppc['iterations']}, {elapsed:.3f} s",flush=True)
        yield name, network.bus.index.to_numpy(copy=True), vm, va, stats


def main():
    with gzip.open(HERE / "expected.csv.gz", "rt", encoding="ascii", newline="") as handle:
        records = list(csv.DictReader(handle))
    totals = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    for name, buses, vm, va, stats in run():
        label = "base" if name == "restored" else name
        np.testing.assert_array_equal(buses, [int(row["bus"]) for row in records])
        np.testing.assert_allclose(vm, [float(row[label+"_vm_pu"]) for row in records], rtol=0, atol=1e-7)
        delta = va - np.array([float(row[label+"_va_degree"]) for row in records])
        np.testing.assert_allclose((delta + 180) % 360 - 180, 0, rtol=0, atol=1e-5)
        for metric, value in stats.items():
            tol = 1e-7 if metric.endswith("_pu") else 1e-3
            if not math.isclose(value, totals[label][metric], abs_tol=tol, rel_tol=0):
                raise ValueError(f"{name}/{metric}: {value} vs {totals[label][metric]}")
    print("PASS: all bus magnitudes, angles and aggregate checks")


if __name__ == "__main__":
    main()
