"""The slow parts of reading STLs and writing 3MFs, done with numpy and on every core: merging an STL's corners into
shared vertices, writing a mesh as 3MF text, and compressing files into the zip. The results are the same, byte for
byte, as those of the plain Python code in reload3mf.py, which is used when there is no numpy (only possible outside
Blender, which brings it along).
"""
import os
import time
import zipfile
import zlib
from array import array
from concurrent.futures import ThreadPoolExecutor

import numpy as np

ROWS = 1 << 15  # lines written at a time: few enough to stay in the processor's cache
BLOCK = 1 << 19  # bytes compressed at a time
WINDOW = 1 << 15  # how far back deflate looks
LEVEL, STRATEGY = 5, zlib.Z_FILTERED  # for meshes as small as zipfile's own (6, default), in two thirds of the time


def cores():
    """How many cores this program may use."""
    return getattr(os, "process_cpu_count", os.cpu_count)() or 1


def points(verts):
    """Flat x, y, z coordinates (an array or a list) as rows, without copying an array."""
    return np.asarray(verts).reshape(-1, 3)


# --------------------------------------------------------------------------
# Reading


def _first_seen(keys):
    """For rows of 3 uint32: (the number of each row's point, counted in the order they first appear; the rows they
    first appear in)."""
    mixed = keys[:, 0].astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)
    for k in (1, 2):
        mixed = ((mixed ^ (mixed >> np.uint64(32))) + keys[:, k]) * np.uint64(0xBF58476D1CE4E5B9)
    order = np.argsort(mixed)
    mixed = mixed[order]
    new = np.empty(len(order), dtype=bool)
    new[:1] = True
    np.not_equal(mixed[1:], mixed[:-1], out=new[1:])
    first = np.minimum.reduceat(order, np.flatnonzero(new))
    of_row = np.empty(len(order), dtype=np.int64)
    of_row[order] = first[np.cumsum(new) - 1]  # the first row of the same point
    if not np.array_equal(keys[of_row], keys):  # two points with the same mix: never seen, but possible
        _, first, where = np.unique(keys, axis=0, return_index=True, return_inverse=True)
        of_row = first[where.reshape(-1)]
    is_first = of_row == np.arange(len(of_row))
    return (np.cumsum(is_first) - 1)[of_row], np.flatnonzero(is_first)


def read_triangles(data, count):
    """(flat float32 vertices, flat vertex numbers, triangles dropped) of a binary STL: the same corners are one
    vertex, and triangles with two equal corners are dropped."""
    rows = np.frombuffer(data, dtype=np.uint8, count=50 * count, offset=84).reshape(count, 50)
    keys = np.ascontiguousarray(rows[:, 12:48]).view("<u4").reshape(-1, 3).astype(np.uint32)
    keys[keys == 0x80000000] = 0  # -0.0 and 0.0 are the same point
    number, first = _first_seen(keys)
    tris = number.reshape(-1, 3)
    good = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    verts, flat = array("f"), array("I")
    verts.frombytes(keys[first].tobytes())
    flat.frombytes(tris[good].astype(np.uint32).tobytes())
    return verts, flat, count - int(good.sum())


# --------------------------------------------------------------------------
# Writing numbers. A line is a row of bytes with room for the longest number, and a mask of the bytes that count.

_GROUPS = np.array([list(b"%03d" % i) for i in range(1000)], dtype=np.uint8)  # the digits of 0-999
_TENS = 10.0 ** np.arange(-4, 7)  # a float32 from 0.0001 up to 1,000,000 has its digits computed here
_SCALE = np.array([10 ** i for i in range(13)], dtype=np.int64)
_WHOLE, _PART = 6, 12  # digits before and after the point


def _split(values, by):
    """divmod with a whole number, several times as fast as numpy's own."""
    high = values // by
    return high, values - high * by


def _float_cells(values, cells, mask):
    """Writes float32 values as "%.9g" does into cells (n x 20 bytes). Returns which ones it can not: those Python
    writes with an exponent, and very large ones."""
    size = np.abs(values).astype(np.float64)
    odd = ~(((size >= 1e-4) & (size < 999999.0)) | (size == 0.0))
    size[odd] = 0.0
    # 9 digits: 8 - exponent after the point. The product is exact (24 bits times 5^12), so it rounds like "%.9g"
    after = np.clip(12 - (np.searchsorted(_TENS, size, side="right") - 1), 3, 12)
    number = np.rint(size * _SCALE[after]).astype(np.int64) * _SCALE[12 - after]
    whole, part = _split(number, 10 ** 12)
    cells[:, 0], mask[:, 0] = ord("-"), np.signbit(values)
    _whole_cells(whole, cells[:, 1:7], mask[:, 1:7])
    high, low = _split(part, 10 ** 6)
    for at, six in ((8, high), (14, low)):
        a, b = _split(six.astype(np.uint32), 1000)
        cells[:, at:at + 3], cells[:, at + 3:at + 6] = _GROUPS.take(a, axis=0), _GROUPS.take(b, axis=0)
    # The zeros at the end go, and the point with them when nothing is left
    digits = cells[:, 8:20] != ord("0")
    left = np.where(part != 0, _PART - np.argmax(digits[:, ::-1], axis=1), 0)
    cells[:, 7], mask[:, 7] = ord("."), left > 0
    mask[:, 8:20] = np.arange(_PART) < left[:, None]
    return odd


def _whole_cells(values, cells, mask):
    """Writes whole numbers into cells (n x 3, 6 or 9 bytes), which must have room for them."""
    width = cells.shape[1]
    rest = values.astype(np.uint32)
    for at in range(width - 3, -1, -3):
        rest, three = _split(rest, 1000)
        cells[:, at:at + 3] = _GROUPS.take(three, axis=0)
    for k in range(width):  # no zeros in front, but a 0 itself
        mask[:, k] = True if k == width - 1 else values >= 10 ** (width - 1 - k)


