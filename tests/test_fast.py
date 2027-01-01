"""Tests for fast.py: the same results, byte for byte, as the plain Python code it stands in for. Needs numpy:

    python -I tests/test_fast.py
"""
import math
import os
import random
import struct
import sys
import tempfile
import unittest
import zipfile
from array import array

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "orca_3mf"))

import build3mf  # noqa: E402
import fast  # noqa: E402
import reload3mf  # noqa: E402


class SameAsPlainTest(unittest.TestCase):
    def plain(self, function, *args):
        """What function gives without numpy."""
        reload3mf.fast = None
        try:
            return function(*args)
        finally:
            reload3mf.fast = fast

    def test_numbers_are_written_like_python_writes_them(self):
        rnd = random.Random(3)
        values = [0.0, -0.0, 1.0, -1.0, 10.0, 0.1, 0.5, 100.0, 1e-4, 9.9999e-5, 1e-7, -3e-12, 999998.9, 999999.0, 1e6,
                  -2.5e8, 1e30, 99999.9921875, 9.99999999, 0.000123456789, 123456.789, 1 / 3]
        values += [rnd.uniform(-1, 1) * 10 ** rnd.uniform(-6, 7) for _ in range(60000)]
        values += [rnd.randrange(-4000, 4000) / 16 for _ in range(3000)]  # short ones
        values += [struct.unpack("<f", struct.pack("<I", rnd.getrandbits(32)))[0] for _ in range(20000)]
        values = [v for v in values if math.isfinite(v)]
        verts = array("f", values[:len(values) // 3 * 3])
        tris = array("I", [0, 9, 10, 999, 1000, 999999, 1000000, 4294967295, 5]
                     + [rnd.randrange(10 ** rnd.randrange(1, 9)) for _ in range(150000)])
        extras = {0: {"paint_seam": "4", "paint_supports": "8"}, 7: {}, 32767: {"paint_seam": "40003"},
                  32768: {"paint_seam": "8"}, len(tris) // 3 - 1: {"paint_seam": "4"}}
        for mesh in (reload3mf.Mesh(verts, tris), reload3mf.Mesh(verts, array("I", [0, 1, 2])),
                     reload3mf.Mesh(array("d", verts), tris)):
            for more in (None, {k: v for k, v in extras.items() if k < mesh.triangle_count}):
                self.assertTrue(reload3mf.mesh_bytes(mesh, "   ", more)
                                == reload3mf.mesh_xml(mesh, "   ", more).encode())

    def test_stls_are_read_and_moved_the_same(self):
        rnd = random.Random(5)
        corners = [tuple(rnd.choice((0.0, -0.0, 1.5, rnd.random())) for _ in range(3)) for _ in range(400)]
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.stl")
            with open(path, "wb") as f:
                f.write(bytes(80) + struct.pack("<I", 3000))
                for _ in range(3000):
                    picked = [c for k in range(3) for c in rnd.choice(corners)]  # some with two equal corners
                    f.write(struct.pack("<12fH", 0, 0, 1, *picked, rnd.randrange(3)))
            new, dropped = reload3mf.read_stl(path)
            old, old_dropped = self.plain(reload3mf.read_stl, path)
        self.assertGreater(dropped, 0)
        self.assertEqual(dropped, old_dropped)
        self.assertEqual((new.verts.tobytes(), new.tris), (old.verts.tobytes(), old.tris))
        self.assertEqual(new.bbox(), self.plain(old.bbox))
        move = (0.1, -7.3, 1e-3)
        self.assertEqual(new.translated(move).verts.tobytes(), self.plain(old.translated, move).verts.tobytes())

    def test_points_with_the_same_mix_stay_apart(self):
        keys = fast.np.array([[1, 2, 3], [4, 5, 6], [1, 2, 3], [7, 8, 9]], dtype=fast.np.uint32)
        sort = fast.np.argsort
        fast.np.argsort = lambda mixed: (mixed.fill(0), sort(mixed))[1]
        try:
            number, first = fast._first_seen(keys)
        finally:
            fast.np.argsort = sort
        self.assertEqual((number.tolist(), first.tolist()), ([0, 1, 0, 2], [0, 1, 3]))


class ZipTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "a.zip")

    def test_files_come_back_as_they_were(self):
        rnd = random.Random(1)
        files = {"empty": b"", "small": b"abc", "block": bytes(fast.BLOCK), "large/text": b"".join(
            b'<vertex x="%d"/>\n' % rnd.randrange(10 ** 6) for _ in range(120000)), "noise": rnd.randbytes(fast.BLOCK + 1)}
        with fast.ZipWriter(self.path) as z:
            for name, data in files.items():
                z.add(name, data)
        with zipfile.ZipFile(self.path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist(), list(files))
            for name, data in files.items():
                self.assertEqual(z.read(name), data, name)

    def test_a_damaged_file_is_found(self):
        with fast.ZipWriter(self.path) as z:
            z.add("a.txt", b"0123456789" * 10000)
        build3mf._check(self.path, [])
        with open(self.path, "r+b") as f:
            f.seek(60)
            byte = f.read(1)[0]
            f.seek(60)
            f.write(bytes([byte ^ 0x55]))
        with self.assertRaisesRegex(reload3mf.ReloadError, "damaged at a.txt"):
            build3mf._check(self.path, [])

    def test_lines_of_meshes_are_counted_and_cut_out(self):
        mesh = reload3mf.Mesh(array("f", range(12)), array("I", [0, 1, 2, 1, 2, 3]))
        data = build3mf._sub_model([(1, mesh, {}, None), (2, mesh, {}, None)])
        rest, verts, tris = build3mf._without_lines(data)
        self.assertEqual((verts, tris), (8, 4))
        self.assertNotIn(b"<vertex ", rest)
        build3mf.ET.fromstring(rest)
        self.assertEqual(build3mf._without_lines(data[:data.rindex(b"</triangles>")])[1:], (8, 2))


if __name__ == "__main__":
    unittest.main()
