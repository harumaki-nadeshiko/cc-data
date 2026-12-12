#!/usr/bin/env python3
"""Official pinned herd7 orchestration/evidence, NOT a Python Arm memory model.

Every command is Docker-only. ``gate`` executes the real pinned herd binary;
``verify-receipt`` only hashes frozen artifacts and never needs git or opam.
The checker owns tests/e2e/litmus metadata, programs and scope reference.
"""

import argparse
import datetime
import hashlib
import itertools
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request


VERSION = '7.58'
COMMIT = '1ca343e16a2038e406d1ac674e7e3a1b722b36c7'
REPOSITORY = 'https://github.com/herd/herdtools7.git'
# Official Git database metadata for COMMIT; all tree objects are recomputed.
SOURCE_TREE = '271f7849890bbcc80d7f1b2106caa94cc18624ac'
API = 'https://api.github.com/repos/herd/herdtools7/git/'
# Published by opam's herdtools7.7.58 package for the official 7.58 archive.
ARCHIVE_SHA512 = ('a8acfafe1b95867f50cfac41ec5f5d46f10a14babe3c6a34fcb412b89cbeb163de539'
                  'f19a7f35690cf4ba1420480b0aaa17a7f4429f8482a810b1405bc224f94')
ARCHIVE_URLS = ('https://codeload.github.com/herd/herdtools7/tar.gz/refs/tags/7.58',
                'https://github.com/herd/herdtools7/archive/refs/tags/7.58.tar.gz')
# The pinned .gitattributes exports exactly these omissions; not arbitrary gaps.
EXPORT_IGNORED = ('doc', 'herd-www', 'catalogue')
ATTRIBUTES_BLOB = '9b18f34887d5fc34dc8e0bc20e4a8db8708cf69f'
MODEL_PATH = 'herd/libdir/aarch64.cat'
MODEL_BLOB = 'b33c20a161cff5ce487df3b9192d006b75bdf909'
VARIANTS = ('relaxed', 'ar', 'dmb-ish', 'dmb-osh', 'dmb-sy',
            'dsb-ish', 'dsb-osh', 'dsb-sy')
REGISTERS = {256: ('1:X0', '1:X1'), 257: ('0:X0', '1:X0'),
             258: ('0:X0', '1:X0'), 259: ('2:X0', '2:X1', '3:X0', '3:X1')}
PACKAGE_PINS = {'ocaml-base-compiler': '4.14.2', 'dune': '3.15.3',
                'menhir': '20231231', 'zarith': '1.13',
                'menhirLib': '20231231', 'menhirSdk': '20231231',
                'menhirCST': '20231231', 'ocamlfind': '1.9.6',
                'conf-which': '1', 'conf-gmp': '5'}
RECEIPT = 'model-verification.json'
ROOT = Path(__file__).resolve().parent.parent


class GateError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise GateError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def blob(data):
    return git_object('blob', data)


