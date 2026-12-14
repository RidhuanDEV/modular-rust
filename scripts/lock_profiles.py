"""Derive offline Cargo subsets from the existing lock in a fresh scratch directory."""
import hashlib
import itertools
import json
from pathlib import Path
import subprocess
import sys

source = Path(__file__).resolve().parents[1]
scratch = Path(sys.argv[1]).resolve(strict=True)
spec = json.loads((source / "template-features.json").read_text())["features"]
manifest = (source / "Cargo.toml").read_text()
lock = (source / "Cargo.lock").read_text()
marker = "[[package]]"
blocks = lock.split(marker)
original_count = len(blocks)
owners = {dep: key for key, feature in spec.items() for dep in feature.get("dependencies", [])}
keys = sorted(set(owners.values()))
profiles = {}


def project(features, storage):
    lines = []
    for line in manifest.splitlines():
        name = line.partition(" = ")[0]
        if name in owners and owners[name] not in features:
            continue
        if name == "axum" and "uploads" not in features:
            line = line.replace(', "multipart"', '')
        if name == "object_store" and storage == "local":
            line = line.replace('"aws", "fs"', '"fs"')
        if name == "reqwest" and storage != "s3":
            continue
        if name == "rustls" and not (features & {"otel", "redis", "email-worker", "uploads"}):
            continue
        if line.startswith("[profile.") and "auth" not in features:
            break
        lines.append(line)
    return "\n".join(lines).rstrip() + "\n"


for flags in itertools.product([False, True], repeat=len(keys)):
    selected = {k for k, enabled in zip(keys, flags) if enabled}
    if any(not selected.issuperset(spec[k]["requires"]) for k in selected):
        continue
    for storage in (["local", "s3"] if "uploads" in selected else ["local"]):
        key = ",".join(sorted(selected)) + ":" + storage
        folder = scratch / str(len(profiles))
        folder.mkdir()
        (folder / "src").mkdir()
        (folder / "src/main.rs").write_text("fn main() {}\n")
        cargo = project(selected, storage)
        (folder / "Cargo.toml").write_text(cargo)
        (folder / "Cargo.lock").write_text(lock)
        subprocess.run(["cargo", "metadata", "--format-version", "1", "--offline"], cwd=folder,
                       timeout=30, check=True, stdout=subprocess.DEVNULL)
        subset = (folder / "Cargo.lock").read_text().split(marker)
        indexes = []
        for block in subset:
            if block not in blocks:
                blocks.append(block)
            indexes.append(blocks.index(block))
        profiles[key] = {"manifest": cargo, "blocks": indexes}
print(json.dumps({"sha256": hashlib.sha256((manifest + lock).encode()).hexdigest(),
                  "keys": keys, "extra": blocks[original_count:], "profiles": profiles}, separators=(",", ":")))
