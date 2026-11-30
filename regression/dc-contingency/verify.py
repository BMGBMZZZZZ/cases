"""Verify signed DC flows, transaction PTDFs, outage factors and island balance."""
import argparse
import json
from pathlib import Path

import numpy as np


HERE = Path(__file__).resolve().parent


def components(incidence):
    adjacency = abs(incidence).T @ abs(incidence)
    remaining = set(range(adjacency.shape[0]))
    groups = []
    while remaining:
        frontier = {min(remaining)}
        group = set()
        while frontier:
            group.update(frontier)
            neighbours = set(np.nonzero(adjacency[list(frontier)].any(axis=0))[0])
            frontier = neighbours - group
        groups.append(sorted(group))
        remaining -= group
    return groups


def solve(incidence, x, injection, base, slack=0):
    keep = np.arange(len(injection)) != slack
    b_flow = incidence / x[:, None]
    b_bus = incidence.T @ b_flow
    theta = np.zeros(len(injection))
    theta[keep] = np.linalg.solve(b_bus[np.ix_(keep, keep)], injection[keep] / base)
    return base * (b_flow @ theta)


def engine_factors(c, lines):
    from pandapower.pypower.idx_brch import BR_STATUS, BR_X, F_BUS, T_BUS, branch_cols
    from pandapower.pypower.idx_bus import BUS_I, BUS_TYPE, bus_cols
    from pandapower.pypower.makeLODF import makeLODF
    from pandapower.pypower.makePTDF import makePTDF

    names = c["buses"]
    buses = np.zeros((len(names), bus_cols))
    buses[:, BUS_I] = np.arange(len(names))
    buses[:, BUS_TYPE] = 1
    buses[0, BUS_TYPE] = 3
    branch = np.zeros((len(lines), branch_cols))
    for row, item in zip(branch, lines):
        row[[F_BUS, T_BUS, BR_X, BR_STATUS]] = (
            names.index(item["from"]), names.index(item["to"]), item["x_pu"], 1)
    ptdf = makePTDF(c["base_mva"], buses, branch, slack=0)
    # A bridge gives a zero denominator; the comparison masks that entire column.
    with np.errstate(divide="ignore", invalid="ignore"):
        lodf = makeLODF(branch, ptdf)
    src, dst = (names.index(c["transfer"][k]) for k in ("from", "to"))
    return ptdf[:, src] - ptdf[:, dst], lodf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pypower", action="store_true", help="also compare pandapower/PYPOWER sensitivity routines")
    args = parser.parse_args()
    c = json.loads((HERE / "case.json").read_text(encoding="utf-8"))
    e = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    names, lines = c["buses"], c["branches"]
    ids = [line["id"] for line in lines]
    if ids != e["branch_order"]:
        raise ValueError("Branch order differs from baseline")
    incidence = np.zeros((len(lines), len(names)))
    for row, line in zip(incidence, lines):
        row[names.index(line["from"])] = 1
        row[names.index(line["to"])] = -1
    x = np.array([line["x_pu"] for line in lines])
    limits = np.array([line["limit_mw"] for line in lines])
    net = np.array(c["net_injection_mw"], dtype=float)
    base = c["base_mva"]
    def check(actual, expected):
        np.testing.assert_allclose(actual, expected, atol=e["absolute_tolerance"], rtol=0)
    check(net.sum(), 0)
    flow = solve(incidence, x, net, base)
    check(flow, e["base_flow_mw"])
    check(incidence.T @ flow, net)
    move = np.zeros(len(names))
    transfer = c["transfer"]
    move[names.index(transfer["from"])] = transfer["mw"]
    move[names.index(transfer["to"])] = -transfer["mw"]
    for slack in range(len(names)):
        check(solve(incidence, x, net, base, slack), flow)
        perturbed = solve(incidence, x, net + move, base, slack)
        check((perturbed - flow) / transfer["mw"], e["transaction_ptdf"])
    if args.pypower:
        engine_ptdf, engine_lodf = engine_factors(c, lines)
        check(engine_ptdf, e["transaction_ptdf"])
    for k, id_ in enumerate(ids):
        row = e["n_minus_one"][id_]
        keep = np.arange(len(ids)) != k
        groups = components(incidence[keep])
        if len(groups) > 1:
            actual = [[names[i] for i in group] for group in groups]
            if row["lodf"] is not None or actual != row["components"]:
                raise ValueError(f"{id_}: island classification")
            check([net[group].sum() for group in groups], row["net_injection_mw"])
            continue
        after = np.zeros_like(flow)
        after[keep] = solve(incidence[keep], x[keep], net, base)
        check(after, row["post_flow_mw"])
        check((after-flow)/flow[k], row["lodf"])
        if args.pypower:
            check(engine_lodf[:, k], row["lodf"])
        if [ids[i] for i in np.flatnonzero(abs(after) > limits)] != row["overloads"]:
            raise ValueError(f"{id_}: incorrect overload set")
    print("PASS: balanced transfer, four reference buses, three connected outages and one islanding outage")


if __name__ == "__main__":
    main()
