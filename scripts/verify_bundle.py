"""Verify the extracted team snapshot with Python 3.12, before local edits."""
from hashlib import sha256
from pathlib import Path
import json

def version(files):
    return sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]

def verify(root):
    manifest = json.loads((root / "MANIFEST.json").read_text("utf8"))
    files = manifest["files"]
    if version(files) != manifest["version"]:
        raise SystemExit("Invalid manifest")
    for name, digest in files.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f"Missing or modified: {name}")
    print("GRiGO OK", manifest["version"], len(files), "files")

if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1])
