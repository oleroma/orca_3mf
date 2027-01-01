"""Tests for the Orca tab in Blender. Run under Blender itself, since the bpy module is only available inside
Blender (Blender 5.2 or newer):

    blender -b -P tests/test_blender.py

Grip.blend is not opened. Each test builds a box part and writes its STL like Combi Export does (world space), sets
up a project with the tab's operators and properties, and presses Build or Import.
"""
import atexit
import math
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(os.path.dirname(HERE), "orca_3mf")
ROOT = os.path.dirname(HERE)

# Keep Blender's user folders out of the real ones, and no __pycache__ in the repository
_USER = tempfile.mkdtemp(prefix="orca_reload_test_")
atexit.register(shutil.rmtree, _USER, ignore_errors=True)
os.environ["BLENDER_USER_RESOURCES"] = _USER
sys.dont_write_bytecode = True

import bpy  # noqa: E402
import bmesh  # noqa: E402  (comes with bpy)
import addon_utils  # noqa: E402  (comes with bpy)

sys.path.insert(0, HERE)
import test_reload as fixtures  # noqa: E402
from test_build import make_template  # noqa: E402

REPO_MODULE = "orca_test"
ADDON = f"bl_ext.{REPO_MODULE}.orca_3mf"


def enable_addon():
    """Stages the add-on at the folder name Blender expects and enables it from there.

    Blender finds an extension at <repo>/<id>/. Stage a clean copy there (without __pycache__) so the test
    does not depend on how the checkout is registered in Blender.
    """
    bpy.context.preferences.use_preferences_save = False
    repos = bpy.context.preferences.extensions.repos
    if not any(r.module == REPO_MODULE for r in repos):
        repo_dir = tempfile.mkdtemp(prefix="orca_3mf_repo_")
        atexit.register(shutil.rmtree, repo_dir, ignore_errors=True)
        shutil.copytree(EXT_DIR, os.path.join(repo_dir, "orca_3mf"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        repos.new(name=REPO_MODULE, module=REPO_MODULE, custom_directory=repo_dir, source='USER')
    if addon_utils.enable(ADDON, default_set=True, handle_error=None) is None:
        raise RuntimeError(f"could not enable {ADDON}")


def mesh_object(name, verts, edges=(), faces=(), location=(0, 0, 0)):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, list(edges), list(faces))
    obj = bpy.data.objects.new(name, me)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def curve_object(name, points, bezier=True):
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    spline = cu.splines.new('BEZIER' if bezier else 'POLY')
    if bezier:
        spline.bezier_points.add(len(points) - 1)
        for bp, p in zip(spline.bezier_points, points):
            bp.co = p
            bp.handle_left_type = bp.handle_right_type = 'VECTOR'
    else:
        spline.points.add(len(points) - 1)
        for sp, p in zip(spline.points, points):
            sp.co = (*p, 1.0)
    obj = bpy.data.objects.new(name, cu)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def list_action(level, action):
    assert bpy.ops.orca_reload.list_action(level=level, action=action) == {'FINISHED'}


def props_placed(part):
    return sum(1 for c in part.instances if c.placed)


class _NullLayout:
    """Takes any layout call (UIList rows drawn outside a window)."""

    def __getattr__(self, name):
        return lambda *args, **kwargs: _NullLayout()

    def __setattr__(self, name, value):
        pass


class OrcaTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_homefile(use_empty=True)
        enable_addon()

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        # The part: a 10 mm box with its top face at z = 10, exported to stl/GripV/parts/box.stl
        verts, tris = fixtures.box((10, 10, 10), center=(30, -40, 5))
        self.part = mesh_object("box", verts, faces=tris)
        self.stl = os.path.join(self.dir, "stl", "GripV", "parts", "box.stl")
        fixtures.write_stl(self.stl, (verts, tris))
        self.template = os.path.join(self.dir, "printer.3mf")
        make_template(self.template)
        settings = bpy.context.scene.orca_reload
        settings.projects.clear()
        settings.stl_root = os.path.join(self.dir, "stl")
        settings.project_root = os.path.join(self.dir, "orca")
        settings.builds_root = ""
        bpy.context.window_manager.orca_reload_log.clear()

    def add_project(self, name="GripV_parts", plates=1):
        settings = bpy.context.scene.orca_reload
        list_action('PROJECT', 'ADD')
        project = settings.projects[settings.project_index]
        project.name = name
        project.folder = "GripV"
        project.stl_folder = "GripV"
        project.template = self.template
        project.overwrite = True  # rebuild in place; test_builds_are_numbered_unless_overwrite_is_on checks off
        for _ in range(plates - 1):
            list_action('PLATE', 'ADD')
        return project

    def add_part(self, path="parts/box.stl", **values):
        list_action('PART', 'ADD')  # without the file browser: an empty part
        project = bpy.context.scene.orca_reload.projects[bpy.context.scene.orca_reload.project_index]
        plate = project.plates[project.plate_index]
        part = plate.parts[plate.part_index]
        part.path = path
        part.name = os.path.basename(path)
        for key, value in values.items():
            setattr(part, key, value)
        return part

    def build(self, index=0):
        self.assertEqual(bpy.ops.orca_reload.build(index=index), {'FINISHED'})
        return bpy.data.texts["Orca build report"].as_string()

    def out(self):
        return os.path.join(self.dir, "orca", "GripV", "GripV_parts.3mf")

    def painted_triangles(self, attribute="paint_seam"):
        with zipfile.ZipFile(self.out()) as z:
            name = [n for n in z.namelist() if n.startswith("3D/Objects/")][0]
            tris = re.findall(r"<triangle ([^>]*)/>", z.read(name).decode())
        return [i for i, t in enumerate(tris) if attribute in t]

    def top_face(self):
        """Indices of the STL's triangles on the top face (z = 10)."""
        mesh, _ = fixtures.orca_reload.read_stl(self.stl)
        return [t for t in range(mesh.triangle_count)
                if all(abs(mesh.verts[3 * mesh.tris[3 * t + k] + 2] - 10) < 1e-6 for k in range(3))]

    def test_build_writes_the_project_with_its_seam(self):
        self.add_project()
        seam = curve_object("SeamTop", [(26, -40, 10), (30, -40, 10.2), (34, -40, 10)])
        self.add_part(seam=seam, copies=3)
        report = self.build()
        self.assertIn("(new)", report)
        self.assertIn("seam on 2 triangles from SeamTop 100%", report)
        self.assertEqual(self.painted_triangles(), self.top_face())
        with zipfile.ZipFile(self.out()) as z:
            self.assertEqual(z.read("3D/3dmodel.model").decode().count("<item "), 3)
        log = [item.text for item in bpy.context.window_manager.orca_reload_log]
        self.assertTrue(log and log[0].endswith("(new)"))

    def test_build_all_skips_unticked_and_reports_problems(self):
        self.add_project()
        self.add_part()
        other = self.add_project("other")
        other.template = ""  # no printer settings: not written
        self.add_part()
        third = self.add_project("third")
        third.use = False
        self.assertEqual(bpy.ops.orca_reload.build(), {'FINISHED'})
        report = bpy.data.texts["Orca build report"].as_string()
        self.assertTrue(os.path.isfile(self.out()))
        self.assertIn("no printer settings", report)
        self.assertNotIn("third", report)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "orca", "GripV", "other.3mf")))

    def test_marked_edges_hidden_guide_and_edge_attribute(self):
        self.add_project()
        # An edges-only mesh on the front face (y = -45), hidden with the eye icon
        guide = mesh_object("SeamFront", [(26, -45, 5), (34, -45, 5)], edges=[(0, 1)])
        guide.hide_set(True)
        self.add_part(seam=guide)
        # A mesh with faces: only its marked edge counts (a strip along the right face, x = 35)
        strip = mesh_object("SeamRight", [(35, -44, 2), (35, -36, 2), (35, -36, 2.5), (35, -44, 2.5)],
                            faces=[(0, 1, 2, 3)])
        strip.data.edges[0].use_seam = True
        self.add_part(seam=strip)
        # Geometry Nodes style: a boolean edge attribute
        gn = mesh_object("SeamGN", [(35, -44, 2), (35, -36, 2), (35, -36, 2.5), (35, -44, 2.5)],
                         faces=[(0, 1, 2, 3)])
        gn.data.attributes.new("orca_seam", 'BOOLEAN', 'EDGE').data[0].value = True
        self.add_part(seam=gn)
        report = self.build()
        for name in ("SeamFront", "SeamRight", "SeamGN"):
            self.assertIn("from %s 100%%" % name, report)
        self.assertTrue(guide.hide_get())

    def test_seam_problems_stop_the_build(self):
        self.add_project()
        sheet = mesh_object("Sheet", [(35, -44, 2), (35, -36, 2), (35, -36, 8)], faces=[(0, 1, 2)])
        self.add_part(seam=sheet)
        report = self.build()
        self.assertIn("seam Sheet has faces but no edges marked as seam", report)
        self.assertFalse(os.path.exists(self.out()))
        # A line away from the part is written, with a warning
        sheet.data.edges[0].use_seam = True
        stray = curve_object("Stray", [(100, 0, 0), (110, 0, 0)])
        bpy.context.scene.orca_reload.projects[0].plates[0].parts[0].seam = stray
        report = self.build()
        self.assertIn("seam line Stray is not on this part", report)
        self.assertTrue(os.path.exists(self.out()))

    def bottom_faces(self, obj):
        return [p.index for p in obj.data.polygons if all(abs(obj.data.vertices[v].co.z) < 1e-6 for v in p.vertices)]

    def test_faces_marked_on_the_object_are_painted_as_support(self):
        self.add_project()
        part = self.add_part()
        self.assertIn("no support marks read for box.stl: Combi Export is not installed", self.build())
        part.source = self.part
        self.assertNotIn("no support marks read", self.build())
        # The buttons, in Edit Mode
        bottom = self.bottom_faces(self.part)
        self.assertFalse(bpy.ops.orca_reload.mark_support.poll())
        bpy.context.view_layer.objects.active = self.part
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(self.part.data)
        bm.faces.ensure_lookup_table()
        for i in bottom:
            bm.faces[i].select_set(True)
        self.assertEqual(bpy.ops.orca_reload.mark_support(mark='SUPPORT'), {'FINISHED'})
        report = self.build()  # still in Edit Mode
        self.assertIn("support on 2 triangles from box", report)
        self.assertEqual(self.painted_triangles("paint_supports"), bottom)
        bpy.ops.mesh.select_all(action='DESELECT')
        self.assertEqual(bpy.ops.orca_reload.mark_support(mark='SUPPORT', select=True), {'FINISHED'})
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertEqual([p.index for p in self.part.data.polygons if p.select], bottom)
        self.assertEqual([d.value for d in self.part.data.attributes["orca_support"].data],
                         [int(p.index in bottom) for p in self.part.data.polygons])
        # A seam on the same part stays next to it
        part.source.orca_reload_setup.seam = curve_object("SeamTop", [(26, -40, 10), (34, -40, 10)])
        self.build()
        self.assertEqual((self.painted_triangles(), self.painted_triangles("paint_supports")),
                         (self.top_face(), bottom))
        # The log says when supports are off
        project = bpy.context.scene.orca_reload.projects[0]
        self.part.orca_reload_setup.orca_object = '[["enable_support", "0"]]'
        self.assertIn("supports are off", self.build())
        self.part.orca_reload_setup.orca_object = '[["enable_support", "1"]]'
        self.assertNotIn("supports are off", self.build())
        self.assertEqual(len(project.plates[0].parts), 1)
        # Cleared: nothing is painted
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.orca_reload.mark_support(mark='NONE')
        bpy.ops.object.mode_set(mode='OBJECT')
        self.build()
        self.assertEqual(self.painted_triangles("paint_supports"), [])

    def test_build_links_parts_to_their_objects_through_combi(self):
        scene = bpy.context.scene
        for d in self.part.data.attributes.new("orca_support", 'BOOLEAN', 'FACE').data:
            d.value = True
        other = os.path.join(self.dir, "stl", "GripV", "parts", "by_hand.stl")
        shutil.copy(self.stl, other)
        self.fake_combi([("GripV/parts", "box.stl", self.part)])
        project = self.add_project()  # no Combi preset picked
        part = self.add_part(angle=math.radians(90))
        hand = self.add_part(path="parts/by_hand.stl")
        report = self.build()
        self.assertIn("linked to object box: box.stl", report)
        self.assertIn("support on 12 triangles from box", report)
        self.assertIn("no support marks read for by_hand.stl", report)
        self.assertEqual((part.source, part.own, hand.source), (self.part, False, None))
        self.assertAlmostEqual(self.part.orca_reload_setup.angle, math.radians(90), places=5)
        # Set up differently from what the object has by now: linked, and it keeps its own
        third = self.add_part(up=(0, -1, 0))
        report = self.build()
        self.assertIn("kept as its own setup", report)
        self.assertEqual((third.source, third.own, tuple(third.up)), (self.part, True, (0, -1, 0)))
        self.assertNotIn("linked to object", self.build())
        # Two presets writing one file from different objects: not guessed
        other_preset = scene.batch_stl_presets.add()
        other_preset.uid = other_preset.name = "u2"
        self.addCleanup(scene.batch_stl_presets.clear)
        cutter = mesh_object("cutter", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], faces=[(0, 1, 2)])
        targets = sys.modules["bl_ext.fake.combi_export.targets"]
        targets.iter_export_objects = lambda scene, preset, ovrs: [
            (0, None, ("GripV/parts", "by_hand.stl"), self.part if preset.uid == "u1" else cutter, [])]
        self.assertIn("from different objects (box, cutter)", self.build())
        self.assertIsNone(hand.source)
        project.combi_preset = "u2"  # the project's own preset decides
        self.assertIn("linked to object cutter: by_hand.stl", self.build())
        hand.source = None
        # Combi failing does not stop the build
        def broken(*args):
            raise RuntimeError("no node group")
        targets.iter_export_objects = broken
        self.assertIn("Combi could not list the files of its preset", self.build())
        self.assertTrue(os.path.isfile(self.out()))
        self.assertEqual(len(project.plates[0].parts), 3)

    def test_support_helper_is_painted_over_the_object(self):
        self.add_project()
        part = self.add_part()
        # Without marks a helper is support all over; hidden with the eye icon it still counts
        helper = mesh_object("Pad", [(25, -45, 0), (35, -45, 0), (35, -35, 0), (25, -35, 0)], faces=[(0, 1, 2, 3)])
        helper.hide_set(True)
        part.support = helper
        bottom = self.bottom_faces(self.part)
        self.assertIn("support on 2 triangles from Pad", self.build())
        self.assertEqual(self.painted_triangles("paint_supports"), bottom)
        self.assertTrue(helper.hide_get())
        # Marked as blocker, over the object's own support
        helper.data.attributes.new("orca_support", 'INT', 'FACE').data[0].value = 2
        part.source = self.part
        part.own = True
        for d in self.part.data.attributes.new("orca_support", 'BOOLEAN', 'FACE').data:
            d.value = True  # as Geometry Nodes may write it
        report = self.build()
        self.assertIn("support blocker on 2 triangles from Pad; support on 12 triangles from box", report)
        with zipfile.ZipFile(self.out()) as z:
            name = [n for n in z.namelist() if n.startswith("3D/Objects/")][0]
            text = z.read(name).decode()
        self.assertEqual((text.count('paint_supports="8"'), text.count('paint_supports="4"')), (2, 10))
        # Away from the part: written, with a warning. Unusable: not written
        helper.location.z = -50
        bpy.context.view_layer.update()
        self.assertIn("the support faces of Pad are not on this part", self.build())
        part.support = mesh_object("Line", [(0, 0, 0), (1, 0, 0)], edges=[(0, 1)])
        os.remove(self.out())
        self.assertIn("support object Line has no faces", self.build())
        self.assertFalse(os.path.exists(self.out()))

    def test_support_marks_follow_modifiers_and_a_mirrored_object(self):
        from bl_ext.orca_test.orca_3mf import blender_supports
        from bl_ext.orca_test.orca_3mf.supports import SupportPainter
        bottom = self.bottom_faces(self.part)
        attribute = self.part.data.attributes.new("orca_support", 'INT', 'FACE')
        for i in bottom:
            attribute.data[i].value = 1
        self.part.modifiers.new("Bevel", 'BEVEL').width = 0.5
        self.part.scale.x = -1
        bpy.context.view_layer.update()
        faces, problem = blender_supports.support_faces(self.part, bpy.context)
        self.assertIsNone(problem)
        verts, tris = faces.points.reshape(-1).tolist(), faces.triangles.reshape(-1).tolist()
        result = SupportPainter(faces).paint(verts, tris)
        zs = [verts[3 * tris[3 * t + k] + 2] for t in result.strings for k in range(3)]
        self.assertLess(min(zs), 0.001)
        self.assertLess(max(zs), 0.6)

    def test_nurbs_seam_follows_the_smooth_curve(self):
        from bl_ext.orca_test.orca_3mf import blender_seams
        cu = bpy.data.curves.new("SeamNurbs", 'CURVE')
        cu.dimensions = '3D'
        cu.bevel_depth = 0.5  # ignored: the seam is the bare line
        spline = cu.splines.new('NURBS')
        spline.points.add(3)
        for sp, p in zip(spline.points, [(0, 0, 0), (1, 2, 0), (3, 2, 0), (4, 0, 0)]):
            sp.co = (*p, 1.0)
        spline.order_u, spline.resolution_u, spline.use_endpoint_u = 4, 6, True
        obj = bpy.data.objects.new("SeamNurbs", cu)
        obj.location = (10, 0, 0)
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        curves, objects = len(bpy.data.curves), len(bpy.data.objects)
        line = blender_seams.curve_polylines(obj)[0]
        self.assertEqual((len(bpy.data.curves), len(bpy.data.objects)), (curves, objects))
        self.assertGreater(len(line), 4)
        self.assertEqual(tuple(round(c, 4) for c in line[0]), (10, 0, 0))
        self.assertEqual(tuple(round(c, 4) for c in line[-1]), (14, 0, 0))
        # The smooth curve stays inside the control polygon: it never reaches the control points' y = 2
        self.assertLess(max(p.y for p in line), 1.9)
        self.assertGreater(max(p.y for p in line), 1.0)
        # A closed spline comes back closed
        spline.use_cyclic_u = True
        line = blender_seams.curve_polylines(obj)[0]
        self.assertEqual(tuple(line[0]), tuple(line[-1]))
        self.assertEqual(len(line), len(set(tuple(round(c, 6) for c in p) for p in line)) + 1)

    def test_definition_is_saved_in_the_blend_file(self):
        project = self.add_project(plates=2)
        project.plates[1].gap = 8.5
        seam = curve_object("SeamTop", [(26, -40, 10), (34, -40, 10)], bezier=False)
        self.add_part(seam=seam, up=(0, -1, 0), angle=math.radians(45), copies=2)
        bpy.context.scene.orca_reload.seam_width = 0.8
        path = os.path.join(self.dir, "saved.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
        bpy.ops.wm.open_mainfile(filepath=path)
        settings = bpy.context.scene.orca_reload
        project = settings.projects[0]
        self.assertEqual([p.name for p in project.plates], ["Plate 1", "Plate 2"])
        self.assertAlmostEqual(project.plates[1].gap, 8.5, places=5)
        part = project.plates[1].parts[0]
        self.assertEqual((part.path, part.copies, part.seam.name), ("parts/box.stl", 2, "SeamTop"))
        self.assertEqual(tuple(round(c, 6) for c in part.up), (0, -1, 0))
        self.assertAlmostEqual(part.angle, math.radians(45), places=5)
        self.assertAlmostEqual(settings.seam_width, 0.8, places=5)
        # Saving also wrote <scene name>_preset_3mf.json next to the .blend, like Combi's <scene>_preset.json
        import json
        saved = os.path.join(self.dir, bpy.context.scene.name + "_preset_3mf.json")
        with open(saved, encoding="utf-8") as f:
            data = json.load(f)
        got = data["orca3mf"]["projects"][0]
        self.assertEqual([p["name"] for p in got["plates"]], ["Plate 1", "Plate 2"])
        self.assertEqual(got["plates"][1]["parts"][0]["seam"], "SeamTop")  # an object by its name
        self.assertAlmostEqual(data["orca3mf"]["seam_width"], 0.8, places=5)
        # Ticked off: saving writes none
        os.remove(saved)
        settings.save_json = False
        bpy.ops.wm.save_mainfile(filepath=path)
        self.assertFalse(os.path.exists(saved))

    def test_import_makes_a_project_that_rebuilds_the_file(self):
        self.add_project(plates=2)
        self.add_part(up=(1, 0, 0), angle=math.radians(90), copies=2)
        self.build()
        settings = bpy.context.scene.orca_reload
        settings.projects.remove(0)  # a 3MF not in the tab yet: a new project
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=self.out()), {'FINISHED'})
        imported = settings.projects[settings.project_index]
        self.assertEqual((imported.name, imported.folder, imported.stl_folder), ("GripV_parts.3mf", "GripV",
                                                                               "GripV/parts"))
        self.assertFalse(imported.overwrite)
        imported.overwrite = True
        self.assertEqual(len(imported.plates), 2)
        part = imported.plates[1].parts[0]
        self.assertEqual((part.name, part.path, part.copies), ("box.stl", "box.stl", 2))
        self.assertEqual(tuple(round(c, 6) for c in part.up), (1, 0, 0))
        self.assertAlmostEqual(part.angle, math.radians(90), places=6)
        self.assertEqual(len(imported.plates[0].parts), 0)
        self.assertEqual([c.placed for c in part.instances], [True, True])  # each copy keeps its spot
        self.assertIn("project_settings.config", imported.profiles)
        # The JSON saved with the file names the settings; the settings themselves go into print_profiles
        import json
        from bl_ext.orca_test.orca_3mf import build3mf, props
        imported.plates[1].parts[0].orca_object = json.dumps([["wall_loops", "3"]])
        profiles_before = imported.profiles

        def saved_part(project):
            return project["plates"][1]["parts"][0]
        settings.save_printer = settings.save_filament = True  # off by default: only the process is saved
        # Two projects on the same process with their own changes share one base file
        cfg = json.loads(json.loads(imported.profiles)[build3mf.SETTINGS])
        cfg.update({"print_settings_id": "0.16mm High Quality @BBL A1", "printer_settings_id": "A1",
                    "filament_settings_id": ["PLA tuned"], "wall_loops": "2", "layer_height": "0.16",
                    "nozzle_temperature": ["220"], "inherits_group": ["", "PLA @System", "A1"],
                    "different_settings_to_system": ["", "nozzle_temperature", ""], "wipe_tower_x": ["4"]})
        imported.profiles = json.dumps({build3mf.SETTINGS: json.dumps(cfg)})
        other = settings.projects.add()
        other.name = "hollow"
        cfg.update({"wall_loops": "3", "different_settings_to_system": ["wall_loops", "nozzle_temperature", ""],
                    "wipe_tower_x": ["9", "9"]})
        other.profiles = json.dumps({build3mf.SETTINGS: json.dumps(cfg)})
        written = props.write_saved_json(bpy.context.scene, os.path.join(self.dir, "grip.blend"))
        with open(os.path.join(self.dir, "Scene_preset_3mf.json"), encoding="utf-8") as f:
            projects = json.load(f)["orca3mf"]["projects"]
        saved, hollow = projects[settings.project_index]["profiles"], projects[-1]["profiles"]
        self.assertEqual(sorted(os.path.relpath(p, self.dir).replace(os.sep, "/") for p in written
                                if "print_profiles" in p),
                         ["print_profiles/filament/PLA @System.json", "print_profiles/machine/A1.json",
                          "print_profiles/process/0.16mm High Quality @BBL A1.json"])
        self.assertEqual(saved["process"], {"preset": "0.16mm High Quality @BBL A1",
                                            "base": "0.16mm High Quality @BBL A1",
                                            "file": "print_profiles/process/0.16mm High Quality @BBL A1.json",
                                            "overrides": {}})
        self.assertEqual(hollow["process"]["overrides"], {"wall_loops": "3"})
        self.assertEqual(hollow["process"]["file"], saved["process"]["file"])
        self.assertEqual((hollow["filaments"][0]["preset"], hollow["filaments"][0]["base"],
                          hollow["filaments"][0]["overrides"]), ("PLA tuned", "PLA @System",
                                                                 {"nozzle_temperature": ["220"]}))
        self.assertEqual(hollow["project_settings"]["wipe_tower_x"], ["9", "9"])  # the project's own
        with open(os.path.join(self.dir, saved["process"]["file"]), encoding="utf-8") as f:
            base = json.load(f)
        self.assertEqual((base["type"], base["wall_loops"], base["layer_height"]), ("process", "2", "0.16"))
        self.assertEqual(saved_part(projects[settings.project_index])["orca_object"], {"wall_loops": "3"})
        self.assertEqual(props.write_saved_json(bpy.context.scene, os.path.join(self.dir, "grip.blend")), [])
        # By default only the process preset is saved; the printer is only named
        settings.save_printer = settings.save_filament = False
        props.write_saved_json(bpy.context.scene, os.path.join(self.dir, "grip.blend"))
        with open(os.path.join(self.dir, "Scene_preset_3mf.json"), encoding="utf-8") as f:
            saved = json.load(f)["orca3mf"]["projects"][settings.project_index]["profiles"]
        self.assertIsNone(saved["printer"]["file"])
        self.assertEqual(saved["printer"]["preset"], "A1")
        self.assertTrue(saved["process"]["file"].startswith("print_profiles/process/"))
        settings.projects.remove(len(settings.projects) - 1)
        imported.profiles = profiles_before
        imported.plates[1].parts[0].orca_object = ""
        before = self.items()
        report = self.build(settings.project_index)
        self.assertIn("(rebuilt)", report)
        self.assertEqual(self.items(), before)  # nothing moved
        # Everything Build needs is in the .blend: the 3MF can go
        os.remove(self.out())
        imported.template = ""
        report = self.build(settings.project_index)
        self.assertIn("settings from the import of", report)
        self.assertEqual(self.items(), before)
        # A new copy is nested in free space by the next Build, which records its spot
        part.copies = 3
        self.assertFalse(part.instances[2].placed)
        self.build(settings.project_index)
        self.assertTrue(part.instances[2].placed)
        self.assertEqual(self.items()[:2], before)

    def items(self):
        """The transforms of the build items, in order."""
        with zipfile.ZipFile(self.out()) as z:
            return re.findall(r'<item [^>]*transform="([^"]*)"', z.read("3D/3dmodel.model").decode())

    def test_update_from_3mf_takes_the_newest_build_back(self):
        settings = bpy.context.scene.orca_reload
        project = self.add_project()
        self.add_part(copies=2)
        self.build()
        project.overwrite = False
        self.build()  # orca/3mf_builds/GripV/GripV_parts.3mf
        build = os.path.join(self.dir, "orca", "3mf_builds", "GripV", "GripV_parts.3mf")
        # Moved in Orca: every item 5 mm to the right
        with zipfile.ZipFile(build) as z:
            entries = {n: z.read(n) for n in z.namelist()}

        def shift(m):
            v = m.group(2).split()
            v[9] = repr(float(v[9]) + 5.0)
            return m.group(1) + " ".join(v) + '"'
        entries["3D/3dmodel.model"] = re.sub(r'(<item [^>]*transform=")([^"]*)"', shift,
                                             entries["3D/3dmodel.model"].decode()).encode()
        with zipfile.ZipFile(build, "w") as z:
            for n, data in entries.items():
                z.writestr(n, data)
        part = project.plates[0].parts[0]
        xs = [c.x for c in part.instances]
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=build), {'FINISHED'})
        self.assertEqual(len(settings.projects), 1)
        self.assertEqual(project.name, "GripV_parts")  # still the project's own 3MF
        part = project.plates[0].parts[0]
        for old, new in zip(xs, [c.x for c in part.instances]):
            self.assertAlmostEqual(new, old + 5.0, places=3)

    def test_relink_finds_missing_parts_from_a_folder_and_names_the_plate(self):
        from bl_ext.orca_test.orca_3mf import operators
        scene = bpy.context.scene
        root = os.path.join(self.dir, "stl")
        for folder in ("buttons/tight", "buttons/tight/cap_loose", "buttons/loose/cap_loose"):
            name = "button.stl" if folder == "buttons/tight" else "dpad.stl"
            fixtures.write_stl(os.path.join(root, folder, name), fixtures.box((5, 5, 2)))
        project = self.add_project()
        project.stl_folder = ""
        self.add_part(path="../../../../button.stl")  # as Import leaves a part Orca kept only the name of
        self.add_part(path="dpad.stl")
        self.add_part(path="missing.stl")
        self.add_part()  # found already: left alone
        project.plates[0].parts[3].path = "GripV/parts/box.stl"
        plate = project.plates[0]
        self.assertEqual(len(operators.missing_parts(scene, project, plate)), 3)
        folder = os.path.join(root, "buttons", "tight", "cap_loose") + os.sep
        # "Plate names are folders" off: the picked folder only, and the plate keeps its name
        self.assertEqual(bpy.ops.orca_reload.relink(directory=folder), {'FINISHED'})
        self.assertEqual(plate.name, "Plate 1")
        self.assertEqual(len(operators.missing_parts(scene, project, plate)), 2)
        # On: the folders above it too, and the plate is named after the folder
        project.plate_paths = True
        self.assertEqual(bpy.ops.orca_reload.relink(directory=folder), {'FINISHED'})
        self.assertEqual(plate.name, "buttons/tight/cap_loose")  # the deepest folder its parts share
        from bl_ext.orca_test.orca_3mf import props
        got = [os.path.normpath(props.part_path(scene, project, plate, p)) for p in plate.parts]
        self.assertEqual(got[:2], [os.path.join(root, "buttons", "tight", "button.stl"),
                                   os.path.join(root, "buttons", "tight", "cap_loose", "dpad.stl")])
        self.assertEqual(got[3], self.stl)
        self.assertEqual([p.path for p in operators.missing_parts(scene, project, plate)], ["missing.stl"])
        self.assertEqual([props.part_mark(scene, project, plate, p)[0] for p in plate.parts],
                         ['NONE', 'NONE', 'ERROR', 'NONE'])  # a file picked by hand is never marked

    def test_builds_are_numbered_unless_overwrite_is_on(self):
        project = self.add_project()
        project.overwrite = False
        self.add_part()
        # 3mf_builds in the 3MF root, then the project's folder (GripV)
        builds = os.path.join(self.dir, "orca", "3mf_builds", "GripV")
        # The 3MF does not exist yet: the build still goes to 3mf_builds, under the plain name
        self.assertIn("3mf_builds/GripV/GripV_parts.3mf (new build of", self.build().replace(os.sep, "/"))
        self.assertFalse(os.path.exists(self.out()))
        self.build()
        self.build()
        self.assertEqual(sorted(os.listdir(builds)), ["GripV_parts.3mf", "GripV_parts_001.3mf", "GripV_parts_002.3mf"])
        self.assertFalse(os.path.exists(self.out()))  # never written
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.out()), "3mf_builds")))
        # A project right in the root: 3mf_builds/<name>; one outside the root: 3mf_builds next to it
        from bl_ext.orca_test.orca_3mf import props
        root = bpy.context.scene.orca_reload.project_root
        project.folder = ""
        self.assertEqual(props.builds_dir(bpy.context.scene, project), os.path.join(root, "3mf_builds"))
        project.folder = "../elsewhere"
        self.assertEqual(props.builds_dir(bpy.context.scene, project),
                         os.path.join(os.path.dirname(root), "elsewhere", "3mf_builds"))
        # A Builds folder picked by hand: the project's folder below it; outside the 3MF root, right in it
        mine = os.path.join(self.dir, "my_builds")
        self.assertEqual(bpy.ops.orca_reload.browse_root(root='BUILDS_ROOT', directory=mine + os.sep), {'FINISHED'})
        self.assertEqual(props.builds_dir(bpy.context.scene, project), mine)
        project.folder = "GripV"
        self.assertIn("my_builds/GripV/GripV_parts.3mf (new build of", self.build().replace(os.sep, "/"))
        self.assertTrue(os.path.isfile(os.path.join(mine, "GripV", "GripV_parts.3mf")))
        bpy.context.scene.orca_reload.builds_root = ""
        # Turned on (the confirmation shows only when clicked): written in place again
        self.assertEqual(bpy.ops.orca_reload.overwrite(), {'FINISHED'})
        self.assertTrue(project.overwrite)
        self.assertIn("(new)", self.build())
        self.assertTrue(os.path.isfile(self.out()))
        self.assertIn("(rebuilt)", self.build())

    def test_reimport_keeps_links_and_marks_what_is_not_sure(self):
        scene = bpy.context.scene
        settings = scene.orca_reload
        project = self.add_project()
        part = self.add_part()
        part.seam = None
        self.add_part(path="parts/lid.stl")
        fixtures.write_stl(os.path.join(self.dir, "stl", "GripV", "parts", "lid.stl"), fixtures.box((4, 4, 4)))
        project.plates[0].parts[1].use = False  # only the tab knows this
        self.build()
        # Orca keeps only the file names
        with zipfile.ZipFile(self.out()) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        text = entries["Metadata/model_settings.config"].decode()
        entries["Metadata/model_settings.config"] = re.sub(r'(key="source_file" value=")[^"]*/', r"\1",
                                                           text).encode()
        with zipfile.ZipFile(self.out(), "w") as z:
            for n, data in entries.items():
                z.writestr(n, data)
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=self.out()), {'FINISHED'})
        self.assertEqual(len(settings.projects), 1)  # the same project, imported again
        plate = settings.projects[0].plates[0]
        # Its link kept; lid was not built, but the tab keeps it (the imported plate's folder is GripV/parts)
        self.assertEqual([(p.path, p.use) for p in plate.parts], [("box.stl", True), ("lid.stl", False)])
        plate.parts[1].use = True
        self.build()
        self.assertEqual(sorted(os.path.basename(p) for p in self.source_files()), ["box.stl", "lid.stl"])
        # Taken off the tab: gone from the 3MF
        plate.parts.remove(1)
        self.build()
        self.assertEqual([os.path.basename(p) for p in self.source_files()], ["box.stl"])

    def test_plate_names_are_folders_switch_renames_and_moves_plates(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        root = os.path.join(self.dir, "stl", "GripV")
        for tol in ("tight", "loose"):
            fixtures.write_stl(os.path.join(root, tol, "button.stl"), fixtures.box((5, 5, 2)))
            fixtures.write_stl(os.path.join(root, tol, "cap_loose", "dpad.stl"), fixtures.box((6, 4, 2)))
        project = self.add_project()  # its STL folder is GripV
        self.add_part(path="tight/button.stl")
        self.add_part(path="tight/cap_loose/dpad.stl")
        plate = project.plates[0]

        def files():
            return [os.path.relpath(props.part_path(scene, project, plate, p), root).replace(os.sep, "/")
                    for p in plate.parts]
        self.assertEqual(files(), ["tight/button.stl", "tight/cap_loose/dpad.stl"])
        project.plate_paths = True  # named after the deepest folder its parts share; same files
        self.assertEqual(plate.name, "tight/cap_loose")
        self.assertEqual([p.path for p in plate.parts], ["../button.stl", "dpad.stl"])
        self.assertEqual(files(), ["tight/button.stl", "tight/cap_loose/dpad.stl"])
        plate.name = "loose/cap_loose"  # renaming points the plate at another folder
        self.assertEqual(files(), ["loose/button.stl", "loose/cap_loose/dpad.stl"])
        # A plate whose name isn't a folder: picking its parts' files names it once all are found
        plate.name = "Plate 1"
        plate.parts[0].path = "button.stl"  # missing now
        plate.parts[1].path = "x/dpad.stl"
        bpy.ops.orca_reload.browse_part(filepath=os.path.join(root, "tight", "button.stl"))  # the active part
        self.assertEqual(plate.name, "Plate 1")  # dpad still missing
        # The warning in the part's row picks that part's file, whichever part is active
        bpy.ops.orca_reload.browse_part(filepath=os.path.join(root, "tight", "cap_loose", "dpad.stl"), part=1)
        self.assertEqual(plate.part_index, 1)
        plate.part_index = 0
        bpy.ops.orca_reload.browse_part(filepath=os.path.join(root, "tight", "button.stl"))
        self.assertEqual(plate.name, "tight/cap_loose")
        self.assertEqual(files(), ["tight/button.stl", "tight/cap_loose/dpad.stl"])
        plate.name = "loose/cap_loose"
        project.plate_paths = False  # its STL folder takes over; same files, the name stays
        self.assertEqual((plate.name, plate.stl_folder), ("loose/cap_loose", "loose/cap_loose"))
        self.assertEqual(files(), ["loose/button.stl", "loose/cap_loose/dpad.stl"])

    def test_built_plates_are_named_by_folder_and_label(self):
        from bl_ext.orca_test.orca_3mf import build3mf, props, ui
        scene = bpy.context.scene
        folder = os.path.join(self.dir, "stl", "GripV", "case")
        stls = ["case_bottom.stl", "case_top.stl", "case_top_grid.stl"]
        for i, name in enumerate(stls):
            fixtures.write_stl(os.path.join(folder, name), fixtures.box((5 + i, 5, 2)))
        project = self.add_project(plates=5)
        for i, name in enumerate(stls + ["case_top.stl"]):
            project.plate_index = i
            self.add_part("case/" + name)
        project.plate_index = 4
        self.add_part()  # parts/box.stl, alone in its folder
        project.plates[3].use = False  # not built: it does not count
        project.plate_paths = True
        plates = project.plates
        self.assertEqual([p.name for p in plates], ["case"] * 4 + ["parts"])
        self.assertEqual({p.folder_name for p in plates}, {"/case", "/parts"})
        labels = props.plate_labels(project)
        self.assertEqual([labels.get(p.as_pointer()) for p in plates], ["bottom", "top", "top_grid", None, None])
        for i, plate in enumerate(plates):
            ui.ORCA_UL_plates.draw_item(None, bpy.context, _NullLayout(), project, plate, 0, None, "", i)
        self.build()
        names = [name for name, _ in build3mf.plate_files(self.out())]
        self.assertEqual(names, ["/case (bottom)", "/case (top)", "/case (top_grid)", "/parts"])
        # Back into the tab: the folders again, every part with its file, and the next Build writes the same names
        before = [[props.part_path(scene, project, p, part) for part in p.parts] for p in plates]
        bpy.ops.orca_reload.update_from_3mf(filepath=self.out())
        project = scene.orca_reload.projects[0]
        plates = project.plates
        self.assertEqual([(p.name, p.use) for p in plates],
                         [("case", True)] * 3 + [("case", False), ("parts", True)])
        self.assertEqual([[props.part_path(scene, project, p, part) for part in p.parts] for p in plates], before)
        self.build()
        self.assertEqual([name for name, _ in build3mf.plate_files(self.out())], names)
        # As a new project
        scene.orca_reload.projects.clear()
        bpy.ops.orca_reload.import_project(filepath=self.out(), plate_paths=True, stl_folder="GripV")
        self.assertEqual([p.name for p in scene.orca_reload.projects[0].plates], ["case"] * 3 + ["parts"])
        # The / typed or not is the same folder; without the switch names are written as they are
        plate = scene.orca_reload.projects[0].plates[0]
        plate.folder_name = "/parts"
        self.assertEqual(plate.name, "parts")
        plate.folder_name = "case"
        self.assertEqual((plate.name, plate.folder_name), ("case", "/case"))
        self.assertNotIn("folder_name", props.to_dict(plate))
        scene.orca_reload.projects[0].plate_paths = False
        self.assertEqual(props.plate_labels(scene.orca_reload.projects[0]), {})

    def test_a_plate_of_the_stl_folder_itself_is_named_after_it(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        project = self.add_project()
        project.stl_folder = "GripV/parts"
        self.add_part(path="box.stl")
        plate = project.plates[0]
        project.plate_paths = True
        self.assertEqual(plate.name, "parts")  # the parts lie in the STL folder itself
        self.assertEqual(os.path.normpath(props.plate_folder(scene, project, plate)),
                         os.path.dirname(self.stl))
        self.assertEqual(os.path.normpath(props.part_path(scene, project, plate, plate.parts[0])), self.stl)
        project.plate_paths = False  # back: the plate's STL folder is the project's
        self.assertEqual(plate.stl_folder, "")
        self.assertEqual(os.path.normpath(props.part_path(scene, project, plate, plate.parts[0])), self.stl)

    def test_import_saves_outside_and_missing_stls_from_the_plate_folder(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        settings = scene.orca_reload
        project = self.add_project()
        part = self.add_part()
        outside = os.path.join(self.dir, "elsewhere", "lid.stl")
        fixtures.write_stl(outside, fixtures.box((10, 10, 10), center=(30, -40, 5)))
        part.path = outside
        self.build()
        os.makedirs(os.path.join(self.dir, "blender"))
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.dir, "blender", "grip.blend"))
        self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
        settings.stl_root = "../stl"
        settings.projects.remove(0)  # a 3MF not in the tab yet: a new project
        # Found, but outside the STL root: saved from the plate's folder, not as a full path
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=self.out()), {'FINISHED'})
        imported = settings.projects[settings.project_index]
        plate = imported.plates[0]
        self.assertEqual(plate.parts[0].path, "../elsewhere/lid.stl")
        self.assertEqual(props.part_path(scene, imported, plate, plate.parts[0]), outside)
        # A 3MF outside the 3MF root: its folder is saved from the root too
        moved = os.path.join(self.dir, "other", "GripV_parts.3mf")
        os.makedirs(os.path.dirname(moved))
        shutil.copy(self.out(), moved)
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=moved), {'FINISHED'})
        imported = settings.projects[settings.project_index]
        self.assertEqual(imported.folder, "../other")
        self.assertEqual(props.project_path(scene, imported), moved)
        # Not found: Orca's stored path, saved the same way
        os.rename(outside, outside + ".moved")
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=self.out()), {'FINISHED'})
        imported = settings.projects[settings.project_index]
        self.assertEqual(imported.plates[0].parts[0].path, "../elsewhere/lid.stl")

    def source_files(self):
        with zipfile.ZipFile(self.out()) as z:
            return re.findall(r'key="source_file" value="([^"]*)"', z.read("Metadata/model_settings.config").decode())

    def test_paths_in_the_3mf_and_the_tab_start_at_the_roots(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        project = self.add_project()
        self.add_part()
        outside = os.path.join(self.dir, "elsewhere", "lid.stl")
        fixtures.write_stl(outside, fixtures.box((10, 10, 10)))
        self.add_part(outside)
        os.makedirs(os.path.join(self.dir, "blender"))
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.dir, "blender", "grip.blend"))
        self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
        scene = bpy.context.scene
        scene.orca_reload.stl_root = "../stl"
        report = self.build()
        # Below the STL root: from the 3MF's folder. Outside it: the full path
        self.assertEqual(self.source_files(), ["../../stl/GripV/parts/box.stl", outside])
        # Shown from the .blend file's folder, the full path only outside the roots
        self.assertIn("../orca/GripV/GripV_parts.3mf (new)", report)
        self.assertNotIn(self.out(), report)
        self.assertEqual(props.shown(scene, self.out()), "../orca/GripV/GripV_parts.3mf")
        self.assertEqual(props.shown(scene, self.stl), "../stl/GripV/parts/box.stl")
        self.assertEqual(props.shown(scene, outside), outside)
        # The relative source_file still finds the STL when the project is imported and rebuilt
        self.assertEqual(bpy.ops.orca_reload.import_project(filepath=self.out()), {'FINISHED'})
        imported = scene.orca_reload.projects[scene.orca_reload.project_index]
        self.assertEqual(props.part_path(scene, imported, imported.plates[0], imported.plates[0].parts[0]), self.stl)
        self.assertIn("(rebuilt)", self.build(scene.orca_reload.project_index))

    def test_build_steps_report_progress_part_by_part(self):
        from bl_ext.orca_test.orca_3mf import operators
        settings = bpy.context.scene.orca_reload
        self.add_project(plates=2)
        self.add_part()
        self.add_part(copies=3)
        list_action('PROJECT', 'COPY')
        list_action('PROJECT', 'PASTE')
        settings.projects[1].name = "second"

        class Reports:
            def report(self, kind, text):
                self.last = (kind, text)

        reports = Reports()
        steps = list(operators._build_steps(reports, bpy.context, list(settings.projects)))
        self.assertEqual([s[1] for s in steps], [6] * len(steps))  # 2 parts + writing, for each project
        done = [s[0] for s in steps]
        self.assertEqual(done, sorted(done))
        self.assertLess(done[-1], 6)
        self.assertEqual([s[2] for s in steps], ["Part 1/4", "Part 2/4", "3MF 1/2", "Part 3/4", "Part 4/4",
                                                 "3MF 2/2"])
        self.assertEqual(reports.last, ({'INFO'}, "2 of 2 projects written"))
        # Stopped half way: the log says so, and what was built is kept
        steps = operators._build_steps(reports, bpy.context, list(settings.projects))
        for step in steps:
            if step[2] == "Part 3/4":
                break
        steps.close()
        log = bpy.data.texts["Orca build report"].as_string()
        self.assertIn("Stopped: 1 of 2 projects written", log)
        # The modal: steps on timer ticks and passes every event on, as Blender's events come (they carry no
        # timer of their own); the Cancel button stops it
        import types
        from bl_ext.orca_test.orca_3mf import props
        self.addCleanup(props.set_building, props.BUILD_IDLE)
        Build = operators.ORCA_OT_build
        tick = types.SimpleNamespace(type='TIMER', value='NOTHING')
        mouse = types.SimpleNamespace(type='MOUSEMOVE', value='NOTHING')
        for cancel in (False, True):
            op = types.SimpleNamespace(_steps=operators._build_steps(reports, bpy.context, list(settings.projects)),
                                       _start=0.0, finished=False, report=reports.report)
            op._finish = lambda context, op=op: (setattr(op, "finished", True), props.set_building(props.BUILD_IDLE))
            op._step = types.MethodType(Build._step, op)
            props.set_building(props.BUILD_ALL)
            self.assertEqual(Build.modal(op, bpy.context, mouse), {'PASS_THROUGH'})
            results = []
            while not op.finished:
                results.append(Build.modal(op, bpy.context, tick))
                if cancel and len(results) == 2:
                    self.assertEqual(bpy.ops.orca_reload.cancel_build(), {'FINISHED'})
            if cancel:
                self.assertEqual(results, [{'PASS_THROUGH'}] * 2 + [{'CANCELLED'}])
                self.assertEqual(reports.last, ({'WARNING'}, "Build cancelled"))
                self.assertIn("Stopped: 0 of 2 projects written", bpy.data.texts["Orca build report"].as_string())
            else:
                self.assertEqual(results, [{'PASS_THROUGH'}] * 6 + [{'FINISHED'}])
                self.assertEqual(reports.last, ({'INFO'}, "2 of 2 projects written"))
                self.assertTrue(bpy.context.window_manager.orca_reload_status.startswith("3MF 2/2 | "))
            self.assertEqual(props.building(), props.BUILD_IDLE)
        # With no window (a script, or Blender in the background) the button builds at once
        self.assertEqual(bpy.ops.orca_reload.build('INVOKE_DEFAULT', index=0), {'FINISHED'})
        self.assertEqual(props.building(), props.BUILD_IDLE)

    def test_allow_out_of_plate(self):
        project = self.add_project()
        self.add_part()
        fixtures.write_stl(self.stl, fixtures.box((300, 10, 10)))
        self.assertTrue(project.allow_out)
        project.allow_out = False
        self.build()
        self.assertFalse(os.path.exists(self.out()))
        project.allow_out = True
        for _ in range(2):  # the second time from its saved spot
            self.assertIn("parts out of plate! box.stl", self.build())
        project.allow_out = False  # a saved spot off the plate stops it too
        self.assertIn("stands off the plate", self.build())

    def test_stl_root_falls_back_to_combi_export(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        scene.orca_reload.stl_root = ""
        added = not hasattr(bpy.types.Scene, "batch_stl_root_dir")
        if added:
            bpy.types.Scene.batch_stl_root_dir = bpy.props.StringProperty(subtype='DIR_PATH')
            self.addCleanup(delattr, bpy.types.Scene, "batch_stl_root_dir")
        scene.batch_stl_root_dir = os.path.join(self.dir, "stl")
        self.assertEqual(props.stl_root(scene), os.path.join(self.dir, "stl"))
        self.add_project()
        self.add_part()
        self.assertIn("(new)", self.build())

    def fake_combi(self, files):
        """Stands in for Combi Export: a preset "Buttons" writing files [(folder below stl, file name, object)]."""
        import contextlib
        import types

        class Preset(bpy.types.PropertyGroup):
            uid: bpy.props.StringProperty()
            name: bpy.props.StringProperty()

        bpy.utils.register_class(Preset)
        self.addCleanup(bpy.utils.unregister_class, Preset)
        bpy.types.Scene.batch_stl_presets = bpy.props.CollectionProperty(type=Preset)
        self.addCleanup(delattr, bpy.types.Scene, "batch_stl_presets")
        preset = bpy.context.scene.batch_stl_presets.add()
        preset.uid, preset.name = "u1", "Buttons"
        root = os.path.join(self.dir, "stl")
        self.combi_files = files
        t = types.ModuleType("bl_ext.fake.combi_export.targets")
        t.blend_dir = lambda: self.dir
        t.root_dir = lambda scene: root
        t.get_flat_overrides = lambda groups, level: []
        t.cached_menu_items = contextlib.nullcontext
        t.iter_export_objects = lambda scene, preset, ovrs: [(0, None, f, f[2], []) for f in self.combi_files]
        t.group_by_signature = lambda objs: {"": ([], [(c, o, b) for _i, c, o, b, _v in objs])}
        t.generate_named_combinations = lambda ovrs: [(None, {}, {})]
        t.export_file_parts = lambda preset, c, o, b, tags, dirs: (o[0].split("/"), o[1])
        t.export_dir = lambda root_, parts, base: os.path.join(root_, *parts)
        sys.modules[t.__name__] = t
        self.addCleanup(sys.modules.pop, t.__name__)
        return preset

    def test_support_marks_are_read_in_the_version_of_each_stl(self):
        """One object, two versions with other marks: each STL gets its own, and the scene ends as it was."""
        for version in ("plain", "loose"):
            shutil.copy(self.stl, os.path.join(self.dir, "stl", "GripV", "parts", "box_%s.stl" % version))
        self.part.data.attributes.new("orca_support", 'INT', 'FACE')

        def marks():
            return self.part.data.attributes["orca_support"].data
        marks()[0].value = 1  # the version the scene is left in

        def value(version):
            return types.SimpleNamespace(input_name="Menu", override_type='MENU', value_menu=version, value_string="")
        block = types.SimpleNamespace(override_target='NODE', parent_group_ptr=None, node_name="menu")
        self.fake_combi([("", "box_plain.stl", self.part), ("", "box_loose.stl", self.part)])
        t = sys.modules["bl_ext.fake.combi_export.targets"]
        t.generate_named_combinations = lambda ovrs: [([(block, value(v))], v, {}) for v in ("plain", "loose")]
        t.export_file_parts = lambda preset, c, o, b, tags, dirs: (["GripV", "parts"], "box_%s.stl" % tags)
        h = types.ModuleType("bl_ext.fake.combi_export.headless")
        h.reconstruct_overrides_for_combo = lambda combo: combo
        h.capture_baseline_states = lambda overrides, objects: ([d.value for d in marks()], [])

        def set_marks(values):
            for d, v in zip(marks(), values):
                d.value = v
            self.part.data.update()
        h.apply_overrides = lambda overrides, objects: set_marks(
            [0 if overrides[0][1].value_menu == "plain" else 1] * len(marks()))
        h.revert_overrides = lambda states, mods, objects: set_marks(states)
        sys.modules[h.__name__] = h
        self.addCleanup(sys.modules.pop, h.__name__)

        self.add_project()
        part = self.add_part(path="parts/box_plain.stl")
        for version, count in (("plain", 0), ("loose", 12)):
            part.path = "parts/box_%s.stl" % version
            self.build()
            self.assertEqual(len(self.painted_triangles("paint_supports")), count, version)
        self.assertEqual(part.source, self.part)
        self.assertEqual([d.value for d in marks()], [1] + [0] * (len(marks()) - 1))

    def test_marks_saved_in_the_stl_are_used_without_the_object(self):
        """Marks Combi saved in the STL: Build takes them, whatever the scene says now, and looks at no version."""
        from bl_ext.orca_test.orca_3mf import combi, supports
        with open(self.stl, "rb") as f:
            data = bytearray(f.read())
        path = os.path.join(self.dir, "stl", "GripV", "parts", "box_saved.stl")
        self.part.data.attributes.new("orca_support", 'INT', 'FACE').data[0].value = 2
        self.add_project()
        part = self.add_part(path="parts/box_saved.stl", source=self.part)

        def never(*_args):
            raise AssertionError("a version was set")
        old, combi.at_version = combi.at_version, never
        self.addCleanup(setattr, combi, "at_version", old)
        for marks in ({}, {3: 1, 5: 2}):
            data[:80] = supports.STL_WITH_MARKS.ljust(80, b"\0")
            for i, mark in marks.items():
                data[84 + 50 * i + 48] = mark
            with open(path, "wb") as f:
                f.write(data)
            for part.source in (self.part, None):
                self.build()
                self.assertEqual(self.painted_triangles("paint_supports"), sorted(marks))

    def test_an_object_without_marks_is_looked_at_once(self):
        """Without a window, the next builds know that an object had no marks, until something changes."""
        from bl_ext.orca_test.orca_3mf import blender_supports
        tree = bpy.data.node_groups.new("names it", 'GeometryNodeTree')
        self.addCleanup(bpy.data.node_groups.remove, tree)
        tree.nodes.new('GeometryNodeStoreNamedAttribute').inputs["Name"].default_value = "orca_support"
        for kind in ('INPUT', 'OUTPUT'):
            tree.interface.new_socket("Geometry", in_out=kind, socket_type='NodeSocketGeometry')
        tree.links.new(tree.nodes.new('NodeGroupInput').outputs[0], tree.nodes.new('NodeGroupOutput').inputs[0])
        self.part.modifiers.new("Nodes", 'NODES').node_group = tree
        self.add_project()
        self.add_part(source=self.part)
        looked, read = [], blender_supports.support_faces

        def count(*args):
            looked.append(args[0].name)
            return read(*args)
        blender_supports.support_faces = count
        self.addCleanup(setattr, blender_supports, "support_faces", read)
        for _ in range(3):
            self.build()
        self.assertEqual(looked, [self.part.name])
        self.assertEqual(self.painted_triangles("paint_supports"), [])
        self.part.data.attributes.new("orca_support", 'INT', 'FACE').data[0].value = 1
        self.part.data.update()
        self.build()
        self.assertEqual(len(looked), 2)
        self.assertTrue(self.painted_triangles("paint_supports"))

    def test_an_object_shown_in_another_scene_is_read_there(self):
        from bl_ext.orca_test.orca_3mf import blender_seams
        other = bpy.data.scenes.new("other")
        self.addCleanup(bpy.data.scenes.remove, other)
        guide = curve_object("guide", [(0, 0, 0), (1, 0, 0)])
        mesh = mesh_object("guide mesh", [(0, 0, 0), (1, 0, 0), (1, 1, 0)], edges=[(0, 1), (1, 2)], location=(0, 0, 5))
        for obj in (guide, mesh):
            bpy.context.scene.collection.objects.unlink(obj)
        other.collection.objects.link(mesh)
        for calculated in (False, True):
            if calculated:
                other.view_layers[0].update()
            with self.subTest(calculated=calculated):
                line, problem = blender_seams.seam_line(mesh, bpy.context)
                self.assertIsNone(problem)
                self.assertEqual(line.segments, [((0, 0, 5), (1, 0, 5)), ((1, 0, 5), (1, 1, 5))])

    def test_only_objects_that_can_have_marks_are_looked_at(self):
        """An object gets marks from its own mesh, or through a modifier, node group or collection; others do not."""
        from bl_ext.orca_test.orca_3mf import blender_supports

        def cube(name):
            bpy.ops.mesh.primitive_cube_add()
            bpy.context.object.name = name
            return bpy.context.object
        plain, cutter, cut, nodes, instancer, typed = (cube(n) for n in (
            "plain", "cutter", "cut", "nodes", "instancer", "typed"))
        cut.modifiers.new("Boolean", 'BOOLEAN').object = cutter
        self.assertEqual(blender_supports.markable(), set())
        cutter.data.attributes.new("orca_support", 'INT', 'FACE')
        tree = bpy.data.node_groups.new("store", 'GeometryNodeTree')
        self.addCleanup(bpy.data.node_groups.remove, tree)
        tree.nodes.new('GeometryNodeStoreNamedAttribute').inputs["Name"].default_value = "orca_support"
        nodes.modifiers.new("Nodes", 'NODES').node_group = tree
        collection = bpy.data.collections.new("cutters")
        self.addCleanup(bpy.data.collections.remove, collection)
        collection.objects.link(cutter)
        info = bpy.data.node_groups.new("info", 'GeometryNodeTree')
        self.addCleanup(bpy.data.node_groups.remove, info)
        info.nodes.new('GeometryNodeCollectionInfo').inputs["Collection"].default_value = collection
        instancer.modifiers.new("Nodes", 'NODES').node_group = info
        named = bpy.data.node_groups.new("named", 'GeometryNodeTree')
        self.addCleanup(bpy.data.node_groups.remove, named)
        socket = named.interface.new_socket("Name", in_out='INPUT', socket_type='NodeSocketString')
        modifier = typed.modifiers.new("Nodes", 'NODES')
        modifier.node_group = named
        getattr(modifier.properties.inputs, socket.identifier).value = "orca_support"
        self.assertEqual(blender_supports.markable(), {"cutter", "cut", "nodes", "instancer", "typed"})

    def test_add_and_update_from_combi(self):
        from bl_ext.orca_test.orca_3mf import operators, ui
        scene = bpy.context.scene
        wm = bpy.context.window_manager
        loose = os.path.join(self.dir, "stl", "GripV", "tol", "box_loose.stl")
        os.makedirs(os.path.dirname(loose), exist_ok=True)
        shutil.copy(self.stl, loose)
        self.fake_combi([("GripV/parts", "box.stl", self.part), ("GripV/tol", "box_loose.stl", self.part),
                         ("GripV/tol", "box_tight.stl", self.part)])  # box_tight not exported yet
        project = self.add_project()
        self.assertEqual(project.combi_preset_pick, 'NONE')
        project.combi_preset_pick = "u1"
        self.assertEqual(project.combi_preset, "u1")
        bpy.context.scene.batch_stl_presets[0].name = "Renamed"  # the link is the preset's uid
        self.assertEqual(project.combi_preset_pick, "u1")
        plate = project.plates[0]
        from bl_ext.orca_test.orca_3mf import combi
        operators.fill_combi_files(scene, project, plate, combi.files(scene, combi.find_preset(scene, "u1")),
                                   wm.orca_reload_combi_files)
        files = {f.name: f for f in wm.orca_reload_combi_files}
        self.assertEqual(sorted(files), ["box.stl", "box_loose.stl", "box_tight.stl"])
        self.assertEqual((files["box_loose.stl"].shown, files["box_loose.stl"].object), ("tol", "box"))
        self.assertFalse(files["box_tight.stl"].exists)
        for f in wm.orca_reload_combi_files:
            ui.ORCA_UL_combi_files.draw_item(None, bpy.context, _NullLayout(), wm, f, 0, None, "", 0)
            f.pick = True
        self.assertEqual(bpy.ops.orca_reload.add_from_combi('EXEC_DEFAULT'), {'FINISHED'})
        self.assertEqual([p.path for p in plate.parts], ["parts/box.stl", "tol/box_loose.stl", "tol/box_tight.stl"])

        # The STLs moved (Combi exports into another folder now): parts are linked again by their unique names
        os.remove(loose)
        moved = os.path.join(self.dir, "stl", "GripV", "tolerances", "box_loose.stl")
        os.makedirs(os.path.dirname(moved))
        shutil.copy(self.stl, moved)
        self.combi_files[:] = [("GripV/parts", "box.stl", self.part), ("GripV/tolerances", "box_loose.stl", self.part)]
        self.assertEqual(bpy.ops.orca_reload.update_from_combi(), {'FINISHED'})
        marks = {p.name: (p.path, p.mark) for p in plate.parts}
        self.assertEqual(marks["box.stl"], ("parts/box.stl", 'NONE'))
        self.assertEqual(marks["box_loose.stl"], ("tolerances/box_loose.stl", 'NONE'))
        self.assertEqual(marks["box_tight.stl"][1], 'ERROR')  # not found, and Combi no longer writes it
        log = bpy.data.texts["Orca build report"].as_string()
        self.assertIn("linked to", log)

    def test_setup_lives_on_the_object(self):
        from bl_ext.orca_test.orca_3mf import combi, operators, props
        scene = bpy.context.scene
        wm = bpy.context.window_manager
        loose = os.path.join(self.dir, "stl", "GripV", "tol", "box_loose.stl")
        os.makedirs(os.path.dirname(loose), exist_ok=True)
        shutil.copy(self.stl, loose)
        self.fake_combi([("GripV/parts", "box.stl", self.part), ("GripV/tol", "box_loose.stl", self.part)])
        project = self.add_project()
        project.combi_preset = "u1"
        plate = project.plates[0]
        operators.fill_combi_files(scene, project, plate, combi.files(scene, combi.find_preset(scene, "u1")),
                                   wm.orca_reload_combi_files)
        for f in wm.orca_reload_combi_files:
            f.pick = True
        self.assertEqual(bpy.ops.orca_reload.add_from_combi('EXEC_DEFAULT'), {'FINISHED'})
        a, b = plate.parts
        shared = self.part.orca_reload_setup
        self.assertEqual((a.source, b.source, a.own, b.own, shared.has), (self.part, self.part, False, False, True))
        self.assertEqual(props.sharing(scene, self.part), 2)
        # Set once on the object: both parts follow
        seam = curve_object("SeamTop", [(26, -40, 10), (30, -40, 10.2), (34, -40, 10)])
        shared.seam = seam
        shared.angle = math.radians(90)
        self.assertEqual(props.setup(b).angle, shared.angle)
        # Own setup: the part starts from the object's values, then goes its own way
        plate.part_index = 0
        self.assertEqual(bpy.ops.orca_reload.own_setup(), {'FINISHED'})
        self.assertTrue(a.own)
        self.assertEqual((a.seam, a.angle), (seam, shared.angle))
        a.angle = 0.0
        self.assertEqual(props.setup(b).angle, shared.angle)
        self.assertEqual(self.build().count("seam on 2 triangles from SeamTop"), 2)  # the object's seam was built
        # Update from 3MF: both linked parts agree -> the object's setup; they disagree -> each keeps its own
        self.assertEqual(bpy.ops.orca_reload.own_setup(), {'FINISHED'})  # a follows the object again
        self.build()
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        a, b = project.plates[0].parts
        self.assertEqual((a.source, a.own, b.own), (self.part, False, False))
        self.assertAlmostEqual(shared.angle, math.radians(90), places=4)
        self.assertEqual(shared.seam, seam)
        plate = project.plates[0]
        plate.part_index = 0
        bpy.ops.orca_reload.own_setup()
        plate.parts[0].up = (0, 0, -1)
        self.build()
        plate.parts[0].own = False  # as if it followed the object while Orca had it turned
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        a, b = project.plates[0].parts
        self.assertEqual((a.own, b.own, a.mark, b.mark), (True, True, 'WARNING', 'WARNING'))
        self.assertEqual((a.seam, b.seam), (seam, seam))

    def test_profiles_from_a_3mf_a_preset_on_top_and_object_settings(self):
        import json
        project = self.add_project()
        project.template = ""
        self.assertEqual(bpy.ops.orca_reload.load_profiles(filepath=self.template), {'FINISHED'})
        self.assertTrue(project.profiles)
        preset = os.path.join(self.dir, "0.20mm tuned.json")
        with open(preset, "w") as f:
            json.dump({"name": "0.20mm tuned", "inherits": "0.20mm Standard @BBL A1",
                       "print_settings_id": "0.20mm tuned", "layer_height": "0.1"}, f)
        self.assertEqual(bpy.ops.orca_reload.apply_preset(filepath=preset), {'FINISHED'})
        part = self.add_part()
        self.assertEqual(bpy.ops.orca_reload.object_setting(action='SET', key="wall_loops", value="5"),
                         {'FINISHED'})
        self.assertEqual(bpy.ops.orca_reload.object_setting(action='SET', key="sparse_infill_density",
                                                            value="25%"), {'FINISHED'})
        self.assertEqual(bpy.ops.orca_reload.object_setting(action='REMOVE', key="wall_loops"), {'FINISHED'})
        self.assertEqual(dict(json.loads(part.orca_object)), {"sparse_infill_density": "25%"})
        self.build()
        with zipfile.ZipFile(self.out()) as z:
            settings = json.loads(z.read("Metadata/project_settings.config"))
            model = z.read("Metadata/model_settings.config").decode()
        self.assertEqual((settings["layer_height"], settings["print_settings_id"]), ("0.1", "0.20mm tuned"))
        self.assertIn('key="sparse_infill_density" value="25%"', model)
        self.assertNotIn("wall_loops", model)

    def test_modifiers_are_built_inside_the_part_and_updated_back(self):
        import json
        project = self.add_project()
        part = self.add_part()
        mod_stl = os.path.join(self.dir, "stl", "GripV", "parts", "inner.stl")
        fixtures.write_stl(mod_stl, fixtures.box((4, 4, 4), center=(32, -40, 5)))
        self.assertEqual(bpy.ops.orca_reload.modifier(action='ADD', directory=os.path.dirname(mod_stl),
                                                      files=[{"name": "inner.stl"}]), {'FINISHED'})
        self.assertEqual(len(part.modifiers), 1)
        self.assertEqual(bpy.ops.orca_reload.object_setting(action='SET', key="sparse_infill_density",
                                                            value="100%", modifier=0), {'FINISHED'})
        self.assertEqual(dict(json.loads(part.modifiers[0].orca_part)), {"sparse_infill_density": "100%"})
        self.assertEqual(part.orca_object, "")  # the part's own settings are untouched
        report = self.build()
        self.assertIn("(+ inner.stl)", report)
        with zipfile.ZipFile(self.out()) as z:
            model = z.read("Metadata/model_settings.config").decode()
        self.assertIn('subtype="modifier_part"', model)
        self.assertIn('key="sparse_infill_density" value="100%"', model)
        self.assertIn('key="matrix" value="1 0 0 2 0 1 0 0 0 0 1 0 0 0 0 1"', model)

        props = sys.modules[ADDON + ".props"]
        part.modifiers.clear()
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        part = project.plates[0].parts[0]
        self.assertEqual([(m.label(), m.kind, props.part_path(bpy.context.scene, project, project.plates[0], m))
                          for m in part.modifiers], [("inner.stl", "modifier_part", mod_stl)])
        self.assertEqual(dict(json.loads(part.modifiers[0].orca_part)), {"sparse_infill_density": "100%"})
        self.assertEqual(bpy.ops.orca_reload.modifier(action='REMOVE', index=0), {'FINISHED'})
        self.assertEqual(len(part.modifiers), 0)

    def test_build_names_untitled_plates(self):
        project = self.add_project(plates=2)
        self.add_part()
        project.plates[0].name = ""
        project.plates[1].name = ""
        project.plates[1].parts.add().path = "parts/box.stl"
        self.build()
        self.assertEqual([p.name for p in project.plates], ["Plate 1", "Plate 2"])

    def test_relative_roots_start_at_the_blend_file(self):
        from bl_ext.orca_test.orca_3mf import props
        os.makedirs(os.path.join(self.dir, "blender"))
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.dir, "blender", "grip.blend"))
        self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
        scene = bpy.context.scene
        scene.orca_reload.stl_root = "../stl"
        scene.orca_reload.project_root = "..\\orca\\"  # typed on Windows
        self.assertEqual(props.stl_root(scene), os.path.join(self.dir, "stl"))
        self.assertEqual(props.project_root(scene), os.path.join(self.dir, "orca"))
        project = self.add_project()
        project.template = "../printer.3mf"
        part = self.add_part()
        self.assertEqual(props.part_path(scene, project, project.plates[0], part), self.stl)
        self.assertIn("(new)", self.build())
        self.assertTrue(os.path.isfile(self.out()))
        scene.orca_reload.project_root = "//../orca"
        self.assertIn("(rebuilt)", self.build())

    def test_folder_buttons_save_relative_paths(self):
        scene = bpy.context.scene
        settings = scene.orca_reload
        project = self.add_project()
        part = self.add_part()
        other = os.path.join(self.dir, "stl", "shared", "box.stl")
        fixtures.write_stl(other, fixtures.box((10, 10, 10)))
        outside = os.path.join(self.dir, "elsewhere", "box.stl")
        fixtures.write_stl(outside, fixtures.box((10, 10, 10)))
        # Not saved yet: the picked folders stay absolute
        self.assertEqual(bpy.ops.orca_reload.browse_root(root='STL_ROOT', directory=os.path.join(self.dir, "stl") +
                                                         os.sep), {'FINISHED'})
        self.assertEqual(settings.stl_root, os.path.join(self.dir, "stl"))
        os.makedirs(os.path.join(self.dir, "blender"))
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(self.dir, "blender", "grip.blend"))
        self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
        settings, project = scene.orca_reload, scene.orca_reload.projects[0]
        part = project.plates[0].parts[0]
        for root, prop, folder, saved in (('STL_ROOT', "stl_root", "stl", "../stl"),
                                          ('PROJECT_ROOT', "project_root", "orca", "../orca"),
                                          ('STL_ROOT', "stl_root", "blender", "."),
                                          ('STL_ROOT', "stl_root", os.path.join("stl", "GripV"), "../stl/GripV")):
            self.assertEqual(bpy.ops.orca_reload.browse_root(root=root, directory=os.path.join(self.dir, folder) +
                                                             os.sep), {'FINISHED'})
            self.assertEqual(getattr(settings, prop), saved)
        settings.stl_root = "../stl"
        self.assertEqual(bpy.ops.orca_reload.browse_template(filepath=self.template), {'FINISHED'})
        self.assertEqual(project.template, "../printer.3mf")
        # A part's STL is saved from its plate's folder, with ../ when it is outside it
        self.assertEqual(bpy.ops.orca_reload.browse_part(filepath=other), {'FINISHED'})
        self.assertEqual(part.path, "../shared/box.stl")
        self.assertEqual(bpy.ops.orca_reload.browse_part(filepath=outside), {'FINISHED'})
        self.assertEqual(part.path, "../../elsewhere/box.stl")
        self.assertEqual(bpy.ops.orca_reload.browse_part(filepath=self.stl), {'FINISHED'})
        self.assertEqual(part.path, "parts/box.stl")
        self.assertIn("(new)", self.build())
        self.assertTrue(os.path.isfile(self.out()))

    def test_copy_paste_and_move(self):
        project = self.add_project()
        self.add_part(copies=4)
        list_action('PLATE', 'COPY')
        list_action('PLATE', 'PASTE')
        self.assertEqual(len(project.plates), 2)
        self.assertEqual(project.plates[1].parts[0].copies, 4)
        project.plates[1].name = "second"
        list_action('PLATE', 'UP')
        self.assertEqual([p.name for p in project.plates], ["second", "Plate 1"])
        list_action('PROJECT', 'ADD')  # a new project takes the settings file of the one before
        settings = bpy.context.scene.orca_reload
        self.assertEqual(settings.projects[1].template, self.template)
        self.assertEqual(len(settings.projects[1].plates), 1)

    def test_load_from_json_puts_the_saved_setup_back(self):
        import json
        from bl_ext.orca_test.orca_3mf import build3mf, props
        settings = bpy.context.scene.orca_reload
        project = self.add_project(plates=2)
        part = self.add_part(up=(1, 0, 0), angle=0.5, copies=2)
        part.orca_object = json.dumps([["wall_loops", "3"]])
        part.instances[0].placed, part.instances[0].x = True, 12.5
        part.seam = curve_object("seam", [(0, 0, 0), (1, 0, 0)])
        project.plates[1].name = "second"
        project["plate_paths"] = True
        cfg = {"print_settings_id": "0.16mm tuned", "printer_settings_id": "A1 tuned",
               "filament_settings_id": ["PLA a", "PLA b"], "wall_loops": "2", "layer_height": "0.16",
               "z_hop": ["1.2"], "nozzle_temperature": ["220", "230"],
               "inherits_group": ["0.16mm base", "PLA @System", "PLA @System", "A1"],
               "different_settings_to_system": ["wall_loops", "nozzle_temperature", "", "z_hop"],
               "wipe_tower_x": ["4", "4"]}
        project.profiles = json.dumps({build3mf.SETTINGS: json.dumps(cfg)})
        settings.stl_root, settings.builds_root = "../stl", "../builds"
        settings.save_printer = settings.save_filament = True
        blend = os.path.join(self.dir, "grip.blend")
        props.write_saved_json(bpy.context.scene, blend)
        saved = os.path.join(self.dir, "Scene_preset_3mf.json")
        with open(saved, encoding="utf-8") as f:
            before = f.read()
        kept = settings.projects.add()
        kept.name = "not in the JSON"
        settings.projects.move(1, 0)
        project.plates.clear()
        settings.stl_root = ""
        self.assertEqual(bpy.ops.orca_reload.load_json(filepath=saved), {'FINISHED'})
        self.assertEqual([p.name for p in settings.projects], ["GripV_parts", "not in the JSON"])
        settings.projects.remove(1)
        loaded = settings.projects[0]
        self.assertTrue(loaded.plate_paths)
        self.assertEqual(settings.stl_root, "../stl")
        part = loaded.plates[1].parts[0]
        self.assertEqual((part.copies, part.instances[0].x, part.seam.name), (2, 12.5, "seam"))
        self.assertEqual(json.loads(json.loads(loaded.profiles)[build3mf.SETTINGS]), cfg)
        props.write_saved_json(bpy.context.scene, blend)
        with open(saved, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)  # saved again, the same file
        # The printer and filament presets not saved: taken from the 3MF the settings came from
        settings.save_printer = settings.save_filament = False
        source = os.path.join(self.dir, "source.3mf")
        with zipfile.ZipFile(source, "w") as z:
            z.writestr(build3mf.SETTINGS, json.dumps(cfg))
        loaded.profiles_from = source
        props.write_saved_json(bpy.context.scene, blend)
        loaded.profiles = ""
        self.assertEqual(bpy.ops.orca_reload.load_json(filepath=saved), {'FINISHED'})
        self.assertEqual(json.loads(json.loads(settings.projects[0].profiles)[build3mf.SETTINGS]), cfg)
        # Without that 3MF: the settings the project has here
        os.remove(source)
        self.assertEqual(bpy.ops.orca_reload.load_json(filepath=saved), {'FINISHED'})
        self.assertEqual(json.loads(json.loads(settings.projects[0].profiles)[build3mf.SETTINGS]), cfg)
        # Nor that: there is no base for them, and Build takes the settings from Settings from
        settings.projects[0].profiles = ""
        self.assertEqual(bpy.ops.orca_reload.load_json(filepath=saved), {'FINISHED'})
        self.assertEqual(settings.projects[0].profiles, "")
        self.assertEqual(settings.projects[0].template, self.template)

    def edit_3mf(self, entry, change, path=None):
        path = path or self.out()
        with zipfile.ZipFile(path) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        text = entries[entry].decode()
        entries[entry] = change(text).encode()
        self.assertNotEqual(text, entries[entry].decode())
        with zipfile.ZipFile(path, "w") as z:
            for n, data in entries.items():
                z.writestr(n, data)

    def log(self):
        return bpy.data.texts["Orca build report"].as_string()

    def test_update_from_3mf_keeps_what_is_not_ticked(self):
        project = self.add_project(plates=3)
        for name in ("lid", "mod"):
            fixtures.write_stl(os.path.join(self.dir, "stl", "GripV", "parts", name + ".stl"),
                               fixtures.box((4, 4, 4), center=(30, -40, 5)))
        project.plate_index = 0
        self.add_part("parts/lid.stl", use=False, angle=0.5)
        part = self.add_part()
        for use in (True, False):
            modifier = part.modifiers.add()
            modifier.path, modifier.use = "parts/%s.stl" % ("mod" if use else "lid"), use
        spare = self.add_part(use=False)
        spare.name = "spare"
        project.plate_index = 1
        self.add_part("parts/lid.stl")
        project.plates[1].use, project.plates[1].gap = False, 9
        project.plate_index = 2
        self.add_part(copies=2)
        self.build()
        for _ in range(2):  # the second time nothing changes any more
            self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
            self.assertEqual([(p.name, p.use) for p in project.plates],
                             [("Plate 1", True), ("Plate 2", False), ("Plate 3", True)])
            first = project.plates[0]
            self.assertEqual([(p.name, p.use) for p in first.parts],
                             [("lid.stl", False), ("box.stl", True), ("spare", False)])
            self.assertAlmostEqual(first.parts[0].angle, 0.5, places=5)
            self.assertEqual([m.use for m in first.parts[1].modifiers], [True, False])
            self.assertEqual((project.plates[1].gap, len(project.plates[1].parts)), (9, 1))
            from bl_ext.orca_test.orca_3mf import operators
            for plate in project.plates:
                self.assertEqual(operators.missing_parts(bpy.context.scene, project, plate), [])
        self.assertIn("kept plate Plate 2, which is not ticked", self.log())

    def test_a_plate_renamed_in_orca_keeps_its_parts_setup(self):
        project = self.add_project()
        seam = curve_object("SeamTop", [(26, -40, 10), (34, -40, 10)])
        self.add_part(seam=seam)
        project.plates[0].gap = 9
        self.build()
        self.edit_3mf("Metadata/model_settings.config", lambda t: re.sub(r'(source_file" value=")[^"]*/', r"\1", t)
                      .replace('"plater_name" value="Plate 1"', '"plater_name" value="Caps"'))
        fixtures.write_stl(os.path.join(self.dir, "stl", "other", "box.stl"), fixtures.box((4, 4, 4)))
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        plate = project.plates[0]
        self.assertEqual((plate.name, plate.gap, plate.parts[0].seam), ("Caps", 9, seam))
        self.assertIn("the tab's plate Plate 1, renamed", self.log())

    def test_a_part_turned_in_orca_leaves_other_projects_alone(self):
        from bl_ext.orca_test.orca_3mf import props
        for name in ("GripV_parts", "other"):
            self.add_project(name)
            props.link_part(self.add_part(), self.part, fresh=True)
        settings = bpy.context.scene.orca_reload
        self.part.orca_reload_setup.angle = math.radians(20)
        settings.project_index = 0
        self.build()

        def turn(m):  # 30 degrees around the vertical, on top
            v = [float(x) for x in m.group(2).split()]
            c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
            for k in (0, 3, 6):
                v[k], v[k + 1] = c * v[k] - s * v[k + 1], s * v[k] + c * v[k + 1]
            return m.group(1) + " ".join(map(repr, v)) + '"'
        self.edit_3mf("3D/3dmodel.model", lambda t: re.sub(r'(<item [^>]*transform=")([^"]*)"', turn, t))
        with zipfile.ZipFile(self.out()) as z:
            wanted = [float(v) for v in re.search(r'<item [^>]*transform="([^"]*)"', z.read(
                "3D/3dmodel.model").decode()).group(1).split()]
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        part = settings.projects[0].plates[0].parts[0]
        self.assertAlmostEqual(math.degrees(self.part.orca_reload_setup.angle), 20, places=3)
        self.assertAlmostEqual(math.degrees(part.instances[0].turn), 30, places=3)
        self.assertFalse(part.own)
        self.build()  # and it stands as Orca had it
        with zipfile.ZipFile(self.out()) as z:
            got = [float(v) for v in re.search(r'<item [^>]*transform="([^"]*)"', z.read(
                "3D/3dmodel.model").decode()).group(1).split()]
        for a, b in zip(got, wanted):
            self.assertAlmostEqual(a, b, places=3)
        # Turned over instead: the object's setup takes it, and the log says that others follow
        self.edit_3mf("3D/3dmodel.model", lambda t: re.sub(
            r'(<item [^>]*transform=")(\S+ ){9}', r"\g<1>1 0 0 0 -1 0 0 0 -1 ", t))
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        self.assertEqual(tuple(round(v, 4) for v in self.part.orca_reload_setup.up), (0, 0, -1))
        self.assertIn("also for 1 part of other projects", self.log())

    def test_a_part_that_differs_only_by_the_first_extruder_follows_its_object(self):
        from bl_ext.orca_test.orca_3mf import props
        self.add_project()
        self.assertFalse(props.link_part(self.add_part(), self.part, fresh=True))
        part = self.add_part(orca_object='[["extruder","1"]]')
        self.assertFalse(props.link_part(part, self.part))
        self.assertFalse(part.own)
        part = self.add_part(orca_object='[["extruder","2"]]')
        self.assertTrue(props.link_part(part, self.part))

    def test_scaled_in_orca_comes_in_unticked(self):
        project = self.add_project()
        self.add_part()
        self.build()
        self.edit_3mf("3D/3dmodel.model", lambda t: re.sub(
            r'(<item [^>]*transform=")1 0 0 0 1 0 0 0 1', r"\g<1>2 0 0 0 2 0 0 0 2", t))
        self.assertEqual(bpy.ops.orca_reload.update_from_3mf(filepath=self.out()), {'FINISHED'})
        part = project.plates[0].parts[0]
        self.assertEqual((part.use, part.mark), (False, 'WARNING'))
        self.assertIn("scaled in Orca", self.log())

    def test_numbered_builds_point_at_the_stls(self):
        project = self.add_project()
        project.overwrite = False
        self.add_part()
        self.build()
        folder = os.path.join(self.dir, "orca", "3mf_builds", "GripV")
        with zipfile.ZipFile(os.path.join(folder, "GripV_parts.3mf")) as z:
            source = re.search(r'source_file" value="([^"]*)"',
                               z.read("Metadata/model_settings.config").decode()).group(1)
        self.assertFalse(os.path.isabs(source))
        self.assertEqual(os.path.normpath(os.path.join(folder, source)), self.stl)

    def test_a_pasted_or_new_project_never_shares_a_3mf(self):
        settings = bpy.context.scene.orca_reload
        self.add_project()
        list_action('PROJECT', 'COPY')
        list_action('PROJECT', 'PASTE')
        list_action('PROJECT', 'PASTE')
        self.assertEqual([p.name for p in settings.projects],
                         ["GripV_parts", "GripV_parts_copy", "GripV_parts_copy2"])
        settings.projects.clear()
        for _ in range(3):
            list_action('PROJECT', 'ADD')
        settings.project_index = 0
        list_action('PROJECT', 'REMOVE')
        list_action('PROJECT', 'ADD')
        self.assertEqual(len({p.name for p in settings.projects}), 3)

    def test_editing_the_tab_during_a_build_never_mixes_up_spots(self):
        from bl_ext.orca_test.orca_3mf import operators
        project = self.add_project()
        self.add_part()
        self.add_part(copies=3).name = "three"
        self.add_part(copies=2).name = "changed"
        steps = operators._build_steps(types.SimpleNamespace(report=lambda *a: None), bpy.context, [project])
        next(steps)
        parts = project.plates[0].parts
        parts.remove(0)
        parts[1].copies = 5
        new = parts.add()
        new.name, new.path = "new", "parts/box.stl"
        for _ in steps:
            pass
        self.assertEqual([(p.name, p.copies, props_placed(p)) for p in parts],
                         [("three", 3, 3), ("changed", 5, 0), ("new", 1, 0)])

    def test_opening_a_file_ends_the_build(self):
        from bl_ext.orca_test.orca_3mf import operators, props
        project = self.add_project()
        self.add_part()
        op = types.SimpleNamespace(report=lambda *a: self.fail("nothing to report"))
        op._steps = operators._build_steps(op, bpy.context, [project])
        next(op._steps)
        props.set_building(0)
        operators.ORCA_OT_build.cancel(op, bpy.context)
        self.assertEqual(props.building(), props.BUILD_IDLE)
        props.set_building(0)
        bpy.ops.wm.read_homefile(use_empty=True)
        self.assertEqual(props.building(), props.BUILD_IDLE)

    def test_guides_in_hidden_collections_are_read_with_their_modifiers(self):
        from bl_ext.orca_test.orca_3mf import blender_seams, blender_supports
        scene = bpy.context.scene
        view_layer = bpy.context.view_layer
        shelf = bpy.data.collections.new("guides")
        scene.collection.children.link(shelf)
        self.addCleanup(lambda: bpy.data.collections.remove(shelf))
        guide = mesh_object("guide", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], faces=[(0, 1, 2)])
        scene.collection.objects.unlink(guide)
        shelf.objects.link(guide)
        guide.data.edges[0].use_seam = True
        guide.modifiers.new("a", 'ARRAY').count = 3
        layer = view_layer.layer_collection.children["guides"]
        collections = len(bpy.data.collections)

        def states():
            yield "shown"
            layer.exclude = True
            yield "excluded"
            layer.exclude = False
            shelf.hide_viewport = True
            yield "collection disabled"
            shelf.hide_viewport = False
            guide.hide_viewport = True
            yield "disabled"
            guide.hide_viewport = False
            view_layer.update()
            guide.hide_set(True)
            yield "eye"
        for state in states():
            with self.subTest(state):
                before = (layer.exclude, shelf.hide_viewport, guide.hide_viewport)
                self.assertEqual(len(blender_seams.mesh_segments(guide, bpy.context)[0]), 3)
                faces, problem = blender_supports.support_faces(guide, bpy.context, helper=True)
                self.assertEqual((len(faces.states), problem), (3, None))
                self.assertEqual((layer.exclude, shelf.hide_viewport, guide.hide_viewport), before)
                self.assertEqual(len(bpy.data.collections), collections)
        self.assertTrue(guide.hide_get())

    def settings_text(self, **changes):
        import json
        from bl_ext.orca_test.orca_3mf import build3mf
        cfg = {"print_settings_id": "mine", "printer_settings_id": "A1", "filament_settings_id": ["PLA"],
               "inherits_group": ["std", "", ""], "different_settings_to_system": ["", "", ""],
               "wall_loops": "2", "layer_height": "0.2", "z_hop": ["1"], "nozzle_temperature": ["220"]}
        cfg.update(changes)
        return json.dumps({build3mf.SETTINGS: json.dumps(cfg)})

    def loaded_settings(self, project):
        import json
        from bl_ext.orca_test.orca_3mf import build3mf
        return json.loads(json.loads(project.profiles)[build3mf.SETTINGS])

    def test_scenes_in_one_folder_never_change_each_others_base_presets(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        other = bpy.data.scenes.new("Other")
        self.addCleanup(lambda: bpy.data.scenes.remove(other))
        third = bpy.data.scenes.new("Third")
        self.addCleanup(lambda: bpy.data.scenes.remove(third))
        blend = os.path.join(self.dir, "x.blend")
        texts = {scene: self.settings_text(), other: self.settings_text(wall_loops="4", layer_height="0.12"),
                 third: self.settings_text(wall_loops="9", different_settings_to_system=["wall_loops", "", ""])}
        for s, text in texts.items():
            s.orca_reload.save_printer = s.orca_reload.save_filament = True
            project = s.orca_reload.projects.add()
            project.name, project.profiles = "p", text
        for _ in range(2):
            written = [props.write_saved_json(s, blend) for s in texts]
        self.assertEqual(written, [[], [], []])  # saved again: nothing moves
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "print_profiles", "process"))),
                         ["std.json", "std_2.json"])
        for s, text in texts.items():
            project = s.orca_reload.projects[0]
            wanted = self.loaded_settings(project)
            project.profiles = ""
            props.load_saved_json(s, props.saved_json_path(s, blend))
            self.assertEqual(self.loaded_settings(s.orca_reload.projects[0]), wanted)

    def test_load_from_json_after_a_preset_and_after_the_3mf_is_gone(self):
        import json
        from bl_ext.orca_test.orca_3mf import build3mf, props
        source = os.path.join(self.dir, "source.3mf")
        with zipfile.ZipFile(source, "w") as z:
            z.writestr(build3mf.SETTINGS, json.loads(self.settings_text())[build3mf.SETTINGS])
        project = self.add_project()
        self.assertEqual(bpy.ops.orca_reload.load_profiles(filepath=source), {'FINISHED'})
        for name, preset in (("walls", {"print_settings_id": "walls", "inherits": "std", "wall_loops": "5"}),
                             ("hot", {"filament_settings_id": ["hot"], "nozzle_temperature": ["240"]})):
            path = os.path.join(self.dir, name + ".json")
            with open(path, "w") as f:
                json.dump(dict(preset, name=name), f)
            self.assertEqual(bpy.ops.orca_reload.apply_preset(filepath=path), {'FINISHED'})
        self.assertTrue(props.saved_from(project).endswith("source.3mf + walls.json + hot.json"))
        wanted = self.loaded_settings(project)
        scene = bpy.context.scene
        saved = props.saved_json_path(scene, os.path.join(self.dir, "x.blend"))
        props.write_saved_json(scene, os.path.join(self.dir, "x.blend"))
        with open(os.path.join(self.dir, "print_profiles", "process", "std.json")) as f:
            self.assertNotIn("wall_loops", json.load(f))  # the preset's value is not the base's
        scene.orca_reload.projects.clear()
        props.load_saved_json(scene, saved)
        self.assertEqual(self.loaded_settings(scene.orca_reload.projects[0]), wanted)
        # A JSON from before kept the presets in the same text
        with open(saved) as f:
            old = f.read()
        with open(saved, "w") as f:
            f.write(old.replace('source.3mf"', 'source.3mf + walls.json"'))
        scene.orca_reload.projects.clear()
        props.load_saved_json(scene, saved)
        self.assertEqual(self.loaded_settings(scene.orca_reload.projects[0]), wanted)
        os.remove(source)
        lines = props.load_saved_json(scene, saved)
        self.assertEqual(self.loaded_settings(scene.orca_reload.projects[0]), wanted)
        self.assertIn("is gone", "\n".join(lines))

    def test_load_from_json_keeps_same_named_projects_apart_and_asks_before_replacing(self):
        from bl_ext.orca_test.orca_3mf import props
        scene = bpy.context.scene
        settings = scene.orca_reload
        for folder in ("GripV", "GripX"):
            project = self.add_project("parts")
            project.folder = folder
            self.add_part()
        settings.project_index = 0
        blend = os.path.join(self.dir, "x.blend")
        props.write_saved_json(scene, blend)
        saved = props.saved_json_path(scene, blend)
        root = settings.project_root
        self.build()  # GripV/parts.3mf is there now
        self.assertEqual(props.load_saved_json(scene, saved), ["Replaced parts", "Replaced parts"])
        self.assertTrue(settings.projects[0].overwrite)  # as it was in the tab
        settings.projects.clear()
        settings.project_root = "elsewhere"
        lines = props.load_saved_json(scene, saved)
        self.assertEqual([(p.folder, p.overwrite) for p in settings.projects], [("GripV", False), ("GripX", True)])
        self.assertIn("3MF root is now %s (it was elsewhere)" % root, lines)
        # Moved to another folder since: still that project
        settings.projects.remove(1)
        props.write_saved_json(scene, blend)
        settings.projects[0].folder = "moved"
        props.load_saved_json(scene, saved)
        self.assertEqual([p.folder for p in settings.projects], ["GripV"])

    def test_panels_draw(self):
        """Draws every panel and list row into a stand-in layout that checks each property, operator and icon."""
        from bl_ext.orca_test.orca_3mf import ui
        icons = set(bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys())
        self.assertFalse(set(ui.ICONS.values()) - icons)
        test = self

        class Layout:
            def __init__(self):
                self.drawn = []

            def __getattr__(self, name):
                return lambda *args, **kwargs: self._call(name, args, kwargs)

            def __setattr__(self, name, value):
                object.__setattr__(self, name, value)

            def _call(self, name, args, kwargs):
                icon = kwargs.get("icon")
                if icon:
                    test.assertIn(icon, icons)
                if name == "prop":
                    test.assertIn(args[1], args[0].bl_rna.properties.keys(), args[1])
                elif name == "operator":
                    category, op = args[0].split(".")
                    test.assertTrue(hasattr(getattr(bpy.ops, category), op), args[0])
                    return type("Props", (), {})()
                elif name == "template_list":
                    test.assertIn(args[3], args[2].bl_rna.properties.keys())
                    test.assertIn(args[5], args[4].bl_rna.properties.keys())
                self.drawn.append(name)
                return Layout()

        self.add_project(plates=2)
        self.add_part(seam=curve_object("SeamTop", [(26, -40, 10), (34, -40, 10)]), copies=2)
        modifier = self.add_part(path="parts/missing.stl").modifiers.add()
        modifier.path = "parts/box.stl"
        modifier.orca_part = '[["sparse_infill_density", "100%"]]'
        self.build()
        bpy.context.window_manager.orca_reload_tips = True
        context = bpy.context
        for cls in ui.classes:
            if issubclass(cls, bpy.types.Panel):
                if hasattr(cls, "poll"):
                    self.assertTrue(cls.poll(context), cls.__name__)
                panel = type("P", (), {"layout": Layout()})()
                if hasattr(cls, "draw_header"):
                    cls.draw_header(panel, context)
                cls.draw(panel, context)
        project = context.scene.orca_reload.projects[0]
        rows = [(ui.ORCA_UL_projects, context.scene.orca_reload, project),
                (ui.ORCA_UL_plates, project, project.plates[1]),
                (ui.ORCA_UL_parts, project.plates[1], project.plates[1].parts[0]),
                (ui.ORCA_UL_parts, project.plates[1], project.plates[1].parts[1]),
                (ui.ORCA_UL_log, context.window_manager, context.window_manager.orca_reload_log[0])]
        for cls, data, item in rows:
            cls.draw_item(None, context, Layout(), data, item, 0, None, "", 0)
        # While a build runs, its progress bar takes the place of the project row or of the 3MF root
        wm = context.window_manager
        from bl_ext.orca_test.orca_3mf import props
        self.addCleanup(props.set_building, props.BUILD_IDLE)
        for building in (0, -1):
            props.set_building(building)
            wm.orca_reload_status = "Part 1/2 | 0.4s"
            layout = Layout()
            ui.ORCA_UL_projects.draw_item(None, context, layout, context.scene.orca_reload, project, 0, None, "", 0)
            panel = type("P", (), {"layout": Layout()})()
            ui.VIEW3D_PT_orca_reload.draw(panel, context)

    def test_panels_and_operators_are_registered(self):
        for name in ("VIEW3D_PT_orca_reload", "VIEW3D_PT_orca_reload_info", "VIEW3D_PT_orca_reload_projects",
                     "VIEW3D_PT_orca_reload_plates", "VIEW3D_PT_orca_reload_parts"):
            self.assertTrue(hasattr(bpy.types, name), name)
        for op in ("list_action", "add_parts", "browse_part", "browse_root", "browse_template", "import_project",
                   "build", "cancel_build", "clear_log"):
            self.assertTrue(hasattr(bpy.ops.orca_reload, op), op)


if __name__ == "__main__":
    # Run through Blender (`blender -b -P test_blender.py`), whose Python exposes the full command line in
    # sys.argv; pass an explicit argv so unittest does not try to parse Blender's own flags.
    unittest.main(argv=[os.path.abspath(__file__)], verbosity=2)
