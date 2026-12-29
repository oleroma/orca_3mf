"""Tests for plate_names.py ("/folder (label)" plate names). Plain Python, no Blender:

    python -I tests/test_plate_names.py
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "orca_3mf"))

import plate_names  # noqa: E402


def names(project, plates):
    """The names written for plates [(folder, STL or list of STLs)]."""
    plates = [(name, [stls] if isinstance(stls, str) else stls) for name, stls in plates]
    return [plate_names.written(name, label) for (name, _), label in zip(plates, plate_names.labels(plates, project))]


VARIANTS = ("cap_plate", "cap_knob", "dpad_stick_cap_plate", "dpad_stick_cap_knob")


class PlateNamesTest(unittest.TestCase):
    def test_plates_of_one_folder_are_told_apart(self):
        for v in VARIANTS + ("stock_bumpers_cap_knob",):
            bumpers = "_stock_bumpers" if "bumpers" in v else ""
            got = names("GripV_case_standard_" + v, [("case_standard", s + ".stl") for s in (
                "case_bottom_standard" + bumpers, "case_top_standard_" + v, "case_top_standard_%s_top_grid" % v,
                "case_bottom_indent" + bumpers, "case_top_indent_" + v, "case_top_indent_%s_top_grid" % v)])
            self.assertEqual(got, ["/case_standard (%s)" % label for label in (
                "bottom", "top", "top_grid", "bottom_indent", "top_indent", "indent top_grid")], v)

    def test_a_piece_of_the_projects_name_is_cut_only_whole(self):
        for v in VARIANTS:  # cap_plate goes, the plate of middle_plate stays
            got = names("GripV_case_hollow_" + v, [("case_hollow", s + ".stl") for s in (
                "case_bottom_hollow", "case_top_hollow_" + v, "case_top_hollow_%s_top_grid" % v, "case_middle_plate")])
            self.assertEqual(got, ["/case_hollow (%s)" % label for label in (
                "bottom", "top", "top_grid", "middle_plate")], v)

    def test_variants_in_one_project(self):
        got = names("GripD_case", [("case", "case_bottom.stl"), ("case", "case_bottom_indent.stl")] + [
            ("circle_holes", "case_top%s_%s_circle_holes.stl" % (i, v)) for i in ("", "_indent") for v in VARIANTS])
        self.assertEqual(got, ["/case", "/case (indent)"] + ["/circle_holes (%s%s)" % (i, v) for i in ("", "indent_")
                                                            for v in VARIANTS])

    def test_a_plate_alone_in_its_folder_has_no_label(self):
        self.assertEqual(names("p", [("case", "a.stl"), ("tight/cap_loose", ["b.stl", "c.stl"]), ("", "d.stl")]),
                         ["/case", "/tight/cap_loose", ""])

    def test_the_same_folder_however_it_is_typed(self):
        self.assertEqual(names("p", [("/Case", "red.stl"), ("case/", "blue.stl")]), ["/Case (red)", "/case (blue)"])

    def test_plates_that_cannot_be_told_apart_are_numbered(self):
        self.assertEqual(names("p", [("cover", "battery_cover.stl"), ("cover", "battery_cover.stl")]),
                         ["/cover (1)", "/cover (2)"])
        self.assertEqual(names("p", [("x", "red.stl"), ("x", "red.stl"), ("x", "blue.stl")]),
                         ["/x (red 1)", "/x (red 2)", "/x (blue)"])

    def test_several_stls_give_the_words_they_share(self):
        self.assertEqual(names("p", [("x", ["lid_red.stl", "../box_red.stl"]), ("x", ["lid_blue.stl", "box_blue.stl"]),
                                     ("x", ["lid.stl", "box.stl"]), ("x", [])]),
                         ["/x (red)", "/x (blue)", "/x (1)", "/x (2)"])

    def test_names_are_read_back_as_folders(self):
        folders = {"case", "case (old)"}
        for name, folder in (("/case (indent top_grid)", "case"), ("/case", "case"), ("case", "case"),
                             ("/case (old)", "case (old)"), ("/case (old) (top)", "case (old)"),
                             ("case (old)", "case (old)"), ("lid (red)", "lid (red)"),  # not written by Build
                             ("/tight/cap (1)", "tight/cap"), ("", "")):
            self.assertEqual(plate_names.read(name, folders.__contains__), folder, name)

    def test_labels_never_hold_brackets(self):
        got = names("p", [("x", "wheel_(red).stl"), ("x", "wheel_(blue).stl")])
        self.assertEqual(got, ["/x (red)", "/x (blue)"])
        self.assertEqual({plate_names.read(n, lambda f: False) for n in got}, {"x"})


if __name__ == "__main__":
    unittest.main()
