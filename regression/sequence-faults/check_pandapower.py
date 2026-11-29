"""Optional pandapower 3.5.6 comparison of the faulted-phase RMS magnitude."""
import cmath
import math

import pandapower as pp
from pandapower.shortcircuit import calc_sc


def calculate(m, zn, fault, zf):
    u = m["nominal_ll_kv"]
    c = m["positive_voltage_factor"]
    if not (1 < u <= 35 and c == 1.1):
        raise ValueError("This max-case adapter expects the 1.10 MV voltage factor.")
    net = pp.create_empty_network(f_hz=m["frequency_hz"])
    source = pp.create_bus(net, u)
    remote = pp.create_bus(net, u)
    zs = complex(*m["source"]["phase_self_ohm"])
    zm = complex(*m["source"]["phase_mutual_ohm"])
    z1, z0 = zs-zm, zs+2*zm+3*zn
    pp.create_ext_grid(net, source, s_sc_max_mva=c*u*u/abs(z1), rx_max=z1.real/z1.imag,
                       x0x_max=z0.imag/z1.imag, r0x0_max=z0.real/z0.imag)
    feeder = m["feeder"]
    ds = complex(*feeder["phase_self_ohm_per_km"])
    dm = complex(*feeder["phase_mutual_ohm_per_km"])
    d1, d0 = ds-dm, ds+2*dm
    pp.create_line_from_parameters(net, source, remote, length_km=feeder["length_km"],
                                   r_ohm_per_km=d1.real, x_ohm_per_km=d1.imag,
                                   r0_ohm_per_km=d0.real, x0_ohm_per_km=d0.imag,
                                   c_nf_per_km=0, c0_nf_per_km=0, max_i_ka=1.0)
    # The 2ph implementation adds its fault impedance to each sequence equivalent.
    # The input BC branch has one total impedance between conductors.
    api_z = zf/2 if fault == "BC" else zf
    calc_sc(net, bus=remote, fault={"ABC": "3ph", "BC": "2ph", "AG": "1ph"}[fault],
            case="max", r_fault_ohm=api_z.real, x_fault_ohm=api_z.imag)
    return float(net.res_bus_sc.at[remote, "ikss_ka"])


def calculate_ports(model, zl, zr, line, zf, site):
    """Return the faulted-bus magnitude and signed left-to-right line phasor."""
    u = model["nominal_ll_kv"]
    c = model["positive_voltage_factor"]
    if not (1 < u <= 35 and c == 1.1):
        raise ValueError("This max-case adapter expects the 1.10 MV voltage factor.")
    net = pp.create_empty_network(f_hz=model["frequency_hz"])
    left = pp.create_bus(net, u)
    right = pp.create_bus(net, u)
    for bus, z in ((left, zl), (right, zr)):
        pp.create_ext_grid(net, bus, s_sc_max_mva=c*u*u/abs(z), rx_max=z.real/z.imag)
    branch = pp.create_line_from_parameters(net, left, right, 1.0, line.real, line.imag, 0, 1.0)
    bus = left if site == "left" else right
    calc_sc(net, bus=bus, fault="3ph", case="max", branch_results=True, return_all_currents=True,
            r_fault_ohm=zf.real, x_fault_ohm=zf.imag)
    row = net.res_line_sc.loc[(branch, bus)]
    port = cmath.rect(row["ikss_from_ka"], math.radians(row["ikss_from_degree"]))
    return float(net.res_bus_sc.at[bus, "ikss_ka"]), port
