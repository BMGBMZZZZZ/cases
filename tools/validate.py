"""Validate the case index and the SHA-256 inventory using only Python 3.8+."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "catalog" / "sha256.json"
MODES = {"bundled", "generator", "reference", "local-import"}
SCHEMA = json.loads((ROOT / "catalog" / "schema.json").read_text(encoding="utf-8"))
CASE_FIELDS = SCHEMA["properties"]["cases"]["items"]["properties"]
STUDIES = set(CASE_FIELDS["studies"]["items"]["enum"])
FIELDS = {"id", "collection", "title", "studies", "delivery", "format", "entry"}


def resolve_entry(path):
    parts = PurePosixPath(path)
    if not path or "\\" in path or parts.is_absolute() or ".." in parts.parts:
        raise ValueError(f"Invalid relative path {path!r}")
    actual = (ROOT / parts).resolve()
    actual.relative_to(ROOT)
    if not actual.is_file():
        raise ValueError(f"Missing file {path}")
    return actual


def check_index():
    index = json.loads((ROOT / "catalog" / "cases.json").read_text(encoding="utf-8"))
    if index["schema_version"] != 1:
        raise ValueError("Unsupported index version")
    collections = index["collections"]
    if not collections or not index["cases"]:
        raise ValueError("Empty index")
    seen = set()
    used = set()
    for key, collection in collections.items():
        resolve_entry(collection["guide"])
        if not collection["source"].strip():
            raise ValueError(f"Missing provenance for {key}")
    for case in index["cases"]:
        if not FIELDS <= case.keys() or not all(case[x] for x in FIELDS):
            raise ValueError(f"Incomplete case {case}")
        key = case["id"]
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", key) or key in seen:
            raise ValueError(f"Invalid or duplicate id {key}")
        seen.add(key)
        used.add(case["collection"])
        if case["collection"] not in collections or case["delivery"] not in MODES:
            raise ValueError(f"Invalid collection or delivery for {key}")
        if not isinstance(case["studies"], list) or not set(case["studies"]) <= STUDIES:
            raise ValueError(f"Invalid study for {key}")
        entry = resolve_entry(case["entry"])
        guide = resolve_entry(collections[case["collection"]]["guide"])
        entry.relative_to(guide.parent)
    if used != set(collections):
        raise ValueError("Orphan collection")
    return index


def checksum(relative):
    h = hashlib.sha256()
    with resolve_entry(relative).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tracked_paths():
    data = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    return sorted(p for p in data.decode("utf-8").split("\0") if p and p != "catalog/sha256.json")


def refresh_inventory():
    paths = tracked_paths()
    if not paths:
        raise ValueError("No indexed files to hash")
    entries = {path: checksum(path) for path in paths}
    with LOCK.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(entries, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def verify_files(index):
    saved = json.loads(LOCK.read_text(encoding="utf-8"))
    if not saved:
        raise ValueError("Empty SHA-256 inventory")
    required = {"catalog/cases.json", "catalog/schema.json"}
    required.update(case["entry"] for case in index["cases"])
    required.update(group["guide"] for group in index["collections"].values())
    if (ROOT / ".git").exists():
        required.update(tracked_paths())
    if not required <= saved.keys():
        raise ValueError(f"Missing inventory entries: {sorted(required - saved.keys())}")
    for path, digest in saved.items():
        if checksum(path) != digest:
            raise ValueError(f"SHA-256 mismatch for {path}")
    return len(saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="print matching case IDs, titles and entry points")
    parser.add_argument("--refresh", action="store_true", help="refresh checksums of Git-indexed paths after staging intended files")
    parser.add_argument("--collection", help="filter the list by collection ID")
    parser.add_argument("--study", choices=sorted(STUDIES), help="filter the list by analysis type")
    args = parser.parse_args()
    index = check_index()
    if args.refresh:
        refresh_inventory()
    total = verify_files(index)
    if args.list or args.collection or args.study:
        if args.collection and args.collection not in index["collections"]:
            parser.error(f"Unknown collection: {args.collection}")
        for case in index["cases"]:
            if args.collection and case["collection"] != args.collection:
                continue
            if args.study and args.study not in case["studies"]:
                continue
            print(f"{case['id']}\t{case['title']}\t{case['entry']}")
    print(f"OK: {len(index['cases'])} case records, {len(index['collections'])} collections, {total} SHA-256 checks.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Validation failed: {error}")
