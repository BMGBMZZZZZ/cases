"""Replay frozen compiled cases in Node with a checksum-locked HiGHS runtime."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
ARCHIVE_SHA = "f54cad62502cce4eb832f2aa137f6635c976523329842d78c5ec217309b73717"
METRICS = ("demandMWh", "servedMWh", "physicalENSMWh", "criticalENSMWh",
           "importMWh", "exportMWh", "pvMWh", "storageChargeMWh", "storageDischargeMWh",
           "verifiedMinutes")


def read_json(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE.parents[1] / "data" / "phase1",
                        help="Directory containing inputs/ and cases/ after unpack")
    parser.add_argument("--case", default="all", help="Input filename stem, or all")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--highs-archive", type=Path, help="Optional previously downloaded highs-1.15.4.tgz")
    args = parser.parse_args()
    inputs = {path.stem: path for path in sorted((args.data / "inputs").glob("*.json"))}
    if not inputs or (args.case != "all" and args.case not in inputs):
        parser.error("No matching input. Unpack data first, then select a published case ID.")
    if args.output.exists():
        parser.error("--output must be a new directory")
    archive = HERE / "engine-source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
        raise ValueError("Engine source ZIP digest mismatch")
    with tempfile.TemporaryDirectory(prefix="tr4-engine-") as tmp:
        engine = Path(tmp)
        with ZipFile(archive) as package:
            package.extractall(engine)
        dist = read_json(engine / "vendor/highs-1.15.4.manifest.json")
        if args.highs_archive:
            payload = args.highs_archive.read_bytes()
        else:
            with urlopen(dist["registry_url"], timeout=60) as response:
                payload = response.read()
        if hashlib.sha256(payload).hexdigest() != dist["archive_sha256"]:
            raise ValueError("HiGHS package digest mismatch")
        (engine / "vendor" / dist["archive"]).write_bytes(payload)
        node = shutil.which("node")
        if not node:
            raise RuntimeError("Node.js 22 or later is required")
        cmd = [node, str(engine / "runner.cjs")]
        subprocess.run(cmd + ["--check"], check=True, stdout=subprocess.PIPE)
        args.output.mkdir(parents=True)
        for case in inputs if args.case == "all" else [args.case]:
            target = args.output / case
            subprocess.run(cmd + [str(inputs[case]), str(target)], check=True, stdout=subprocess.PIPE)
            expected = read_json(args.data / "cases" / case / "summary.json")
            actual = read_json(target / "summary.json")
            for key in METRICS:
                if not math.isclose(actual[key], expected[key], rel_tol=1e-10, abs_tol=1e-7):
                    raise ValueError(f"{case}/{key}: {actual[key]} vs {expected[key]}")
            print(f"{case}: verified {len(METRICS)} summary values", flush=True)


if __name__ == "__main__":
    run()
