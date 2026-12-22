"""Tests for supports.py (marked faces to Orca support painting). Needs numpy, not Blender (Blender's own Python has it):

    python -I tests/test_supports.py
"""
import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "orca_3mf"))

import reload3mf  # noqa: E402
import seams  # noqa: E402
import supports  # noqa: E402
from supports import BLOCKER, ENFORCER, NONE, combine  # noqa: E402


def SupportPainter(faces, snap=1.0):
    """The painter of faces made by face()."""
    points, owners, states = [], [], []
    for number, (_, tris, state) in enumerate(faces):
        states.append(state)
        for tri in tris:
            owners.append(number)
            points += tri
    return supports.SupportPainter(supports.Faces(points, range(len(points)), owners, states), snap)


def quad(x0, x1, y0, y1, z=0.0, up=True):
    points = [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]
    return points if up else points[::-1]


def face(points, state):
    """One face for SupportPainter, cut into triangles from its first corner."""
    points = [tuple(map(float, p)) for p in points]
    return points, [(points[0], points[i], points[i + 1]) for i in range(1, len(points) - 1)], state


def box(size, states=None):
    """The six faces of a box around the origin, size half as wide: {'+z': points}, as SupportPainter faces."""
    s = size
    sides = {
        "+z": [(-s, -s, s), (s, -s, s), (s, s, s), (-s, s, s)], "-z": [(-s, s, -s), (s, s, -s), (s, -s, -s), (-s, -s, -s)],
        "+x": [(s, -s, -s), (s, s, -s), (s, s, s), (s, -s, s)], "-x": [(-s, s, -s), (-s, -s, -s), (-s, -s, s), (-s, s, s)],
        "+y": [(s, s, -s), (-s, s, -s), (-s, s, s), (s, s, s)], "-y": [(-s, -s, -s), (s, -s, -s), (s, -s, s), (-s, -s, s)]}
    return [face(points, (states or {}).get(name, NONE)) for name, points in sides.items()]


