"""Recalculate the published TR4 AC snapshots and external-grid fault cases."""
import argparse
from collections import Counter
import csv
import json
import math
import os
from pathlib import Path

os.environ.setdefault("NUMBA_DISABLE_JIT", "1")
import pandapower as pp
from pandapower.shortcircuit import calc_sc
from power_flow import solve


HERE = Path(__file__).resolve().parent
TOL = {"pcc_import_mw": 1e-5, "pcc_q_mvar": 1e-5, "served_load_mw": 1e-5,
       "unserved_load_mw": 1e-5, "loss_mw": 1e-5, "min_vm_pu": 1e-6,
       "max_vm_pu": 1e-6, "min_load_10kv_vm_pu": 1e-6, "max_loading_percent": 1e-4}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def indexed(rows_, *keys):
    result = {tuple(r[k] for k in keys): r for r in rows_}
    if len(result) != len(rows_):
        raise ValueError(f"Duplicate {keys}")
    return result


def write(path, data):
    fields = dict.fromkeys(key for row in data for key in row)
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(data)


def check(expected, actual, tol, label):
    if (expected in ("", None)) and actual is None:
        return
    if actual is None or expected in ("", None) or not math.isclose(float(expected), actual, rel_tol=0, abs_tol=tol):
        raise ValueError(f"{label}: computed {actual}, expected {expected}, tolerance {tol}")


def power_flow(data, out):
    cases = read_json(data / "mapped_inputs/cases.json")["cases"]
    model = read_json(data / "topology/tr4_network.json")
    reference = indexed(rows(data / "power_flow/load_flow_summary.csv"), "case_id")
    if len(cases) != len(reference) or {(c["case_id"],) for c in cases} != reference.keys():
        raise ValueError("AC input and frozen case IDs differ")
    ref_buses = indexed(rows(data / "power_flow/buses_results.csv"), "case_id", "id")
    summaries = []
    details = {key: [] for key in ("buses", "branches", "loads", "sources", "pcc")}
    for case in cases:
        label = case["case_id"]
        row = {"case_id": label, "solve_status": case["availability"]}
        ref = reference[label,]
        if case["availability"] == "READY_SCREENING":
            result = solve(model, case["scenario"])
            row.update(result["summary"], solve_status=result["status"])
            for name, tolerance in TOL.items():
                check(ref[name], row[name], tolerance, f"{label}/{name}")
            for table, output in details.items():
                for asset, values in result[table].items():
                    if table == "buses":
                        check(ref_buses[label, asset]["vm_pu"], values["vm_pu"], 1e-6, f"{label}/{asset}/vm")
                    output.append({"case_id": label, "id": asset, **values})
        if ref["solve_status"] != row["solve_status"]:
            raise ValueError(f"{label}: unexpected solve status")
        summaries.append(row)
    if len(details["buses"]) != len(ref_buses):
        raise ValueError("Missing archived bus rows")
    write(out / "power_flow_summary.csv", summaries)
    for table, output in details.items():
        write(out / f"{table}.csv", output)
    return dict(Counter(row["solve_status"] for row in summaries))


def short_circuit(data, out):
    matrix = rows(data / "historical/short_circuit/short_circuit_case_matrix.csv")
    reference = indexed(rows(data / "short_circuit/short_circuit_case_matrix.csv"), "case_id")
    if indexed(matrix, "case_id").keys() != reference.keys():
        raise ValueError("Fault input and reference case IDs differ")
    computed = {}
    eligible = [r for r in matrix if r["source_contribution"] == "external_grid_only"]
    if any(r["fault_type"] != "3ph_bolted" for r in eligible):
        raise ValueError("External-source screening expects a three-phase bolted fault")
    for mode, strength in sorted({(r["case"], r["source_case"]) for r in eligible}):
        net = pp.from_json(str(data / "models" / f"{mode}.json"))
        for table in ("gen", "sgen", "motor", "storage"):
            net[table].loc[:, "in_service"] = False
        if int(net.ext_grid.in_service.sum()) != 1:
            raise ValueError(f"{mode}: expected exactly one energized external grid")
        calc_sc(net, fault="3ph", case=strength, ip=True, ith=True, tk_s=1.0,
                kappa_method="C", lv_tol_percent=10)
        buses = dict(zip(net.bus.name, net.bus.index))
        for case in eligible:
            if (case["case"], case["source_case"]) != (mode, strength):
                continue
            label = case["case_id"]
            bus = buses[case["fault_bus"]]
            if net.bus.at[bus, "vn_kv"] <= 1:
                raise ValueError("This replay covers the 10 and 35 kV screening buses")
            res = net.res_bus_sc.loc[bus]
            values = {"ikss_ka": float(res.ikss_ka), "ip_ka_external_source_only": float(res.ip_ka),
                      "skss_mva": math.sqrt(3) * net.bus.at[bus, "vn_kv"] * float(res.ikss_ka)}
            for name, val in values.items():
                check(reference[label,][name], val, 1e-5, f"{label}/{name}")
            computed[label] = values
    results = []
    for case in matrix:
        label = case["case_id"]
        if case["status"] != reference[label,]["status"] or (label in computed) != bool(reference[label,]["ikss_ka"]):
            raise ValueError(f"{label}: status/coverage mismatch")
        results.append({**case, **computed.get(label, {})})
    write(out / "short_circuit_matrix.csv", results)
    return {"computed": len(computed), "pending": len(matrix) - len(computed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE.parents[1] / "data/phase2")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"pandapower": pp.__version__, "power_flow": power_flow(args.data, args.output),
              "short_circuit": short_circuit(args.data, args.output)}
    (args.output / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
