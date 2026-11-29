"""Verify the local OpenDSS model collection against the upstream Git blobs."""
from hashlib import sha1
import json
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    files = {item["path"]: item for item in manifest["files"]}
    for case in manifest["cases"]:
        if case["entrypoint"] not in files:
            raise SystemExit(f"Unlisted master file for {case['id']}")
    for item in files.values():
        data = (root / item["path"]).read_bytes()
        header = f"blob {len(data)}\0".encode("ascii")
        digest = sha1(header + data).hexdigest()
        if digest != item["git_blob_sha1"]:
            raise SystemExit(f"Upstream Git blob mismatch: {item['path']}")
    print(f"Verified {len(files)} original upstream blobs for {len(manifest['cases'])} feeders.")


if __name__ == "__main__":
    main()
