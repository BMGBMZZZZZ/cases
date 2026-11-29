"""Compare the engineering engine with independent storage dispatch expectations."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import csv
import gzip
import json
import math
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
SHIPPED = HERE.parents[1] / "projects/tr4/solvers/tr4-phase1/engine-source.zip"
TOL = 1e-8


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def equal(actual, expected, label):
    if not math.isclose(actual, expected, abs_tol=TOL, rel_tol=0):
        raise ValueError(f"{label}: got {actual}, expected {expected}")


@contextmanager
def get_runner(source):
    if source.is_file() and source.suffix == ".zip":
        with tempfile.TemporaryDirectory(prefix="dispatch-engine-") as temp:
            folder = Path(temp)
            with ZipFile(source) as engine:
                engine.extractall(folder)
            yield folder / "runner.cjs"
    else:
        yield source.resolve(strict=True)


def run_case(bundle, folder, name, runner, reject=None):
    inp = folder / f"{name}.json"
    inp.write_text(json.dumps(bundle), encoding="utf-8")
    output = folder / name
    result = subprocess.run(["node", str(runner), str(inp), str(output)], capture_output=True,
                            encoding="utf-8", check=False)
    if reject is not None:
        if result.returncode == 0 or reject not in result.stderr or (output / "summary.json").exists():
            raise ValueError(f"{name}: expected an input rejection for {reject}, got {result.stderr}")
        return None
    if result.returncode:
        raise ValueError(f"{name}: {result.stderr}")
    summary = read_json(output / "summary.json")
    if summary["status"] != "completed" or summary["throughMin"] != bundle["window"]["endMin"]:
        raise ValueError(f"{name}: incomplete trajectory")
    with gzip.open(output / "intervals.json.gz", "rt", encoding="utf-8") as handle:
        return summary, json.load(handle)


def check_trace(summary, intervals, base):
    with (HERE / "golden.csv").open(encoding="utf-8", newline="") as handle:
        golden = list(csv.DictReader(handle))
    if len(golden) != len(intervals):
        raise ValueError(f"Expected {len(golden)} intervals, got {len(intervals)}")
    for row, expected in zip(intervals, golden):
        loads = {load["id"]: load for load in row["loads"]}
        ac = row["storage"][0]["acMW"]
        dt = (row["endMin"] - row["startMin"]) / 60
        start, end = row["energyStartMWh"]["B"], row["energyEndMWh"]["B"]
        pv = row["renewables"]["PV"]
        ens = sum(load["demandMW"] - load["servedMW"] for load in loads.values())
        actual = {"start_min":row["startMin"], "end_min":row["endMin"], "e_start_mwh":start,
                  "e_end_mwh":end, "soc_end_pu":end / base, "battery_ac_mw":ac,
                  "pcc_import_signed_mw":row["gridMW"], "pv_to_ac_mw":pv["actualMW"],
                  "curtailed_mw":pv["curtailedMW"], "critical_served_mw":loads["L"]["servedMW"],
                  "flex_served_mw":loads["F"]["servedMW"], "ens_mw":ens}
        for field, value in actual.items():
            equal(value, float(expected[field]), f"minute {row['startMin']} {field}")
        equal(start + dt * (0.8 * max(0, -ac) - max(0, ac) / 0.5), end, "cell-side energy")
        served = sum(load["servedMW"] for load in loads.values())
        equal(row["gridMW"] + pv["actualMW"] + ac, served, "AC bus balance")
        equal(pv["actualMW"] + pv["curtailedMW"], pv["resourceMW"], "PV balance")
    totals = {"demandMWh":6.45, "servedMWh":6.15, "physicalENSMWh":0.3, "criticalENSMWh":0,
              "importMWh":2.8, "exportMWh":1.0, "pvMWh":4.75, "curtailedMWh":2.0,
              "storageChargeMWh":1.5, "storageDischargeMWh":1.1}
    for field, expected in totals.items():
        equal(summary[field], expected, field)


def check_variants(bundle, work, runner):
    # Re-use only the first hour so each perturbation has a separate hand solution.
    first = deepcopy(bundle)
    first["window"]["endMin"] = 60
    first["input"]["rows"] = first["input"]["rows"][:1]
    for key in ("importLimitMW", "exportLimitMW"):
        invalid = deepcopy(first)
        del invalid["input"]["policy"][key]
        run_case(invalid, work, "missing-" + key, runner, reject=key)

    no_export = deepcopy(first)
    no_export["input"]["policy"]["exportLimitMW"] = 0
    totals, intervals = run_case(no_export, work, "no-export", runner)
    equal(totals["exportMWh"], 0, "zero export")
    equal(totals["curtailedMWh"], 3, "export displaced to curtailment")
    equal(totals["storageChargeMWh"], 1, "full battery charging energy")
    for row in intervals:
        equal(row["gridMW"], 0, "zero export pointwise")

    capped = deepcopy(first)
    capped["dispatchConstraints"] = [{"constraint_id":"PV-LIMIT", "target":{"type":"pv","id":"PV"},
                                      "windows":[{"startMin":0,"endMin":60}], "capMW":0.5}]
    totals, intervals = run_case(capped, work, "pv-capped", runner)
    equal(totals["pvMWh"], 0.5, "PV output after source cap")
    equal(totals["storageDischargeMWh"], 0.5, "storage covers limited PV")
    equal(totals["importMWh"] + totals["exportMWh"], 0, "source-limited PCC exchange")
    for row in intervals:
        equal(row["pvMW"], 0.5, "instantaneous PV cap")
    equal(intervals[-1]["energyEndMWh"]["B"], 1.4, "source-limited end energy")

    no_import = deepcopy(first)
    no_import["input"]["policy"]["importLimitMW"] = 0
    r = no_import["input"]["rows"][0]
    r["demandMW"] = {"L":0.5, "F":0}
    r["renewableAvailableMW"] = {"PV":0}
    totals, _ = run_case(no_import, work, "no-import", runner)
    equal(totals["importMWh"], 0, "zero import")
    equal(totals["storageDischargeMWh"], 0.5, "storage discharge with zero import")
    equal(totals["servedMWh"], 0.5, "served load with zero import")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, default=SHIPPED, help="engine-source.zip or runner.cjs")
    args = parser.parse_args()
    bundle = read_json(HERE / "input.json")
    base = bundle["input"]["scenario"]["config"]["storage"][0]["baseMWh"]
    with get_runner(args.engine) as runner, tempfile.TemporaryDirectory(prefix="storage-golden-") as tmp:
        work = Path(tmp)
        summary, intervals = run_case(bundle, work, "mixed-dispatch", runner)
        check_trace(summary, intervals, base)
        check_variants(bundle, work, runner)
    print("PASS: 8 chronological intervals, 10 energy totals, 3 operating limits, 2 rejected inputs.")


if __name__ == "__main__":
    main()
