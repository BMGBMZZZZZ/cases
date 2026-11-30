"""Optional phase-domain cross-check with DSS-Extensions (DSS C-API 0.14.5 through dss-python 0.15.7).

The network keeps its real ratings and connections: the grid as a voltage source with an isolated star point, the
earthing transformer as a YNd bank whose delta is unloaded with its 55-ohm neutral resistor, TD as Yd11 with an
isolated HV star point and TA as Dyn11 (LeadLag=Euro), the cable from its sequence data at the case temperature, and
the generator (Z0 including 3 R_N) and each motor (isolated star point) as voltage sources behind their corrected
impedances. Source EMFs are taken from a no-load solution, so no current flows before the fault; a Fault element of
1e-9 ohm per path is then solved in snapshot mode and its currents are scaled by c Un / sqrt(3) over the pre-fault
voltage at the fault bus. DSS keeps every transformer winding referenced with a 1 ppm admittance to earth
(ppm_antifloat); this sets the tolerance and leaves a residual of microamperes where the reference has no earth path.
"""
import cmath
import math
import tempfile

from dss import DSS

from verify import Model, vector_group

RTOL = 5e-6
NO_PATH_KA = 1e-5
R_FAULT = 1e-9


def base_commands(case, model):
    """Circuit without the generator and motors; impedances in ohms, transformer data in percent of their rating."""
    grid, cab, earth = case["grid"], case["cable"], case["earthing_transformer"]
    zq = next(el for el in model.elements if el[0] == "grid")[3]
    warm = 1 + cab["alpha_per_k"] * (cab["end_temperature_c"] - 20) if model.which == "min" else 1.0
    (r1, x1), (r0, x0) = cab["z1_ohm_per_km"], cab["z0_ohm_per_km"]
    kv_grid = model.level[grid["bus"]]
    lines = [
        "Clear",
        f"Set DefaultBaseFrequency={case['frequency_hz']}",
        f"New Circuit.mgsc bus1={grid['bus']} basekv={kv_grid} pu=1 angle=0 "
        f"Z1=[{zq.real!r}, {zq.imag!r}] Z0=[{zq.real!r}, {zq.imag!r}]",
        f"Edit Vsource.source bus2=GRIDN.1.1.1",
        f"New Line.cable phases=3 bus1={cab['from']} bus2={cab['to']} length={cab['length_km']} units=km "
        f"R1={r1 * warm!r} X1={x1!r} R0={r0 * warm!r} X0={x0!r} C1=0 C0=0",
    ]
    # earthing bank: zero-sequence leakage z0 seen from the star side, neutral to earth through R_N
    s_kva = 1000.0
    zb = kv_grid ** 2 / (s_kva / 1000)
    r_pct, x_pct = 100 * earth["z0_ohm"][0] / zb, 100 * earth["z0_ohm"][1] / zb
    lines += [
        f"New Transformer.earthing phases=3 windings=2 buses=[{earth['bus']}.1.2.3.4, EARTHD.1.2.3] "
        f"conns=[wye, delta] kVs=[{kv_grid}, 10] kVA={s_kva} %Rs=[{r_pct / 2!r}, {r_pct / 2!r}] XHL={x_pct!r} "
        "%imag=0 %noloadloss=0",
        f"New Reactor.rn phases=1 bus1={earth['bus']}.4 bus2={earth['bus']}.0 "
        f"R={earth['neutral_resistance_ohm']!r} X=0",
    ]
    for k, (name, t) in enumerate(case["transformers"].items()):
        hv_w, lv_w, clock = vector_group(t["vector_group"])
        if clock not in (1, 11) or "YN" == hv_w and lv_w == "yn":
            raise ValueError(f"{name}: only Yd/Dyn groups with clock 1 or 11 are mapped")
        kt = model.kt[name]
        r = t["ur_percent"] * kt
        x = math.sqrt(t["uk_percent"] ** 2 - t["ur_percent"] ** 2) * kt
        conn = {"YN": "wye", "Y": "wye", "D": "delta", "yn": "wye", "y": "wye", "d": "delta"}
        # star points: YN/yn solidly to earth (node 0); Y/y to a private isolated node
        hv_bus = f"{t['hv']}.1.2.3" + (".0" if hv_w == "YN" else f".{5 + k}" if hv_w == "Y" else "")
        lv_bus = f"{t['lv']}.1.2.3" + (".0" if lv_w == "yn" else f".{5 + k}" if lv_w == "y" else "")
        lines.append(
            f"New Transformer.{name} phases=3 windings=2 buses=[{hv_bus}, {lv_bus}] "
            f"conns=[{conn[hv_w]}, {conn[lv_w]}] kVs=[{t['u_hv_kv']}, {t['u_lv_kv']}] kVA={t['s_r_mva'] * 1000} "
            f"%Rs=[{r / 2!r}, {r / 2!r}] XHL={x!r} %imag=0 %noloadloss=0 LeadLag={'Euro' if clock == 11 else 'ANSI'}")
    return lines


def source_commands(case, model, emf):
    """Generator and motors as voltage sources whose EMF equals the no-load voltage of their bus."""
    lines = []
    for el in model.elements:
        if el[1] != "shunt" or el[3] is None or el[0] == "grid":
            continue
        bus = el[2][0]
        magnitude, angle = emf[bus]
        z1, z0 = el[3], el[4] if el[4] is not None else el[3]
        star = "" if el[4] is not None else f" bus2={el[0].upper()}N.1.1.1"
        lines.append(f"New Vsource.{el[0]} bus1={bus}{star} basekv={magnitude * math.sqrt(3) / 1000!r} pu=1 "
                     f"angle={angle!r} Z1=[{z1.real!r}, {z1.imag!r}] Z2=[{z1.real!r}, {z1.imag!r}] "
                     f"Z0=[{z0.real!r}, {z0.imag!r}]")
    return lines


