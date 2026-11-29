"""TR4 frozen network routines extracted from EL-grid."""


import math
import build_pandapower as BUILDER


VOLTAGE_MIN = 0.95


VOLTAGE_MAX = 1.05


BALANCE_TOL_MW = 1e-5


def result_value(table, index, name):
    if name not in table.columns or index not in table.index:
        return None
    value = float(table.at[index, name])
    return value if math.isfinite(value) else None


def solve(model, scenario, outages=(), *, keep_net=False):
    """Solve source-connected islands, exposing disconnected devices as unserved."""
    import networkx as nx
    import pandapower as pp
    from pandapower.topology import create_nxgraph

    outages = set(outages)
    net = BUILDER.build_network(model, scenario)
    metadata = net.tr4_metadata
    equipment = metadata["equipment_indices"]
    branches_by_id = {item["id"]: item for table in ("lines", "transformers") for item in model[table]}
    for branch in outages:
        if branch not in branches_by_id:
            raise ValueError(f"Unsupported line/transformer outage: {branch}")
        table, index = equipment[branch]
        net[table].at[index, "in_service"] = False

    references = [(int(row.bus), row.name) for row in net.ext_grid.loc[net.ext_grid.in_service].itertuples(index=False)]
    references.extend((int(row.bus), row.name) for row in net.gen.loc[net.gen.in_service & net.gen.slack].itertuples(index=False))
    energized = set()
    graph = create_nxgraph(net, respect_switches=True)
    for island in nx.connected_components(graph):
        active_refs = [name for bus, name in references if bus in island]
        if len(active_refs) > 1:
            raise ValueError(f"More than one slack source in a connected island: {active_refs}")
        if active_refs:
            energized.update(island)

    active = {}
    disconnected = []
    for asset, (table, index) in equipment.items():
        if table not in {"load", "motor", "shunt", "gen", "sgen"}:
            continue
        device = net[table].loc[index]
        active[asset] = bool(device.in_service)
        if active[asset] and int(device.bus) not in energized:
            disconnected.append(asset)
            net[table].at[index, "in_service"] = False

    status = "no_energized_load"
    error = None
    solved = False
    if references:
        try:
            BUILDER.run_loadflow(net)
            solved = bool(net.converged)
        except pp.LoadflowNotConverged as exc:
            error = str(exc)
        if not solved:
            status = "not_converged"
        else:
            status = "converged_partial" if disconnected else "converged"

    switch_closed = {
        item["id"]: bool(scenario.get("switches", {}).get(item["id"], item["default_closed"]))
        for item in model["switches"]
    }
    branch_switch_open = {
        item.get("element_id"): item["bus"] for item in model["switches"]
        if item["kind"] == "element" and not switch_closed[item["id"]] and item["element_id"] in branches_by_id
    }
    buses = {}
    for asset, index in metadata["ac_bus_indices"].items():
        buses[asset] = {
            "energized": index in energized,
            "vn_kv": float(net.bus.at[index, "vn_kv"]),
            "vm_pu": result_value(net.res_bus, index, "vm_pu") if solved else None,
            "va_degree": result_value(net.res_bus, index, "va_degree") if solved else None,
        }

    branches = {}
    for asset, item in branches_by_id.items():
        table, index = equipment[asset]
        if table == "line":
            from_bus, to_bus = item["from_bus"], item["to_bus"]
            from_side, to_side = "from", "to"
            kind = "line"
        else:
            from_bus, to_bus = item["hv_bus"], item["lv_bus"]
            from_side, to_side = "hv", "lv"
            kind = "transformer"
        is_on = asset not in outages
        from_live = is_on and buses[from_bus]["energized"] and branch_switch_open.get(asset) != from_bus
        to_live = is_on and buses[to_bus]["energized"] and branch_switch_open.get(asset) != to_bus
        values = net[f"res_{table}"]

        def extract(name):
            return result_value(values, index, name) if solved and (from_live or to_live) else None

        i_from = extract(f"i_{from_side}_ka")
        i_to = extract(f"i_{to_side}_ka")
        maximum = max((value for value in (i_from, i_to) if value is not None), default=None)
        source_current_basis = item.get("source_current_at_max_temperature_ka")
        if source_current_basis is not None and maximum is not None:
            source_loading = maximum / (source_current_basis * item["parallel"]) * 100
        else:
            source_loading = None
        branches[asset] = {
            "kind": kind,
            "from_bus": from_bus,
            "to_bus": to_bus,
            "energized": from_live or to_live,
            "both_ends_connected": from_live and to_live,
            "loading_percent": extract("loading_percent"),
            "p_mw_from": extract(f"p_{from_side}_mw"),
            "q_mvar_from": extract(f"q_{from_side}_mvar"),
            "p_mw_to": extract(f"p_{to_side}_mw"),
            "q_mvar_to": extract(f"q_{to_side}_mvar"),
            "i_ka_from": i_from,
            "i_ka_to": i_to,
            "source_current_at_max_temperature_ka": source_current_basis,
            "source_max_temperature_current_sensitivity_percent": source_loading,
            "loss_mw": extract("pl_mw"),
            "loss_mvar": extract("ql_mvar"),
        }

    pcc = {}
    for item in model["external_grids"]:
        asset = item["id"]
        _, index = equipment[asset]
        connected = bool(net.ext_grid.at[index, "in_service"])
        pcc[asset] = {
            "energized": connected,
            "p_mw": result_value(net.res_ext_grid, index, "p_mw") if connected and solved else (None if connected else 0.0),
            "q_mvar": result_value(net.res_ext_grid, index, "q_mvar") if connected and solved else (None if connected else 0.0),
            "bus": item["pcc_bus"],
        }

    loads = {}
    for table, input_table in (("load", "loads"), ("motor", "motors")):
        for item in model[input_table]:
            asset = item["id"]
            _, index = equipment[asset]
            row = net[table].loc[index]
            if table == "motor":
                p_mw = row.pn_mech_mw * row.loading_percent / row.efficiency_percent
                q_mvar = p_mw * math.tan(math.acos(row.cos_phi))
            else:
                p_mw, q_mvar = float(row.p_mw), float(row.q_mvar)
            connected = bool(row.in_service)
            loads[asset] = {
                "bus": item["bus"],
                "kind": table,
                "energized": connected,
                "p_mw": float(p_mw) if active[asset] else 0.0,
                "q_mvar": float(q_mvar) if active[asset] else 0.0,
                "served_p_mw": result_value(net[f"res_{table}"], index, "p_mw") if connected and solved else (None if connected else 0.0),
            }

    sources = {}
    for item in model["generators"] + model["converters"]:
        asset = item["id"]
        table, index = equipment[asset]
        row = net[table].loc[index]
        connected = bool(row.in_service)
        kind = item.get("kind", "generator")
        sn = float(item["sn_mva"])
        p_limit = 25.0 if kind == "bess" else sn
        p = result_value(net[f"res_{table}"], index, "p_mw") if connected and solved else (None if connected else 0.0)
        q = result_value(net[f"res_{table}"], index, "q_mvar") if connected and solved else (None if connected else 0.0)
        s = math.hypot(p, q) if p is not None and q is not None else None
        q_margin = math.sqrt(max(sn**2 - p**2, 0.0)) - abs(q) if s is not None and abs(p) <= sn else None
        issues = []
        q_min_source = item.get("q_min_mvar_source")
        q_max_source = item.get("q_max_mvar_source")
        source_q_window_exceeded = None
        if connected and p is not None:
            if kind in {"pv", "bess"} and abs(p) > p_limit + BALANCE_TOL_MW:
                issues.append("active_power_limit")
            if s > sn + BALANCE_TOL_MW:
                issues.append("apparent_power_limit")
            if q_min_source is not None and q_max_source is not None:
                source_q_window_exceeded = not q_min_source - BALANCE_TOL_MW <= q <= q_max_source + BALANCE_TOL_MW
        sources[asset] = {
            "bus": item.get("ac_bus", item.get("bus")),
            "kind": kind,
            "mode": str(row.tr4_source_mode),
            "energized": connected,
            "p_mw": p,
            "q_mvar": q,
            "s_mva": s,
            "sn_mva": sn,
            "p_limit_mw": p_limit,
            "q_margin_mvar": q_margin,
            "q_min_mvar_source": q_min_source,
            "q_max_mvar_source": q_max_source,
            "source_q_window_exceeded": source_q_window_exceeded,
            "issues": issues,
        }

    scheduled = sum(row["p_mw"] for row in loads.values())
    disconnected_load = sum(row["p_mw"] for row in loads.values() if not row["energized"])
    served = sum(row["served_p_mw"] for row in loads.values() if row["served_p_mw"] is not None) if solved or not references else None
    voltage = [row["vm_pu"] for row in buses.values() if row["vm_pu"] is not None]
    loading = [row["loading_percent"] for row in branches.values() if row["loading_percent"] is not None]
    load_bus_voltage = {asset: row["vm_pu"] for asset, row in buses.items() if asset.startswith("BUS_LOAD_10_") and row["vm_pu"] is not None}
    branch_loading = {asset: row["loading_percent"] for asset, row in branches.items() if row["loading_percent"] is not None}
    line_loss = sum(row["loss_mw"] or 0.0 for row in branches.values() if row["kind"] == "line") if solved else None
    trafo_loss = sum(row["loss_mw"] or 0.0 for row in branches.values() if row["kind"] == "transformer") if solved else None
    pcc_p = sum(row["p_mw"] for row in pcc.values()) if solved or not references else None
    pcc_q = sum(row["q_mvar"] for row in pcc.values()) if solved or not references else None
    fixed_p = sum(row["p_mw"] for row in sources.values() if row["mode"] != "slack") if solved else None
    slack_p = sum(row["p_mw"] for row in sources.values() if row["mode"] == "slack") if solved else None
    shunt_p = float(net.res_shunt.p_mw.sum()) if solved and "p_mw" in net.res_shunt else 0.0
    loss = line_loss + trafo_loss + shunt_p if solved else None
    balance = pcc_p + fixed_p + slack_p - served - loss if solved else None
    if solved and abs(balance) > BALANCE_TOL_MW:
        raise ValueError(f"Active-power balance residual {balance:.6g} MW in {scenario.get('scenario_id')}")

    summary = {
        "scheduled_load_mw": scheduled,
        "served_load_mw": served,
        "unserved_load_mw": scheduled - served if served is not None else None,
        "disconnected_load_mw": disconnected_load,
        "line_loss_mw": line_loss,
        "transformer_loss_mw": trafo_loss,
        "shunt_loss_mw": shunt_p if solved else None,
        "loss_mw": loss,
        "min_vm_pu": min(voltage, default=None),
        "max_vm_pu": max(voltage, default=None),
        "min_load_10kv_vm_pu": min(load_bus_voltage.values(), default=None),
        "max_loading_percent": max(loading, default=None),
        "max_loading_branch_id": max(branch_loading, key=branch_loading.get, default=None),
        "pcc_import_mw": pcc_p,
        "pcc_q_mvar": pcc_q,
        "fixed_source_injection_mw": fixed_p,
        "internal_slack_mw": slack_p,
        "balance_mw": balance,
    }
    findings = {
        "voltage_outside_screening_range": [asset for asset, row in buses.items() if row["vm_pu"] is not None and not VOLTAGE_MIN <= row["vm_pu"] <= VOLTAGE_MAX],
        "overloaded_branches": [asset for asset, row in branches.items() if row["loading_percent"] is not None and row["loading_percent"] > 100 + BALANCE_TOL_MW],
        "sources_outside_screening_limits": [asset for asset, row in sources.items() if row["issues"]],
        "branches_exceeding_source_max_temperature_current_sensitivity": [asset for asset, row in branches.items() if row["source_max_temperature_current_sensitivity_percent"] is not None and row["source_max_temperature_current_sensitivity_percent"] > 100 + BALANCE_TOL_MW],
        "sources_exceeding_unvalidated_export_q_window": [asset for asset, row in sources.items() if row["source_q_window_exceeded"]],
    }
    result = {
        "status": status,
        "error": error,
        "references": [name for _, name in references],
        "disconnected_devices": sorted(disconnected),
        "buses": buses,
        "branches": branches,
        "pcc": pcc,
        "sources": sources,
        "loads": loads,
        "summary": summary,
        "findings": findings,
    }
    if keep_net:
        result["net"] = net
    return result
