#!/usr/bin/env python3
"""Build pinned static Connector/C + dynamically linked P5 ARM guest in Docker."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
out = root / 'build/mysql_dsm'
out.mkdir(exist_ok=True)
src, build = out / 'connector-src', out / 'connector-arm'
revision = '77bdf5a5725ec13c9067723ee2d3e1c5787e8c71'
commands = []
env = {k: v for k, v in os.environ.items() if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')}
with (out / 'arm-build.log').open('w') as log:
    def run(cmd):
        commands.append(cmd)
        log.write('$ ' + ' '.join(cmd) + '\n'); log.flush()
        subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    if not src.exists():
        run(['git', 'clone', '--depth', '1', '--branch', 'v3.3.17',
             'https://github.com/mariadb-corporation/mariadb-connector-c.git', str(src)])
    assert subprocess.check_output(['git', '-C', str(src), 'rev-parse', 'HEAD'], text=True).strip() == revision
    run(['cmake', '-S', str(src), '-B', str(build),
         '-DCMAKE_TOOLCHAIN_FILE=' + str(root / 'apps/mysql_dsm/arm-toolchain.cmake'),
         '-DCMAKE_BUILD_TYPE=Release', '-DWITH_SSL=OFF', '-DWITH_CURL=OFF',
         # Connector's ARM coroutine ASM emits BTI even with -march=armv8-a.
         # Select its portable ucontext implementation; P5 only uses synchronous SQL.
         '-DCMAKE_C_FLAGS=-march=armv8-a -mno-outline-atomics -DASAN_PREFER_NON_ASM=1',
         '-DWITH_UNIT_TESTS=OFF', '-DWITH_EXTERNAL_ZLIB=OFF',
         '-DCLIENT_PLUGIN_CACHING_SHA2_PASSWORD=STATIC',
         '-DCLIENT_PLUGIN_SHA256_PASSWORD=STATIC', '-DCLIENT_PLUGIN_CLIENT_ED25519=OFF',
         '-DCLIENT_PLUGIN_AUTH_GSSAPI_CLIENT=OFF', '-DCLIENT_PLUGIN_REMOTE_IO=OFF'])
    run(['cmake', '--build', str(build), '--target', 'mariadbclient', '-j4'])
    binary = out / 'mysql_dsm.arm'
    run(['aarch64-linux-gnu-g++', '-O2', '-g', '-std=c++17', '-Wall', '-Wextra', '-Werror',
         '-pthread', '-march=armv8-a', '-mno-outline-atomics', '-DP5_SE',
         '-I' + str(src / 'include'), '-I' + str(build / 'include'),
         'apps/mysql_dsm/main.cc', str(build / 'libmariadb/libmariadbclient.a'),
         '-ldl', '-o', str(binary)])
    run(['aarch64-linux-gnu-readelf', '-h', '-l', str(binary)])
result = dict(connector_revision=revision, commands=commands,
              binary=str(binary), sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
(out / 'arm-build.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