def phase_voltage(circuit, bus, node=1):
    circuit.SetActiveBus(bus)
    nodes = list(circuit.ActiveBus.Nodes)
    v = circuit.ActiveBus.Voltages
    k = nodes.index(node)
    return complex(v[2 * k], v[2 * k + 1])


def element_currents(circuit, name, count):
    circuit.SetActiveElement(name)
    c = circuit.ActiveCktElement.Currents
    return [complex(c[2 * k], c[2 * k + 1]) for k in range(count)]


def solve(text, circuit):
    text.Command = "Set Mode=Snapshot ControlMode=Off"
    text.Command = "Solve"
    if not circuit.Solution.Converged:
        raise RuntimeError("DSS snapshot did not converge")


def fault_command(bus, kind, name):
    if kind == "k3":
        return f"New Fault.{name} phases=3 bus1={bus}.1.2.3 r={R_FAULT!r}"
    if kind == "k2":
        return f"New Fault.{name} phases=1 bus1={bus}.2 bus2={bus}.3 r={R_FAULT!r}"
    if kind == "k1":
        return f"New Fault.{name} phases=1 bus1={bus}.1 r={R_FAULT!r}"
    return f"New Fault.{name} phases=2 bus1={bus}.2.3 r={R_FAULT!r}"


def cross_check(case, reference):
    previous = DSS.DataPath
    with tempfile.TemporaryDirectory(prefix="mgsc-dss-") as scratch:
        DSS.DataPath = scratch
        try:
            _cross_check(case, reference)
        finally:
            DSS.Text.Command = "Clear"
            DSS.DataPath = previous


def _cross_check(case, reference):
    text, circuit = DSS.Text, DSS.ActiveCircuit
    worst, count, residual = 0.0, 0, 0.0

    def check(got, want, label):
        nonlocal worst, count
        error = abs(got - want) / want
        if not math.isfinite(got) or error > RTOL:
            raise ValueError(f"DSS {label}: {got} vs reference {want}")
        worst, count = max(worst, error), count + 1

    for which in case["cases"]:
        model = Model(case, which)
        machines = [el for el in model.elements if el[1] == "shunt" and el[3] is not None and el[0] != "grid"]
        for line in base_commands(case, model):
            text.Command = line
        solve(text, circuit)
        emf = {}
        for el in machines:
            v = phase_voltage(circuit, el[2][0])
            emf[el[2][0]] = (abs(v), math.degrees(cmath.phase(v)))
        for line in source_commands(case, model, emf):
            text.Command = line
        solve(text, circuit)
        for el in machines:
            idle = max(abs(i) for i in element_currents(circuit, f"Vsource.{el[0]}", 3))
            if idle > 1e-3:
                raise ValueError(f"DSS {which}: {el[0]} carries {idle} A before the fault")
        pre = {bus: abs(phase_voltage(circuit, bus)) for bus in case["faults"]}
        for n, (bus, kinds) in enumerate(case["faults"].items()):
            scale = model.source(bus) / pre[bus]  # kV over V: DSS amperes become kA at c Un / sqrt(3)
            for kind in kinds:
                fname = f"f{n}{kind}"
                text.Command = fault_command(bus, kind, fname)
                solve(text, circuit)
                want = reference["faults"][which][bus][kind]
                paths = {"k3": 3, "k2e": 2}.get(kind, 1)
                currents = [scale * i for i in element_currents(circuit, f"Fault.{fname}", paths)]
                label = f"{which}/{bus}/{kind}"
                if kind == "k3":
                    for i in currents:
                        check(abs(i), want["ikss_ka"], label)
                elif kind in ("k2", "k1") and "ikss_ka" in want:
                    check(abs(currents[0]), want["ikss_ka"], label)
                elif kind == "k1":
                    residual = max(residual, abs(currents[0]))
                    if abs(currents[0]) > NO_PATH_KA:
                        raise ValueError(f"DSS {label}: {abs(currents[0])} kA without a zero-sequence path")
                else:
                    earth = abs(currents[0] + currents[1])
                    check(abs(currents[0]), want["i_l2_ka"], label + "/L2")
                    check(abs(currents[1]), want["i_l3_ka"], label + "/L3")
                    if want["i_earth_ka"] > 0:
                        check(earth, want["i_earth_ka"], label + "/E")
                    else:
                        residual = max(residual, earth)
                        if earth > NO_PATH_KA:
                            raise ValueError(f"DSS {label}: {earth} kA to earth without a zero-sequence path")
                spec = case["transfer"]
                if which == spec["case"] and bus == spec["fault_bus"] and kind == "k1":
                    hv = element_currents(circuit, f"Transformer.{spec['transformer']}", 3)
                    for phase, (i, want_i) in enumerate(zip(hv, reference["transfer"]["hv_phase_ka"])):
                        if want_i > 0:
                            check(abs(scale * i), want_i, f"transfer/HV phase {'ABC'[phase]}")
                        elif abs(scale * i) > NO_PATH_KA:
                            raise ValueError(f"DSS transfer: HV phase {'ABC'[phase]} carries {abs(scale * i)} kA")
                text.Command = f"Disable Fault.{fname}"
    print(f"PASS: DSS-Extensions phase-domain solution matches {count} fault currents including the Dyn11 HV "
          f"phases; largest relative difference {worst:.1e}, largest residual without an earth path "
          f"{residual * 1e6:.1f} mA")
