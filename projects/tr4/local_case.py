"""Import the frozen local TR4 study and replay selected cases (Python >= 3.9)."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from math import isclose, isfinite
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


HERE = Path(__file__).resolve().parent
DEFAULT_DATA = HERE / "data"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def member(base, name):
    target = (base / name).resolve()
    if base.resolve() not in target.parents:
        raise ValueError(f"File outside the case directory: {name}")
    return target


def check_file(path, item):
    if path.stat().st_size != item["bytes"] or sha256(path) != item["sha256"]:
        raise ValueError(f"Frozen file mismatch: {path}")


def check_package(manifest, data):
    for item in manifest["files"]:
        check_file(member(data, item["target"]), item)
    for case in manifest["phase1_cases"]:
        bundle = read_json(data / case["input"])
        series, window = bundle["input"], bundle["window"]
        count = case["simulation_hours"]
        if (series["resolutionMin"] != 60 or series["timezoneOffsetMinutes"] != 120
                or len(series["rows"]) != count
                or any(r["timeMin"] != i * 60 for i, r in enumerate(series["rows"]))
                or window["statStartMin"] != case["warmup_hours"] * 60
                or window["endMin"] != count * 60
                or count - case["warmup_hours"] != case["statistics_hours"]):
            raise ValueError(f"Unexpected time grid or statistics window: {case['id']}")
    comparisons = read_csv(data / "phase1/reference/comparison.csv")
    keys = {(r["run_id"], r["metric"]) for r in comparisons}
    if (len(comparisons) != 270 or len(keys) != 270
            or any(r["within_tolerance"] != "True" for r in comparisons)):
        raise ValueError("Phase-one archive comparison failed")
    flow = read_csv(data / "phase2/power_flow/load_flow_summary.csv")
    faults = read_csv(data / "phase2/short_circuit/short_circuit_case_matrix.csv")
    mapped = read_json(data / "phase2/mapped_inputs/cases.json")["cases"]
    if {r["case_id"] for r in mapped} != {r["case_id"] for r in flow}:
        raise ValueError("Load flow and mapped case IDs differ")
    if (Counter(r["solve_status"] for r in flow) != manifest["phase2_counts"]["load_flow"]
            or Counter(r["status"] for r in faults) != manifest["phase2_counts"]["short_circuit"]):
        raise ValueError("Phase-two status counts differ")
    for row in faults:
        if row["status"] == "screening_computed":
            if not isfinite(float(row["ikss_ka"])) or float(row["ikss_ka"]) <= 0:
                raise ValueError(f"Invalid fault current: {row['case_id']}")
        elif not row["reason"].strip() or row["ikss_ka"].strip():
            raise ValueError(f"Incomplete pending fault record: {row['case_id']}")
    print(f"{len(manifest['files'])} files checked; 10 dispatch cases, 270 archive comparisons, "
          f"{len(flow)} flow entries and {len(faults)} fault entries verified.")


def archive_index():
    return read_json(HERE / "archives" / "index.json")["archives"]


def unpack(manifest, destination):
    if destination.exists():
        raise ValueError(f"Destination exists; use verify or choose a new --data directory: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".tr4-import-") as tmp:
        staged = Path(tmp) / "data"
        for archive in archive_index():
            path = member(HERE / "archives", archive["file"])
            check_file(path, archive)
            expected = {item["path"]: item for item in archive["members"]}
            with tarfile.open(path, "r|xz") as bundle:
                for info in bundle:
                    if not info.isfile() or info.name in seen or info.name not in expected:
                        raise ValueError(f"Unexpected archive member: {info.name}")
                    item = expected.pop(info.name)
                    if info.size != item["bytes"]:
                        raise ValueError(f"Unexpected size: {info.name}")
                    seen.add(info.name)
                    target = member(staged, info.name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.extractfile(info) as source, target.open("xb") as writer:
                        shutil.copyfileobj(source, writer)
                    check_file(target, item)
            if expected:
                raise ValueError(f"Missing members in {archive['file']}")
        check_package(manifest, staged)
        staged.rename(destination)
    print(f"Restored and verified {len(seen)} study files in {destination}")


def verify_data(manifest, data):
    check_package(manifest, data)
    if (data / "phase1/cases").is_dir():
        count = 0
        for archive in archive_index():
            for item in archive["members"]:
                check_file(member(data, item["path"]), item)
                count += 1
        print(f"Verified all {count} published member digests.")


def import_local(manifest, root, destination):
    if destination.exists():
        raise ValueError(f"Destination exists; use verify, or choose a new --data directory: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".tr4-import-") as folder:
        staged = Path(folder) / "data"
        for item in manifest["files"]:
            source = member(root, item["source"])
            target = member(staged, item["target"])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        check_package(manifest, staged)
        staged.rename(destination)


def check_close(actual, expected, label, tolerance=1e-6):
    if not isclose(float(actual), float(expected), abs_tol=tolerance, rel_tol=0):
        raise ValueError(f"{label}: {actual} vs archived {expected}")


def dispatch(manifest, data, engine, case_id, output):
    engine = engine.resolve(strict=True)
    if sha256(engine) != manifest["engine"]["sha256"]:
        raise ValueError("Runner SHA-256 differs from the reference")
    case = next(c for c in manifest["phase1_cases"] if c["id"] == case_id)
    case_file = data / case["input"]
    check_file(case_file, next(f for f in manifest["files"] if f["target"] == case["input"]))
    if output.exists():
        raise ValueError(f"Select a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["node", str(engine), "--check"], check=True)
    reference = next(r for r in read_csv(data / "phase1/reference/verified_summary.csv")
                     if r["run_id"] == case_id)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".tr4-run-") as tmp:
        result = Path(tmp) / "case"
        subprocess.run(["node", str(engine), str(case_file.resolve()), str(result)], check=True)
        summary = read_json(result / "summary.json")
        if summary["status"] != "completed":
            raise ValueError(f"Runner status: {summary['status']}")
        check_close(summary["verifiedMinutes"], case["statistics_hours"] * 60, "statistics window")
        for field, column in (("demandMWh", "demand_mwh"), ("servedMWh", "served_mwh"),
                              ("importMWh", "import_mwh"), ("exportMWh", "export_mwh"),
                              ("criticalENSMWh", "critical_ens_mwh"),
                              ("storageChargeMWh", "charge_mwh"),
                              ("storageDischargeMWh", "discharge_mwh")):
            check_close(summary[field], reference[column], field)
        result.rename(output)
    print(f"Checked seven energy totals and the statistics window for {case_id}.")


def models(manifest, data):
    import pandapower as pp

    for item in manifest["files"]:
        if not item["target"].startswith("phase2/models/"):
            continue
        path = data / item["target"]
        check_file(path, item)
        net = pp.from_json(str(path))
        archived = net.res_bus["vm_pu"].dropna().copy()
        pp.runpp(net, numba=False)
        solved = net.res_bus["vm_pu"].dropna()
        if not net.converged or archived.empty or not archived.index.equals(solved.index):
            raise ValueError(f"Unexpected energized buses in {path.name}")
        check_close((archived - solved).abs().max(), 0, path.name)
        print(f"{path.stem}: min Vm = {solved.min():.6f} pu, grid P = {net.res_ext_grid.p_mw.sum():.6f} MW")


def main():
    manifest = read_json(HERE / "manifest.json")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ops = parser.add_subparsers(dest="action", required=True)
    importer = ops.add_parser("import")
    importer.add_argument("root", type=Path, help="EL-grid study root")
    ops.add_parser("verify")
    ops.add_parser("unpack", help="Restore all inputs and results shipped with this repository")
    replay = ops.add_parser("dispatch")
    replay.add_argument("case", choices=[c["id"] for c in manifest["phase1_cases"]])
    replay.add_argument("--engine", type=Path, required=True, help="EL-grid phase1_v2/engine/runner.cjs")
    replay.add_argument("--out", type=Path, required=True)
    ops.add_parser("models")
    args = parser.parse_args()
    data = args.data.resolve()
    if args.action == "import":
        import_local(manifest, args.root.resolve(), data)
    elif args.action == "unpack":
        unpack(manifest, data)
    elif args.action == "verify":
        verify_data(manifest, data)
    elif args.action == "dispatch":
        dispatch(manifest, data, args.engine, args.case, args.out.resolve())
    else:
        models(manifest, data)


if __name__ == "__main__":
    main()
