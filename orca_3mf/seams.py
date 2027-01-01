"""Seam lines to OrcaSlicer seam painting.

A seam line is a set of line segments in the STL's own coordinates (Blender world space, millimetres in Grip).
SeamPainter finds the lines that lie on a part's surface, snaps them onto it and paints a thin strip along them as
seam enforcer, in the format Orca stores in a 3MF: one paint_seam string per triangle.

The format (Orca's TriangleSelector, the same in PrusaSlicer and Bambu Studio) is a subdivision tree per triangle,
written as hex digits, one per node. A leaf is its state shifted left by two (0 none, 4 enforcer, 8 blocker). A
split into four is "3" after its four children, child 0 first: (v0, m01, m20), (m01, v1, m12), (m12, v2, m20),
(m01, m12, m20), where mXY is the midpoint of edge X-Y. Orca reads the string from the end, root first.

Needs numpy, which Blender brings along; Blender itself is not needed.
"""

import math

import numpy as np

NONE, ENFORCER, BLOCKER = 0, 1, 2

# A split triangle stops splitting when its longest edge is at most this share of the strip width, or at this depth.
LEAF_SHARE = 0.5
MAX_DEPTH = 10


class SeamLine:
    """One seam guide: a name for the report, its segments, and an optional filter.

    only: the line is used only on parts whose label (the STL path) contains this text, ignoring case;
    \\ and / are the same.
    """

    def __init__(self, name, segments, only=""):
        self.name = name
        self.segments = [(tuple(map(float, a)), tuple(map(float, b))) for a, b in segments]
        self.only = _plain(only or "").strip()

    def applies_to(self, label):
        return not self.only or self.only in _plain(label)


def _plain(text):
    return text.replace("\\", "/").lower()


class SeamResult:
    """paint_seam strings by triangle index, and the lines used with the share of each that lies on the part."""

    def __init__(self, strings, lines):
        self.strings = strings
        self.lines = lines

    def note(self):
        names = ", ".join("%s %d%%" % (name, round(100 * share)) for name, share in self.lines)
        return "seam on %d triangles from %s" % (len(self.strings), names)


# --------------------------------------------------------------------------
# Small vector helpers on tuples


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _mid(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)


def _dist2(p, q):
    dx, dy, dz = p[0] - q[0], p[1] - q[1], p[2] - q[2]
    return dx * dx + dy * dy + dz * dz


