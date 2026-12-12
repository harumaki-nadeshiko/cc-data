#!/usr/bin/env python3
"""Independent final-state, receipt, SQL-count, read-value and XA oracle."""
import json
from pathlib import Path


def journal(path):
    records = {}
    raw = path.read_bytes()
    assert not raw or raw.endswith(b"\n"), (path, "torn tail")
    for line in raw.decode().splitlines():
        op, tx, mask, digest = line.split()
        body = f"{op} {tx} {mask}"
        h = 14695981039346656037
        for byte in body.encode():
            h = ((h ^ byte) * 1099511628211) & ((1 << 64) - 1)
        assert h == int(digest), (path, "checksum")
        tx, mask = int(tx), int(mask)
        if op == "B":
            assert tx not in records and mask
            records[tx] = dict(mask=mask, decision=None, done=False)
        else:
            r = records[tx]
            assert r["mask"] == mask and not r["done"]
            if op in ("C", "A"):
                assert r["decision"] is None
                r["decision"] = op
            else:
                assert op == "F" and r["decision"]
                r["done"] = True
    return records


def verify(directory, nodes, epoch, count, sql):
    directory = Path(directory)
    expected = [{i: [1000, 0] for i in range(nodes * 2 * 4)} for _ in range(nodes)]
    receipts = [dict() for _ in range(nodes)]
    tombstones = [set() for _ in range(nodes)]
    reads = writes = commits = aborts = 0
    intervals = []
    ledger = {}
    for n in range(nodes):
        for lane in range(2):
            records = journal(directory / f"decision{n}-{lane}.log")
            ledger[n, lane] = records
            assert all(r["done"] for r in records.values()), (n, lane, "unresolved decision")
            normal = {(n * 2 + lane) * 1000000 + i for i in range(1, count + 1)}
            assert normal <= set(records), (n, lane, "missing offered transaction")
            fixtures = {900000000: "A", 900000001: "C", 900000002: "C", 900000003: "A"} if n == lane == 0 else {}
            assert set(records) == normal | set(fixtures), (n, lane, "unexpected logical transactions")
            for i in range(1, count + 1):
                assert records[(n * 2 + lane) * 1000000 + i]["decision"] == ("A" if i % 5 == 0 else "C")
            for tx, decision in fixtures.items():
                assert records[tx]["decision"] == decision
            local_state = [[1000] * (4 if nodes == 1 else 2) for _ in range(nodes)]
            ended = set()
            for line in (directory / f"transactions{n}-{lane}.tsv").read_text().splitlines():
                fields = line.split("\t")
                tx = int(fields[1])
                if fields[0] == "READ":
                    target = int(fields[2])
                    assert list(map(int, fields[3:])) == local_state[target], (n, lane, tx, "read mismatch", fields, local_state[target])
                    # READ entries are one per prepared branch; journal is the independent outcome.
                    if records[tx]["decision"] == "C":
                        local_state[target] = [v + (1 if i % 2 == 0 else -1)
                                               for i, v in enumerate(local_state[target])]
                else:
                    assert fields[0] == "END" and tx not in ended
                    ended.add(tx)
                    assert fields[2] == records[tx]["decision"] and int(fields[3]) == 8
                    scheduled, started, finished = map(int, fields[4:])
                    assert scheduled <= started <= finished
                    intervals.append((n, lane, started, finished))
            assert ended == normal, (n, lane, "completion mismatch")
            for tx, r in records.items():
                assert r["mask"] == (1 << n) | (1 << ((n + 1) % nodes))
                if r["decision"] == "C":
                    commits += 1
                    for target in range(nodes):
                        if r["mask"] & (1 << target):
                            pairs = 4 if nodes == 1 else 2
                            receipts[target][f"p5_{epoch}_{n}_{lane}_{tx}"] = pairs * 2
                            for i in range(pairs):
                                row = expected[target][(n * 2 + lane) * 4 + i]
                                row[0] += 1 if i % 2 == 0 else -1
                                row[1] += 1
                else:
                    aborts += 1
                    for target in range(nodes):
                        if r["mask"] & (1 << target):
                            tombstones[target].add(f"p5_{epoch}_{n}_{lane}_{tx}")
    per_node = []
    for n in range(nodes):
        actual = {int(row[0]): list(map(int, row[1:]))
                  for row in sql(n, "SELECT id,balance,version FROM p5.accounts ORDER BY id")}
        assert actual == expected[n], (n, "account oracle mismatch", actual, expected[n])
        assert sum(v[0] for v in actual.values()) == 1000 * len(actual), (n, "balance conservation")
        actual_receipts = {r[0]: int(r[1]) for r in sql(n, "SELECT xid,data_sql FROM p5.receipts")}
        assert actual_receipts == receipts[n], (n, "branch receipt mismatch")
        assert {r[0] for r in sql(n, "SELECT xid FROM p5.aborts")} == tombstones[n], (n, "abort tombstone mismatch")
        assert sql(n, "XA RECOVER") == [], (n, "in-doubt XA remains")
        node_reads = node_writes = duplicates = 0
        sql_intervals = []
        seen = set()
        for lane in range(2):
            for line in (directory / f"agent{n}-{lane}.tsv").read_text().splitlines():
                coord, worker, tx, seq, op, status, data_sql, started, finished = map(int, line.split())
                assert status in (0, 2, 3), (n, "agent error", line)
                if op == 1 and status == 0:
                    assert (coord, worker, tx) not in seen
                    seen.add((coord, worker, tx))
                    assert data_sql == (8 if nodes == 1 else 4)
                    node_reads += data_sql // 2
                    node_writes += data_sql // 2
                    sql_intervals.append((worker, started, finished))
                if status in (2, 3):
                    assert data_sql == 0
                    duplicates += 1
        assert node_reads > 1 and node_writes > 1
        reads += node_reads
        writes += node_writes
        overlap = any(a[0] == b[0] == n and a[1] != b[1] and
                      max(a[2], b[2]) < min(a[3], b[3]) for a in intervals for b in intervals)
        assert overlap, (n, "no overlapping read/write transaction lanes")
        sql_overlap = any(a[0] != b[0] and max(a[1], b[1]) < min(a[2], b[2])
                          for a in sql_intervals for b in sql_intervals)
        assert sql_overlap, (n, "no overlapping SQL execution fragments")
        per_node.append(dict(node=n, reads=node_reads, writes=node_writes,
                             duplicate_prepares=duplicates, concurrent_lanes=overlap,
                             concurrent_sql_fragments=sql_overlap,
                             receipts=len(actual_receipts), xa_remaining=0))
    # Every started logical transaction, including rollback and recovery fixtures, executes 8 data SQL.
    assert reads == writes == 4 * (commits + aborts)
    result = dict(passed=True, commits=commits, aborts=aborts, reads=reads, writes=writes,
                  data_sql=reads + writes, per_node=per_node,
                  oracle="exact per-row balance/version + atomic receipts + returned reads + XA closure")
    (directory / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
