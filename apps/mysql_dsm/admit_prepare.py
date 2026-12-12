#!/usr/bin/env python3
"""Re-audit a terminal prepare without rewriting an original launcher failure.

Admission means guest/device/transaction evidence permits a restart experiment.
It does NOT convert a SIGKILLed host gem5 into a clean host exit.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
from verify import journal

assert Path('/.dockerenv').exists(), 'Docker-only'

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()

def admit(directory):
    directory = Path(directory).resolve()
    raw = json.loads((directory / 'result.json').read_text())
    audit = json.loads((directory / 'terminal-audit.json').read_text())
    assert audit['result'] == raw and raw['mode'] == 'prepare' and raw['nodes'] == 2
    assert raw['exits']['ubio0'] == raw['exits']['ubio1'] == 0
    assert raw['exits']['gem50'] == 0 and raw['exits']['gem51'] == -9
    hashes = {}
    for name in ('result.json', 'terminal-audit.json', 'run_chi.py'):
        hashes[name] = sha(directory / name)
    normal_commits = normal_aborts = data_sql = 0
    nodes = {}
    for n in range(2):
        node = audit['nodes'][str(n)]
        assert node['gzip_complete'] and not node['panic']
        assert node['server_ready'] and node['server_shutdown']
        terminals = '\n'.join(x['text'] for x in node['terminals'])
        assert re.search(r'P5-CHI EXIT exiting with last active thread context code 0 tick \d+', terminals)
        assert 'P5-CHI DRAIN pending=0' in terminals and 'P5-CHI OBSERVATION' in terminals
        assert 'sending TERMINATE to ubio' in '\n'.join(node['log_tail'])
        for group, fields in (
            (node['gem5_states']['ORDER-STATE'], ('ordinary_pending', 'order_children', 'pending_fences',
               'pending_clear', 'pending_publication', 'pending_release', 'pending_order_ack', 'store_queue_depth')),
            (node['gem5_states']['NODE-STATE'], ('pending',)),
            (node['ubio_states']['UBCC-STATE'], ('outstanding', 'tombstones', 'resident_waiters',
               'pending_requesters', 'atomic_active', 'atomic_waiters', 'atomic_replay_inflight',
               'atomic_revokes_pending', 'atomic_tokens', 'atomic_turns', 'pending_release', 'cpu_pending_atomics')),
            (node['ubio_states']['HOME-ORDER-STATE'], ('ordinary_pending', 'clear_pending', 'permission_pending',
               'publication_pending', 'atomic_result_ack_pending', 'fence_pending', 'fence_response_pending'))):
            for field in fields:
                assert re.search(r'\b' + field + r'=0\b', group), (n, field, group)
        p5 = (directory / f'node{n}/p5.log').read_text()
        assert f'DRIVER node={n} offered=10 rejected=0' in p5
        assert f'P5-CHI COMPLETE node={n}' in p5
        queues = [list(row) for row in re.findall(r'P5-CHI QUEUE node=\d+ lane=(\d+) head=(\d+) tail=(\d+)', p5)]
        assert len(queues) == 4 and all(h == t for _, h, t in queues)
        local = directory / f'run{n}'
        for lane in range(2):
            records = journal(local / f'decision{n}-{lane}.log')
            expected = {(n * 2 + lane) * 1000000 + i for i in range(1, 6)}
            assert set(records) == expected | ({900000000} if n == lane == 0 else set())
            for tx in expected:
                record = records[tx]
                abort = tx % 1000000 == 5
                assert record['done'] and record['mask'] == 3
                assert record['decision'] == ('A' if abort else 'C')
                normal_aborts += abort
                normal_commits += not abort
            if n == lane == 0:
                assert records[900000000] == dict(mask=3, decision=None, done=False)
            endings = []
            for line in (local / f'transactions{n}-{lane}.tsv').read_text().splitlines():
                fields = line.split('\t')
                if fields[0] == 'END':
                    endings.append(int(fields[1]))
                    assert int(fields[3]) == 8
            assert set(endings) == expected and len(endings) == 5
        prepared = (local / f'n{n}/xa-before-restart.tsv').read_text().splitlines()
        assert len(prepared) == 1 and prepared[0].split('\t')[3] == 'p5_51001_0_0_900000000'
        fragments = []
        for lane in range(2):
            for line in (local / f'agent{n}-{lane}.tsv').read_text().splitlines():
                coord, worker, tx, seq, op, status, statements, start, end = map(int, line.split())
                assert status in (0, 2)
                if op == 1 and status == 0:
                    assert statements == 4
                    data_sql += statements
                    fragments.append((coord, worker, tx))
        assert len(fragments) == len(set(fragments)) == 21
        nodes[str(n)] = dict(prepared_xid=prepared[0], queues=queues,
                            device=node['device'], fsync=node['fsync'])
        for path in local.rglob('*'):
            if path.is_file() and path.suffix in ('.tsv', '.log', '.err') and 'data' not in path.relative_to(local).parts:
                hashes[str(path.relative_to(directory))] = sha(path)
        # Bind the data that the recovery will actually copy, including redo.
        for path in sorted((local / f'n{n}/data').rglob('*')):
            if path.is_file():
                hashes[str(path.relative_to(directory))] = sha(path)
        hashes[f'gem5{n}.log.gz'] = sha(directory / f'gem5{n}.log.gz')
        hashes[f'node{n}/p5.log'] = sha(directory / f'node{n}/p5.log')
    assert (normal_commits, normal_aborts, data_sql) == (16, 4, 168)
    return dict(stage_passed=True, recovery_admissible=True, nodes=2, mode='prepare',
                raw_launcher_passed=False, clean_host_exit=False,
                scope='guest prepare/device shutdown/protocol closure verified; host node1 exit killed by launcher race',
                cause='run_chi.py broke on any UBIO exit including rc=0 before all host gem5 exits',
                commits=normal_commits, aborts=normal_aborts, in_doubt=1,
                data_sql=data_sql, per_node=nodes, evidence_sha256=hashes)

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('directory', type=Path)
    args = p.parse_args()
    result = admit(args.directory)
    (args.directory / 'prepare-admission.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'evidence_sha256'}, indent=2))
