"""Optional pandapower 3.5.6 cross-check: power flow states and IEC 60909 maximum short-circuit states."""
import warnings

import pandapower as pp
from pandapower.shortcircuit import calc_sc

from verify import section_load


def build(case, load_set, transformers, tie_closed, motor_sections):
    net = pp.create_empty_network(f_hz=case["frequency_hz"])
    t = case["transformer"]
    lv = {}
    for k, name in enumerate(("I", "II"), start=1):
        hv = pp.create_bus(net, case["hv_kv"], name=f"HV{k}")
        lv[name] = pp.create_bus(net, case["lv_kv"], name=name)
        source = case["sources"][f"S{k}"]
        pp.create_ext_grid(net, hv, vm_pu=1.0, s_sc_max_mva=source["s_sc_max_mva"], rx_max=source["r_over_x"])
        pp.create_transformer_from_parameters(
            net, hv, lv[name], t["s_r_mva"], t["u_hv_kv"], t["u_lv_kv"], t["ur_percent"], t["uk_percent"], 0.0, 0.0,
            shift_degree=0, name=f"T{k}", in_service=f"T{k}" in transformers)
        if load_set:
            s = section_load(case, load_set)
            pp.create_load(net, lv[name], p_mw=s.real, q_mvar=s.imag)
        if name in motor_sections:
            m = case["motors"]
            for _ in range(m["per_section"]):
                pp.create_motor(net, lv[name], pn_mech_mw=m["p_mw"], cos_phi=m["cos_phi"],
                                efficiency_percent=m["efficiency"] * 100, lrc_pu=m["ilr_over_ir"], rx=m["r_over_x"],
                                vn_kv=m["u_r_kv"], cos_phi_n=m["cos_phi"], efficiency_n_percent=m["efficiency"] * 100)
    pp.create_switch(net, lv["I"], lv["II"], et="b", closed=tie_closed, name="bus tie")
    return net, lv


def cross_check(case, reference):
    worst, count = 0.0, 0
    for name, ref in reference["power_flow"].items():
        load_set, state = name.split("/")
        spec = case["power_flow_states"][state]
        net, lv = build(case, load_set, spec["transformers"], spec["bus_tie_closed"], [])
        pp.runpp(net, calculate_voltage_angles=True, numba=False, tolerance_mva=1e-10)
        feeding = spec["transformers"][0]
        trafo = net.res_trafo.loc[net.trafo.index[net.trafo.name == feeding][0]]
        bus = lv["I" if feeding == "T1" else "II"]
        errors = [abs(net.res_bus.at[bus, "vm_pu"] * case["lv_kv"] - ref["v_kv"]) / ref["v_kv"],
                  abs(trafo.loading_percent / 100 - ref["loading_pu"]), abs(trafo.pl_mw - ref["loss_mw"])]
        worst, count = max(worst, max(errors)), count + 1
    for state, spec in case["short_circuit_states"].items():
        net, lv = build(case, None, spec["transformers"], spec["bus_tie_closed"], spec["motor_sections"])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            calc_sc(net, bus=lv["I"], case="max", ip=True, kappa_method="C", topology="meshed")
        ref = reference["short_circuit"][state]
        row = net.res_bus_sc.loc[lv["I"]]
        errors = [abs(row.ikss_ka - ref["ikss_ka"]) / ref["ikss_ka"], abs(row.ip_ka - ref["ip_ka"]) / ref["ip_ka"]]
        worst, count = max(worst, max(errors)), count + 1
    if worst > 1e-6:
        raise ValueError(f"pandapower deviation {worst:.3g} exceeds 1e-6 (relative)")
    print(f"pandapower {pp.__version__}: {count} power-flow and short-circuit states match, "
          f"max relative deviation {worst:.2e}")
