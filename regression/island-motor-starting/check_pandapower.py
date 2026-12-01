"""Optional power-flow check with pandapower 3.5.6.

For every scenario whose source stays a voltage source at the checked instant, the operating point is rebuilt as a
power flow: an external grid at the pre-start internal EMF behind the source impedance, the ZIP loads with
pandapower's own constant-impedance and constant-current shares, the motor feeder as an impedance and the motor as a
constant-impedance load at the slip of that instant. Checked are the pre-start bus voltage (1.0 p.u. by construction
of the EMF), the locked-rotor point and the post-start operating point at the final slip. Current-limited points,
the soft starter and the drive are not power-flow problems and are covered by the time-domain check instead.
"""
import math
import warnings

import pandapower as pp

from verify import Island

TOL = 1e-8


def build(island, slip):
    """slip None: motor disconnected."""
    net = pp.create_empty_network(sn_mva=island.sb, f_hz=island.case["frequency_hz"])
    kv = island.case["base"]["u_kv"]
    src, bus = pp.create_bus(net, vn_kv=kv, name="EMF"), pp.create_bus(net, vn_kv=kv, name="B10")
    pp.create_ext_grid(net, src, vm_pu=island.e, va_degree=0.0)
    pp.create_impedance(net, src, bus, rft_pu=island.zs.real, xft_pu=island.zs.imag, sn_mva=island.sb)
    zp, zq = island.zip_p, island.zip_q
    pp.create_load(net, bus, p_mw=island.p0 * island.sb, q_mvar=island.q0 * island.sb,
                   const_z_p_percent=100 * zp[0], const_i_p_percent=100 * zp[1],
                   const_z_q_percent=100 * zq[0], const_i_q_percent=100 * zq[1])
    motor = None
    if slip is not None:
        motor = pp.create_bus(net, vn_kv=kv, name="M")
        pp.create_impedance(net, bus, motor, rft_pu=island.zf.real, xft_pu=island.zf.imag, sn_mva=island.sb)
        s = 1 / (island.motor.z(slip) * island.km).conjugate() * island.sb  # MVA drawn at 1.0 p.u.
        pp.create_load(net, motor, p_mw=s.real, q_mvar=s.imag, const_z_p_percent=100, const_z_q_percent=100)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pp.runpp(net, tolerance_mva=1e-9, max_iteration=50, numba=False)
    current_ka = math.hypot(net.res_ext_grid.p_mw.iat[0], net.res_ext_grid.q_mvar.iat[0]) / island.e \
        / island.sb * island.i_base_ka
    return net.res_bus.vm_pu.at[bus], (net.res_bus.vm_pu.at[motor] if motor is not None else None), current_ka


def cross_check(case, reference):
    worst, count = 0.0, 0

    def check(got, want, label):
        nonlocal worst, count
        error = abs(got - want) / max(1.0, abs(want))
        if not math.isfinite(got) or error > TOL:
            raise ValueError(f"pandapower {label}: {got} vs reference {want}")
        worst, count = max(worst, error), count + 1

    for name, spec in case["scenarios"].items():
        r = reference["scenarios"][name]
        if spec["starter"]["kind"] != "dol" or r["status"] == "no_operating_point":
            continue
        island = Island(case, name)
        check(build(island, None)[0], 1.0, f"{name}/pre-start")
        lr = r["locked_rotor"]
        if lr["mode"] == "voltage":
            v, vm, i = build(island, 1.0)
            check(v, lr["v_bus_pu"], f"{name}/locked rotor bus")
            check(vm, lr["v_motor_pu"], f"{name}/locked rotor motor")
            check(i, lr["source_current_ka"], f"{name}/locked rotor current")
        if r["status"] == "started":
            op = island.solve(1.0 - r["final_slip"])
            v, vm, i = build(island, r["final_slip"])
            check(v, op["v"], f"{name}/post-start bus")
            check(vm, op["vt"], f"{name}/post-start motor")
            check(i, abs(op["it"]) * island.i_base_ka, f"{name}/post-start current")
    print(f"PASS: pandapower 3.5.6 power flows match {count} voltages and source currents; "
          f"largest relative difference {worst:.1e}")