def _lines(rows, texts, width, fill):
    """Lines of three numbers each: texts are the four pieces around them. fill(k, cells, mask) writes number k of
    every line. Returns (bytes as n x length, mask)."""
    length = sum(map(len, texts)) + 3 * width
    cells, mask = np.empty((rows, length), dtype=np.uint8), np.ones((rows, length), dtype=bool)
    at = 0
    for k, text in enumerate(texts):
        cells[:, at:at + len(text)] = np.frombuffer(text, dtype=np.uint8)
        at += len(text)
        if k < 3:
            fill(k, cells[:, at:at + width], mask[:, at:at + width])
            at += width
    return cells, mask


def _packed(cells, mask, own):
    """The bytes that count, with the lines of own ({line number: bytes}) in place of theirs."""
    if not own:
        return [cells[mask].tobytes()]
    numbers = sorted(own)
    mask[numbers] = False
    ends = np.cumsum(np.count_nonzero(mask, axis=1))[numbers].tolist()
    data, out, last = cells[mask].tobytes(), [], 0
    for number, end in zip(numbers, ends):
        out += [data[last:end], own[number]]
        last = end
    return out + [data[last:]]


def _in_blocks(count, lines):
    """lines(start) of every ROWS lines, in order; the cores share them (numpy lets go of Python while it works)."""
    with ThreadPoolExecutor(min(cores(), 4)) as pool:
        return [piece for pieces in pool.map(lines, range(0, count, ROWS)) for piece in pieces]


def vertex_lines(verts, indent):
    """The <vertex> lines of flat float32 coordinates, as pieces of bytes."""
    texts = [indent + b'<vertex x="', b'" y="', b'" z="', b'"/>\n']
    every = points(verts)

    def lines(start):
        block = every[start:start + ROWS]
        odd = np.zeros(len(block), dtype=bool)

        def fill(k, cells, mask):
            odd[:] |= _float_cells(block[:, k], cells, mask)
        cells, mask = _lines(len(block), texts, 20, fill)
        return _packed(cells, mask, {i: indent + b'<vertex x="%.9g" y="%.9g" z="%.9g"/>\n' % tuple(block[i].tolist())
                                     for i in np.flatnonzero(odd).tolist()})
    return _in_blocks(len(every), lines)


def triangle_lines(tris, indent, extras=None):
    """The <triangle> lines of flat vertex numbers, as pieces of bytes; extras as in reload3mf.mesh_xml."""
    texts = [indent + b'<triangle v1="', b'" v2="', b'" v3="', b'"/>\n']
    every = points(tris)
    largest = int(every.max()) if len(every) else 0
    width = next(w for w in (3, 6, 9, 12) if largest < 10 ** w)
    own = {}
    for i, attrs in (extras or {}).items():
        if attrs and 0 <= i < len(every):
            own.setdefault(i - i % ROWS, {})[i % ROWS] = indent + (
                '<triangle v1="%d" v2="%d" v3="%d"' % tuple(every[i].tolist())
                + "".join(' %s="%s"' % kv for kv in attrs.items()) + "/>\n").encode("utf-8")

    def lines(start):
        block = every[start:start + ROWS]
        cells, mask = _lines(len(block), texts, width,
                             lambda k, cells, mask: _whole_cells(block[:, k], cells, mask))
        return _packed(cells, mask, own.get(start))
    return _in_blocks(len(every), lines)


# --------------------------------------------------------------------------
# The zip


def _deflate(data, start, last):
    """One block of data, compressed as it stands after the bytes before it."""
    before = data[max(start - WINDOW, 0):start]
    packer = zlib.compressobj(LEVEL, zlib.DEFLATED, -zlib.MAX_WBITS, zlib.DEF_MEM_LEVEL, STRATEGY,
                              *([before] if before else []))
    return packer.compress(data[start:start + BLOCK]) + packer.flush(zlib.Z_FINISH if last else zlib.Z_SYNC_FLUSH)


class ZipWriter:
    """Writes files (bytes) into a zip, compressed on every core in blocks that make one ordinary deflate stream.
    add() returns at once, so the next file can be made meanwhile; they are written in the order they were added."""

    def __init__(self, path):
        self.zip = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, allowZip64=True)
        self.pool = ThreadPoolExecutor(cores())
        self.waiting = []

    def add(self, name, data):
        starts = range(0, max(len(data), 1), BLOCK)
        self.waiting.append((name, len(data), self.pool.submit(zlib.crc32, data),
                             [self.pool.submit(_deflate, data, s, s == starts[-1]) for s in starts]))
        while self.waiting and all(job.done() for job in self.waiting[0][3]):
            self._write_first()

    def _write_first(self):
        # zipfile has no function for a file that is compressed already
        name, size, crc, blocks = self.waiting.pop(0)
        blocks = [job.result() for job in blocks]
        z, info = self.zip, zipfile.ZipInfo(name, time.localtime()[:6])
        info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o600 << 16
        info.CRC, info.file_size, info.compress_size = crc.result(), size, sum(map(len, blocks))
        info.header_offset = z.fp.tell()
        z.fp.write(info.FileHeader())
        for block in blocks:
            z.fp.write(block)
        z.filelist.append(info)
        z.NameToInfo[name] = info
        z.start_dir = z.fp.tell()
        z._didModify = True

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        try:
            while self.waiting and kind is None:
                self._write_first()
        finally:
            self.pool.shutdown(cancel_futures=True)
            self.zip.close()
