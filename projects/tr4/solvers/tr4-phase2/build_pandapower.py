"""TR4 frozen network routines extracted from EL-grid."""


import math


SCENARIO_TABLES = {
    "switches": ("switches",),
    "sources": ("generators", "converters"),
    "loads": ("loads",),
    "motors": ("motors",),
    "capacitors": ("capacitors",),
}


def require_bool(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} must be true or false.")
    return value


def require_number(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number.")
    return value


def fields(item, names):
    return {name: item[name] for name in names.split()}


def validate_scenario(model, scenario):
    if not isinstance(scenario, dict):
        raise ValueError("The scenario must be a JSON object.")
    extra = set(scenario) - {"scenario_id", *SCENARIO_TABLES}
    if extra:
        raise ValueError(f"Unknown scenario fields: {sorted(extra)}.")
    for section, tables in SCENARIO_TABLES.items():
        values = scenario.get(section, {})
        if not isinstance(values, dict):
            raise ValueError(f"Scenario section {section} must be a JSON object.")
        known_ids = {item["id"] for table in tables for item in model[table]}
        unknown = set(values) - known_ids
        if unknown:
            raise ValueError(f"Unknown IDs in {section}: {sorted(unknown)}.")


def device_setting(scenario, section, asset_id, optional):
    value = scenario.get(section, {}).get(asset_id, {"in_service": False})
    if not isinstance(value, dict) or set(value) - {"in_service", *optional}:
        raise ValueError(f"Unrecognized {section}.{asset_id} setting.")
    return value, require_bool(value.get("in_service"), f"{asset_id}.in_service")


def add_source(pp, net, item, settings, terminal, synchronous):
    asset_id = item["id"]
    if not isinstance(settings, dict):
        raise ValueError(f"sources.{asset_id} must be a JSON object.")
    expected = {
        "off": {"mode"}, "slack": {"mode", "vm_pu"}, "pv": {"mode", "p_mw", "vm_pu"},
        "pq": {"mode", "p_mw", "q_mvar"},
    }
    mode = settings.get("mode")
    if not isinstance(mode, str) or mode not in expected:
        raise ValueError(f"{asset_id}.mode must be off, slack, pv or pq.")
    if set(settings) != expected[mode]:
        raise ValueError(f"{asset_id} in mode {mode} needs exactly {sorted(expected[mode])}.")
    if item.get("kind") == "pv" and mode == "slack":
        raise ValueError(f"{asset_id} is a PV converter with no validated grid forming model.")

    p_mw = require_number(settings.get("p_mw", 0.0), f"{asset_id}.p_mw")
    q_mvar = require_number(settings.get("q_mvar", 0.0), f"{asset_id}.q_mvar")
    vm_pu = require_number(settings.get("vm_pu", 1.0), f"{asset_id}.vm_pu")
    if vm_pu <= 0:
        raise ValueError(f"{asset_id}.vm_pu must be positive.")
    bus = terminal(item, "bus" if synchronous else "ac_bus", mode != "off")
    common = {
        "bus": bus, "p_mw": p_mw, "name": asset_id, "source_name": item["name"],
        "sn_mva": item["sn_mva"], "in_service": mode != "off", "tr4_source_mode": mode,
    }
    if mode in {"pv", "slack"} or (synchronous and mode == "off"):
        params = {}
        if synchronous:
            vn_kv = item["vn_kv"]
            params = {
                "vn_kv": vn_kv,
                "xdss_pu": item["xdss_pu"],
                "rdss_ohm": item["rdss_pu"] * vn_kv**2 / item["sn_mva"],
            }
        index = pp.create_gen(
            net, vm_pu=vm_pu, slack=mode == "slack", slack_weight=float(mode == "slack"),
            **common, **params,
        )
        return "gen", int(index)
    return "sgen", int(pp.create_sgen(net, q_mvar=q_mvar, **common))


def add_external_grids(pp, net, model, buses, switches, elements):
    grids = model.get("external_grids", [])
    if not grids:
        return

    closed_grids = [
        grid["id"] for grid in grids
        if net.switch.at[switches[grid["switch_id"]], "closed"]
    ]
    if len(closed_grids) > 1:
        raise ValueError("Scheme C permits at most one closed 35 kV PCC breaker.")

    scr = model["grid_interconnection"]["scr"]
    basis = require_number(scr["basis_mw"], "SCR capacity basis")
    scr_floor = require_number(scr["required_min"], "minimum SCR")
    if basis <= 0 or scr_floor <= 0:
        raise ValueError("The SCR capacity basis and minimum SCR must be positive.")

    for grid in grids:
        asset_id = grid["id"]
        grid_bus = buses[grid["bus"]]
        pcc_bus = buses[grid["pcc_bus"]]
        breaker = net.switch.loc[switches[grid["switch_id"]]]
        endpoints = {grid_bus, pcc_bus}
        if (breaker["et"] != "b" or {breaker["bus"], breaker["element"]} != endpoints
                or len(endpoints) != 2 or any(net.bus.at[bus, "vn_kv"] != 35.0 for bus in endpoints)):
            raise ValueError(f"{asset_id} requires a breaker between separate grid and station 35 kV nodes.")

        s_min, s_max, xr_min, xr_max, vm_pu, va_degree = (
            require_number(grid[key], f"{asset_id}.{key}")
            for key in ("s_sc_min_mva", "s_sc_max_mva", "x_over_r_min", "x_over_r_max",
                        "default_vm_pu", "default_va_degree")
        )
        if s_min / basis < scr_floor or s_max < s_min:
            raise ValueError(f"{asset_id} short-circuit capacities violate the SCR floor or min/max order.")
        if vm_pu <= 0 or xr_min <= 0 or xr_max <= 0:
            raise ValueError(f"{asset_id} voltage and both X/R ratios must be positive.")

        index = pp.create_ext_grid(
            net, grid_bus, name=asset_id, source_name=grid["name"], vm_pu=vm_pu, va_degree=va_degree,
            s_sc_min_mva=s_min, s_sc_max_mva=s_max, rx_min=1 / xr_min, rx_max=1 / xr_max,
            in_service=asset_id in closed_grids,
        )
        elements[asset_id] = ("ext_grid", int(index))


def build_network(model, scenario=None):
    """Return a pandapowerNet with stable source IDs retained in tr4_metadata."""
    import pandapower as pp

    if scenario is None:
        scenario = {}
    validate_scenario(model, scenario)
    base = model["base"]
    net = pp.create_empty_network(
        name=model.get("name", "TR4 矿山微电网"), f_hz=base["frequency_hz"], sn_mva=base["power_mva"],
    )
    buses = {
        item["id"]: int(pp.create_bus(net, vn_kv=item["vn_kv"], name=item["id"],
                                     source_name=item["name"]))
        for item in model["buses"] if item["kind"] == "ac"
    }
    elements = {}
    for item in model["lines"]:
        end_temp = item.get("iec_sc_reference", {}).get("IEC 短路温度(C)")
        sc_params = {"endtemp_degree": end_temp} if end_temp is not None else {}
        index = pp.create_line_from_parameters(
            net, from_bus=buses[item["from_bus"]], to_bus=buses[item["to_bus"]],
            name=item["id"], source_name=item["name"], type="cs",
            **fields(item, "length_km parallel r_ohm_per_km x_ohm_per_km c_nf_per_km "
                           "r0_ohm_per_km x0_ohm_per_km c0_nf_per_km max_i_ka"),
            **sc_params,
        )
        elements[item["id"]] = ("line", int(index))
    for item in model["transformers"]:
        index = pp.create_transformer_from_parameters(
            net, hv_bus=buses[item["hv_bus"]], lv_bus=buses[item["lv_bus"]],
            name=item["id"], source_name=item["name"], vector_group=item["vector_group"],
            pfe_kw=0.0 if item["pfe_kw"] is None else item["pfe_kw"],
            i0_percent=0.0 if item["i0_percent"] is None else item["i0_percent"],
            **fields(item, "sn_mva vn_hv_kv vn_lv_kv vk_percent vkr_percent shift_degree"),
        )
        elements[item["id"]] = ("trafo", int(index))

    switches, terminals = {}, {}
    for item in model["switches"]:
        asset_id = item["id"]
        bus = buses[item["bus"]]
        closed = require_bool(scenario.get("switches", {}).get(asset_id, item["default_closed"]),
                              f"{asset_id}.closed")
        if item["kind"] == "bus_bus":
            et, index = "b", buses[item["other_bus"]]
        elif item["kind"] == "element":
            target = item["element_id"]
            if target in elements:
                table, index = elements[target]
                et = {"line": "l", "trafo": "t"}[table]
            else:
                # An auxiliary terminal preserves the switch for one-terminal equipment.
                if target in terminals:
                    raise ValueError(f"Multiple switches on one terminal of {target}.")
                et = "b"
                index = int(pp.create_bus(
                    net, vn_kv=float(net.bus.at[bus, "vn_kv"]), name=f"AUX_{target}", type="n",
                    source_name=f"{target} 间隔设备侧",
                ))
                terminals[target] = (item["bus"], index, closed)
        else:
            raise ValueError(f"Unsupported switch kind for {asset_id}: {item['kind']}.")
        switches[asset_id] = int(pp.create_switch(
            net, bus=bus, element=index, et=et, closed=closed, type="CB",
            name=asset_id, source_name=item["name"],
        ))

    add_external_grids(pp, net, model, buses, switches, elements)

    def terminal(item, node_key, enabled):
        asset_id, node = item["id"], item[node_key]
        if asset_id not in terminals:
            return buses[node]
        switch_node, aux_bus, closed = terminals[asset_id]
        if switch_node != node:
            raise ValueError(f"{asset_id} switch bus differs from its device terminal.")
        if enabled and not closed:
            raise ValueError(f"{asset_id} is enabled but its feeder breaker is open.")
        return aux_bus

    for table in ("generators", "converters"):
        for item in model[table]:
            asset_id = item["id"]
            settings = scenario.get("sources", {}).get(asset_id, {"mode": "off"})
            elements[asset_id] = add_source(pp, net, item, settings, terminal, table == "generators")
    for item in model["loads"]:
        asset_id = item["id"]
        settings, enabled = device_setting(scenario, "loads", asset_id, ("p_mw", "q_mvar"))
        index = pp.create_load(
            net, bus=terminal(item, "bus", enabled), name=asset_id, source_name=item["name"],
            p_mw=require_number(settings.get("p_mw", item["p_mw"]), f"{asset_id}.p_mw"),
            q_mvar=require_number(settings.get("q_mvar", item["q_mvar"]), f"{asset_id}.q_mvar"),
            in_service=enabled,
        )
        elements[asset_id] = ("load", int(index))
    for item in model["motors"]:
        asset_id = item["id"]
        settings, enabled = device_setting(scenario, "motors", asset_id, ("loading_percent",))
        loading = require_number(settings.get("loading_percent", 100.0), f"{asset_id}.loading_percent")
        if loading < 0:
            raise ValueError(f"{asset_id}.loading_percent cannot be negative.")
        bus = terminal(item, "bus", enabled)
        index = pp.create_motor(
            net, bus=bus, name=asset_id, source_name=item["name"],
            loading_percent=loading, in_service=enabled, vn_kv=float(net.bus.at[bus, "vn_kv"]),
            **fields(item, "pn_mech_mw cos_phi efficiency_percent lrc_pu rx"),
        )
        elements[asset_id] = ("motor", int(index))
    for item in model["capacitors"]:
        asset_id = item["id"]
        enabled = require_bool(scenario.get("capacitors", {}).get(asset_id, False),
                               f"{asset_id}.in_service")
        index = pp.create_shunt(
            net, bus=terminal(item, "bus", enabled), name=asset_id, source_name=item["name"],
            q_mvar=-item["q_mvar_injected"], vn_kv=item["vn_kv"], in_service=enabled,
        )
        elements[asset_id] = ("shunt", int(index))
    grounding = {
        item["id"]: {**item, "pandapower_bus": terminal(item, "bus", False)}
        for item in model["grounding_transformers"]
    }
    unknown_targets = set(terminals) - set(elements) - set(grounding)
    if unknown_targets:
        raise ValueError(f"Unresolved switch targets: {sorted(unknown_targets)}.")

    net["tr4_metadata"] = {
        "scope": (
            "Balanced AC load flow and external grid three-phase fault inputs. "
            "Full-system short-circuit models are not validated."
        ),
        "grid_interconnection": model.get("grid_interconnection"),
        "scenario_id": scenario.get("scenario_id"),
        "ac_bus_indices": buses,
        "equipment_indices": {key: list(value) for key, value in elements.items()},
        "switch_indices": switches,
        "grounding_transformers": grounding,
        "transformers_with_missing_magnetizing_data": [
            item["id"] for item in model["transformers"]
            if item["pfe_kw"] is None or item["i0_percent"] is None
        ],
    }
    return net


def run_loadflow(net):
    """Run with one reference source per energized island."""
    import networkx as nx
    import pandapower as pp
    from pandapower.topology import create_nxgraph

    internal_refs = net.gen.loc[net.gen["in_service"] & net.gen["slack"], ["bus", "name"]]
    grid_refs = net.ext_grid.loc[net.ext_grid["in_service"], ["bus", "name"]]
    references = list(internal_refs.itertuples(index=False)) + list(grid_refs.itertuples(index=False))
    if not references:
        raise ValueError("The scenario needs a slack source and its closed feeder.")
    active_devices = {}
    for table in ("load", "motor", "shunt", "gen", "sgen"):
        for _, row in net[table][net[table]["in_service"]].iterrows():
            active_devices.setdefault(int(row["bus"]), []).append(row["name"])
    graph = create_nxgraph(net, respect_switches=True)
    for island in nx.connected_components(graph):
        refs = [reference.name for reference in references if reference.bus in island]
        if len(refs) > 1:
            raise ValueError(f"More than one slack source in an island: {refs}.")
        unpowered = sorted(name for bus in island for name in active_devices.get(bus, []))
        if not refs and unpowered:
            raise ValueError(f"In-service equipment without a connected slack source: {unpowered}.")
    pp.runpp(net, calculate_voltage_angles=True, check_connectivity=True, numba=False)
    return net
