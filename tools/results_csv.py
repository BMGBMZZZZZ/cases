"""Exchange reference results with engines that cannot write this repository's JSON layout.

PowerFactory, ETAP, EasyPower and similar tools export tables, not nested JSON. This tool flattens a reference file
(expected.json, reference.json, baseline.json) into a CSV template with one row per value, reads the filled CSV back,
and compares it with the reference. Standard library only.

Rows are keyed by a JSON Pointer (RFC 6901) without the leading slash, e.g. faults/max/B35/k3/ikss_ka; list items
carry their index (impedances/max/B35/z1_ohm/0 is R, /1 is X). The unit is taken from the key suffix (_ka -> kA,
_ohm -> ohm, ...). A blank value means "not computed": compare skips it and to-json leaves it out (null inside a
list). Excel exports with ';' or tab separators and decimal commas are accepted.

  python tools/results_csv.py template regression/microgrid-short-circuit/expected.json -o mgsc.csv
  python tools/results_csv.py compare regression/microgrid-short-circuit/expected.json mgsc.csv --rtol 1e-3
  python tools/results_csv.py to-json regression/microgrid-short-circuit/expected.json mgsc.csv -o mgsc.json
  python tools/results_csv.py selftest

to-json produces a file for verify.py --results of the suites that accept a subset of values; compare works for any
reference file with one relative and one absolute tolerance.
"""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
REFERENCE_NAMES = ("expected.json", "reference.json", "baseline.json")
UNITS = [  # longest suffix first
    ("_ohm_per_km", "ohm/km"), ("_percent", "%"), ("_mvar", "Mvar"), ("_kvar", "kvar"), ("_mwh", "MWh"),
    ("_kwh", "kWh"), ("_mva", "MVA"), ("_kva", "kVA"), ("_ohm", "ohm"), ("_deg", "deg"), ("_rad", "rad"),
    ("_pct", "%"), ("_min", "min"), ("_ka", "kA"), ("_kv", "kV"), ("_pu", "p.u."), ("_mw", "MW"), ("_kw", "kW"),
    ("_hz", "Hz"), ("_ms", "ms"), ("_mj", "MJ"), ("_km", "km"), ("_a", "A"), ("_v", "V"), ("_s", "s"), ("_h", "h"),
    ("_c", "degC"),
]


def escape(key):
    return str(key).replace("~", "~0").replace("/", "~1")


def unit_of(path):
    for key in reversed(path):
        if isinstance(key, str):
            for suffix, unit in UNITS:
                if key.lower().endswith(suffix):
                    return unit
            return ""
    return ""


