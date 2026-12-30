"""Host bindings. FreeType handles and mapped bytes never enter the output pack."""

import ctypes as ct
import os
from functools import lru_cache
from pathlib import Path

from .metrics import Bitmap
from .model import MAX_CONTOURS, MAX_POINTS, Glyph, Metrics


class Outline(ct.Structure):
    _fields_ = [
        ("advance", ct.c_uint16),
        ("count", ct.c_uint16),
        ("contours", ct.c_uint16),
        ("x", ct.c_int16 * MAX_POINTS),
        ("y", ct.c_int16 * MAX_POINTS),
        ("tags", ct.c_uint8 * MAX_POINTS),
        ("ends", ct.c_uint16 * MAX_CONTOURS),
    ]

    def glyph(self):
        start = 0
        contours = []
        for last in self.ends[: self.contours]:
            end = last + 1
            contours.append(tuple(zip(self.x[start:end], self.y[start:end], self.tags[start:end])))
            start = end
        if start != self.count:
            raise ValueError("inconsistent contour endpoints")
        return Glyph(self.advance, tuple(contours))


class _Box(ct.Structure):
    _fields_ = [
        ("left", ct.c_int32),
        ("top", ct.c_int32),
        ("width", ct.c_uint32),
        ("height", ct.c_uint32),
        ("advance", ct.c_uint32),
    ]


def _path():
    if value := os.environ.get("MTFONT_HOST_LIB"):
        return Path(value).resolve()
    root = Path(__file__).resolve().parents[1] / "build"
    for folder in (root, root / "Release", root / "Debug"):
        for name in ("libmtfont_host.so", "libmtfont_host.dylib", "mtfont_host.dll"):
            if (folder / name).exists():
                return folder / name
    raise ValueError("build the host library with CMake or set MTFONT_HOST_LIB")


@lru_cache(maxsize=1)
def library():
    lib = ct.CDLL(str(_path()))

    def bind(name, result, *args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args

    ptr, u32, u16 = ct.c_void_p, ct.c_uint32, ct.c_uint16
    text, size, status = ct.c_char_p, ct.c_size_t, ct.c_int
    bind("mt_host_create", ptr)
    bind("mt_host_destroy", None, ptr)
    bind("mt_source_open", text, ptr, text, size, status, ptr)
    bind("mt_source_next", u32, ptr, u32)
    bind("mt_source_glyph", text, ptr, u32, ptr)
    raster_args = (ptr, u16, u16, ptr, ct.c_uint, ptr, ct.c_int)
    bind("mt_host_measure", status, *raster_args)
    bind("mt_host_draw", status, *raster_args, ptr, size)
    bind("mt_host_face_size", size)
    bind("mt_host_outline_size", size)
    bind("mtfont_open", status, ptr, text, size)
    bind("mtfont_lookup", status, ptr, u32, ptr)
    bind("mtfont_decode", status, ptr, u32, ptr)
    if lib.mt_host_outline_size() != ct.sizeof(Outline):
        raise ValueError("rebuild mtfont_host to match the Python tools")
    return lib


class NativePack:
    """Keep the immutable pack alive for the lifetime of the C face."""

    def __init__(self, data: bytes):
        self.lib = library()
        self.data = data
        self.face = ct.create_string_buffer(self.lib.mt_host_face_size())
        if self.lib.mtfont_open(self.face, data, len(data)):
            raise ValueError("C decoder rejected MTFont header or indexes")

    def outline(self, cp):
        idx = ct.c_uint32()
        if not 0 <= cp <= 0x10FFFF or self.lib.mtfont_lookup(self.face, cp, ct.byref(idx)):
            raise KeyError(cp)
        out = Outline()
        if self.lib.mtfont_decode(self.face, idx, ct.byref(out)):
            raise ValueError(f"C decoder rejected U+{cp:04X}")
        return out


class Raster:
    """One non-shared scratch area. Use as a context manager."""

    def __init__(self):
        self.lib = library()
        self.ctx = self.lib.mt_host_create()
        if not self.ctx:
            raise ValueError("cannot initialize FreeType")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.ctx:
            self.lib.mt_host_destroy(self.ctx)
            self.ctx = None

    def render(self, outline, px, units, grid, *, reference=False):
        if not self.ctx or not 1 <= px <= 1024:
            raise ValueError("invalid render size or closed context")
        box = _Box()
        args = (self.ctx, units, grid, ct.byref(outline), px, ct.byref(box), reference)
        if self.lib.mt_host_measure(*args):
            raise ValueError("invalid outline")
        size = box.width * box.height
        if size > 4096 * 1024 or max(box.width, box.height) > 4096:
            raise ValueError("rendered glyph exceeds bitmap limits")
        pixels = (ct.c_uint8 * size)()
        if self.lib.mt_host_draw(*args, pixels, size):
            raise ValueError("rasterization failed")
        return Bitmap(box.left, box.top, box.width, box.height, bytes(pixels))


class Source(Raster):
    def __init__(self, path, weight=None):
        if weight is not None and not 1 <= weight <= 1000:
            raise ValueError("weight must be in 1..1000")
        self.data = Path(path).read_bytes()
        super().__init__()
        try:
            metrics = (ct.c_int32 * 4)()
            error = self.lib.mt_source_open(
                self.ctx, self.data, len(self.data), weight or 0, metrics
            )
            if error:
                raise ValueError(error.decode())
            self.metrics = Metrics(*metrics)
            self.metrics.check()
            self.codes = set()
            cp = 0xFFFFFFFF
            while True:
                cp = self.lib.mt_source_next(self.ctx, cp)
                if cp == 0xFFFFFFFF:
                    break
                if not 0xD800 <= cp <= 0xDFFF:
                    self.codes.add(cp)
        except BaseException:
            self.close()
            raise

    def outline(self, cp):
        if not self.ctx or cp not in self.codes:
            raise KeyError(cp)
        out = Outline()
        error = self.lib.mt_source_glyph(self.ctx, cp, ct.byref(out))
        if error:
            raise ValueError(f"U+{cp:04X}: {error.decode()}")
        return out