def mesh(faces):
    """(flat verts, flat tris) of faces."""
    verts, tris = [], []
    for _, cut, _ in faces:
        for tri in cut:
            for p in tri:
                tris.append(len(verts) // 3)
                verts += p
    return verts, tris


def areas(result, verts, tris):
    """{state: painted area} of a result."""
    total = {}
    for t, text in (result.strings if result else {}).items():
        a, b, c = (tuple(verts[3 * i:3 * i + 3]) for i in tris[3 * t:3 * t + 3])
        for state, (p, q, r) in seams.leaves(seams.decode(text), a, b, c):
            u, v = seams._sub(q, p), seams._sub(r, p)
            n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            total[state] = total.get(state, 0.0) + 0.5 * seams._dot(n, n) ** 0.5
    return total


class SupportPainterTest(unittest.TestCase):
    def test_the_same_mesh_gets_whole_triangles(self):
        faces = box(10, {"-z": ENFORCER, "+x": BLOCKER})
        verts, tris = mesh(faces)
        result = SupportPainter(faces).paint(verts, tris)
        self.assertEqual(result.strings, {2: "4", 3: "4", 4: "8", 5: "8"})
        self.assertEqual((result.supports, result.blockers), (2, 2))
        self.assertEqual(result.note("Knob"), "support on 2 triangles, support blocker on 2 triangles from Knob")

    def test_other_tolerances_get_the_same_faces(self):
        painter = SupportPainter(box(10, {"-z": ENFORCER}), snap=1.0)
        for size in (9.7, 10.3):
            verts, tris = mesh(box(size))
            result = painter.paint(verts, tris)
            self.assertEqual(sorted(result.strings), [2, 3], size)  # the bottom, not the walls around it
            self.assertAlmostEqual(areas(result, verts, tris)[ENFORCER], (2 * size) ** 2, delta=30)
        self.assertIsNone(painter.paint(*mesh(box(12))))  # further than the snap distance

    def test_a_mark_ends_at_its_face(self):
        # The left half is marked; the STL has the whole square as one face, a little above
        faces = [face(quad(-10, 0, -10, 10), ENFORCER), face(quad(0, 10, -10, 10), NONE)]
        verts, tris = mesh([face(quad(-10, 10, -10, 10, z=0.3), NONE)])
        result = SupportPainter(faces).paint(verts, tris)
        self.assertAlmostEqual(areas(result, verts, tris)[ENFORCER], 200, delta=4)

    def test_a_helper_ends_at_its_outer_edge_and_may_face_either_way(self):
        verts, tris = mesh([face(quad(-10, 10, -10, 10), NONE)])
        for up in (True, False):
            helper = [face(quad(-3, 3, -2, 2, z=0.2, up=up), ENFORCER)]
            result = SupportPainter(helper).paint(verts, tris)
            self.assertAlmostEqual(areas(result, verts, tris)[ENFORCER], 24, delta=1.5)

    def test_a_thin_wall_is_painted_on_the_marked_side(self):
        wall = [face(quad(-5, 5, -5, 5, z=0.4), NONE), face(quad(-5, 5, -5, 5, z=0, up=False), ENFORCER)]
        ring = [(-5, -5), (5, -5), (5, 5), (-5, 5), (-5, -5)]
        wall += [face([(*p, 0), (*q, 0), (*q, 0.4), (*p, 0.4)], NONE) for p, q in zip(ring, ring[1:])]
        self.assertEqual(SupportPainter(wall).paint(*mesh(wall)).strings, {2: "4", 3: "4"})

    def test_combine_puts_one_over_the_other(self):
        verts, tris = mesh([face(quad(-10, 10, -10, 10), NONE)])
        under = SupportPainter([face(quad(-10, 10, -10, 10), ENFORCER)]).paint(verts, tris)
        over = SupportPainter([face(quad(-3, 3, -2, 2), BLOCKER)]).paint(verts, tris)
        area = areas(combine(over, under), verts, tris)
        self.assertAlmostEqual(area[BLOCKER], 24, delta=1.5)
        self.assertAlmostEqual(area[ENFORCER] + area[BLOCKER], 400, places=3)
        self.assertEqual(combine(under, over).strings, under.strings)

    def test_nothing_marked_paints_nothing(self):
        faces = box(10)
        self.assertIsNone(SupportPainter(faces).paint(*mesh(faces)))
        self.assertIsNone(SupportPainter([]).paint(*mesh(faces)))


class SavedMarksTests(unittest.TestCase):
    """The marks Combi Export saves in an STL."""

    HEAD = b"Batch STL Fast Export orca_support"

    def write(self, marks, head=HEAD, extra=b""):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "part.stl")
        a, b, c, d = (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)
        shapes = [(a, b, c), (a, a, d), (a, c, d), (b, c, d)]  # the second one has two equal corners
        with open(path, "wb") as f:
            f.write(head.ljust(80, b"\0") + struct.pack("<I", len(shapes)))
            for shape, mark in zip(shapes, marks):
                f.write(struct.pack("<12fH", 0, 0, 0, *(v for p in shape for v in p), mark))
            f.write(extra)
        return path

    def test_marks_follow_the_triangles_the_build_reads(self):
        path = self.write([0, 1, 1, 2])
        mesh, dropped = reload3mf.read_stl(path)
        self.assertEqual((mesh.triangle_count, dropped), (3, 1))
        saved = supports.saved_marks(path)
        self.assertEqual(saved.trees, {1: 1, 2: 2})
        self.assertEqual(saved.paint(mesh.verts, mesh.tris).strings, {1: "4", 2: "8"})

    def test_no_marks_and_not_saved_are_told_apart(self):
        self.assertEqual(supports.saved_marks(self.write([0, 0, 0, 0])).trees, {})
        self.assertIsNone(supports.saved_marks(self.write([1, 1, 1, 1], head=b"Batch STL Fast Export")))
        self.assertIsNone(supports.saved_marks(self.write([1, 1, 1, 1], extra=b"x")))
        self.assertIsNone(supports.saved_marks("missing.stl"))


if __name__ == "__main__":
    unittest.main()
