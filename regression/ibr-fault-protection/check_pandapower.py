"""Optional pandapower 3.5.6 cross-check of the two modes that have a voltage source."""
import cmath
import math
import warnings

import pandapower as pp
from pandapower.shortcircuit import calc_sc


def build(case, mode):
    net = pp.create_empty_network(f_hz=case["frequency_hz"])
    buses = {name: pp.create_bus(net, case["nominal_kv"], name=name) for name in ("B1", "B2")}
    feeder = case["feeder"]
    pp.create_line_from_parameters(net, buses[feeder["from"]], buses[feeder["to"]], feeder["length_km"],
                                   feeder["r20_ohm_per_km"], feeder["x_ohm_per_km"], 0, 1.0,
                                   endtemp_degree=feeder["end_temperature_c"], alpha=feeder["alpha_per_k"])
    source = case["modes"][mode]["voltage_source"]
    if source == "grid":
        grid = case["grid"]
        pp.create_ext_grid(net, buses[grid["bus"]], s_sc_max_mva=grid["s_sc_mva"]["max"],
                           s_sc_min_mva=grid["s_sc_mva"]["min"], rx_max=grid["r_over_x"], rx_min=grid["r_over_x"])
    elif source == "generator":
        g = case["generator"]
        xd = g["xdss_pu"] * g["u_r_kv"] ** 2 / g["s_r_mva"]
        pp.create_gen(net, buses[g["bus"]], p_mw=0, sn_mva=g["s_r_mva"], vn_kv=g["u_r_kv"], xdss_pu=g["xdss_pu"],
                      rdss_ohm=g["r_over_xdss"] * xd, cos_phi=g["cos_phi_r"], slack=True)
    for name in case["modes"][mode]["converters"]:
        conv = case["converters"][name]
        pp.create_sgen(net, buses[conv["bus"]], p_mw=0, sn_mva=conv["s_r_mva"], name=name, k=conv["k_max"],
                       current_source=True, generator_type="current_source")
    if len(net.sgen):
        net.sgen["current_angle_degree"] = [case["converters"][n]["angle_deg"] for n in net.sgen.name]
    return net, buses


def cross_check(case, reference):
    tol = case["tolerance"]["current_ka"]
    worst, count = 0.0, 0
    for mode, spec in case["modes"].items():
        if spec["voltage_source"] is None:
            continue
        for which in ("max", "min"):
            net, buses = build(case, mode)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                calc_sc(net, fault="3ph", case=which, ip=which == "max", kappa_method="C",
                        branch_results=True, return_all_currents=True)
            for fault, bus in case["faults"].items():
                ref = reference["faults"][mode][which][fault]
                index = buses[bus]
                row = net.res_line_sc.loc[(0, index)]
                port = cmath.rect(row["ikss_from_ka"], math.radians(row["ikss_from_degree"]))
                errors = [abs(net.res_bus_sc.at[index, "ikss_ka"] - ref["ikss_iec_ka"]),
                          abs(port - complex(*ref["i_rf_ka"]))]
                if which == "max":
                    errors.append(abs(net.res_bus_sc.at[index, "ip_ka"] - ref["ip_ka"]))
                if max(errors) > tol:
                    raise ValueError(f"pandapower {mode}/{which}/{fault}: deviation {max(errors):.3g} kA")
                worst, count = max(worst, max(errors)), count + 1
    try:
        net, _ = build(case, "island-bess")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            calc_sc(net, fault="3ph", case="max")
        outcome = f"returned {net.res_bus_sc.ikss_ka.round(6).tolist()} kA"
    except Exception as exc:  # documented limitation of the equivalent voltage source method
        outcome = f"raised {type(exc).__name__}"
    print(f"pandapower {pp.__version__}: {count} fault records (Ik'', ip, feeder phasor) match, max deviation "
          f"{worst:.2e} kA; island-bess without a voltage source {outcome}")
