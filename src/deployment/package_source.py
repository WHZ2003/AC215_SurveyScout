"""Package current Git-visible files plus data, with hashes, excluding local credentials."""

import hashlib
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
output = root / ".local" / "migration"
output.mkdir(parents=True, exist_ok=True)
# Fixed Git subcommand with an executable resolved from the operator's PATH, never remote input.
names = (
    subprocess.check_output(  # noqa: S603
        [shutil.which("git"), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
    )
    .decode()
    .split("\0")
)
files = {root / name for name in names if name}
files.update(path for path in (root / "data").rglob("*") if path.is_file())
manifest = {}
with tarfile.open(output / "surveyscout-source-data.tgz", "w:gz") as archive:
    for path in sorted(files):
        relative = path.relative_to(root)
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"Path outside repository: {relative}")
        if path.name == ".env" or ".local" in relative.parts or "service-account" in path.name:
            raise ValueError(f"Credential path refused: {relative}")
        manifest[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        archive.add(path, arcname=relative.as_posix(), recursive=False)
(output / "source-data-sha256.json").write_text(
    json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
)
print(
    json.dumps({"files": len(manifest), "data_files": sum(k.startswith("data/") for k in manifest)})
)
