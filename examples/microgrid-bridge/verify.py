"""Replay the synthetic bridge scenario using the supplied fsm-mg checkout."""
import argparse
import json
import math
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fsm_repo", type=Path, help="Path to the pinned fsm-mg checkout")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    command = ["node", str(args.fsm_repo / "bin/fsm-mg.cjs"), str(folder / "scenario.json")]
    run = json.loads(subprocess.check_output(command))
    matches = [
        run["status"] == expected["status"],
        run["throughMin"] == expected["throughMin"],
        run["final"]["mode"] == expected["final_mode"],
        any(t["rule"] == "U04" and t["status"] == "committed" and t["timeMin"] == expected["diesel_loaded_min"]
            for t in run["transitions"]),
        all(math.isclose(run["totals"][name], value, rel_tol=0, abs_tol=1e-9)
            for name, value in expected["totals"].items()),
    ]
    if not all(matches):
        raise ValueError("State, feedback time or energy differs from expected.json")
    print(f'{run["status"]}: {run["throughMin"]} min, {run["totals"]["servedMWh"]:.2f} MWh served')


if __name__ == "__main__":
    main()