def git_object(kind, data):
    return hashlib.sha1(kind.encode('ascii') + b' ' + str(len(data)).encode('ascii') + b'\0' + data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


def timestamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def command(argv, cwd=None, timeout=120):
    require(Path('/.dockerenv').is_file(), 'external build/tool commands require Docker')
    result = subprocess.run([str(x) for x in argv], cwd=cwd, check=False,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout)
    require(result.returncode == 0, 'command failed: {}\n{}'.format(
        ' '.join(str(x) for x in argv), result.stderr.decode('utf-8', errors='replace')))
    return result.stdout.decode('utf-8').strip()


def git(source, *args):
    return command(['git', '-C', source] + list(args))


def checked_tree(rows):
    """Reconstruct Git's Merkle trees from API/ls-tree entries, fail on any gap."""
    entries = {}
    children = {'': []}
    for row in rows:
        name = row['path']
        path = PurePosixPath(name)
        require(name and not path.is_absolute() and name == path.as_posix() and
                all(part not in ('', '.', '..', '.git') for part in path.parts),
                'unsafe source tree path: ' + name)
        require(name not in entries, 'duplicate source tree entry: ' + name)
        mode, kind, digest = row['mode'], row['type'], row['sha']
        require((mode, kind) in (('040000', 'tree'), ('100644', 'blob'),
                                ('100755', 'blob'), ('120000', 'blob')),
                'unsupported source entry mode/type: ' + name)
        require(re.fullmatch('[0-9a-f]{40}', digest), 'invalid source Git object hash')
        entries[name] = {'path': name, 'mode': mode, 'type': kind, 'sha': digest}
        children.setdefault(path.parent.as_posix() if path.parent.as_posix() != '.' else '', []).append(name)
        if kind == 'tree':
            children.setdefault(name, [])
    for directory in sorted(children, key=lambda name: name.count('/') + bool(name), reverse=True):
        if directory:
            require(directory in entries and entries[directory]['type'] == 'tree',
                    'tree manifest is missing a parent: ' + directory)
        ordered = sorted(children[directory], key=lambda name:
                         PurePosixPath(name).name.encode('utf-8') +
                         (b'/' if entries[name]['type'] == 'tree' else b''))
        raw = b''.join(entries[name]['mode'].lstrip('0').encode('ascii') + b' ' +
                       PurePosixPath(name).name.encode('utf-8') + b'\0' +
                       bytes.fromhex(entries[name]['sha']) for name in ordered)
        expected = entries[directory]['sha'] if directory else SOURCE_TREE
        require(git_object('tree', raw) == expected, 'source Git tree hash mismatch: ' + (directory or '/'))
    require(entries.get('.gitattributes', {}).get('sha') == ATTRIBUTES_BLOB,
            'pinned archive export policy mismatch')
    require(entries.get(MODEL_PATH, {}).get('sha') == MODEL_BLOB, 'pinned model Git blob mismatch')
    return entries


def ignored_export(name):
    # Unanchored .gitignore/.gitattributes patterns match nested basenames too.
    return (PurePosixPath(name).name in ('.gitattributes', '.gitignore') or
            any(name == prefix or name.startswith(prefix + '/') for prefix in EXPORT_IGNORED))


def checked_proof(proof):
    require(proof.get('schema') == 1 and proof.get('commit') == COMMIT and
            proof.get('tree') == SOURCE_TREE and proof.get('repository') == REPOSITORY,
            'source transport proof pin mismatch')
    entries = checked_tree(proof['entries'])
    blobs = {name for name, row in entries.items() if row['type'] == 'blob'}
    present = proof['present_paths']
    require(len(present) == len(set(present)) and set(present).issubset(blobs),
            'invalid source proof file inventory')
    if proof.get('transport') == 'official-codeload':
        require(proof.get('archive_sha512') == ARCHIVE_SHA512 and
                proof.get('archive_url') in ARCHIVE_URLS and
                all(ignored_export(name) for name in blobs - set(present)),
                'archive checksum or export omissions mismatch')
    else:
        require(proof.get('transport') == 'official-git' and set(present) == blobs,
                'incomplete Git source transport proof')
    for name, target in proof.get('symlinks', {}).items():
        require(name in present and entries[name]['mode'] == '120000' and
                blob(target.encode('utf-8')) == entries[name]['sha'], 'source symlink proof mismatch')
    require(set(proof.get('symlinks', {})) ==
            {name for name in present if entries[name]['mode'] == '120000'}, 'missing symlink proof')
    return entries


def resolve_source_blob(entries, symlinks, name):
    """Resolve a pinned symlink chain without consulting a host filesystem."""
    entry = entries.get(name, {})
    seen = set()
    while entry.get('mode') == '120000':
        require(entry['path'] not in seen, 'source dependency symlink cycle')
        seen.add(entry['path'])
        target = PurePosixPath(entry['path']).parent / symlinks[entry['path']]
        require(not target.is_absolute(), 'absolute source dependency symlink')
        parts = []
        for part in target.parts:
            if part == '..':
                require(parts, 'source dependency symlink escapes source')
                parts.pop()
            elif part != '.':
                parts.append(part)
        entry = entries.get('/'.join(parts), {})
    return entry


def proof_path(source):
    return source.parent / 'source-proof.json'


def source_identity(source):
    """Bind source to a recomputed pinned tree, with or without a .git checkout."""
    source = source.resolve()
    proof = read_json(proof_path(source))
    entries = checked_proof(proof)
    actual = set()
    for directory, dirs, names in os.walk(str(source), followlinks=False):
        base = Path(directory)
        if base == source:
            dirs[:] = [name for name in dirs if name not in ('.git', '_build')]
        for name in list(dirs):
            if (base / name).is_symlink():
                names.append(name)
                dirs.remove(name)
        for name in names:
            relative = (base / name).relative_to(source).as_posix()
            if relative != 'Version.ml':
                actual.add(relative)
    require(actual == set(proof['present_paths']), 'source has missing/extra non-generated files')
    files = {}
    for name in proof['present_paths']:
        mode, expected = entries[name]['mode'], entries[name]['sha']
        path = source / name
        if mode == '120000':
            require(path.is_symlink(), 'pinned symlink replaced: ' + name)
            data = os.readlink(str(path)).encode('utf-8')
            require(source in path.resolve().parents, 'source symlink escapes pinned checkout: ' + name)
            require(os.readlink(str(path)) == proof['symlinks'][name], 'source symlink target changed')
        else:
            require(path.is_file() and not path.is_symlink(), 'pinned regular file replaced: ' + name)
            data = path.read_bytes()
            require(bool(path.stat().st_mode & 0o111) == (mode == '100755'),
                    'pinned source executable mode changed: ' + name)
        require(blob(data) == expected, 'source Git blob mismatch: ' + name)
        # The Git blob binds symlink text; the frozen library dereferences it,
        # so its SHA256 inventory binds the actual pinned target bytes too.
        files[name] = sha(path) if path.is_file() else hashlib.sha256(data).hexdigest()
    require(MODEL_PATH in files, 'pinned source missing AArch64 model')
    require(blob((source / MODEL_PATH).read_bytes()) == MODEL_BLOB, 'AArch64 CAT blob mismatch')
    return files


def fetch_json(url):
    errors = []
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={
                'User-Agent': 'cc-ep-phase1-pinned-herd-bootstrap',
                'Accept': 'application/vnd.github+json'})
            with urllib.request.urlopen(request, timeout=45) as response:
                return json.load(response)
        except (OSError, ValueError) as error:
            errors.append(str(error))
            if attempt < 2:
                time.sleep(2 ** attempt)
    # libcurl/OpenSSL is independent of the failing Git/GnuTLS transport and
    # may also handle a proxy differently from Python's urllib. Still official
    # HTTPS, and every resulting tree hash is checked against SOURCE_TREE.
    try:
        return json.loads(command(['curl', '--fail', '--location', '--retry', '2',
            '--connect-timeout', '15', '--max-time', '60', '--proto', '=https',
            '--proto-redir', '=https', '--header', 'Accept: application/vnd.github+json',
            '--user-agent', 'cc-ep-phase1-pinned-herd-bootstrap', url], timeout=210))
    except (GateError, OSError, ValueError, subprocess.SubprocessError) as error:
        errors.append(str(error))
        raise GateError('official GitHub metadata fetch failed: ' + url + '\n' + '\n'.join(errors)) from error


def fetch_tree():
    # A recursive response is only usable if all reconstructed child tree
    # hashes match. If GitHub truncates it, fetch authenticated subtrees instead.
    commit = fetch_json(API + 'commits/' + COMMIT)
    require(commit.get('sha') == COMMIT and commit.get('tree', {}).get('sha') == SOURCE_TREE,
            'official commit/tree identity changed')
    tree = fetch_json(API + 'trees/' + SOURCE_TREE + '?recursive=1')
    require(tree.get('sha') == SOURCE_TREE, 'official tree response pin mismatch')
    if not tree.get('truncated'):
        checked_tree(tree['tree'])
        return tree['tree']
    rows = []

    def descend(digest, prefix=''):
        data = fetch_json(API + 'trees/' + digest)
        require(data.get('sha') == digest and data.get('truncated') is False,
                'incomplete official subtree response')
        for row in data['tree']:
            full = dict(row, path=prefix + row['path'])
            rows.append(full)
            if row['type'] == 'tree':
                descend(row['sha'], full['path'] + '/')

    descend(SOURCE_TREE)
    checked_tree(rows)
    return rows


