import unittest

from geometry_validator.geometry_commands import GeometryCommandError, run_geometry_commands
from state.state_manager import StateManager


class GeometryWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.manager = StateManager()

    def run_commands(self, *commands, **kwargs):
        return run_geometry_commands(self.manager, "workspace", list(commands), **kwargs)

    def test_preview_is_read_only_and_preserves_redo(self):
        seed = self.run_commands({"tool": "create_point", "coordinates": [0, 0]})
        seed_id = seed["canvas"]["add"][0]["id"]
        revision = self.run_commands({"tool": "undo"})["canvas_revision"]
        preview = self.run_commands({"tool": "create_point", "coordinates": [2, 0]}, expected_revision=revision, preview=True)
        self.assertEqual(preview["canvas_revision"], revision)
        self.assertEqual(len(preview["canvas"]["add"]), 1)
        self.assertEqual(self.manager.canvas_metadata("workspace", include_objects=True)["objects"], [])
        redo = self.run_commands({"tool": "redo"})
        self.assertEqual(redo["canvas"]["add"][0]["id"], seed_id)
        with self.assertRaises(GeometryCommandError):
            self.run_commands({"tool": "create_point", "coordinates": [1, 0]}, expected_revision=revision, preview=True)

    def test_styles_undo_and_visibility_keep_coordinates(self):
        created = self.run_commands({"tool": "create_point", "coordinates": [3, 7]})
        key = created["canvas"]["add"][0]["id"]
        self.run_commands({"tool": "set_object_style", "target_id": key, "color": "#1122aa", "opacity": .5})
        self.run_commands({"tool": "set_object_style", "target_id": key, "label_visible": False})
        self.assertEqual(self.manager.get_object("workspace", key)["display_style"],
                         {"color": "#1122aa", "opacity": .5, "label_visible": False})
        self.run_commands({"tool": "undo"})
        reset = self.run_commands({"tool": "undo"})["canvas"]["update"][0]
        self.assertEqual(reset["display_style"], {})
        self.assertEqual(reset["position"], [3, 7])
        self.run_commands({"tool": "set_visibility", "objects": [key], "visible": False})
        self.assertIs(self.run_commands({"tool": "undo"})["canvas"]["update"][0]["hidden"], False)

    def test_mark_angle_recomputes_and_rejects_undefined_angle(self):
        seed = self.run_commands(
            {"tool": "create_point", "coordinates": [2, 0], "key": "first"},
            {"tool": "create_point", "coordinates": [0, 0], "key": "vertex"},
            {"tool": "create_point", "coordinates": [2, 2], "key": "last"},
            {"tool": "mark_angle", "points": ["@first", "@vertex", "@last"]},
        )
        first, vertex, last, marker = seed["canvas"]["add"]
        self.assertAlmostEqual(marker["angle_degrees"], 45)
        self.assertFalse(marker["right_angle"])
        revised = self.run_commands({"tool": "move_point", "points": [last["id"]], "coordinates": [0, 2]})
        changed = next(obj for obj in revised["canvas"]["update"] if obj["id"] == marker["id"])
        self.assertAlmostEqual(changed["angle_degrees"], 90)
        self.assertTrue(changed["right_angle"])
        with self.assertRaises(GeometryCommandError):
            self.run_commands({"tool": "mark_angle", "points": [first["id"], vertex["id"], first["id"]]})