def leaves(value, path=()):
    """(path, value) for every scalar; empty containers count as values so that the layout survives."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from leaves(item, path + (key,))
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from leaves(item, path + (index,))
    else:
        yield path, value


def pointer(path):
    return "/".join(escape(k) for k in path)


def text_of(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return repr(value) if isinstance(value, float) else str(value)


def template(reference, with_reference=False, filled=False):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    header = ["path", "unit"] + (["reference"] if with_reference else []) + ["value"]
    writer.writerow(header)
    for path, value in leaves(reference):
        row = [pointer(path), unit_of(path)]
        if with_reference:
            row.append(text_of(value))
        row.append(text_of(value) if filled else "")
        writer.writerow(row)
    return out.getvalue()


def read_rows(text):
    """{pointer: raw value} for the non-blank value cells of a filled template."""
    sample = text[:4096]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows or "path" not in rows[0] or "value" not in rows[0]:
        raise ValueError("the CSV needs a header with 'path' and 'value' columns")
    ip, iv = rows[0].index("path"), rows[0].index("value")
    values = {}
    for number, row in enumerate(rows[1:], start=2):
        if len(row) <= max(ip, iv) or not row[ip].strip():
            continue
        raw = row[iv].strip()
        if raw:
            if row[ip].strip() in values:
                raise ValueError(f"line {number}: {row[ip]} appears twice")
            values[row[ip].strip()] = (raw, delimiter, number)
    return values


def parse(raw, delimiter, like):
    """Interpret a cell in the type of the reference value it replaces."""
    if isinstance(like, bool):
        if raw.lower() in ("true", "false"):
            return raw.lower() == "true"
        raise ValueError(f"expected true or false, got {raw!r}")
    if like is None:
        if raw.lower() in ("null", "none"):
            return None
        raise ValueError(f"expected null, got {raw!r}")
    if isinstance(like, (int, float)):
        text = raw.replace(",", ".") if delimiter != "," and "." not in raw else raw
        try:
            number = int(text) if isinstance(like, int) and text.lstrip("+-").isdigit() else float(text)
        except ValueError:
            raise ValueError(f"expected a number, got {raw!r}") from None
        return number
    if isinstance(like, (dict, list)):
        return json.loads(raw)
    return raw


def read_text(path):
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel saved in the local code page; only the ASCII columns are used
        return data.decode("latin-1")


def to_json(reference, values):
    """Rebuild the reference layout from the filled cells; blank leaves are left out."""
    known = {pointer(p): v for p, v in leaves(reference)}
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise ValueError("paths not in the reference: " + ", ".join(unknown[:10]))

    def build(value, path):
        if isinstance(value, dict) and value:
            out = {}
            for key, item in value.items():
                built = build(item, path + (key,))
                if built is not MISSING:
                    out[key] = built
            return out if out else MISSING
        if isinstance(value, list) and value:
            items = [build(item, path + (i,)) for i, item in enumerate(value)]
            if all(item is MISSING for item in items):
                return MISSING
            return [None if item is MISSING else item for item in items]
        key = pointer(path)
        if key not in values:
            return MISSING
        raw, delimiter, line = values[key]
        try:
            return parse(raw, delimiter, value)
        except ValueError as exc:
            raise ValueError(f"line {line} ({key}): {exc}") from None

    result = build(reference, ())
    return {} if result is MISSING else result


class _Missing:
    def __repr__(self):
        return "MISSING"


MISSING = _Missing()


def compare(reference, values, rtol, atol):
    """(checked, skipped, failures, worst) for the filled cells against the reference."""
    known = {pointer(p): v for p, v in leaves(reference)}
    failures = [f"{key}: not in the reference" for key in sorted(set(values) - set(known))]
    checked, worst = 0, []
    for key, expected in known.items():
        if key not in values:
            continue
        raw, delimiter, line = values[key]
        checked += 1
        try:
            actual = parse(raw, delimiter, expected)
        except ValueError as exc:
            failures.append(f"{key} (line {line}): {exc}")
            continue
        if isinstance(expected, (int, float)) and not isinstance(expected, bool):
            if not math.isfinite(actual):
                failures.append(f"{key}: {raw} is not finite")
                continue
            limit = atol + rtol * abs(expected)
            error = abs(actual - expected)
            worst.append((error / limit if limit else math.inf, key, expected, actual))
            if error > limit:
                failures.append(f"{key}: reference {expected:.6g}, got {actual:.6g}")
        elif actual != expected:
            failures.append(f"{key}: reference {expected!r}, got {actual!r}")
    worst.sort(reverse=True)
    return checked, len(known) - checked, failures, worst[:5]


def selftest():
    """Every reference file must survive template -> filled CSV -> JSON unchanged, and compare with itself."""
    files = sorted(p for name in REFERENCE_NAMES for base in ("regression", "examples")
                   for p in (ROOT / base).rglob(name))
    total = 0
    for path in files:
        reference = json.loads(path.read_text(encoding="utf-8"))
        text = template(reference, filled=True)
        values = read_rows(text)
        rebuilt = to_json(reference, values)
        if rebuilt != reference or not same_types(rebuilt, reference):
            raise AssertionError(f"{path.relative_to(ROOT)}: CSV round trip changed the data")
        checked, _, failures, _ = compare(reference, values, 0.0, 0.0)
        if failures:
            raise AssertionError(f"{path.relative_to(ROOT)}: {failures[0]}")
        # the same values written with ';' and decimal commas, as Excel saves them under many European locales
        semi = io.StringIO()
        writer = csv.writer(semi, delimiter=";", lineterminator="\n")
        for row in csv.reader(io.StringIO(text)):
            writer.writerow(row[:-1] + [row[-1].replace(".", ",") if is_plain_number(row[-1]) else row[-1]])
        if to_json(reference, read_rows(semi.getvalue())) != reference:
            raise AssertionError(f"{path.relative_to(ROOT)}: decimal-comma CSV changed the data")
        total += checked
    if not files:
        raise AssertionError("no reference files found")
    print(f"PASS: {len(files)} reference files, {total} values survive template, CSV and JSON unchanged")


def is_plain_number(cell):
    try:
        float(cell)
    except ValueError:
        return False
    return "," not in cell and cell.lower() not in ("nan", "inf", "-inf", "infinity", "-infinity")


def same_types(a, b):
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same_types(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(same_types(x, y) for x, y in zip(a, b))
    return type(a) is type(b)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("template", help="write a CSV with one blank value cell per reference value")
    p.add_argument("reference", type=Path)
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--with-reference", action="store_true", help="add a column with the reference values")
    p = sub.add_parser("to-json", help="convert a filled CSV to the reference's JSON layout")
    p.add_argument("reference", type=Path)
    p.add_argument("csv", type=Path)
    p.add_argument("-o", "--output", type=Path)
    p = sub.add_parser("compare", help="compare a filled CSV with the reference")
    p.add_argument("reference", type=Path)
    p.add_argument("csv", type=Path)
    p.add_argument("--rtol", type=float, default=1e-3, help="relative tolerance (default 1e-3)")
    p.add_argument("--atol", type=float, default=1e-6, help="absolute tolerance in the value's unit (default 1e-6)")
    sub.add_parser("selftest", help="round-trip every reference file in the repository")
    args = parser.parse_args()

    if args.command == "selftest":
        selftest()
        return
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    if args.command == "template":
        text = template(reference, with_reference=args.with_reference)
        if args.output:
            args.output.write_text(text, encoding="utf-8-sig", newline="")
            print(f"{args.output}: {text.count(chr(10)) - 1} values to fill")
        else:
            sys.stdout.write(text)
        return
    values = read_rows(read_text(args.csv))
    if args.command == "to-json":
        text = json.dumps(to_json(reference, values), indent=2, ensure_ascii=False) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8")
            print(f"{args.output}: {len(values)} values")
        else:
            sys.stdout.write(text)
        return
    checked, skipped, failures, worst = compare(reference, values, args.rtol, args.atol)
    print(f"compared {checked} values, {skipped} left blank; tolerance {args.atol:g} + {args.rtol:g} x |reference|")
    for ratio, key, expected, actual in worst:
        print(f"  {ratio:8.3f} of allowance  {key}: reference {expected:.6g}, got {actual:.6g}")
    for line in failures:
        print("FAIL:", line)
    if failures or not checked:
        sys.exit(1)
    print("PASS: every filled value is within tolerance")


if __name__ == "__main__":
    main()
