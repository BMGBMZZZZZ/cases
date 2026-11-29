"""Replay clean, biased and underobserved SCADA data on a four-bus network."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import pandapower as pp
from pandapower.estimation import estimate, remove_bad_data
from pandapower.estimation.state_estimation import StateEstimation
from scipy.stats import chi2

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "network.json").read_text(encoding="utf-8"))


def network():
    net = pp.create_empty_network(sn_mva=CFG["base_mva"], f_hz=CFG["frequency_hz"])
    for i in range(4):
        pp.create_bus(net, vn_kv=CFG["nominal_kv"], name=f"B{i}")
    pp.create_ext_grid(
        net,
        CFG["slack_bus"],
        vm_pu=CFG["slack_vm_pu"],
        va_degree=CFG["slack_va_degree"],
    )
    for load in CFG["loads"]:
        pp.create_load(net, **load)
    for i, line in enumerate(CFG["lines"]):
        pp.create_line_from_parameters(net, **line, **CFG["line_per_km"], name=f"L{i}")
    return net


def measurements(net, rows, scenario):
    for idx, row in enumerate(rows):
        sensor = row["sensor"]
        if scenario == "underobserved" and sensor not in CFG["underobserved_sensors"]:
            continue
        value = float(row["measured"])
        if scenario == "biased" and sensor == CFG["corrupt_sensor"]:
            value += CFG["added_bias"]
        pp.create_measurement(
            net,
            row["quantity"],
            row["element_type"],
            value,
            float(row["sigma"]),
            int(row["element"]),
            side=row["side"] or None,
            index=idx,
            name=sensor,
        )


def fit(net, truth):
    engine = StateEstimation(net, tolerance=1e-9, maximum_iterations=30, recycle=True)
    result = engine.estimate(zero_injection=None)
    if not result["success"]:
        raise ValueError("WLS failed on an observable input")
    solver = engine.solver
    residual = np.ravel(solver.r)
    h = solver.H
    covariance = np.diag(1.0 / np.diag(solver.R_inv)) - h @ np.linalg.solve(
        solver.Gm, h.T
    )
    normalized = np.abs(residual) / np.sqrt(np.diag(covariance))
    max_index = int(engine.eppci.pp_meas_indices[np.argmax(normalized)])
    rank = int(np.linalg.matrix_rank(h))
    dof = len(residual) - rank
    j = float(residual @ solver.R_inv @ residual)
    boundary = float(chi2.ppf(1.0 - CFG["chi2_false_alarm"], dof))
    diff = np.abs(net.res_bus_est[["vm_pu", "va_degree"]].to_numpy() - truth)
    return {
        "count": len(residual),
        "rank": rank,
        "dof": dof,
        "j": j,
        "chi2_limit": boundary,
        "alarm": j > boundary,
        "largest_normalized": float(max(normalized)),
        "highest_sensor": str(net.measurement.at[max_index, "name"]),
        "max_vm_error_pu": float(diff[:, 0].max()),
        "max_angle_error_degree": float(diff[:, 1].max()),
    }


def run(selected=None):
    with (ROOT / "measurements.csv").open(encoding="utf-8", newline="") as src:
        rows = list(csv.DictReader(src))
    reference = network()
    pp.runpp(reference, numba=False, lightsim2grid=False, tolerance_mva=1e-10)
    truth = reference.res_bus[["vm_pu", "va_degree"]].to_numpy()
    archived = np.genfromtxt(ROOT / "truth.csv", delimiter=",", names=True)
    np.testing.assert_allclose(
        truth,
        np.column_stack((archived["vm_pu"], archived["va_degree"])),
        rtol=0,
        atol=1e-9,
    )
    for row in rows:
        idx = int(row["element"])
        col = row["quantity"]
        if row["element_type"] == "bus":
            val = reference.res_bus.at[
                idx, {"v": "vm_pu", "p": "p_mw", "q": "q_mvar"}[col]
            ]
        else:
            val = reference.res_line.at[
                idx, f"{col}_{row['side']}_{'mw' if col == 'p' else 'mvar'}"
            ]
        np.testing.assert_allclose(float(row["true_value"]), val, rtol=0, atol=1e-9)
        np.testing.assert_allclose(
            float(row["measured"]),
            val + float(row["sigma"]) * float(row["fixed_noise_in_sigma"]),
            rtol=0,
            atol=1e-9,
        )
    results = {}
    for scenario in [selected] if selected else ("clean", "biased", "underobserved"):
        net = network()
        measurements(net, rows, scenario)
        if scenario == "underobserved":
            # Each of the only four rows directly observes a distinct voltage magnitude.
            # The three non-reference phase-angle columns are exactly zero.
            try:
                estimate(net, zero_injection=None)
            except UserWarning as exc:
                if "Measurements available: 4. Measurements required: 7" not in str(
                    exc
                ):
                    raise
                results[scenario] = {
                    "status": "rejected",
                    "count": 4,
                    "states": 7,
                    "reason": str(exc),
                }
            else:
                raise ValueError("WLS did not reject the voltage-only input")
            continue
        result = fit(net, truth)
        if result["rank"] != 7 or result["alarm"] != (scenario == "biased"):
            raise ValueError(
                f"unexpected observability or chi-square decision: {result}"
            )
        results[scenario] = result
        if scenario == "biased":
            if (
                result["highest_sensor"] != CFG["corrupt_sensor"]
                or result["largest_normalized"] <= CFG["lnr_threshold"]
            ):
                raise ValueError(
                    "largest normalized residual failed to locate biased sensor"
                )
            before = set(net.measurement.name)
            if not remove_bad_data(
                net,
                rn_max_threshold=CFG["lnr_threshold"],
                tolerance=1e-9,
                maximum_iterations=30,
            ):
                raise ValueError("bad-data removal failed")
            if before - set(net.measurement.name) != {CFG["corrupt_sensor"]}:
                raise ValueError("wrong sensors removed by pandapower")
            result = fit(net, truth)
            results["after_removal"] = result
        if (
            result["alarm"]
            or result["max_vm_error_pu"] > 0.002
            or result["max_angle_error_degree"] > 0.05
        ):
            raise ValueError(f"state or residual outside acceptance limits: {result}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("clean", "biased", "underobserved"))
    results = run(parser.parse_args().case)
    expected = json.loads((ROOT / "baseline.json").read_text(encoding="utf-8"))
    for scenario, outcome in results.items():
        if scenario != "underobserved":
            for metric in (
                "j",
                "largest_normalized",
                "max_vm_error_pu",
                "max_angle_error_degree",
            ):
                np.testing.assert_allclose(
                    outcome[metric], expected[scenario][metric], rtol=1e-5, atol=1e-8
                )
    print(json.dumps(results, indent=2, allow_nan=False))
