"""Run selected regression cases from an integrity-checked pandapower release."""
import argparse
import hashlib
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

VERSION = "3.5.6"
COMMIT = "fe517927858f8ffb8ef28db5a15f1a175f57dbbd"
FILENAME = "test_iec60909_4.py"
URL = (f"https://raw.githubusercontent.com/e2nIEE/pandapower/{COMMIT}"
       f"/pandapower/test/shortcircuit/{FILENAME}")
SHA256 = "b3d84b681b14824942b13ed36ab0be3586f1b6566d85676a45c03a0c0ee14c48"
TESTS = ("test_iec_60909_4_3ph", "test_iec_60909_4_3ph_min",
         "test_iec_60909_4_2ph", "test_iec_60909_4_1ph")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path,
                        help="local upstream test file for offline use")
    args = parser.parse_args()
    try:
        installed = version("pandapower")
        version("pytest")
    except PackageNotFoundError as exc:
        parser.exit(2, f"Missing dependency: {exc.name}. See README.md.\n")
    if installed != VERSION:
        parser.exit(2, f"Expected pandapower {VERSION}, found {installed}.\n")
    try:
        if args.source:
            data = args.source.read_bytes()
        else:
            with urlopen(URL, timeout=30) as response:
                data = response.read()
    except OSError as exc:
        parser.exit(2, f"Could not read the upstream file: {exc}. "
                    "Use --source PATH for offline reproduction.\n")

    # A Windows checkout may have converted the Git blob's LF line endings to CRLF.
    data = data.replace(b"\r\n", b"\n")
    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != SHA256:
        parser.exit(2, f"Upstream file checksum mismatch: {actual_sha}\n")

    with TemporaryDirectory() as scratch:
        test_file = Path(scratch) / FILENAME
        test_file.write_bytes(data)
        selectors = [f"{test_file}::{test}" for test in TESTS]
        env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        # The small reference network can run without compiling Numba kernels.
        env.setdefault("NUMBA_DISABLE_JIT", "1")
        cmd = [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
               *selectors]
        return subprocess.run(cmd, cwd=scratch, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
