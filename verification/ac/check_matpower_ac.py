"""Solve the nine archived, literal MATPOWER-v2 input files, without MATLAB."""
import argparse
import csv
from io import StringIO
from pathlib import Path
import re
import sys

import numpy as np
from scipy.sparse import bmat, spmatrix
from scipy.sparse.linalg import spsolve
from pandapower.pypower.dSbus_dV import dSbus_dV
from pandapower.pypower.makeSbus import makeSbus
from pandapower.pypower.makeYbus import makeYbus
from pandapower.pypower.opf import opf
from pandapower.pypower.ppoption import ppoption

# Five significant digits, as published in PGLib-OPF v23.07 BASELINE.md (TYP).
OPF_REFERENCE = {
    "pglib_opf_case14_ieee": "2.1781e+03",
    "pglib_opf_case24_ieee_rts": "6.3352e+04",
    "pglib_opf_case30_ieee": "8.2085e+03",
    "pglib_opf_case57_ieee": "3.7589e+04",
    "pglib_opf_case118_ieee": "9.7214e+04",
    "pglib_opf_case300_ieee": "5.6522e+05",
}
PF_CASES = ("case89pegase", "case_ACTIVSg200", "case_ACTIVSg2000")
BASELINE = Path(__file__).resolve().parent / "ac_baseline.csv"
# Same order as the solvers' own stopping criteria; mismatch residuals are checked by threshold only.
VM_ATOL_PU = 1e-6
OBJECTIVE_RTOL = 1e-6


def baseline_differences(row, expected):
    problems = []
    if row["analysis"] != expected["analysis"] or int(row["buses"]) != int(expected["buses"]):
        problems.append("analysis type or bus count differs")
    for key in ("vmin_pu", "vmax_pu"):
        if abs(float(row[key]) - float(expected[key])) > VM_ATOL_PU:
            problems.append(f"{key} {row[key]} vs baseline {expected[key]}")
    if expected["objective"] and abs(float(row["objective"]) - float(expected["objective"])) > (
            OBJECTIVE_RTOL * abs(float(expected["objective"]))):
        problems.append(f"objective {row['objective']} vs baseline {expected['objective']}")
    return problems


def load_case(path):
    # These archive entries store numeric matrices as literals. Never execute .m files.
    source = re.sub(r"%[^\n]*", "", path.read_text(encoding="utf-8-sig"))
    case = {"version": "2", "baseMVA": float(re.search(r"mpc\.baseMVA\s*=\s*([\d.eE+-]+)", source)[1])}
    for key in ("bus", "gen", "branch", "gencost"):
        block = re.search(r"mpc\." + key + r"\s*=\s*\[([^\]]+)\]", source)[1]
        case[key] = np.loadtxt(StringIO(block.replace(";", "\n")), ndmin=2)
    bus, gen, branch = (case[k] for k in ("bus", "gen", "branch"))
    if np.any(bus[:, 1] == 4):
        raise ValueError("this archive checker expects all buses in service")
    on = gen[:, 7] > 0
    case["gen"] = gen[on].copy()
    case["gencost"] = case["gencost"][on].copy()
    case["branch"] = branch[branch[:, 10] > 0].copy()
    ids = {int(num): i for i, num in enumerate(bus[:, 0])}
    bus[:, 0] = np.arange(len(bus))
    for key, columns in (("gen", (0,)), ("branch", (0, 1))):
        for col in columns:
            case[key][:, col] = [ids[int(v)] for v in case[key][:, col]]
    for key, minimum in (("bus", 18), ("gen", 26), ("branch", 26)):
        case[key] = np.pad(case[key], ((0, 0), (0, max(0, minimum - case[key].shape[1]))))
    return case


