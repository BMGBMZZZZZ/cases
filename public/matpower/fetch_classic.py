"""Fetch pinned MATPOWER data or read the exact files from an installed release."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import urlopen


def materialize(case, output, source_dir):
    destination = output / (case["name"] + ".m")
    expected = case["sha256"]
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).hexdigest() == expected:
            return "verified"
        raise ValueError(f"{destination} exists with a different digest")
    if source_dir is None:
        with urlopen(case["raw_url"], timeout=45) as response:
            data = response.read()
    else:
        data = (source_dir / destination.name).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{destination.name}: downloaded or installed bytes differ from the pinned version")
    output.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # Atomic and safe when two processes request the same pinned bytes.
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)
    return "saved"


def main():
    home = Path(__file__).resolve().parent
    manifest = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
    cases = {c["name"]: c for c in manifest["cases"] if c["mode"] == "upstream-download"}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", metavar="CASE", nargs="*", help="Default: all nine classic cases.")
    parser.add_argument("--source-dir", type=Path, help="MATPOWER 8.1 data directory for offline use.")
    parser.add_argument("--output", type=Path, default=home / "downloaded")
    args = parser.parse_args()
    invalid = set(args.names) - set(cases)
    if invalid:
        parser.error("Unknown names: " + ", ".join(sorted(invalid)) + ". Available: " + ", ".join(cases))
    try:
        for name in args.names or cases:
            print(f"{name}: {materialize(cases[name], args.output, args.source_dir)}")
    except (OSError, URLError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
