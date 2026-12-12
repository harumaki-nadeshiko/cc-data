#!/usr/bin/env python3
"""Mutation tests against recorded real-MySQL results, not a mock success path."""
import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
from verify import verify

assert Path("/.dockerenv").exists(), "Docker-only"
source = Path(sys.argv[1])
result = json.loads((source / "result.json").read_text())
queries = {}
for item in json.loads((source / "commands.json").read_text()):
    cmd = item["command"]
    if len(cmd) > 5 and cmd[1] == "sql" and "stdout" in item:
        queries[int(cmd[5]), item["input"]] = [line.split("\t") for line in item["stdout"].splitlines()]
with tempfile.TemporaryDirectory(prefix="p5-oracle-") as tmp:
    tmp = Path(tmp)
    for path in source.glob("*.tsv"):
        shutil.copy2(path, tmp / path.name)
    for path in source.glob("decision*.log"):
        shutil.copy2(path, tmp / path.name)
    def check(q):
        return verify(tmp, result["nodes"], result["epoch"], result["parameters"]["transactions_per_lane"],
                      lambda n, s: q[n, s])
    assert check(queries)["passed"]
    for label, query, change in (
        ("wrong balance", "SELECT id,balance,version FROM p5.accounts ORDER BY id", lambda r: r[0].__setitem__(1, "99999")),
        ("missing receipt", "SELECT xid,data_sql FROM p5.receipts", lambda r: r.pop()),
        ("in-doubt XA", "XA RECOVER", lambda r: r.append(["1", "6", "0", "orphan"])),
        ("missing tombstone", "SELECT xid FROM p5.aborts", lambda r: r.pop()),
    ):
        mutated = copy.deepcopy(queries)
        change(mutated[0, query])
        try:
            check(mutated)
        except AssertionError:
            print("PASS negative oracle:", label)
        else:
            raise AssertionError("false PASS: " + label)
    path = tmp / "transactions0-0.tsv"
    text = path.read_text()
    first, rest = text.split("\n", 1)
    fields = first.split("\t")
    assert fields[0] == "READ"
    fields[3] = "99999"
    path.write_text("\t".join(fields) + "\n" + rest)
    try:
        check(queries)
    except AssertionError:
        print("PASS negative oracle: wrong returned SQL read")
    else:
        raise AssertionError("false PASS: read mutation")
