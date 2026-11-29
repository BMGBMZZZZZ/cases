"""Run four DC-OPF linear programs, or check a solver export against hand solutions."""
import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOL = 1e-6


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def solve(grid, c):
    from scipy.optimize import linprog

    ga, gb = grid["generators"]["GA"], grid["generators"]["GB"]
    rate = c["thermal_limit_mw"]
    slope = grid["base_mva"] / grid["branch"]["x_pu"]
    # Variables: GA, GB, f(A->B), theta_B. theta_A = 0 rad.
    equations = [[1, 0, -1, 0], [0, 1, 1, 0], [0, 0, 1, slope]]
    demands = [c["load_a_mw"], c["load_b_mw"], 0]
    bounds = [(ga["min_mw"], c["max_ga_mw"]), (gb["min_mw"], c["max_gb_mw"]),
              (-rate, rate), (None, None)]
    cost = [ga["cost_usd_per_mwh"], gb["cost_usd_per_mwh"], 0, 0]
    opt = linprog(cost, A_eq=equations, b_eq=demands, bounds=bounds, method="highs")
    if opt.status == 2:
        if opt.x is not None or opt.fun is not None:
            raise ValueError("infeasible primary run returned a stale solution")
        # Separately find minimum mandatory demand relief at B as a diagnostic.
        relaxed = [row + [coef] for row, coef in zip(equations, (0, 1, 0))]
        audit = linprog([0, 0, 0, 0, 1], A_eq=relaxed, b_eq=demands,
                        bounds=bounds + [(0, c["load_b_mw"])], method="highs")
        if not audit.success:
            raise ValueError(f"shortfall LP did not solve: {audit.message}")
        return dict(status="infeasible", solution=None, minimum_shortfall_mw=audit.fun)
    if not opt.success:
        raise ValueError(f"unexpected HiGHS status: {opt.status}: {opt.message}")
    pa, pb, flow, angle_b = opt.x
    binding = "none"
    if abs(flow-rate) < TOL:
        binding = "forward"
    elif abs(flow+rate) < TOL:
        binding = "reverse"
    solution = dict(ga_mw=pa, gb_mw=pb, branch_mw_a_to_b=flow,
                    angle_a_deg=0, angle_b_deg=math.degrees(angle_b), cost_usd_per_h=opt.fun,
                    lmp_a_usd_per_mwh=opt.eqlin.marginals[0], lmp_b_usd_per_mwh=opt.eqlin.marginals[1],
                    binding_branch=binding)
    return dict(status="optimal", solution=solution, minimum_shortfall_mw=0)


def check(expected, actual, path):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or actual.keys() != expected.keys():
            raise ValueError(f"{path}: fields differ")
        for key, field in expected.items():
            check(field, actual[key], f"{path}.{key}")
    elif expected is None or isinstance(expected, str):
        if expected != actual:
            raise ValueError(f"{path}: {actual!r} != {expected!r}")
    elif (isinstance(actual, bool) or not isinstance(actual, (float, int))
          or not math.isfinite(actual) or abs(actual-expected) > TOL):
        raise ValueError(f"{path}: {actual!r} != {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, help="Compare JSON from another engine; no SciPy required.")
    args = parser.parse_args()
    grid = load(ROOT / "cases.json")
    expected = load(ROOT / "expected.json")
    cases = {c["id"]: c for c in grid["cases"]}
    if cases.keys() != expected.keys():
        raise ValueError("input IDs differ from reference")
    if args.results:
        check(expected, load(args.results), "results")
        print(f"PASS {len(cases)} external cases")
        return
    for name in [*cases, "uncongested"]:
        actual = solve(grid, cases[name])
        check(expected[name], actual, name)
        print(f"PASS {name}: {actual['status']}, minimum shortfall {actual['minimum_shortfall_mw']:g} MW")


if __name__ == "__main__":
    main()

