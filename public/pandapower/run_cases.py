"""Run the packaged pandapower network examples and verify their stored baselines."""

import argparse
import csv
import json
import math
from pathlib import Path

import pandapower as pp
import pandapower.networks as networks

ROOT = Path(__file__).resolve().parent
METRICS = ("vmin_pu", "vmax_pu", "grid_p_mw", "grid_q_mvar")
COUNTS = ("bus", "energized_bus", "line", "trafo", "trafo3w", "switch", "sgen")


def read_network(case, use_factory):
    if case["input"] and not use_factory:
        return pp.from_json(str(ROOT / case["input"]))
    return getattr(networks, case["factory"])(**case["kwargs"])


def calculate(net):
    pp.runpp(net, algorithm="nr", init="dc", calculate_voltage_angles=True,
             tolerance_mva=1e-8, numba=False, lightsim2grid=False)
    if not net.converged:
        raise RuntimeError("power flow did not converge")
    voltages = net.res_bus.vm_pu.dropna()
    summary = {key: len(net[key]) for key in COUNTS if key != "energized_bus"}
    summary.update(energized_bus=len(voltages),
                   vmin_pu=voltages.min(), vmax_pu=voltages.max(),
                   grid_p_mw=net.res_ext_grid.p_mw.sum(),
                   grid_q_mvar=net.res_ext_grid.q_mvar.sum())
    return summary


def verify(case_id, summary, expected):
    for key in COUNTS:
        if summary[key] != int(expected[key]):
            raise ValueError(f"{case_id}: {key} measured {summary[key]}, expected {expected[key]}")
    for key in METRICS:
        if not math.isclose(summary[key], float(expected[key]), rel_tol=1e-7, abs_tol=1e-6):
            raise ValueError(f"{case_id}: {key} measured {summary[key]}, expected {expected[key]}")


def main():
    config = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in config["cases"]}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=cases, help="run a single network")
    parser.add_argument("--from-factory", action="store_true",
                        help="build the tutorial networks from their original factories")
    parser.add_argument("--export-dir", type=Path,
                        help="save unsolved pandapower JSON networks to this directory")
    args = parser.parse_args()
    if pp.__version__ != config["version"]:
        print(f"pandapower {pp.__version__}; reference results use {config['version']}")
    with (ROOT / "baseline.csv").open(encoding="utf-8", newline="") as file:
        expected = {row["id"]: row for row in csv.DictReader(file)}
    for case_id in ([args.case] if args.case else cases):
        net = read_network(cases[case_id], args.from_factory)
        if args.export_dir:
            args.export_dir.mkdir(parents=True, exist_ok=True)
            pp.reset_results(net)
            net.converged = False
            pp.to_json(net, str(args.export_dir / f"{case_id}.json"))
        summary = calculate(net)
        verify(case_id, summary, expected[case_id])
        print(f"{case_id:22} OK   Vmin={summary['vmin_pu']:.6f} pu   "
              f"Pgrid={summary['grid_p_mw']:.6f} MW")


if __name__ == "__main__":
    main()
