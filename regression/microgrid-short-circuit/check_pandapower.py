"""Optional cross-check with pandapower 3.5.6 (IEC 60909-0:2016 implementation).

k3 and k2 at every bus for the maximum and minimum cases, and ip and Ith at the duty bus. pandapower is run with
lv_tol_percent=6 (c 1.05/0.95 below 1 kV), topology="meshed" and kappa_method="C"; K_T, K_G, the motor impedance and
the cable end temperature are applied by pandapower itself from the rated data. Zero-sequence results, Ib and Idc are
not compared here: the phase-domain check in check_opendss.py covers the unbalanced faults.

Known difference: for kappa method C, pandapower 3.5.6 (shortcircuit/kappa.py) overwrites the whole shunt admittance
of a generator bus with the generator's R_Gf admittance, so the motors on B10 drop out of Zc. ip and Ith are therefore
compared with kappa recomputed without those shunts, and the deviation from the IEC reference is reported.
Warnings about bus voltages behind off-nominal transformer ratios and about Ith near generators (n = 1 is used on both
sides) are silenced; neither affects the compared currents.
"""
import logging
import math
import warnings

import pandapower as pp
import pandapower.shortcircuit as sc

from verify import Model

RTOL = 1e-9


def kappa_without_generator_bus_shunts(case):
    """kappa at the duty bus with every positive-sequence shunt on the generator bus except the generator left out."""
    model = Model(case, "max")
    gen_bus = case["generator"]["bus"]
    model.elements = [el for el in model.elements
                      if not (el[1] == "shunt" and el[2][0] == gen_bus and el[0] != "generator" and el[3] is not None)]
    return model.kappa(case["duty"]["bus"])


def build(case, which):
    net = pp.create_empty_network(sn_mva=1.0, f_hz=case["frequency_hz"])
    bus = {name: pp.create_bus(net, vn_kv=kv, name=name) for name, kv in case["nominal_kv"].items()}
    grid, cab, spec = case["grid"], case["cable"], case["cases"][which]
    pp.create_ext_grid(net, bus[grid["bus"]], s_sc_max_mva=grid["s_sc_mva"]["max"],
                       s_sc_min_mva=grid["s_sc_mva"]["min"], rx_max=grid["r_over_x"], rx_min=grid["r_over_x"])
    pp.create_line_from_parameters(net, bus[cab["from"]], bus[cab["to"]], length_km=cab["length_km"],
                                   r_ohm_per_km=cab["z1_ohm_per_km"][0], x_ohm_per_km=cab["z1_ohm_per_km"][1],
                                   c_nf_per_km=0.0, max_i_ka=1.0, endtemp_degree=cab["end_temperature_c"])
    for name, t in case["transformers"].items():
        pp.create_transformer_from_parameters(net, bus[t["hv"]], bus[t["lv"]], sn_mva=t["s_r_mva"],
                                              vn_hv_kv=t["u_hv_kv"], vn_lv_kv=t["u_lv_kv"],
                                              vk_percent=t["uk_percent"], vkr_percent=t["ur_percent"], pfe_kw=0.0,
                                              i0_percent=0.0, vector_group=t["vector_group"], name=name)
    if spec["generator"]:
        g = case["generator"]
        xd_ohm = g["xdss_pu"] * g["u_r_kv"] ** 2 / g["s_r_mva"]
        pp.create_gen(net, bus[g["bus"]], p_mw=0.0, vm_pu=1.0, sn_mva=g["s_r_mva"], vn_kv=g["u_r_kv"],
                      xdss_pu=g["xdss_pu"], rdss_ohm=g["r_over_x"] * xd_ohm, cos_phi=g["cos_phi_r"])
    if spec["motors"]:
        m = case["motors"]
        for _ in range(m["count"]):
            pp.create_motor(net, bus[m["bus"]], pn_mech_mw=m["p_mw"], cos_phi=m["cos_phi"],
                            efficiency_percent=100 * m["efficiency"], cos_phi_n=m["cos_phi"],
                            efficiency_n_percent=100 * m["efficiency"], lrc_pu=m["ilr_over_ir"],
                            rx=m["r_over_x"], vn_kv=m["u_r_kv"])
    return net, bus


def cross_check(case, reference):
    logging.getLogger("pandapower.shortcircuit.calc_sc").setLevel(logging.ERROR)
    worst, count = 0.0, 0
    duty_bus, tk, f = case["duty"]["bus"], case["duty"]["tk_s"], case["frequency_hz"]
    feeder = reference["duty"]["feeder_breaker"]
    kappa = kappa_without_generator_bus_shunts(case)
    lk = math.log(kappa - 1)
    m_heat = (math.exp(4 * f * tk * lk) - 1) / (2 * f * tk * lk)
    ip_pp = kappa * math.sqrt(2) * feeder["ikss_ka"]
    ith_pp = feeder["ikss_ka"] * math.sqrt(m_heat + 1.0)
    for which in case["cases"]:
        for fault, kind in (("3ph", "k3"), ("2ph", "k2")):
            net, bus = build(case, which)
            peak = which == "max" and fault == "3ph"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                sc.calc_sc(net, fault=fault, case=which, lv_tol_percent=6, topology="meshed", kappa_method="C",
                           ip=peak, ith=peak, tk_s=tk)
            for name, kinds in reference["faults"][which].items():
                pairs = [(net.res_bus_sc.at[bus[name], "ikss_ka"], kinds[kind]["ikss_ka"], f"{which}/{name}/{kind}")]
                if peak and name == duty_bus:
                    pairs += [(net.res_bus_sc.at[bus[name], "ip_ka"], ip_pp, f"{which}/{name}/ip"),
                              (net.res_bus_sc.at[bus[name], "ith_ka"], ith_pp, f"{which}/{name}/ith")]
                for got, want, label in pairs:
                    error = abs(got - want) / want
                    if not math.isfinite(got) or error > RTOL:
                        raise ValueError(f"pandapower {label}: {got} kA vs reference {want} kA")
                    worst, count = max(worst, error), count + 1
    print(f"PASS: pandapower 3.5.6 matches {count} k3/k2, ip and Ith values; largest relative difference {worst:.1e}")
    print(f"note: pandapower leaves the {duty_bus} motors out of kappa method C: kappa {kappa:.4f} instead of "
          f"{feeder['kappa']:.4f}, ip {100 * (ip_pp / feeder['ip_ka'] - 1):+.2f}%, "
          f"Ith {100 * (ith_pp / feeder['ith_ka'] - 1):+.2f}%")
