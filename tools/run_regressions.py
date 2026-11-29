"""Run the new regression suites from any working directory."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
# Steps in a suite share a temporary directory, including native solver output.
SUITES = {
    "ac-limits": [("python", "ac-limits-islands/verify.py")],
    "faults": [("python", "sequence-faults/run.py")],
    "harmonics": [("python", "harmonics/verify.py")],
    "smib": [("python", "transient-stability/smib/replay.py")],
    "storage": [("node-via-python", "storage-dispatch/verify.py")],
    "dc-contingency": [("power-python", "dc-contingency/verify.py", "--pypower")],
    "dispatch-opf": [("power-python", "dispatch-opf/verify.py")],
    "state-estimation": [("power-python", "state-estimation/run.py")],
    "large-ac": [("power-python", "large-ac/verify.py")],
    "faults-pandapower": [("power-python", "sequence-faults/run.py", "--pandapower")],
    "kundur": [("andes-python", "transient-stability/andes-kundur/replay.py")],
    "harmonics-opendss": [("powershell", "harmonics/verify_opendss.ps1")],
    "ieee13-opendss": [("powershell", "ieee13-phase/solve.ps1", "-Output", "{output}"),
                       ("python", "ieee13-phase/verify.py", "{output}")],
}
PORTABLE = ("ac-limits", "faults", "harmonics", "smib")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--list", action="store_true", help="list suite IDs and interpreters")
    choice.add_argument("--all", action="store_true", help="run every suite, including native OpenDSS")
    choice.add_argument("--suite", nargs="+", choices=tuple(SUITES), help="run named suites")
    p.add_argument("--power-python", default=sys.executable, help="Python with SciPy and pandapower 3.5.6")
    p.add_argument("--andes-python", default=sys.executable, help="Python with ANDES 2.0.0")
    p.add_argument("--powershell", default=shutil.which("pwsh") or shutil.which("powershell") or "pwsh",
                   help="PowerShell with access to the registered EPRI OpenDSS COM server")
    args = p.parse_args()
    if args.list:
        for name, steps in SUITES.items():
            print(f"{name:20} {', '.join(step[0] for step in steps)}")
        return 0
    commands = {"python": [sys.executable], "node-via-python": [sys.executable],
                "power-python": [args.power_python], "andes-python": [args.andes_python],
                "powershell": [args.powershell, "-NoProfile", "-NonInteractive", "-File"]}
    requested = list(SUITES) if args.all else args.suite or list(PORTABLE)
    failed = []
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for name in requested:
        print(f"\n=== {name} ===", flush=True)
        try:
            with tempfile.TemporaryDirectory(prefix="elgrid-regression-") as tmp:
                output = str(Path(tmp) / "result.json")
                for kind, script, *opts in SUITES[name]:
                    command = commands[kind] + [str(ROOT / "regression" / script)]
                    command.extend(x.format(output=output) for x in opts)
                    subprocess.run(command, check=True, cwd=ROOT, env=env)
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"FAIL {name}: {error}", file=sys.stderr, flush=True)
            failed.append(name)
    print(f"\n{len(requested)-len(failed)}/{len(requested)} suites passed", flush=True)
    if failed:
        print("Failed: " + ", ".join(failed), file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
