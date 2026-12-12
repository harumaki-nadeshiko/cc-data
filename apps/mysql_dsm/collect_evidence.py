#!/usr/bin/env python3
"""Archive small evidence and source hashes, keeping multi-GB datadirs in build/."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

assert Path("/.dockerenv").exists(), "Docker-only"
root = Path(__file__).resolve().parents[2]
dest = root / "apps/mysql_dsm/evidence/20261108"
dest.mkdir(parents=True, exist_ok=True)
manifest = dict(runs={}, commands=[])
for name in ("1n-final", "2n-final", "8n-final"):
    source = root / "build/mysql_dsm" / name
    target = dest / name
    target.mkdir(exist_ok=True)
    result = json.loads((source / "result.json").read_text())
    assert result["passed"]
    for path in source.iterdir():
        if path.is_file() and path.suffix in (".json", ".tsv", ".log"):
            shutil.copy2(path, target / path.name)
    for path in source.glob("n*/*.err"):
        shutil.copy2(path, target / (path.parent.name + "-" + path.name))
    manifest["runs"][name] = dict(original=str(source), passed=result["passed"],
                                  binary_sha256=result["binary_sha256"],
                                  mysqld_sha256=result["mysqld_sha256"])
for name, command in (
    ("journal-test.log", [str(root / "build/mysql_dsm/journal_test")]),
    ("negative-verifier.log", ["python3", "apps/mysql_dsm/test_verifier.py", "build/mysql_dsm/2n-final"]),
    ("dependencies.log", ["dpkg-query", "-W", "qemu-user-static", "libmariadb-dev", "libmariadb3", "g++"]),
):
    run = subprocess.run(command, cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (dest / name).write_text(run.stdout)
    manifest["commands"].append(dict(command=command, returncode=run.returncode, log=name))
    assert run.returncode == 0
manifest["source_sha256"] = {
    str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted((root / "apps/mysql_dsm").iterdir()) if p.is_file()
}
manifest["evidence_sha256"] = {
    str(p.relative_to(dest)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted(dest.rglob("*")) if p.is_file() and p.name != "manifest.json"
}
(dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
print("Evidence:", dest)