def extract_archive(archive, destination, entries):
    """Extract only pinned regular files/symlinks, with no tar path traversal."""
    present, links = set(), {}
    root = None
    with tarfile.open(str(archive), 'r:gz') as stream:
        for member in stream:
            path = PurePosixPath(member.name)
            require(not path.is_absolute() and all(part not in ('.', '..') for part in path.parts),
                    'unsafe archive member path')
            require(path.parts, 'empty archive member path')
            if root is None:
                root = path.parts[0]
            require(path.parts[0] == root, 'multiple roots in official source archive')
            name = PurePosixPath(*path.parts[1:]).as_posix()
            if name == '.':
                require(member.isdir(), 'archive root is not a directory')
                continue
            require(name in entries, 'archive contains a file outside pinned tree: ' + name)
            row = entries[name]
            if member.isdir():
                require(row['type'] == 'tree', 'archive directory/type mismatch')
                continue
            require(row['type'] == 'blob' and name not in present, 'archive duplicate/type mismatch: ' + name)
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if row['mode'] == '120000':
                require(member.issym(), 'archive symlink/type mismatch: ' + name)
                require(not PurePosixPath(member.linkname).is_absolute(), 'absolute source symlink')
                require(destination.resolve() in (target.parent / member.linkname).resolve().parents,
                        'archive symlink escapes source: ' + name)
                data = member.linkname.encode('utf-8')
                links[name] = member.linkname
            else:
                require(member.isfile(), 'archive contains non-regular input: ' + name)
                require(bool(member.mode & 0o111) == (row['mode'] == '100755'), 'archive mode mismatch: ' + name)
                source = stream.extractfile(member)
                require(source is not None, 'archive file has no data: ' + name)
                with source:
                    data = source.read()
                target.write_bytes(data)
                target.chmod(0o755 if row['mode'] == '100755' else 0o644)
            require(blob(data) == row['sha'], 'official archive Git blob mismatch: ' + name)
            present.add(name)
    # Symlinks are created last, so no tar entry can write through one.
    for name, target in links.items():
        (destination / name).symlink_to(target)
    return sorted(present), links


