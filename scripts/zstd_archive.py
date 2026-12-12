"""Bounded streaming libzstd binding (standard image has lib, not CLI)."""
import ctypes as C
import ctypes.util
import hashlib
from functools import lru_cache


class Buffer(C.Structure):
    _fields_ = [('data', C.c_void_p), ('size', C.c_size_t), ('pos', C.c_size_t)]


@lru_cache(maxsize=1)
def library():
    lib = C.CDLL(ctypes.util.find_library('zstd') or 'libzstd.so.1')
    for name in ('ZSTD_createCStream', 'ZSTD_createDStream'):
        getattr(lib, name).restype = C.c_void_p
    for name in ('ZSTD_initCStream', 'ZSTD_initDStream', 'ZSTD_freeCStream', 'ZSTD_freeDStream'):
        getattr(lib, name).argtypes = [C.c_void_p] + ([C.c_int] if name == 'ZSTD_initCStream' else [])
        getattr(lib, name).restype = C.c_size_t
    for name in ('ZSTD_compressStream', 'ZSTD_decompressStream'):
        getattr(lib, name).argtypes = [C.c_void_p, C.POINTER(Buffer), C.POINTER(Buffer)]
        getattr(lib, name).restype = C.c_size_t
    lib.ZSTD_endStream.argtypes = [C.c_void_p, C.POINTER(Buffer)]
    lib.ZSTD_endStream.restype = C.c_size_t
    lib.ZSTD_isError.argtypes = [C.c_size_t]
    lib.ZSTD_isError.restype = C.c_uint
    return lib


def transform(source, target, decompress=False):
    lib = library()
    def checked(code):
        if lib.ZSTD_isError(code): raise RuntimeError('zstd stream error ' + str(code))
        return code
    state = lib.ZSTD_createDStream() if decompress else lib.ZSTD_createCStream()
    if not state: raise MemoryError('zstd allocation')
    digest, total, remaining = hashlib.sha256(), 0, 1
    output = C.create_string_buffer(128 * 1024)
    try:
        checked(lib.ZSTD_initDStream(state) if decompress else lib.ZSTD_initCStream(state, 3))
        while True:
            block = source.read(128 * 1024)
            if not block: break
            if not decompress: digest.update(block); total += len(block)
            storage = C.create_string_buffer(block)
            inp = Buffer(C.cast(storage, C.c_void_p), len(block), 0)
            while inp.pos < inp.size:
                out = Buffer(C.cast(output, C.c_void_p), len(output), 0)
                remaining = checked((lib.ZSTD_decompressStream if decompress else lib.ZSTD_compressStream)(state, C.byref(out), C.byref(inp)))
                data = output.raw[:out.pos]
                if decompress: digest.update(data); total += len(data)
                if target is not None: target.write(data)
        if decompress:
            if remaining: raise RuntimeError('incomplete zstd frame')
        else:
            while True:
                out = Buffer(C.cast(output, C.c_void_p), len(output), 0)
                remaining = checked(lib.ZSTD_endStream(state, C.byref(out)))
                target.write(output.raw[:out.pos])
                if not remaining: break
        return digest.hexdigest(), total
    finally:
        (lib.ZSTD_freeDStream if decompress else lib.ZSTD_freeCStream)(state)


def decoded_blocks(source):
    """Yield bounded decoded blocks; validate frame completion, never seek/spool."""
    lib = library()
    state = lib.ZSTD_createDStream()
    if not state:
        raise MemoryError('zstd allocation')
    output = C.create_string_buffer(128 * 1024)
    remaining = 1
    def checked(code):
        if lib.ZSTD_isError(code):
            raise RuntimeError('zstd stream error ' + str(code))
        return code
    try:
        checked(lib.ZSTD_initDStream(state))
        while True:
            block = source.read(128 * 1024)
            if not block:
                break
            storage = C.create_string_buffer(block)
            inp = Buffer(C.cast(storage, C.c_void_p), len(block), 0)
            while inp.pos < inp.size:
                out = Buffer(C.cast(output, C.c_void_p), len(output), 0)
                remaining = checked(lib.ZSTD_decompressStream(state, C.byref(out), C.byref(inp)))
                yield output.raw[:out.pos]
        if remaining:
            raise EOFError('incomplete zstd frame')
    finally:
        lib.ZSTD_freeDStream(state)