def power_flow(case):
    base, bus, gen, branch = (case[k] for k in ("baseMVA", "bus", "gen", "branch"))
    ybus, _, _ = makeYbus(base, bus, branch)
    sbus = makeSbus(base, bus, gen)
    pq = np.where(bus[:, 1] == 1)[0]
    pvpq = np.where(np.isin(bus[:, 1], (1, 2)))[0]
    mag = bus[:, 7].copy()
    for g in gen:
        idx = int(g[0])
        if bus[idx, 1] in (2, 3):
            mag[idx] = g[5]
    theta = np.deg2rad(bus[:, 8])
    for _ in range(30):
        v = mag * np.exp(1j * theta)
        balance = v * (ybus @ v).conj() - sbus
        residual = np.r_[balance[pvpq].real, balance[pq].imag]
        error = np.abs(residual).max() * base
        if error <= 1e-6:
            return mag, error
        dvm, dva = dSbus_dV(ybus, v)
        jac = bmat([[dva[pvpq][:, pvpq].real, dvm[pvpq][:, pq].real],
                    [dva[pq][:, pvpq].imag, dvm[pq][:, pq].imag]], format="csr")
        dx = spsolve(jac, -residual)
        theta[pvpq] += dx[:len(pvpq)]
        mag[pq] += dx[len(pvpq):]
    raise ValueError("AC power flow did not converge")


def optimal_power_flow(case):
    # The bundled PYPOWER Hessian uses SciPy's retired conjugate-transpose alias.
    if not hasattr(spmatrix, "H"):
        spmatrix.H = property(lambda matrix: matrix.getH())
    opts = ppoption(VERBOSE=0, INIT="flat", PF_DC=False, OPF_FLOW_LIM=0,
                    OPF_IGNORE_ANG_LIM=False, OPF_VIOLATION=1e-7)
    result = opf(case, opts)
    if not result["success"]:
        raise ValueError("AC optimal power flow did not converge")
    base, bus, gen, branch = (result[k] for k in ("baseMVA", "bus", "gen", "branch"))
    ybus, _, _ = makeYbus(base, bus, branch)
    v = bus[:, 7] * np.exp(1j * np.deg2rad(bus[:, 8]))
    difference = (v * (ybus @ v).conj() - makeSbus(base, bus, gen)) * base
    error = max(abs(difference.real).max(), abs(difference.imag).max())
    if error > 1e-3:
        raise ValueError(f"nodal P/Q balance residual {error} exceeds 1e-3 MW/MVAr")
    return bus[:, 7], error, result["f"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("public", type=Path, help="repository's public directory")
    ap.add_argument("--no-baseline", action="store_true",
                    help=f"only print results; skip the comparison with {BASELINE.name}")
    args = ap.parse_args()
    columns = ["case", "analysis", "buses", "vmin_pu", "vmax_pu", "max_residual_MW_or_MVAr", "objective"]
    expected = {}
    if not args.no_baseline:
        with BASELINE.open(encoding="utf-8", newline="") as handle:
            expected = {row["case"]: row for row in csv.DictReader(handle)}
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(columns)
    paths = [args.public / "matpower/data" / f"{name}.m" for name in PF_CASES]
    paths.extend(args.public / "ieee/pglib-opf" / f"{name}.m" for name in OPF_REFERENCE)
    errors = []
    for path in paths:
        try:
            case = load_case(path)
            if path.stem.startswith("pglib_"):
                v, residual, obj = optimal_power_flow(case)
                if f"{obj:.4e}" != OPF_REFERENCE[path.stem]:
                    raise ValueError(f"objective {obj} differs from upstream {OPF_REFERENCE[path.stem]}")
                analysis = "AC OPF"
            else:
                v, residual = power_flow(case)
                obj, analysis = "", "AC PF"
            row = [path.stem, analysis, len(v), f"{min(v):.9f}", f"{max(v):.9f}", f"{residual:.3e}", obj]
            writer.writerow(row)
            sys.stdout.flush()
            if not args.no_baseline:
                if path.stem not in expected:
                    raise ValueError(f"no baseline row in {BASELINE.name}")
                problems = baseline_differences(dict(zip(columns, row)), expected[path.stem])
                if problems:
                    raise ValueError("; ".join(problems))
        except Exception as exc:
            errors.append((path.name, str(exc)))
    if expected and set(expected) != {path.stem for path in paths}:
        errors.append((BASELINE.name, "baseline cases differ from the solved cases"))
    for item in errors:
        print(*item, file=sys.stderr)
    if not errors and not args.no_baseline:
        print(f"PASS: {len(paths)} cases match {BASELINE.name} "
              f"(|dVm| <= {VM_ATOL_PU:g} pu, objective rel. <= {OBJECTIVE_RTOL:g})", file=sys.stderr)
    return bool(errors)


if __name__ == "__main__":
    sys.exit(main())