def fetch_source(args):
    require(args.source is not None, '--source is required')
    source = args.source
    if source.exists():
        if not proof_path(source).exists():
            require((source / '.git').is_dir(), 'existing exported source lacks verified transport proof')
            record_git_source(source)
        source_identity(source)
        return
    source.parent.mkdir(parents=True, exist_ok=True)
    failures = []
    # Archive is a different official TRANSPORT of the same pinned source.
    # SHA512 from release opam metadata plus independently reconstructed Git
    # trees/blobs bind every byte; a Git TLS error never relaxes the model pin.
    with tempfile.TemporaryDirectory(prefix='fetch.', dir=str(source.parent)) as temporary:
        staging = Path(temporary)
        for url in ARCHIVE_URLS:
            try:
                archive = staging / 'herdtools7-7.58.tar.gz'
                command(['curl', '--fail', '--location', '--retry', '3', '--retry-connrefused',
                         '--connect-timeout', '15', '--max-time', '180', '--proto', '=https',
                         '--proto-redir', '=https', '--output', archive, url], timeout=780)
                require(hashlib.sha512(archive.read_bytes()).hexdigest() == ARCHIVE_SHA512,
                        'official source archive SHA512 mismatch')
                rows = fetch_tree()
                entries = checked_tree(rows)
                exported = staging / 'exported'
                if exported.exists():
                    shutil.rmtree(exported)
                exported.mkdir()
                present, links = extract_archive(archive, exported, entries)
                proof = {'schema': 1, 'repository': REPOSITORY, 'commit': COMMIT,
                         'tree': SOURCE_TREE, 'transport': 'official-codeload',
                         'archive_url': url, 'archive_sha512': ARCHIVE_SHA512,
                         'entries': rows, 'present_paths': present, 'symlinks': links}
                checked_proof(proof)
                write_json(proof_path(source), proof)
                exported.rename(source)
                source_identity(source)
                print('Official archive verified against release SHA512 and pinned Git tree: ' + SOURCE_TREE)
                return
            except (GateError, OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as error:
                failures.append(str(error))
                print('Official archive transport failed: ' + str(error), file=sys.stderr)
                # An installed-but-invalid source must never trigger a fallback.
                require(not source.exists(), 'archive source verification failed after installation')
        # Bounded last transport attempt. Avoid the former 3x300s Git delay.
        clone = staging / 'git-source'
        try:
            command(['git', '-c', 'http.version=HTTP/1.1', 'clone', '--depth', '1',
                     '--single-branch', '--branch', VERSION, REPOSITORY, clone], timeout=60)
            record_git_source(clone, proof_path(source))
            clone.rename(source)
            source_identity(source)
            return
        except (GateError, OSError, ValueError, subprocess.SubprocessError) as error:
            failures.append(str(error))
    raise GateError('all SAME-PIN official source transports failed:\n' + '\n'.join(failures))


def record_git_source(source, destination=None):
    require(git(source, 'rev-parse', 'HEAD') == COMMIT and
            git(source, 'rev-parse', 'HEAD^{tree}') == SOURCE_TREE, 'official Git source pin mismatch')
    rows = []
    for row in git(source, 'ls-tree', '-r', '-t', COMMIT).splitlines():
        metadata, name = row.split('\t', 1)
        mode, kind, digest = metadata.split()
        rows.append({'path': name, 'mode': mode, 'type': kind, 'sha': digest})
    entries = checked_tree(rows)
    present = sorted(name for name, row in entries.items() if row['type'] == 'blob')
    proof = {'schema': 1, 'repository': REPOSITORY, 'commit': COMMIT, 'tree': SOURCE_TREE,
             'transport': 'official-git', 'entries': rows, 'present_paths': present,
             'symlinks': {name: os.readlink(str(source / name)) for name in present
                          if entries[name]['mode'] == '120000'}}
    checked_proof(proof)
    write_json(destination or proof_path(source), proof)


def prepare_build(args):
    source_identity(args.source)
    require(args.prefix is not None, '--prefix is required')
    require((args.source / 'VERSION.txt').read_text(encoding='utf-8').strip() == VERSION,
            'official source release version mismatch')
    # This is precisely the upstream version-gen.sh output template. No source
    # .git is needed, and rev can never leak from the enclosing cc-ep checkout.
    libdir = str(args.prefix / 'share/herdtools7') + '/'
    text = ('(* GENERATED, DO NOT EDIT *)\nlet version = ' + json.dumps(VERSION) +
            '\nlet rev = ' + json.dumps(COMMIT) + '\nlet libdir = ' + json.dumps(libdir) + '\n')
    (args.source / 'Version.ml').write_text(text, encoding='utf-8')
    cli = (args.source / 'herd/herd.ml').read_text(encoding='utf-8')
    for option in ('-set-libdir', '-speedcheck', '-exit', '-hexa', '-show', '-model', '-I'):
        require('"' + option + '"' in cli, 'pinned official herd CLI lacks option: ' + option)


def binary_version(herd):
    version = command([herd, '-version'])
    require(re.search(r'(?<![\d.])7\.58(?![\d.])', version), 'herd7 version mismatch: ' + version)
    require(COMMIT in version, 'herd7 embedded source revision mismatch: ' + version)
    return version


def model_command(herd, libdir, model, program):
    return [str(herd), '-set-libdir', str(libdir), '-I', str(libdir), '-model', str(model),
            '-show', 'none', '-speedcheck', 'false', '-hexa', 'false',
            '-exit', 'true', str(program)]


def evidence_invocation(argv, output):
    """Freeze a portable invocation: every path is relative to the receipt dir."""
    root = Path(output).resolve()
    relative = list(argv)
    for index in (0, 2, 4, 6, 15):
        path = Path(argv[index]).resolve()
        try:
            relative[index] = path.relative_to(root).as_posix()
        except ValueError:
            raise GateError('model invocation path escapes evidence directory: ' + str(argv[index]))
    return relative


def record_bootstrap(args):
    files = source_identity(args.source)
    inventory = args.bootstrap.parent / 'opam-packages.txt'
    installed = {}
    for line in inventory.read_text(encoding='utf-8').splitlines():
        fields = line.split()
        if fields and not fields[0].startswith('#') and len(fields) == 2:
            installed[fields[0]] = fields[1]
    for name, version in PACKAGE_PINS.items():
        require(installed.get(name) == version, 'bootstrap package pin mismatch: ' + name)
    require(8 <= args.jobs <= 16, 'herd build jobs must be 8..16')
    write_json(args.bootstrap, {
        'schema': 1, 'status': 'BUILT', 'created_at': timestamp(),
        'repository': REPOSITORY, 'tag': VERSION, 'commit': COMMIT,
        'herd_version': binary_version(args.herd), 'herd_binary_sha256': sha(args.herd),
        'docker_image': 'ubcc-dev:ubuntu20.04', 'build_jobs': args.jobs,
        'source_files_sha256': files, 'package_pins': PACKAGE_PINS,
        'source_tree': SOURCE_TREE, 'source_proof_sha256': sha(proof_path(args.source)),
        'source_transport': read_json(proof_path(args.source))['transport'],
        'generated_version_sha256': sha(args.source / 'Version.ml'),
        'opam_packages': installed, 'opam_inventory_sha256': sha(inventory),
        'apt_inventory_sha256': sha(args.bootstrap.parent / 'apt-packages.txt'),
        'opam_switch_export_sha256': sha(args.bootstrap.parent / 'opam-switch.export'),
        'build': ['prepare-build (upstream Version.ml template with verified pin)',
                  'dune build --profile release herd/herd.exe'],
    })


def check_bootstrap(args):
    data = read_json(args.bootstrap)
    require(data.get('status') == 'BUILT' and data.get('commit') == COMMIT,
            'bootstrap receipt missing/wrong pin')
    require(data.get('package_pins') == PACKAGE_PINS, 'bootstrap dependency pins changed')
    proof = read_json(proof_path(args.source))
    require(data.get('source_tree') == SOURCE_TREE and
            data.get('source_proof_sha256') == sha(proof_path(args.source)),
            'bootstrap source transport proof mismatch')
    require(data.get('source_transport') == proof.get('transport'), 'bootstrap source transport changed')
    require(data.get('generated_version_sha256') == sha(args.source / 'Version.ml'),
            'generated upstream Version.ml changed')
    require(data.get('herd_binary_sha256') == sha(args.herd), 'bootstrapped herd binary changed')
    require(data.get('source_files_sha256') == source_identity(args.source),
            'bootstrapped source changed')
    for name, key in (('opam-packages.txt', 'opam_inventory_sha256'),
                      ('opam-switch.export', 'opam_switch_export_sha256'),
                      ('apt-packages.txt', 'apt_inventory_sha256')):
        require(data.get(key) == sha(args.bootstrap.parent / name), 'bootstrap inventory changed: ' + name)
    return data


def begin(output):
    output.mkdir(parents=True, exist_ok=True)
    receipt = output / RECEIPT
    if receipt.exists():
        receipt.unlink()
    write_json(output / 'status.json', {'status': 'IN_PROGRESS', 'started_at': timestamp()})


def expected_contract(litmus):
    pin = read_json(litmus / 'model.json')
    for key, expected in (('commit', COMMIT), ('repository', REPOSITORY),
                          ('herd_version', VERSION), ('model_path', MODEL_PATH),
                          ('model_git_blob_sha1', MODEL_BLOB)):
        require(pin.get(key) == expected, 'checker model pin mismatch: ' + key)
    table = read_json(litmus / 'outcomes.json')
    require(table.get('model_id') == pin.get('model_id'), 'checker model/table ID mismatch')
    require(table.get('variants') == list(VARIANTS), 'exact eight variant contract required')
    require(table.get('domains') == ['split-ISH', 'wide-ISH'], 'domain contract mismatch')
    require(set(table.get('programs', {})) == {'256', '257', '258', '259'},
            'exact TC256..259 coverage required')
    expected = {}
    for tc, registers in REGISTERS.items():
        item = table['programs'][str(tc)]
        require(item.get('width') == len(registers), 'outcome width mismatch: ' + str(tc))
        for kind in ('relaxed', 'ordered'):
            rows = item.get(kind)
            require(isinstance(rows, list) and rows, 'empty/missing exact whitelist')
            require(all(isinstance(row, list) and len(row) == len(registers)
                        and all(type(v) is int and v in (0, 1) for v in row) for row in rows),
                    'invalid binary-valued whitelist')
            require(len(rows) == len(set(map(tuple, rows))), 'duplicate whitelist tuple')
        require(set(map(tuple, item['relaxed'])) == set(itertools.product((0, 1), repeat=len(registers))),
                'relaxed contract must include the complete binary outcome space')
        focus = tuple(item['focus'])
        require(set(map(tuple, item['ordered'])) == set(map(tuple, item['relaxed'])) - {focus},
                'ordered whitelist/focus contract mismatch')
        for variant in VARIANTS:
            name = 'tc{}-{}.litmus'.format(tc, variant)
            expected[name] = {
                'tc': tc, 'variant': variant, 'registers': list(registers),
                'states': sorted(item['relaxed' if variant == 'relaxed' else 'ordered']),
            }
    actual = {path.name for path in (litmus / 'programs').glob('*.litmus')}
    require(actual == set(expected), 'missing/extra exact litmus programs: ' + str(actual ^ set(expected)))
    require((litmus / 'scope_reference.py').is_file(), 'independent scope reference is missing')
    return pin, expected


def validate_program(path, registers):
    # No filter/forall may prune the enumerated state space. A locations clause
    # is optional when the final exists predicate already mentions every read.
    text = path.read_text(encoding='utf-8')
    text = re.sub(r'\(\*.*?\*\)', '', text, flags=re.DOTALL)
    require(re.match(r'\s*AArch64\s+\S+', text), 'not an AArch64 program: ' + path.name)
    require(not re.search(r'\b(?:filter|forall)\b|~\s*exists', text, re.IGNORECASE),
            'state filtering/negated condition is forbidden: ' + path.name)
    conditions = re.findall(r'(?ims)^\s*exists\s*\((.*?)\)\s*$', text)
    require(len(conditions) == 1, 'one exists predicate required: ' + path.name)
    outputs = set(re.findall(r'\b\d+:[XW]\d+\b', conditions[0]))
    locations = re.search(r'\blocations\s*\[(.*?)\]', text, re.DOTALL | re.IGNORECASE)
    if locations:
        outputs.update(re.findall(r'\b\d+:[XW]\d+\b', locations[1]))
    require(set(registers).issubset(outputs), 'not all observed reads are enumerated: ' + path.name)


def enumerate_states(output, registers, allowed_flags=()):
    """Parse exactly the declared States rows; never regex-slice on indentation."""
    lines = output.splitlines()
    sections = [(index, re.fullmatch(r'States\s+(\d+)\s*', line.strip()))
                for index, line in enumerate(lines)]
    sections = [(index, match) for index, match in sections if match]
    require(len(sections) == 1, 'herd stdout must contain exactly one States section')
    index, header = sections[0]
    count = int(header[1])
    require(count > 0, 'herd enumerated zero states')
    rows = []
    cursor = index + 1
    for _ in range(count):
        while cursor < len(lines) and not lines[cursor].strip():
            cursor += 1
        require(cursor < len(lines), 'truncated States section')
        line = lines[cursor].strip()
        cursor += 1
        pairs = re.findall(r'(\d+:[XW]\d+)\s*=\s*(-?(?:0x[0-9a-fA-F]+|\d+))\s*;', line)
        require(pairs, 'unparseable herd state row: ' + line)
        require(len({key for key, _ in pairs}) == len(pairs), 'duplicate read in herd state row')
        values = {key: int(value, 16) if 'x' in value.lower() else int(value)
                  for key, value in pairs}
        require(set(registers).issubset(values), 'missing read register in herd state row: ' + line)
        rows.append(tuple(values[key] for key in registers))
    # A larger actual section than its header or missing summary is corruption.
    remaining = '\n'.join(lines[cursor:])
    require(not re.search(r'^\s*\d+:[XW]\d+\s*=', remaining, re.MULTILINE),
            'more state rows than declared')
    require(re.search(r'(?m)^(?:Ok|No)\b', remaining), 'missing herd condition summary')
    require(len(rows) == len(set(rows)), 'duplicate projected state rows; ambiguous projection')
    require(not re.search(r'(?mi)^(?:Loop|Undef)\b', output),
            'herd reported cut-off/undefined executions')
    flags = re.findall(r'(?m)^Flag\s+(.+?)\s*$', output)
    require(all(flag in allowed_flags for flag in flags),
            'herd reported unapproved flagged executions: ' + ', '.join(flags))
    require(re.search(r'(?m)^Observation\s+\S+\s+(?:Never|Sometimes|Always)\b', remaining),
            'missing herd observation summary')
    return sorted([list(row) for row in rows])


def program_flags(name):
    # The pinned Arm CAT explicitly reports this assumption for ISH/OSH barriers.
    # It is valid ONLY for our full-domain herd query, never split-ISH evidence.
    return ('Assuming-common-inner-shareable-domain',) if name.endswith(
        ('-dmb-ish.litmus', '-dsb-ish.litmus', '-dmb-osh.litmus', '-dsb-osh.litmus')) else ()


def clean_environment():
    env = dict(os.environ)
    for key in list(env):
        if key.startswith('HERD'):
            del env[key]
    env.update({'LC_ALL': 'C', 'LANG': 'C'})
    return env


def artifact(output, path):
    return {'path': str(path.relative_to(output)), 'sha256': sha(path)}


def gate(args):
    begin(args.output)
    bootstrap = check_bootstrap(args)
    pin, expected = expected_contract(args.litmus_dir)
    version = binary_version(args.herd)
    # Freeze the binary and entire model library before running; includes,
    # macros, bell files and configuration cannot come from a different install.
    destination = args.output / 'herd'
    if destination.exists():
        shutil.rmtree(destination)
    (destination / 'bin').mkdir(parents=True)
    frozen_herd = destination / 'bin/herd7'
    shutil.copy2(args.herd, frozen_herd)
    libdir = destination / 'libdir'
    shutil.copytree(args.source / 'herd/libdir', libdir, symlinks=False)
    # Runtime models never need the source .git directory (remote excludes it).
    dependencies = {}
    dependency_blobs = {}
    artifacts = {}
    for path in sorted(libdir.rglob('*')):
        if path.is_file():
            source_name = 'herd/libdir/' + path.relative_to(libdir).as_posix()
            require(bootstrap['source_files_sha256'].get(source_name) == sha(path),
                    'model library file is not pinned tracked source: ' + source_name)
            dependencies[source_name] = sha(path)
            dependency_blobs[source_name] = blob(path.read_bytes())
            artifacts[str(path.relative_to(args.output))] = sha(path)
    require(MODEL_PATH in dependencies, 'frozen CAT dependency is missing')
    model = libdir / 'aarch64.cat'
    artifacts[str(frozen_herd.relative_to(args.output))] = sha(frozen_herd)
    provenance = args.output / 'provenance'
    provenance.mkdir(exist_ok=True)
    for source in (args.bootstrap, proof_path(args.source), args.source / 'Version.ml',
                   args.bootstrap.parent / 'opam-packages.txt',
                   args.bootstrap.parent / 'opam-switch.export',
                   args.bootstrap.parent / 'apt-packages.txt',
                   args.source / 'LICENSE.txt', args.source / 'VERSION.txt',
                   args.litmus_dir / 'model.json', args.litmus_dir / 'outcomes.json',
                   args.litmus_dir / 'scope_reference.py', Path(__file__),
                   Path(__file__).with_suffix('.sh')):
        target = provenance / source.name
        shutil.copy2(source, target)
        artifacts[str(target.relative_to(args.output))] = sha(target)
    logs = args.output / 'logs'
    if logs.exists():
        shutil.rmtree(logs)
    logs.mkdir(exist_ok=True)
    programs = {}
    # One independent process per exact program; no custom Python model and no
    # auto-adjustment of the expected set after observing the official model.
    for name, contract in sorted(expected.items()):
        source = args.litmus_dir / 'programs' / name
        validate_program(source, contract['registers'])
        frozen_source = args.output / 'programs' / name
        frozen_source.parent.mkdir(exist_ok=True)
        shutil.copy2(source, frozen_source)
        argv = model_command(frozen_herd, libdir, model, frozen_source)
        stdout_path = logs / (source.stem + '.stdout')
        stderr_path = logs / (source.stem + '.stderr')
        command_path = logs / (source.stem + '.command.json')
        write_json(command_path, {'schema': 2, 'format': 'relative-v1',
                                  'argv': evidence_invocation(argv, args.output),
                                  'cwd': libdir.resolve().relative_to(args.output.resolve()).as_posix(),
                                  'timeout_seconds': args.timeout,
                                  'environment': {'LC_ALL': 'C', 'LANG': 'C', 'HERD*': 'UNSET'}})
        with stdout_path.open('wb') as stdout, stderr_path.open('wb') as stderr:
            try:
                run = subprocess.run(argv, cwd=str(libdir), env=clean_environment(),
                                     stdout=stdout, stderr=stderr, timeout=args.timeout,
                                     check=False)
            except subprocess.TimeoutExpired as error:
                raise GateError('herd timeout: ' + name + '; partial stdout/stderr retained') from error
        require(run.returncode == 0, 'official herd failed: ' + name + '; see ' + str(stderr_path))
        require(not re.search(r'(?i)warning|fatal|user error|legal outcomes may be missing',
                              stderr_path.read_text(encoding='utf-8')),
                'herd diagnostic prevents complete model evidence: ' + name)
        states = enumerate_states(stdout_path.read_text(encoding='utf-8'), contract['registers'],
                                  program_flags(name))
        require(states == contract['states'], 'MODEL/TABLE MISMATCH {}: expected {}, observed {}'.format(
            name, contract['states'], states))
        write_json(command_path, dict(read_json(command_path), returncode=run.returncode))
        programs[name] = dict(contract, sha256=sha(source), states=states,
                              status='VERIFIED', full_domain_only=True,
                              stdout=artifact(args.output, stdout_path),
                              stderr=artifact(args.output, stderr_path),
                              stdout_sha256=sha(stdout_path), stderr_sha256=sha(stderr_path),
                              command=artifact(args.output, command_path))
        for path in (stdout_path, stderr_path, command_path, frozen_source):
            artifacts[str(path.relative_to(args.output))] = sha(path)
    # Recheck inputs before publishing so concurrent edits cannot produce a
    # receipt combining new metadata with old enumerations.
    require(sha(args.herd) == bootstrap['herd_binary_sha256'], 'herd binary changed during gate')
    require(expected_contract(args.litmus_dir) == (pin, expected), 'contract changed during gate')
    for name, item in programs.items():
        require(sha(args.litmus_dir / 'programs' / name) == item['sha256'],
                'program changed during gate: ' + name)
    for name in ('model.json', 'outcomes.json', 'scope_reference.py'):
        require(sha(args.litmus_dir / name) == sha(provenance / name),
                'metadata changed during gate: ' + name)
    scope = [{'tc': tc, 'variant': variant, 'domain': 'split-ISH',
              'status': 'NOT_HERD_VALIDATED', 'reference': pin.get('scope_reference'),
              'requires': 'independent scope reference tests plus TC264 cut/target evidence'}
             for tc in REGISTERS for variant in ('dmb-ish', 'dsb-ish')]
    receipt = {
        'schema': 1, 'status': 'VERIFIED', 'created_at': timestamp(),
        'model_id': pin['model_id'], 'repository': REPOSITORY, 'commit': COMMIT,
        'model_git_blob_sha1': MODEL_BLOB, 'model_sha256': sha(model),
        'model_path': 'herd/libdir/aarch64.cat', 'herd_version': version,
        'herd_binary_sha256': sha(frozen_herd), 'herd_binary': 'herd/bin/herd7',
        'model_metadata_sha256': sha(args.litmus_dir / 'model.json'),
        'table_sha256': sha(args.litmus_dir / 'outcomes.json'),
        'scope_reference_sha256': sha(args.litmus_dir / 'scope_reference.py'),
        'dependencies': dependencies, 'dependency_git_blobs': dependency_blobs,
        'bootstrap_sha256': sha(args.bootstrap), 'package_pins': PACKAGE_PINS,
        'programs': programs, 'program_count': len(programs),
        'configuration_count': 40, 'herd_validated_configuration_count': 32,
        'scope_references': scope, 'scope_validation': 'SEPARATE_GATE_REQUIRED',
        'artifacts': artifacts,
    }
    require(len(programs) == 32, 'incomplete official herd coverage')
    write_json(args.output / RECEIPT, receipt)
    verify_receipt(args)
    write_json(args.output / 'status.json', {'status': 'VERIFIED', 'finished_at': timestamp()})
    print('Official herd7 {}: all 32 complete full-domain outcome sets match; scope gate remains separate.'.format(VERSION))
    print('Receipt: ' + str(args.output / RECEIPT))


def verify_receipt(args):
    """Read-only remote validation: no git checkout, tool execution or rebuild."""
    pin, expected = expected_contract(args.litmus_dir)
    receipt = read_json(args.output / RECEIPT)
    require(receipt.get('status') == 'VERIFIED', 'official herd receipt is not VERIFIED')
    require(re.search(r'(?<![\d.])7\.58(?![\d.])', receipt.get('herd_version', '')),
            'frozen herd version mismatch')
    require(COMMIT in receipt.get('herd_version', ''), 'frozen herd embedded revision mismatch')
    for key, value in (('commit', COMMIT), ('repository', REPOSITORY),
                        ('model_id', pin['model_id']), ('model_git_blob_sha1', MODEL_BLOB),
                        ('program_count', 32), ('configuration_count', 40),
                        ('herd_validated_configuration_count', 32),
                        ('package_pins', PACKAGE_PINS)):
        require(receipt.get(key) == value, 'receipt contract mismatch: ' + key)
    for name, key in (('model.json', 'model_metadata_sha256'), ('outcomes.json', 'table_sha256'),
                      ('scope_reference.py', 'scope_reference_sha256')):
        require(receipt.get(key) == sha(args.litmus_dir / name), 'current metadata hash mismatch: ' + name)
    artifacts = receipt.get('artifacts', {})
    require(isinstance(artifacts, dict) and artifacts, 'missing frozen evidence inventory')
    for name, digest in artifacts.items():
        path = (args.output / name).resolve()
        require(args.output.resolve() in path.parents, 'artifact path escapes evidence directory')
        require(path.is_file() and sha(path) == digest, 'frozen evidence hash mismatch: ' + name)
    require(receipt.get('herd_binary_sha256') == sha(args.output / 'herd/bin/herd7'),
            'frozen herd binary hash mismatch')
    model = args.output / 'herd/libdir/aarch64.cat'
    require(sha(model) == receipt.get('model_sha256') and blob(model.read_bytes()) == MODEL_BLOB,
            'frozen AArch64 CAT identity mismatch')
    dependencies = receipt.get('dependencies', {})
    actual = {'herd/libdir/' + path.relative_to(args.output / 'herd/libdir').as_posix(): sha(path)
              for path in (args.output / 'herd/libdir').rglob('*') if path.is_file()}
    require(dependencies == actual and MODEL_PATH in dependencies, 'frozen dependency closure mismatch')
    bootstrap = read_json(args.output / 'provenance/bootstrap.json')
    require(bootstrap.get('commit') == COMMIT and bootstrap.get('status') == 'BUILT',
            'frozen bootstrap pin mismatch')
    require(sha(args.output / 'provenance/bootstrap.json') == receipt.get('bootstrap_sha256'),
            'frozen bootstrap hash mismatch')
    require(bootstrap.get('herd_binary_sha256') == receipt.get('herd_binary_sha256') and
            bootstrap.get('package_pins') == PACKAGE_PINS, 'bootstrap/executable binding mismatch')
    source_proof_path = args.output / 'provenance/source-proof.json'
    require(bootstrap.get('source_tree') == SOURCE_TREE and
            bootstrap.get('source_proof_sha256') == sha(source_proof_path),
            'frozen source transport proof mismatch')
    source_proof = read_json(source_proof_path)
    source_entries = checked_proof(source_proof)
    require(bootstrap.get('source_transport') == source_proof['transport'],
            'frozen source transport provenance mismatch')
    require(bootstrap.get('generated_version_sha256') == sha(args.output / 'provenance/Version.ml'),
            'frozen generated version input mismatch')
    expected_library = {name for name in source_proof['present_paths']
                        if name.startswith('herd/libdir/') and
                        resolve_source_blob(source_entries, source_proof['symlinks'], name).get('type') == 'blob'}
    require(set(dependencies) == expected_library, 'pinned model library dependency inventory is incomplete')
    for name, key in (('opam-packages.txt', 'opam_inventory_sha256'),
                      ('opam-switch.export', 'opam_switch_export_sha256'),
                      ('apt-packages.txt', 'apt_inventory_sha256')):
        require(sha(args.output / 'provenance' / name) == bootstrap.get(key),
                'frozen dependency inventory mismatch: ' + name)
    for name, digest in dependencies.items():
        path = args.output / name
        require(name in source_proof['present_paths'] and
                bootstrap.get('source_files_sha256', {}).get(name) == digest,
                'dependency absent from pinned source: ' + name)
        require(blob(path.read_bytes()) == receipt.get('dependency_git_blobs', {}).get(name),
                'dependency Git blob mismatch: ' + name)
        # Cryptographically bind each dependency to the pinned Git Merkle root,
        # not merely a hash inventory copied into the bootstrap receipt.
        entry = resolve_source_blob(source_entries, source_proof['symlinks'], name)
        require(entry.get('type') == 'blob' and entry.get('sha') == blob(path.read_bytes()),
                'dependency does not match pinned source tree: ' + name)
    require(set(receipt.get('programs', {})) == set(expected), 'missing/extra official herd results')
    for name, contract in expected.items():
        item = receipt['programs'][name]
        validate_program(args.litmus_dir / 'programs' / name, contract['registers'])
        require(item.get('status') == 'VERIFIED' and item.get('sha256') == sha(args.litmus_dir / 'programs' / name),
                'current program hash/status mismatch: ' + name)
        require(item.get('states') == contract['states'] and item.get('registers') == contract['registers'],
                'receipt whitelist mismatch: ' + name)
        require(sha(args.output / 'programs' / name) == item['sha256'],
                'frozen program does not match current program: ' + name)
        for field in ('stdout', 'stderr', 'command'):
            evidence = item.get(field, {})
            require(evidence.get('path') in artifacts and evidence.get('sha256') == artifacts[evidence['path']],
                    'missing/mismatched {} evidence: {}'.format(field, name))
        require(item.get('stdout_sha256') == item['stdout']['sha256'] and
                item.get('stderr_sha256') == item['stderr']['sha256'],
                'raw log hash mismatch: ' + name)
        invocation = read_json(args.output / item['command']['path'])
        argv = invocation.get('argv', [])
        # The final evidence format is root-relative, so a remote sync or a
        # different checkout path cannot invalidate byte-identical sidecars.
        require(invocation.get('schema') == 2 and invocation.get('format') == 'relative-v1' and
                invocation.get('cwd') == 'herd/libdir',
                'model invocation evidence format mismatch: ' + name)
        require(len(argv) == 16 and argv[0] == 'herd/bin/herd7' and
                argv[1:2] == ['-set-libdir'] and argv[2] == 'herd/libdir' and
                argv[3:4] == ['-I'] and argv[4] == 'herd/libdir' and
                argv[5:6] == ['-model'] and argv[6] == 'herd/libdir/aarch64.cat' and
                argv[7:15] == ['-show', 'none', '-speedcheck', 'false', '-hexa', 'false', '-exit', 'true'] and
                argv[15] == 'programs/' + name and invocation.get('returncode') == 0,
                'official model invocation mismatch: ' + name)
        observed = enumerate_states((args.output / item['stdout']['path']).read_text(encoding='utf-8'),
                                    contract['registers'], program_flags(name))
        require(observed == contract['states'], 'actual herd stdout/table mismatch: ' + name)
    scope = receipt.get('scope_references', [])
    require(len(scope) == 8 and receipt.get('scope_validation') == 'SEPARATE_GATE_REQUIRED' and
            {(row.get('tc'), row.get('variant'), row.get('domain'), row.get('status')) for row in scope} ==
            {(tc, variant, 'split-ISH', 'NOT_HERD_VALIDATED') for tc in REGISTERS
             for variant in ('dmb-ish', 'dsb-ish')}, 'scope exceptions must remain explicit')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('begin', 'fetch-source', 'package-pins', 'prepare-build',
                                          'record-bootstrap', 'check-bootstrap', 'gate', 'verify-receipt'))
    parser.add_argument('--source', type=Path)
    parser.add_argument('--herd', type=Path)
    parser.add_argument('--bootstrap', type=Path)
    parser.add_argument('--prefix', type=Path)
    parser.add_argument('--litmus-dir', type=Path, default=ROOT / 'tests/e2e/litmus')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/m1/litmus')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--timeout', type=int, default=120)
    args = parser.parse_args()
    require(Path('/.dockerenv').is_file(), 'requires Docker image ubcc-dev:ubuntu20.04')
    for name in ('source', 'herd', 'bootstrap', 'prefix', 'litmus_dir', 'output'):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, value.resolve())
    if args.action in ('record-bootstrap', 'check-bootstrap', 'gate'):
        require(all((args.source, args.herd, args.bootstrap)), '--source, --herd and --bootstrap are required')
    if args.action in ('fetch-source', 'prepare-build'):
        require(args.source is not None, '--source is required')
    require(args.timeout > 0, 'model timeout must be positive')
    try:
        if args.action == 'begin':
            begin(args.output)
        elif args.action == 'fetch-source':
            fetch_source(args)
        elif args.action == 'package-pins':
            for name, version in PACKAGE_PINS.items():
                print(name + '.' + version)
        elif args.action == 'prepare-build':
            prepare_build(args)
        elif args.action == 'record-bootstrap':
            record_bootstrap(args)
        elif args.action == 'check-bootstrap':
            check_bootstrap(args)
        elif args.action == 'gate':
            gate(args)
        else:
            verify_receipt(args)
            print('Frozen official herd evidence verified (no build/model execution).')
    except Exception as error:
        if args.action == 'gate':
            receipt = args.output / RECEIPT
            if receipt.exists():
                receipt.unlink()
            write_json(args.output / 'status.json', {'status': 'FAILED', 'error': str(error),
                                                     'finished_at': timestamp()})
        raise


if __name__ == '__main__':
    try:
        main()
    except (GateError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('phase1 herd gate: ' + str(error), file=sys.stderr)
        sys.exit(1)