def closest_point_on_triangle(p, a, b, c):
    """Closest point to p on triangle abc (Ericson, Real-Time Collision Detection, 5.1.5)."""
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3) if d1 != d3 else 0.0
        return (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6) if d2 != d6 else 0.0
        return (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and d4 - d3 >= 0.0 and d5 - d6 >= 0.0:
        den = (d4 - d3) + (d5 - d6)
        w = (d4 - d3) / den if den else 0.0
        return (b[0] + w * (c[0] - b[0]), b[1] + w * (c[1] - b[1]), b[2] + w * (c[2] - b[2]))
    den = va + vb + vc
    if not den:
        return a
    v, w = vb / den, vc / den
    return (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)


# --------------------------------------------------------------------------
# Paint strings


def encode(node):
    """Paint string of a tree: an int leaf state, or a tuple of four child trees in Orca's child order."""
    if isinstance(node, int):
        return "%X" % (node << 2)
    return "".join(encode(child) for child in node) + "3"


def decode(text):
    """Tree of a paint string (the inverse of encode, for split-into-four trees and states below 3)."""
    digits = [int(ch, 16) for ch in reversed(text)]
    pos = [0]

    def node():
        code = digits[pos[0]]
        pos[0] += 1
        if code & 0b11 == 0:
            return code >> 2
        if code != 3:
            raise ValueError("only splits into four are supported, got %X" % code)
        # Root first, children last to first.
        kids = [node() for _ in range(4)]
        return tuple(reversed(kids))

    tree = node()
    if pos[0] != len(digits):
        raise ValueError("%d digits left over" % (len(digits) - pos[0]))
    return tree


def leaves(tree, a, b, c):
    """(state, (a, b, c)) of every leaf of a tree on triangle abc."""
    if isinstance(tree, int):
        yield tree, (a, b, c)
        return
    m01, m12, m20 = _mid(a, b), _mid(b, c), _mid(c, a)
    for child, tri in zip(tree, ((a, m01, m20), (m01, b, m12), (m12, c, m20), (m01, m12, m20))):
        for leaf in leaves(child, *tri):
            yield leaf


LEAF = {state: encode(state) for state in (NONE, ENFORCER, BLOCKER)}


# --------------------------------------------------------------------------
# Painter


# The arithmetic below is done on whole arrays of points (n x 3).

GROUP = 16  # neighbouring samples or segments that are looked at together first
PAIRS = 1 << 18  # pairs measured at a time


def _dots(a, b):
    return a[:, 0] * b[:, 0] + a[:, 1] * b[:, 1] + a[:, 2] * b[:, 2]


def _dists2(p, q):
    d = p - q
    return _dots(d, d)


def _segment_dists2(p, a, b):
    """Squared distance of each point to its segment ab."""
    d, from_a = b - a, p - a
    size = _dots(d, d)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(size > 0.0, np.clip(_dots(from_a, d) / size, 0.0, 1.0), 0.0)
    e = from_a - t[:, None] * d
    return _dots(e, e)


def _closest_points(p, a, b, c):
    """closest_point_on_triangle of each point and its triangle."""
    ab, ac = b - a, c - a
    ap, bp, cp = p - a, p - b, p - c
    d1, d2, d3, d4, d5, d6 = (_dots(side, to) for to in (ap, bp, cp) for side in (ab, ac))
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    den, edge = va + vb + vc, (d4 - d3) + (d5 - d6)
    zero = np.zeros(len(p))
    with np.errstate(divide="ignore", invalid="ignore"):
        cases = (  # the first that holds counts: where it holds, and how far to go along ab, ac and bc
            ((d1 <= 0.0) & (d2 <= 0.0), zero, zero),
            ((d3 >= 0.0) & (d4 <= d3), zero + 1.0, zero),
            ((vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0), np.where(d1 != d3, d1 / (d1 - d3), 0.0), zero),
            ((d6 >= 0.0) & (d5 <= d6), zero, zero + 1.0),
            ((vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0), zero, np.where(d2 != d6, d2 / (d2 - d6), 0.0)),
        )
        v = np.select([on for on, _, _ in cases], [v for _, v, _ in cases], np.where(den != 0.0, vb / den, 0.0))
        w = np.select([on for on, _, _ in cases], [w for _, _, w in cases], np.where(den != 0.0, vc / den, 0.0))
        q = a + ab * v[:, None] + ac * w[:, None]
        on_bc = (va <= 0.0) & (d4 - d3 >= 0.0) & (d5 - d6 >= 0.0) & ~np.any([on for on, _, _ in cases], axis=0)
        along = np.where(edge != 0.0, (d4 - d3) / edge, 0.0)
    for where, corner in ((cases[1][0] & ~cases[0][0], b), (cases[3][0] & ~(cases[0][0] | cases[1][0] | cases[2][0]), c)):
        q[where] = corner[where]
    q[on_bc] = b[on_bc] + along[on_bc, None] * (c[on_bc] - b[on_bc])
    return q


def _near_pairs(lo, hi, tri_lo, tri_hi):
    """(item, triangle) numbers of the boxes lo..hi (neighbours in a row) and the triangles' boxes that touch, in
    blocks of about PAIRS."""
    inside = np.flatnonzero(((tri_hi >= lo.min(axis=0)) & (tri_lo <= hi.max(axis=0))).all(axis=1))
    tri_lo, tri_hi = tri_lo[inside], tri_hi[inside]
    found, size = [], 0
    for start in range(0, len(lo), GROUP):
        glo, ghi = lo[start:start + GROUP], hi[start:start + GROUP]
        near = np.flatnonzero(((tri_hi >= glo.min(axis=0)) & (tri_lo <= ghi.max(axis=0))).all(axis=1))
        item, t = np.nonzero(((tri_hi[near] >= glo[:, None]) & (tri_lo[near] <= ghi[:, None])).all(axis=2))
        found.append((item + start, inside[near[t]]))
        size += len(item)
        if size > PAIRS:
            yield tuple(np.concatenate(part) for part in zip(*found))
            found, size = [], 0
    if size:
        yield tuple(np.concatenate(part) for part in zip(*found))


class SeamPainter:
    """Paints seam lines onto meshes as Orca seam enforcers.

    width: width of the painted strip on the surface. Orca counts a perimeter point as enforced when painting is
        within one line width of it, so a strip about one line wide is enough.
    snap: how far a line may be from the surface and still be snapped onto it (variants with other tolerances
        move the surface a little).
    min_share: a line is used on a part only when at least this share of it is within snap of the part, so a line
        drawn on one part does not paint the part next to it where they touch.
    """

    def __init__(self, lines, width=0.6, snap=1.0, min_share=0.5):
        if width <= 0 or snap < 0:
            raise ValueError("width must be above 0 and snap 0 or more")
        self.lines = [line for line in lines if line.segments]
        self.radius = width / 2.0
        self.snap = snap
        self.min_share = min_share
        self.step = min(0.25, self.radius)
        self.leaf2 = (LEAF_SHARE * width) ** 2
        self.used = {line.name: 0 for line in self.lines}  # parts each line was painted on

    def _samples(self, lines):
        """Points along the lines' segments: (points, the line each is on, whether the next one is on the same
        segment), lines as their numbers."""
        points, owners, joined = [], [], []
        for number, line in enumerate(lines):
            for a, b in line.segments:
                n = max(1, int(math.ceil(math.sqrt(_dist2(a, b)) / self.step)))
                t = np.arange(n + 1)[:, None] / n
                points.append(np.array(a) + (np.array(b) - np.array(a)) * t)
                owners.append(np.full(n + 1, number))
                joined.append(np.arange(n + 1) < n)
        return np.concatenate(points), np.concatenate(owners), np.concatenate(joined)

    def paint(self, verts, tris, label=""):
        """Seam painting for an indexed mesh (flat x, y, z list and flat triangle index list).

        Returns a SeamResult, or None when no seam line lies on this mesh."""
        lines = [line for line in self.lines if line.applies_to(label)]
        if not lines or not len(tris):
            return None
        samples, owners, joined = self._samples(lines)
        corners = np.asarray(tris).reshape(-1, 3)
        points = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
        box = [points[corners[:, k]] for k in range(3)]
        lo, hi = np.minimum(np.minimum(*box[:2]), box[2]), np.maximum(np.maximum(*box[:2]), box[2])

        # 1. Snap every sample to its closest point on the surface.
        snapped = np.zeros_like(samples)
        best = np.full(len(samples), np.inf)
        pad = self.snap * (1.0 + 1e-9) + 1e-9
        for s, t in _near_pairs(samples - pad, samples + pad, lo, hi):
            q = _closest_points(samples[s], *(points[corners[t, k]] for k in range(3)))
            d2 = _dists2(samples[s], q)
            order = np.lexsort((t, d2, s))  # of triangles just as close, the first one
            order = order[np.concatenate(([True], np.diff(s[order]) != 0))]
            order = order[(d2[order] <= self.snap * self.snap) & (d2[order] < best[s[order]])]
            snapped[s[order]], best[s[order]] = q[order], d2[order]
        on = np.isfinite(best)

        # 2. Lines that lie on this mesh, and the snapped segments of each.
        share = np.bincount(owners, on, len(lines)) / np.bincount(owners, minlength=len(lines))
        used = (share >= self.min_share) & (share > 0)
        if not used.any():
            return None
        # Neighbouring snapped samples make a segment; a snapped sample next to an unsnapped one a dot.
        first = np.flatnonzero(on & used[owners])
        after = np.where(joined[first] & on[np.minimum(first + 1, len(on) - 1)], first + 1, first)
        begin, end = snapped[first], snapped[after]

        # 3. Paint a strip of the strip width along the snapped segments.
        pad = self.radius * (1.0 + 1e-9) + 1e-9
        strings = {}
        pairs = list(_near_pairs(np.minimum(begin, end) - pad, np.maximum(begin, end) + pad, lo, hi))
        if pairs:
            segs, t = (np.concatenate(part) for part in zip(*pairs))
            near, where = np.unique(t, return_inverse=True)
            texts = self._texts([points[corners[near, k]] for k in range(3)], where.reshape(-1), segs, begin, end)
            strings = {number: text for number, text in zip(near.tolist(), texts) if text != LEAF[NONE]}
        names = [(line.name, float(part)) for line, part, use in zip(lines, share, used) if use]
        for name, _ in names:
            self.used[name] += 1
        return SeamResult(strings, names)

    def _texts(self, abc, node, seg, begin, end, depth=0):
        """The paint string of each triangle abc (three arrays of corners). node, seg: pairs of a triangle and a
        segment begin..end that may reach it."""
        a, b, c = abc
        r2 = self.radius * self.radius
        states = np.full(len(a), NONE)
        cen = (a + b + c) / 3.0
        reach = np.sqrt(np.maximum(np.maximum(_dists2(cen, a), _dists2(cen, b)), _dists2(cen, c))) + self.radius
        whole = np.ones(len(seg), dtype=bool)
        for p in abc:
            whole &= _segment_dists2(p[node], begin[seg], end[seg]) <= r2
        away = _segment_dists2(cen[node], begin[seg], end[seg])
        near = away <= (reach * reach)[node]
        small = np.maximum(np.maximum(_dists2(a, b), _dists2(b, c)), _dists2(c, a)) <= self.leaf2
        if depth >= MAX_DEPTH:
            small[:] = True
        states[node[small[node] & (away <= r2)]] = ENFORCER
        states[node[whole]] = ENFORCER  # a capsule is convex: the whole triangle is inside it
        split = np.zeros(len(a), dtype=bool)
        split[node[near]] = True
        split &= ~small & (states == NONE)
        texts = [LEAF[state] for state in states.tolist()]
        which = np.flatnonzero(split)
        if not len(which):
            return texts
        a, b, c = (p[which] for p in abc)
        m01, m12, m20 = (a + b) * 0.5, (b + c) * 0.5, (c + a) * 0.5
        # The children of a triangle stand next to each other, in Orca's order
        kids = [np.stack(four, axis=1).reshape(-1, 3) for four in
                ((a, m01, m12, m01), (m01, b, c, m12), (m20, m12, m20, m20))]
        near &= split[node]
        number = np.cumsum(split) - 1
        kid = (4 * number[node[near]][:, None] + np.arange(4)).reshape(-1)
        below = self._texts(kids, kid, np.repeat(seg[near], 4), begin, end, depth + 1)
        for i, parent in enumerate(which.tolist()):
            four = below[4 * i:4 * i + 4]
            texts[parent] = four[0] if len(four[0]) == 1 and four.count(four[0]) == 4 else "".join(four) + "3"
        return texts
