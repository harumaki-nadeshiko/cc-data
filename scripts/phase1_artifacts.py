#!/usr/bin/env python3
"""Frozen Phase1 build identities. No compilation or implicit artifact repair."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 'phase1-epoch-v1'
SOURCE_DIRS = ('protocol', 'modules', 'framework', 'include', 'scripts', 'config', 'configs',
               'tests/e2e', 'tools', 'gem5/src', 'gem5/configs', 'gem5/site_scons',
               'gem5/build_opts', 'gem5/ext', 'thirdparty/zeromq/include')
SOURCE_SUFFIXES = frozenset(('.py', '.sh', '.cc', '.hh', '.h', '.c', '.cpp', '.hpp',
                             '.isa', '.sm', '.slicc', '.json', '.cat', '.litmus',
                             '.yaml', '.yml', '.toml', '.in', '.s', '.S', '.txt'))
REQUIRED_GATES = ('protocol_mirror', 'native', 'gem5', 'workloads',
                  'reference_se_contract', 'reference_atomic_rmw',
                  'reference_atomic_liveness', 'reference_coherence_message_abi',
                  'reference_ha_controller', 'reference_capacity_waiter_liveness',
                  'reference_outer_order', 'test_atomic_verify',
                  'test_protocol_watchdog', 'test_se_primitives_verify',
                  'test_se_atomic_matrix', 'test_memory_order_verify',
                  'test_phase1_wrapup_matrix', 'test_phase1_scope_reference', 'model')


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    temp.replace(path)


def repo_path(path, root=ROOT):
    """All persistent inputs/outputs must be local to this checkout."""
    path = Path(path).resolve()
    if path != root and root not in path.parents:
        raise ValueError('path must be inside repository: ' + str(path))
    return path


def source_paths(root=ROOT):
    paths = set()
    for dirname in SOURCE_DIRS:
        base = root / dirname
        if not base.is_dir():
            continue
        for path in base.rglob('*'):
            relative = path.relative_to(root)
            if set(relative.parts) & {'.git', '__pycache__', 'logs', 'build', 'shared_ipc',
                                      'node_modules', '.pytest_cache'}:
                continue
            if path.name == 'model-verification.json':
                continue  # generated model receipt, hashed in model/artifact identity
            if path.is_file() and (path.suffix in SOURCE_SUFFIXES or
                                   path.name in ('SConstruct', 'SConscript', 'Makefile')):
                paths.add(relative.as_posix())
    for name in ('gem5/SConstruct', 'gem5/SConsopts', '.gitmodules'):
        if (root / name).is_file():
            paths.add(name)
    return sorted(paths)


def source_snapshot(root=ROOT):
    files = {name: sha256(root / name) for name in source_paths(root)}
    return dict(files=files, sha256=digest_json(files))


def model_snapshot(root=ROOT):
    base = root / 'tests/e2e/litmus'
    files = {path.relative_to(root).as_posix(): sha256(path)
             for path in sorted(base.rglob('*')) if path.is_file() and
             '__pycache__' not in path.parts and path.suffix != '.pyc'}
    evidence = root / 'build/m1/litmus'
    files.update({path.relative_to(root).as_posix(): sha256(path)
                  for path in sorted(evidence.rglob('*')) if path.is_file()})
    if not files:
        raise ValueError('missing pinned litmus/model inputs')
    return dict(files=files, sha256=digest_json(files))


def artifact_paths(root=ROOT):
    paths = [root / 'build/ARM/gem5.opt']
    paths += [root / 'build/bin' / name for name in ('ubio', 'networksim', 'barrier_manager')]
    for dirname in ('build/m1/bin', 'build/m1/workloads', 'build/m1/litmus'):
        paths += [path for path in sorted((root / dirname).rglob('*')) if path.is_file()]
    receipt = root / 'build/m1/model-receipt.json'
    if receipt.is_file():
        paths.append(receipt)
    for dirname in ('build/framework/lib', 'thirdparty/zeromq/lib'):
        paths += [path for path in sorted((root / dirname).glob('*')) if path.is_file()]
    return paths


def seal_epoch(gates, started, finished, metadata=None, root=ROOT, initial_source=None):
    """Seal failed epochs too; consumers require every gate to be PASS."""
    source = source_snapshot(root)
    if initial_source and source['sha256'] != initial_source['sha256']:
        gates['source_unchanged'] = dict(status='FAIL', reason='sources changed during build epoch')
    else:
        gates['source_unchanged'] = dict(status='PASS')
    try:
        model = model_snapshot(root)
    except ValueError as error:
        model = dict(files={}, sha256=digest_json({}), error=str(error))
        gates['model'] = dict(status='FAIL', reason=str(error))
    binaries = {path.relative_to(root).as_posix(): sha256(path)
                for path in artifact_paths(root) if path.is_file()}
    identity = dict(source_sha256=source['sha256'], binary_sha256=digest_json(binaries),
                    model_sha256=model['sha256'])
    passed = all(gates.get(name, {}).get('status') == 'PASS'
                 for name in REQUIRED_GATES + ('source_unchanged',))
    epoch = dict(schema=SCHEMA, started=started, finished=finished,
                 status='PASS' if passed else 'FAIL', gates=gates, source=source,
                 model=model, artifacts=binaries, identity=identity,
                 metadata=metadata or {})
    epoch['epoch_sha256'] = digest_json(identity)
    build = root / 'build/m1'
    build.mkdir(parents=True, exist_ok=True)
    checksums = ''.join(f'{digest}  {name}\n' for name, digest in sorted(binaries.items()))
    (build / 'SHA256SUMS').write_text(checksums)
    write_json(build / 'epoch.json', epoch)
    return epoch


def load_epoch(path, root=ROOT, require_pass=True):
    path = repo_path(path, root)
    epoch = json.loads(path.read_text())
    if epoch.get('schema') != SCHEMA:
        raise ValueError('unrecognized Phase1 epoch schema')
    identity = dict(source_sha256=epoch['source']['sha256'],
                    binary_sha256=digest_json(epoch['artifacts']),
                    model_sha256=epoch['model']['sha256'])
    if epoch.get('identity') != identity or epoch.get('epoch_sha256') != digest_json(identity):
        raise ValueError('inconsistent frozen epoch identity')
    if digest_json(epoch['source']['files']) != identity['source_sha256']:
        raise ValueError('inconsistent frozen source manifest')
    if digest_json(epoch['model']['files']) != identity['model_sha256']:
        raise ValueError('inconsistent frozen model manifest')
    if require_pass and (epoch.get('status') != 'PASS' or any(
            epoch.get('gates', {}).get(name, {}).get('status') != 'PASS'
            for name in REQUIRED_GATES + ('source_unchanged',))):
        raise ValueError('build/reference/checker/model gates did not all pass')
    verify_epoch(epoch, root)
    return epoch


def verify_epoch(epoch, root=ROOT):
    if source_snapshot(root)['sha256'] != epoch['identity']['source_sha256']:
        raise ValueError('source hash differs from frozen build (new build epoch required)')
    try:
        current_model = model_snapshot(root)['sha256']
    except ValueError:
        current_model = digest_json({})
    if current_model != epoch['identity']['model_sha256']:
        raise ValueError('pinned model hash differs from frozen build')
    for name, expected in epoch['artifacts'].items():
        path = repo_path(root / name, root)
        if not path.is_file() or sha256(path) != expected:
            raise ValueError('build artifact differs from frozen epoch: ' + name)


class FrozenArtifacts:
    """Initial hashes are verified once; a changed stat is always rehashed.

    Read-only artifact mounts are recommended. Full source/model/artifact hashes
    are checked again at campaign exit, including previously carried PASS runs.
    """
    def __init__(self, epoch, root=ROOT):
        self.root = root
        self.expected = epoch['artifacts']
        self.stats = {name: self.signature(root / name) for name in self.expected}

    @staticmethod
    def signature(path):
        st = path.stat()
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    def check(self, workload):
        names = ['build/ARM/gem5.opt', 'build/bin/ubio', 'build/bin/networksim',
                 'build/bin/barrier_manager', workload]
        if 'build/m1/model-receipt.json' in self.expected:
            names.append('build/m1/model-receipt.json')
        for name in names:
            if name not in self.expected:
                raise ValueError('artifact absent from frozen manifest: ' + name)
            path = self.root / name
            if self.signature(path) != self.stats[name] and sha256(path) != self.expected[name]:
                raise ValueError('frozen artifact changed: ' + name)


def git_revision(root=ROOT):
    result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.stdout.strip() if result.returncode == 0 else None
