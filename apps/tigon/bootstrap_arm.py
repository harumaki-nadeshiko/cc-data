"""Pinned distro-source cross build of real glog/gflags (Docker only)."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import urllib.request

assert Path('/.dockerenv').exists(), 'Docker required'
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'build/tigon'
PREFIX = OUT / 'deps-arm'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
sources = [('gflags', '2.2.2', 'http://archive.ubuntu.com/ubuntu/pool/universe/g/gflags/gflags_2.2.2.orig.tar.gz',
            '34af2f15cf7367513b352bdcd2493ab14ce43692d2dcd9dfc499492966c64dcf'),
           ('glog', '0.4.0', 'http://archive.ubuntu.com/ubuntu/pool/universe/g/google-glog/google-glog_0.4.0.orig.tar.gz',
            'f28359aeba12f30d73d9e4711ef356dc842886968112162bc73002645139c39c')]
manifest = {}
for name, version, url, expected_sha in sources:
    archive = OUT / (name + '-' + version + '.tar.gz')
    if not archive.exists():
        with opener.open(url, timeout=60) as response:
            archive.write_bytes(response.read())
    manifest[name] = dict(version=version, url=url, sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    assert manifest[name]['sha256'] == expected_sha, 'dependency SHA mismatch: ' + name
    source = OUT / ('deps-source-' + name)
    if not source.exists():
        source.mkdir()
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                if member.name.startswith('/') or '..' in Path(member.name).parts:
                    raise ValueError('unsafe archive')
            tar.extractall(source)
    subdir = next(x for x in source.iterdir() if x.is_dir())
    build = OUT / ('deps-build-' + name)
    cmd = ['cmake', '-S', str(subdir), '-B', str(build), '-DCMAKE_SYSTEM_NAME=Linux',
        '-DCMAKE_SYSTEM_PROCESSOR=aarch64', '-DCMAKE_C_COMPILER=aarch64-linux-gnu-gcc',
        '-DCMAKE_CXX_COMPILER=aarch64-linux-gnu-g++', '-DCMAKE_CXX_FLAGS=-march=armv8-a -mno-outline-atomics',
        '-DCMAKE_INSTALL_PREFIX=' + str(PREFIX), '-DBUILD_SHARED_LIBS=OFF', '-DBUILD_TESTING=OFF',
        '-DBUILD_TESTS=OFF', '-DWITH_GFLAGS=OFF', '-DWITH_GTEST=OFF', '-DWITH_UNWIND=OFF']
    if name == 'glog':
        cmd += ['-DWITH_GFLAGS=ON', '-Dgflags_DIR=' + str(PREFIX/'lib/cmake/gflags')]
    subprocess.run(cmd, check=True)
    subprocess.run(['cmake', '--build', str(build), '-j2'], check=True)
    subprocess.run(['cmake', '--install', str(build)], check=True)
(OUT / 'dependencies.json').write_text(json.dumps(manifest, indent=2) + '\n')
