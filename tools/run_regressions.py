"""Run the repository's verification suites from any working directory.

Without options, the fast suites that need only the Python 3.10+ standard library run.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter


ROOT = Path(__file__).resolve().parents[1]
NEEDS = ("node", "power", "andes", "opendss", "network")
UNPACK_TR4 = ("python", "projects/tr4/local_case.py", "--data", "{tmp}/tr4", "unpack")
# Steps run from the repository root and share one temporary directory, {tmp}; {output} is a file in it.
# "needs" lists what a suite requires beyond the Python standard library. "offline" names a runner
# option that is forwarded to the last step and replaces the download behind the "network" need.
# "requires" names a runner option without which the suite cannot run at all.
SUITES = {
    "catalog": {"steps": [("python", "tools/validate.py")]},
    "ac-limits": {"steps": [("python", "regression/ac-limits-islands/verify.py")]},
    "faults": {"steps": [("python", "regression/sequence-faults/run.py")]},
    "harmonics": {"steps": [("python", "regression/harmonics/verify.py")]},
    "smib": {"steps": [("python", "regression/transient-stability/smib/replay.py")]},
    "rustpower-5bus": {"steps": [("python", "examples/rustpower-5bus/verify.py")]},
    "feeder-blobs": {"steps": [("python", "public/ieee-feeders/verify.py")]},
    "ibr-protection": {"steps": [("python", "regression/ibr-fault-protection/verify.py")]},
    "capacitor-resonance": {"steps": [("python", "regression/capacitor-resonance/verify.py")]},
    "aidc-mv-2n": {"steps": [("python", "regression/aidc/mv-2n/verify.py")]},
    "aidc-ride-through": {"steps": [("python", "regression/aidc/ride-through/verify.py")]},
    "aidc-gpu-oscillation": {"steps": [("python", "regression/aidc/gpu-oscillation/verify.py")]},
    "microgrid-sc": {"steps": [("python", "regression/microgrid-short-circuit/verify.py")]},
    "motor-starting": {"steps": [("python", "regression/island-motor-starting/verify.py")]},
    "results-csv": {"steps": [("python", "tools/results_csv.py", "selftest")]},
    "tr4-archive": {"steps": [UNPACK_TR4]},
    "storage": {"needs": ("node",), "steps": [("python", "regression/storage-dispatch/verify.py")]},
    "tr4-phase1": {"needs": ("node", "network"), "offline": ("--highs-archive", "highs_archive"),
                   "steps": [UNPACK_TR4, ("python", "projects/tr4/solvers/tr4-phase1/replay.py",
                                          "--data", "{tmp}/tr4/phase1", "--output", "{tmp}/phase1")]},
    "microgrid-bridge": {"needs": ("node",), "requires": ("--fsm-mg", "fsm_mg"),
                         "steps": [("python", "examples/microgrid-bridge/verify.py", "{fsm_mg}")]},
    "dc-contingency": {"needs": ("power",),
                       "steps": [("power-python", "regression/dc-contingency/verify.py", "--pypower")]},
    "dispatch-opf": {"needs": ("power",), "steps": [("power-python", "regression/dispatch-opf/verify.py")]},
    "state-estimation": {"needs": ("power",),
                         "steps": [("power-python", "regression/state-estimation/run.py")]},
    "large-ac": {"needs": ("power",), "steps": [("power-python", "regression/large-ac/verify.py")]},
    "faults-pandapower": {"needs": ("power",),
                          "steps": [("power-python", "regression/sequence-faults/run.py", "--pandapower")]},
    "ibr-protection-pandapower": {"needs": ("power",), "steps": [
        ("power-python", "regression/ibr-fault-protection/verify.py", "--pandapower")]},
    "capacitor-resonance-dss": {"needs": ("power",), "steps": [
        ("power-python", "regression/capacitor-resonance/verify.py", "--opendss")]},
    "aidc-mv-2n-pandapower": {"needs": ("power",), "steps": [
        ("power-python", "regression/aidc/mv-2n/verify.py", "--pandapower")]},
    "microgrid-sc-pandapower": {"needs": ("power",), "steps": [
        ("power-python", "regression/microgrid-short-circuit/verify.py", "--pandapower")]},
    "microgrid-sc-dss": {"needs": ("power",), "steps": [
        ("power-python", "regression/microgrid-short-circuit/verify.py", "--opendss")]},
    "motor-starting-pandapower": {"needs": ("power",), "steps": [
        ("power-python", "regression/island-motor-starting/verify.py", "--pandapower")]},
    "matpower-pglib-ac": {"needs": ("power",),
                          "steps": [("power-python", "verification/ac/check_matpower_ac.py", "public")]},
    "pandapower-networks": {"needs": ("power",), "steps": [("power-python", "public/pandapower/run_cases.py")]},
    "iec60909-4": {"needs": ("power", "network"), "offline": ("--source", "iec_source"),
                   "steps": [("power-python", "public/iec60909/run_checks.py")]},
    "tr4-phase2": {"needs": ("power",),
                   "steps": [UNPACK_TR4, ("power-python", "projects/tr4/solvers/tr4-phase2/replay.py",
                                          "--data", "{tmp}/tr4/phase2", "--output", "{tmp}/phase2")]},
    "kundur": {"needs": ("andes",),
               "steps": [("andes-python", "regression/transient-stability/andes-kundur/replay.py")]},
    "harmonics-opendss": {"needs": ("opendss",), "steps": [("powershell", "regression/harmonics/verify_opendss.ps1")]},
    "ieee13-opendss": {"needs": ("opendss",),
                       "steps": [("powershell", "regression/ieee13-phase/solve.ps1", "-Output", "{output}"),
                                 ("python", "regression/ieee13-phase/verify.py", "{output}")]},
}
DEFAULT = ("catalog", "ac-limits", "faults", "harmonics", "smib", "rustpower-5bus", "feeder-blobs",
           "ibr-protection", "capacitor-resonance", "aidc-mv-2n", "aidc-ride-through", "aidc-gpu-oscillation",
           "microgrid-sc", "motor-starting", "results-csv")


def needs(name, args):
    suite = SUITES[name]
    offline = suite.get("offline")
    if offline and getattr(args, offline[1]):
        return tuple(n for n in suite.get("needs", ()) if n != "network")
    return suite.get("needs", ())


def describe():
    width = max(map(len, SUITES)) + 1
    print(f"{'suite':{width}} {'default':8} {'needs':16} entry")
    for name, suite in SUITES.items():
        need = list(suite.get("needs", ()))
        if "requires" in suite:
            need.append(suite["requires"][0])
        entry = " + ".join(step[1] for step in suite["steps"] if step is not UNPACK_TR4 or len(suite["steps"]) == 1)
        print(f"{name:{width}} {'yes' if name in DEFAULT else '-':8} {', '.join(need) or '-':16} {entry}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--list", action="store_true", help="list suites, default set, needs and entry points")
    choice.add_argument("--all", action="store_true", help="run every suite, including native OpenDSS")
    choice.add_argument("--suite", nargs="+", choices=tuple(SUITES), help="run named suites")
    p.add_argument("--without", nargs="+", choices=NEEDS, default=(), metavar="NEED",
                   help=f"skip suites that need any of: {', '.join(NEEDS)}")
    p.add_argument("--power-python", default=sys.executable, help="Python with SciPy, pytest and pandapower 3.5.6")
    p.add_argument("--andes-python", default=sys.executable, help="Python with ANDES 2.0.0")
    p.add_argument("--powershell", default=shutil.which("pwsh") or shutil.which("powershell") or "pwsh",
                   help="PowerShell with access to the registered EPRI OpenDSS COM server")
    p.add_argument("--highs-archive", type=Path, help="local highs-1.15.4.tgz for tr4-phase1 (offline)")
    p.add_argument("--iec-source", type=Path, help="local upstream test_iec60909_4.py for iec60909-4 (offline)")
    p.add_argument("--fsm-mg", type=Path, help="checkout of fsm-mg at the commit pinned for microgrid-bridge")
    args = p.parse_args()
    missing = sorted({step[1] for suite in SUITES.values() for step in suite["steps"]
                      if not (ROOT / step[1]).is_file()})
    if missing:
        p.error("suite entry points not found: " + ", ".join(missing))
    if args.list:
        describe()
        return 0
    commands = {"python": [sys.executable], "power-python": [args.power_python],
                "andes-python": [args.andes_python],
                "powershell": [args.powershell, "-NoProfile", "-NonInteractive", "-File"]}
    requested = list(SUITES) if args.all else args.suite or list(DEFAULT)
    skipped = {}
    for name in requested:
        blocked = sorted(set(needs(name, args)) & set(args.without))
        option = SUITES[name].get("requires")
        if blocked:
            skipped[name] = "needs " + ", ".join(blocked)
        elif option and getattr(args, option[1]) is None:
            if args.suite:
                p.error(f"{name} requires {option[0]} PATH")
            skipped[name] = f"requires {option[0]} PATH"
    run = [name for name in requested if name not in skipped]
    failed = []
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for name in run:
        print(f"\n=== {name} ===", flush=True)
        start = perf_counter()
        try:
            with tempfile.TemporaryDirectory(prefix="elgrid-regression-") as tmp:
                values = {"tmp": tmp, "output": str(Path(tmp) / "result.json"),
                          "fsm_mg": str(args.fsm_mg.resolve()) if args.fsm_mg else ""}
                steps = SUITES[name]["steps"]
                for index, (kind, script, *opts) in enumerate(steps):
                    command = commands[kind] + [str(ROOT / script)]
                    command.extend(x.format(**values) for x in opts)
                    offline = SUITES[name].get("offline")
                    if offline and index == len(steps) - 1 and getattr(args, offline[1]):
                        command += [offline[0], str(getattr(args, offline[1]).resolve())]
                    subprocess.run(command, check=True, cwd=ROOT, env=env)
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"FAIL {name}: {error}", file=sys.stderr, flush=True)
            failed.append(name)
        else:
            print(f"--- {name} passed in {perf_counter() - start:.1f} s", flush=True)
    summary = f"\n{len(run) - len(failed)}/{len(run)} suites passed"
    if skipped:
        summary += f"; {len(skipped)} skipped (" + "; ".join(f"{k}: {v}" for k, v in skipped.items()) + ")"
    print(summary, flush=True)
    if failed:
        print("Failed: " + ", ".join(failed), file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
