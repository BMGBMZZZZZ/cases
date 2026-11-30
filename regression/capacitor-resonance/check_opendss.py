"""Optional cross-check with DSS-Extensions (DSS C-API), an independent implementation of the OpenDSS language.

The same nine circuits are built as OpenDSS text commands and solved one harmonic order at a time. Driving-point
impedance at B1 equals V_B1 / I_h because B2 has no shunt element. The 3rd order uses the same source current
as a probe; with equal zero- and positive-sequence data the balanced 3rd-order result matches the equivalent.
"""
import math
import tempfile

from dss import DSS


def commands(case, level, ratio_id, record):
    rs, xs = record["source_ohm"]
    rl, xl, xc = record["branch_ohm"]
    un = case["nominal_kv"]
    cable, src = case["cable"], case["harmonic_source"]
    i1 = src["p_mw"] / (math.sqrt(3) * un * src["cos_phi"]) * 1000
    orders = [1, 3] + src["orders"]
    lines = [
        "Clear",
        f"Set DefaultBaseFrequency={case['frequency_hz']}",
        f"New Circuit.capres phases=3 bus1=B1 basekv={un} pu=1 angle=0 R1={rs!r} X1={xs!r} R0={rs!r} X0={xs!r}",
        "New Spectrum.fundonly NumHarm=1 harmonic=(1) %mag=(100) angle=(0)",
        "Edit Vsource.source spectrum=fundonly",
        f"New Line.cable phases=3 bus1=B1 bus2=B2 R1={cable['r_ohm_per_km']} X1={cable['x_ohm_per_km']} "
        f"R0={cable['r_ohm_per_km']} X0={cable['x_ohm_per_km']} C1=0 C0=0 length={cable['length_km']} units=km",
        f"New Reactor.loadr phases=3 bus1=B1 R={un ** 2 / case['linear_load']['p_mw']!r} X=0",
        "New Spectrum.vfd NumHarm={} harmonic=({}) %mag=({}) angle=({})".format(
            len(orders), " ".join(map(str, orders)), " ".join(f"{100 / h!r}" if h > 1 else "100" for h in orders),
            " ".join("0" for _ in orders)),
        f"New Isource.vfd phases=3 bus1=B2 amps={i1!r} angle=0 spectrum=vfd",
    ]
    kvar = (un ** 2 / xc) * 1000
    if xl > 0:
        lines.append(f"New Reactor.detune phases=3 bus1=B1 bus2=B1C R={rl!r} X={xl!r}")
        lines.append(f"New Capacitor.bank phases=3 bus1=B1C kvar={kvar!r} kv={un}")
    else:
        lines.append(f"New Capacitor.bank phases=3 bus1=B1 kvar={kvar!r} kv={un}")
    lines += ["Set ControlMode=Off", "Solve Mode=Snapshot"]
    return lines, i1


def phase_a(circuit, bus):
    circuit.SetActiveBus(bus)
    return circuit.ActiveBus.VMagAngle[0]


def cross_check(case, reference):
    # The harmonic solution writes <circuit>_SavedVoltages.dbl into the data path; keep it out of the checkout.
    previous = DSS.DataPath
    with tempfile.TemporaryDirectory(prefix="capres-dss-") as scratch:
        DSS.DataPath = scratch
        try:
            _cross_check(case, reference)
        finally:
            DSS.Text.Command = "Clear"
            DSS.DataPath = previous


def _cross_check(case, reference):
    text, circuit = DSS.Text, DSS.ActiveCircuit
    worst, count = 0.0, 0
    for name, record in reference.items():
        level, ratio_id = name.split("/")
        lines, i1 = commands(case, level, ratio_id, record)
        for line in lines:
            text.Command = line
        u_phase = case["nominal_kv"] / math.sqrt(3) * 1000
        for h in [3] + case["harmonic_source"]["orders"]:
            text.Command = "Set Mode=Harmonics"
            text.Command = f"Set Harmonics=[{h}]"
            text.Command = "Solve"
            if not circuit.Solution.Converged or abs(circuit.Solution.Frequency - h * case["frequency_hz"]) > 1e-9:
                raise RuntimeError(f"{name}: no harmonic solution at order {h}")
            current = i1 / h
            v1, v2 = phase_a(circuit, "B1"), phase_a(circuit, "B2")
            checks = []
            if str(h) in record["impedance"]:
                checks.append((v1 / current, record["impedance"][str(h)]["z11_ohm"]))
            if str(h) in record["harmonics"]:
                row = record["harmonics"][str(h)]
                checks += [(v1 / u_phase * 100, row["b1_percent"]), (v2 / u_phase * 100, row["b2_percent"])]
            for got, want in checks:
                error = abs(got - want) / abs(want)
                if error > 1e-6:
                    raise ValueError(f"{name}, order {h}: DSS {got} vs reference {want}")
                worst, count = max(worst, error), count + 1
            text.Command = "Set Mode=Snapshot"
            text.Command = "Solve"
    import dss

    engine = " ".join(DSS.Version.split()[:5]).replace(" Library version", "")
    print(f"dss-python {dss.__version__} ({engine}): {count} harmonic impedances and voltages match, "
          f"max relative deviation {worst:.2e}")
