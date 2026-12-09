import json
import unittest
from math import dist
from unittest.mock import patch

from fastapi.testclient import TestClient

from controller import xuly_chatbot as chat
from controller.execution_controller import ExecutionController
from geometry_validator.geometry_registry import NameManager
from main import app
from orchestrator.orchestrator import Orchestrator
from orchestrator.problem_context import retrieve_context, scoped_context
from state.state_manager import StateManager


class GeometryObjectContextTests(unittest.TestCase):
    def setUp(self):
        self.manager = StateManager()
        self.conversation = "geometry-context"
        self.enterContext(patch.object(chat, "state_manager", self.manager))
        self.enterContext(patch.object(chat, "execution_controller", ExecutionController(self.manager)))

    def state(self):
        return self.manager.get_state(self.conversation)

    def run_tasks(self, question, *tasks, selected=None):
        plan = {
            "_canvas_confirmation": "Đã cập nhật hình.",
            "tasks": [{
                "id": f"task_{index}", "domain": "geometry", "depends_on": [],
                **task,
            } for index, task in enumerate(tasks)],
        }
        with patch.object(chat, "create_plan", return_value=plan):
            return chat.xuly_thongtin(question, self.conversation, selected_object_ids=selected)

    def triangle(self, x, length, *, shared=None, names=("A", "B", "C")):
        a, b, c = names
        response = self.run_tasks(
            f"Vẽ thêm tam giác {a}{b}{c}." if not shared else f"Vẽ tam giác {a}{b}{c} dùng chung điểm A.",
            {"operation": "draw_polygon_2d", "input": {
                "vertices": list(names),
                "coordinates": {a: [x, 0], b: [x + length, 0], c: [x, 3]},
                "constraints": [{"type": "segment_length", "segment": [a, b], "length": length}],
                **({"point_refs": {a: shared}} if shared else {}),
            }},
        )
        self.assertTrue(response["success"], response)
        return response["canvas"]["add"][0]

    def test_distinct_abc_shapes_keep_their_coordinates_and_constraints(self):
        left = self.triangle(0, 4)
        right = self.triangle(10, 6)
        self.assertEqual(left["label"], right["label"])
        self.assertNotEqual(left["group_ids"], right["group_ids"])
        self.assertTrue(set(left["point_ids"].values()).isdisjoint(right["point_ids"].values()))
        self.assertEqual(right["coordinates"]["A"], [10, 0])
        for shape, expected in ((left, 4), (right, 6)):
            segment = [shape["point_ids"][name] for name in "AB"]
            self.assertAlmostEqual(dist(*[shape["coordinates"][name] for name in "AB"]), expected)
            self.assertTrue(any(
                constraint["point_refs"]["segment"] == segment and constraint["length"] == expected
                for constraint in self.state()["constraints"].values()
            ))

    def test_duplicate_labels_can_coexist_in_one_plan(self):
        def shape(x):
            return {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "C"],
                "coordinates": {"A": [x, 0], "B": [x+4, 0], "C": [x, 3]},
            }}
        response = self.run_tasks("Vẽ hai tam giác ABC độc lập.", shape(0), shape(10))
        self.assertTrue(response["success"], response)
        first, second = response["canvas"]["add"]
        self.assertEqual(second["coordinates"]["A"], [10, 0])
        self.assertNotEqual(first["point_ids"]["A"], second["point_ids"]["A"])

    def test_explicitly_shared_point_belongs_to_both_groups(self):
        first = self.triangle(0, 4)
        shared = first["point_ids"]["A"]
        second = self.triangle(0, 6, shared=shared, names=("A", "D", "E"))
        point = self.state()["geometry_registry"]["points"][shared]
        self.assertEqual(second["point_ids"]["A"], shared)
        self.assertEqual(set(point["group_ids"]), set(first["group_ids"] + second["group_ids"]))
        line = chat.connect_canvas_points(self.conversation, first["point_ids"]["B"], second["point_ids"]["D"])
        self.assertEqual(set(line["group_ids"]), set(first["group_ids"] + second["group_ids"]))

    def test_rename_keeps_dependency_and_delete_cascades_by_id(self):
        tri = self.triangle(0, 4)
        original = tri["point_ids"]["A"]
        result = self.run_tasks(
            "Dựng trung điểm M của đoạn AB.",
            {"operation": "draw_point", "input": {
                "name": "M", "constructions": {"M": {"construct": "midpoint", "depends_on": ["A", "B"]}},
            }},
        )
        self.assertTrue(result["success"], result)
        midpoint = result["canvas"]["add"][0]["id"]
        response = self.run_tasks(
            "Đổi tên điểm A thành K.", {"operation": "rename_object", "input": {"target_ref": original, "label": "K"}},
        )
        self.assertEqual(response["canvas"]["update"][0]["point_ids"]["K"], original)
        registry = self.state()["geometry_registry"]
        self.assertIn(midpoint, registry["dependents"][original])
        self.assertEqual(registry["constructions"][midpoint]["depends_on"], [original, tri["point_ids"]["B"]])
        result = self.run_tasks("Xóa điểm K.", {"operation": "remove_object", "input": {"target_ref": original}})
        self.assertEqual(set(result["canvas"]["remove"]), {midpoint, tri["id"]})

    def test_selected_area_uses_the_target_and_ambiguous_question_asks(self):
        first = self.triangle(0, 4)
        second = self.triangle(10, 6)
        with patch.object(chat, "create_plan") as plan:
            ambiguous = chat.xuly_thongtin("Tính diện tích tam giác ABC.", self.conversation)
            plan.assert_not_called()
        self.assertIn("chọn hình", ambiguous["message"]["content"])
        reply = self.run_tasks(
            "Đo diện tích tam giác ABC.",
            {"operation": "measure_object", "input": {"metric": "area"}}, selected=[second["id"]],
        )
        self.assertIn("9 đơn vị tọa độ", reply["message"]["content"])
        self.assertNotIn("6 đơn vị tọa độ", reply["message"]["content"])
        ctx = self.state()["problem_context"]
        self.assertEqual(ctx["target_object_ids"], [second["id"]])
        self.assertEqual(ctx["target_group_ids"], second["group_ids"])
        self.assertNotIn(first["point_ids"]["A"], ctx["data_provenance"]["points"])

    def test_http_selection_reaches_the_answer_prompt(self):
        first = self.triangle(0, 4)
        second = self.triangle(10, 6)
        answer = {"tasks": [{"id": "solve", "operation": "answer", "input": {}}]}
        with (
            patch.object(chat, "create_plan", return_value=answer),
            patch.object(chat, "_generate_final_answer", return_value=("Kết quả.", {"status": "not_required"})) as model,
            TestClient(app) as client,
        ):
            reply = client.post("/chat", json={
                "message": "Tính diện tích tam giác ABC.", "conversation_id": self.conversation,
                "selected_object_ids": [second["id"]],
            })
        self.assertEqual(reply.status_code, 200, reply.text)
        prompt = json.loads(model.call_args.args[0].splitlines()[-1])
        self.assertEqual([obj["id"] for obj in prompt["objects"]], [second["id"]])
        self.assertNotIn(first["id"], model.call_args.args[0])

    def test_independent_canvas_growth_does_not_inflate_planner_payload(self):
        first = self.triangle(0, 4)
        question = f"Đo diện tích đối tượng {first['id']}."
        scope_before = scoped_context(self.state(), retrieve_context(question, self.state()))
        for index in range(20):
            self.triangle(10 + 10 * index, 4)
        scope_after = scoped_context(self.state(), retrieve_context(question, self.state()))
        for section in ("canvas_objects", "constraints", "geometry_registry"):
            self.assertEqual(scope_before[section], scope_after[section])
        unrelated = scoped_context(self.state(), retrieve_context("Giải phương trình x^2 = 2.", self.state()))
        self.assertEqual(unrelated["canvas_objects"], {})
        self.assertEqual(unrelated["recent_turns"], [])
        with patch.object(chat.llm_client, "generate_json", side_effect=[
            {"skills": ["plane_geometry"]}, {"tasks": [{"operation": "measure_object", "input": {"metric": "area"}}]},
        ]) as generate:
            Orchestrator(chat.llm_client).create_plan(question, self.state())
        request = json.loads(generate.call_args.kwargs["user_prompt"].splitlines()[-1])
        self.assertEqual(list(request["canvas_objects"]), [first["id"]])

    def test_legacy_snapshot_keeps_object_ids_and_resolves_points(self):
        a = {"id": "point_A", "kind": "point", "label": "A", "position": [0, 0], "dimension": "2d"}
        line = {"id": "old_line", "kind": "line", "label": "AB", "point_names": ["A", "B"],
                "points": [[0, 0], [4, 0]], "dimension": "2d"}
        self.manager.add_object(self.conversation, a)
        self.manager.add_object(self.conversation, line)
        snapshot = self.state()
        snapshot.pop("geometry_registry")
        self.manager._states[self.conversation] = snapshot
        state = self.state()
        self.assertEqual(state["canvas_objects"], {"point_A": a, "old_line": line})
        self.assertEqual(state["geometry_registry"]["objects"]["old_line"]["point_ids"]["A"], "point_A")
        self.assertEqual(
            chat.connect_canvas_points(self.conversation, "A", "B")["points"], [[0, 0], [4, 0]],
        )

    def test_names_auto_allocate_and_local_rename_conflicts_are_rejected(self):
        manager = NameManager()
        self.assertEqual(manager.allocate(set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")), "A₁")
        response = self.run_tasks("Tạo một điểm.", {"operation": "draw_point", "input": {"position": [0, 0]}})
        self.assertEqual(response["canvas"]["add"][0]["label"], "A")
        shape = self.triangle(10, 4)
        with self.assertRaisesRegex(ValueError, "đã được dùng"):
            self.manager.rename_geometry(self.conversation, shape["point_ids"]["A"], "B")

    def test_update_by_object_id_changes_only_the_selected_triangle(self):
        first = self.triangle(0, 4)
        second = self.triangle(10, 6)
        result = self.run_tasks(
            "Dời đỉnh C của tam giác thứ nhất.", {
                "operation": "update_object",
                "input": {"object_id": first["id"], "coordinates": {"C": [1, 3]}},
            },
        )
        self.assertTrue(result["success"], result)
        updated, = result["canvas"]["update"]
        self.assertEqual(updated["id"], first["id"])
        self.assertEqual(updated["coordinates"]["C"], [1, 3])
        self.assertEqual(self.state()["canvas_objects"][second["id"]]["coordinates"]["C"], [10, 3])

    def test_recent_base_midpoint_stays_in_the_latest_group(self):
        first = self.triangle(0, 4)
        second, = self.run_tasks(
            "Vẽ thêm tam giác ABC.", {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "C"], "base_edge": ["A", "B"],
                "coordinates": {"A": [10, 0], "B": [16, 0], "C": [10, 3]},
            }},
        )["canvas"]["add"]
        with patch.object(chat, "create_plan") as model:
            result = chat.xuly_thongtin(
                "Vẽ trung điểm cạnh đáy hình vừa tạo.", self.conversation,
            )
        model.assert_not_called()
        self.assertTrue(result["success"], result)
        midpoint, = result["canvas"]["add"]
        spec = self.state()["geometry_registry"]["constructions"][midpoint["id"]]
        self.assertEqual(spec["depends_on"], [second["point_ids"][name] for name in "AB"])
        self.assertEqual(midpoint["position"], [13, 0])
        self.assertNotIn(first["group_ids"][0], midpoint["group_ids"])

    def test_point_provenance_distinguishes_problem_data_and_illustration(self):
        result = self.run_tasks(
            "Cho A(1,2). Vẽ thêm các điểm làm hình minh họa.",
            {"operation": "draw_point", "input": {"name": "A", "coordinates": {"A": [1, 2]}}},
            {"operation": "draw_point", "input": {
                "name": "B", "coordinates": {"B": [3, 4]},
                "coordinate_control": {"point_B": {"source": "user"}},
            }},
        )
        first, second = result["canvas"]["add"]
        points = self.state()["geometry_registry"]["points"]
        self.assertEqual(points[first["id"]]["provenance"], "problem_given")
        self.assertEqual(points[second["id"]]["provenance"], "illustration")

    def test_shared_edge_is_one_registry_edge_in_two_groups(self):
        first = self.triangle(0, 4)
        response = self.run_tasks(
            "Vẽ tam giác ABD dùng chung cạnh AB.",
            {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "D"], "coordinates": {"D": [0, -3]},
                "point_refs": {name: first["point_ids"][name] for name in "AB"},
            }},
        )
        self.assertTrue(response["success"], response)
        second, = response["canvas"]["add"]
        self.assertNotEqual(first["group_ids"], second["group_ids"])
        registry = self.state()["geometry_registry"]
        both = set(registry["objects"][first["id"]]["edge_ids"]).intersection(
            registry["objects"][second["id"]]["edge_ids"],
        )
        edge_id, = both
        self.assertEqual(set(registry["edges"][edge_id]["group_ids"]), set(first["group_ids"] + second["group_ids"]))

    def test_repeated_illustrative_triangle_has_a_separate_layout(self):
        first = self.triangle(0, 4)
        second = self.triangle(0, 4)
        self.assertNotEqual(first["coordinates"], second["coordinates"])
        self.assertGreater(second["coordinates"]["A"][0], first["coordinates"]["B"][0])

    def test_segment_command_references_existing_points_rather_than_copying_them(self):
        triangle = self.triangle(0, 4)
        result = self.run_tasks(
            "Vẽ đoạn AB.", {"operation": "draw_line", "input": {"points": ["A", "B"], "extent": "segment"}},
        )
        line, = result["canvas"]["add"]
        self.assertEqual(line["point_ids"], {name: triangle["point_ids"][name] for name in "AB"})
        self.assertEqual(line["group_ids"], triangle["group_ids"])

    def test_direct_canvas_actions_use_selected_ids_without_a_model(self):
        triangle = self.triangle(0, 4)
        key = triangle["id"]
        with patch.object(chat, "create_plan") as planner:
            selected = chat.xuly_thongtin(f"Chọn đối tượng {key}.", self.conversation)
            measured = chat.xuly_thongtin("Đo diện tích.", self.conversation)
            deleted = chat.xuly_thongtin(f'Hãy xóa đối tượng "{key}" khỏi canvas.', self.conversation)
        planner.assert_not_called()
        self.assertEqual(selected["selected_object_ids"], [key])
        self.assertIn("6 đơn vị tọa độ", measured["message"]["content"])
        self.assertEqual(deleted["canvas"]["remove"], [key])

    def test_legacy_constraint_with_ids_equal_to_labels_keeps_both_endpoints(self):
        for name, x in (("A", 0), ("B", 3)):
            self.manager.add_object(self.conversation, {
                "id": name, "kind": "point", "label": name, "position": [x, 0], "dimension": "2d",
            })
        self.manager.set_constraint(self.conversation, "saved", {
            "type": "segment_length", "segment": ["A", "B"], "length": 3,
            "object_ids": ["A", "B"], "status": "verified",
        })
        self.assertEqual(self.state()["constraints"]["saved"]["point_refs"]["segment"], ["A", "B"])
        response = self.run_tasks(
            "Dời điểm A.", {"operation": "update_object", "input": {"object_id": "A", "position": [1, 0]}},
        )
        self.assertTrue(response["success"], response)
        state = self.state()
        self.assertAlmostEqual(
            dist(*(state["canvas_objects"][name]["position"] for name in "AB")), 3,
        )

    def test_generated_point_names_use_numeric_suffixes_in_canvas_and_constraints(self):
        self.triangle(0, 4)
        self.run_tasks("Vẽ điểm D1.", {
            "operation": "draw_point", "input": {"name": "D1", "coordinates": {"D1": [2, 7]}},
        })
        response = self.run_tasks("Vẽ thêm một tam giác đều cạnh 5 bên phải.", {
            "operation": "draw_polygon_2d", "input": {
                "vertices": ["D", "C_new", "D_new"],
                "coordinates": {"D": [6, 0], "C_new": [11, 0], "D_new": [8.5, 5 * 3 ** 0.5 / 2]},
                "constraints": [{"type": "equilateral_triangle", "points": ["D", "C_new", "D_new"]}],
            },
        })
        self.assertTrue(response["success"], response)
        triangle, = response["canvas"]["add"]
        self.assertEqual(triangle["vertices"], ["D", "C1", "D2"])
        self.assertEqual(set(triangle["point_ids"]), {"D", "C1", "D2"})
        label, = response["message"]["verified_geometry"]
        self.assertTrue(label.startswith("Ba cạnh bằng nhau ("))
        self.assertCountEqual(label.removeprefix("Ba cạnh bằng nhau (").removesuffix(")").split(", "), ["D", "C1", "D2"])

    def test_added_triangle_to_the_right_does_not_share_or_overlap_a_vertex(self):
        first, = self.run_tasks("Vẽ tam giác ABC.", {
            "operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "C"],
                "coordinates": {"A": [0, 0], "B": [0, 3], "C": [4, 0]},
            },
        })["canvas"]["add"]
        for proposal_refs in ({}, {"point_refs": {"C": first["point_ids"]["C"]}}):
            with self.subTest(proposal_refs=proposal_refs):
                response = self.run_tasks(
                    "Vẽ thêm một tam giác đều cạnh 5 ở bên phải tam giác ABC.",
                    {"operation": "draw_polygon_2d", "input": {
                        "vertices": ["C", "D", "E"],
                        "coordinates": {"C": [4, 0], "D": [9, 0], "E": [6.5, 5 * 3 ** 0.5 / 2]},
                        "constraints": [{"type": "equilateral_triangle", "points": ["C", "D", "E"]}],
                        **proposal_refs,
                    }},
                )
                self.assertTrue(response["success"], response)
                second, = response["canvas"]["add"]
                self.assertTrue(set(second["point_ids"].values()).isdisjoint(first["point_ids"].values()))
                self.assertNotIn("C", second["vertices"])
                self.assertGreater(min(point[0] for point in second["coordinates"].values()), 4)
                a, b, c = second["coordinates"].values()
                for start, end in ((a, b), (b, c), (c, a)):
                    self.assertAlmostEqual(dist(start, end), 5)

    def test_using_two_existing_points_reuses_their_ids_and_keeps_both_triangles_separate(self):
        first = self.triangle(0, 4)
        response = self.run_tasks(
            "Tạo điểm D(2,-3), sau đó vẽ tam giác ABD sử dụng hai điểm A và B đã có.",
            {"operation": "draw_point", "input": {"name": "D", "coordinates": {"D": [2, -3]}}},
            {"operation": "draw_polygon_2d", "depends_on": ["task_0"], "input": {
                "vertices": ["A", "B", "D"],
                # A model can echo or misplace existing vertices in coordinates.
                "coordinates": {"A": [1, 0], "B": [5, 0], "D": [2, -3]},
            }},
        )
        self.assertTrue(response["success"], response)
        point, second = response["canvas"]["add"]
        self.assertEqual(second["vertices"], ["A", "B", "D"])
        self.assertEqual(second["point_ids"], {
            "A": first["point_ids"]["A"], "B": first["point_ids"]["B"], "D": point["id"],
        })
        self.assertEqual(second["coordinates"], {"A": [0, 0], "B": [4, 0], "D": [2, -3]})
        registry = self.state()["geometry_registry"]
        self.assertCountEqual((item["label"] for item in registry["points"].values()), "ABCD")
        self.assertNotEqual(first["id"], second["id"])
        self.assertTrue(set(first["group_ids"]).isdisjoint(second["group_ids"]))
        delete = self.run_tasks(
            f'Hãy xóa đối tượng "{second["id"]}" khỏi canvas.',
            {"operation": "remove_object", "input": {"object_id": second["id"]}},
        )
        self.assertEqual(delete["canvas"]["remove"], [second["id"]])
        self.assertIn(first["id"], self.state()["canvas_objects"])


    def test_numeric_model_aliases_do_not_create_duplicate_requested_points(self):
        first = self.triangle(0, 4)
        response = self.run_tasks(
            "Vẽ tam giác ABD sử dụng hai điểm A và B đã có.",
            {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A1", "B1", "D"],
                "coordinates": {"A1": [0, 0], "B1": [4, 0], "D": [2, -3]},
                "group_ids": first["group_ids"],
            }},
        )
        self.assertTrue(response["success"], response)
        second, = response["canvas"]["add"]
        self.assertEqual(second["vertices"], ["A", "B", "D"])
        self.assertEqual(second["point_ids"]["A"], first["point_ids"]["A"])
        self.assertEqual(second["point_ids"]["B"], first["point_ids"]["B"])
        self.assertTrue(set(second["group_ids"]).isdisjoint(first["group_ids"]))
        self.assertEqual(len(self.state()["geometry_registry"]["points"]), 4)

    def test_free_points_with_distinct_labels_get_distinct_coordinates(self):
        response = self.run_tasks(
            "Vẽ hai điểm A và B.",
            {"operation": "draw_point", "input": {"name": "A", "coordinates": {"A": [0, 0]}}},
            {"operation": "draw_point", "input": {"name": "B", "coordinates": {"B": [0, 0]}}},
        )
        self.assertTrue(response["success"], response)
        a, b = response["canvas"]["add"]
        self.assertEqual(a["position"], [0, 0])
        self.assertNotEqual(a["position"], b["position"])

    def test_explicit_duplicate_coordinates_are_rejected_without_partial_canvas_changes(self):
        response = self.run_tasks(
            "Vẽ A(0,0) và B(0,0).",
            {"operation": "draw_point", "input": {"name": "A", "coordinates": {"A": [0, 0]}}},
            {"operation": "draw_point", "input": {"name": "B", "coordinates": {"B": [0, 0]}}},
        )
        self.assertFalse(response["success"], response)
        self.assertIn("trùng tọa độ", response["message"]["content"])
        self.assertEqual(self.state()["canvas_objects"], {})
        self.assertEqual(response["canvas"]["add"], [])

    def test_update_cannot_move_a_point_onto_a_different_named_point(self):
        first = self.triangle(0, 4)
        response = self.run_tasks(
            "Dời điểm C vào vị trí của A.",
            {"operation": "update_object", "object_id": first["id"], "input": {
                "coordinates": {"C": [0, 0]},
            }},
        )
        self.assertFalse(response["success"], response)
        self.assertEqual(self.state()["canvas_objects"][first["id"]]["coordinates"]["C"], [0, 3])
        self.assertEqual(response["canvas"]["update"], [])

    def test_construction_result_cannot_overlap_a_different_named_point(self):
        for name, x in (("A", 0), ("B", 4), ("C", 2)):
            self.manager.add_object(self.conversation, {
                "id": name, "kind": "point", "label": name, "position": [x, 0], "dimension": "2d",
            })
        result = self.run_tasks(
            "Dựng trung điểm M của đoạn AB.",
            {"operation": "draw_point", "input": {
                "name": "M", "constructions": {"M": {"construct": "midpoint", "depends_on": ["A", "B"]}},
            }},
        )
        self.assertFalse(result["success"], result)
        self.assertIn("trùng tọa độ", result["message"]["content"])
        self.assertEqual(set(self.state()["canvas_objects"]), {"A", "B", "C"})

    def test_named_added_triangle_reuses_the_existing_h_without_explicit_plan_refs(self):
        first, = self.run_tasks(
            "Vẽ điểm H.", {"operation": "draw_point", "input": {
                "name": "H", "coordinates": {"H": [0, 0]},
            }},
        )["canvas"]["add"]
        response = self.run_tasks(
            "Vẽ thêm tam giác DPH.",
            {"operation": "draw_point", "input": {"name": "H", "coordinates": {"H": [4, 2]}}},
            {"operation": "draw_polygon_2d", "depends_on": ["task_0"], "input": {
                "vertices": ["D", "P", "H"], "coordinates": {"D": [3, 0], "P": [5, 0], "H": [4, 2]},
            }},
        )
        self.assertTrue(response["success"], response)
        triangle, = response["canvas"]["add"]
        self.assertEqual(triangle["point_ids"]["H"], first["id"])
        self.assertEqual(triangle["coordinates"]["H"], first["position"])
        self.assertEqual(len(self.state()["geometry_registry"]["points"]), 3)

    def test_math_prompt_omits_illustrative_coordinates_and_planner_measurements(self):
        triangle = self.triangle(0, 4)
        plan = {"tasks": [{"id": "solve", "operation": "answer", "input": {"math_context": {
            "givens": ["AB = 4", "AC = 3"], "variables": [], "conditions": [], "goals": ["Diện tích ABC"],
        }}}]}
        with (
            patch.object(chat, "create_plan", return_value=plan),
            patch.object(chat, "_generate_final_answer", return_value=("Cần thêm dữ kiện.", {"status": "not_required"})) as model,
        ):
            chat.xuly_thongtin("Tính diện tích tam giác ABC.", self.conversation, selected_object_ids=[triangle["id"]])
        payload = json.loads(model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["points"], {})
        self.assertNotIn("coordinates", payload["objects"][0])
        self.assertNotIn("constraints", payload)
        self.assertEqual(payload["math_context"][0]["givens"], [])

    def test_area_from_problem_data_reports_missing_given_lengths(self):
        triangle = self.triangle(0, 4)
        with patch.object(chat, "llm_client") as model:
            result = chat.xuly_thongtin(
                "Tính diện tích tam giác ABC dựa trên dữ kiện của đề bài.",
                self.conversation, selected_object_ids=[triangle["id"]],
            )
        model.generate_json.assert_not_called()
        self.assertIn("Chưa đủ dữ kiện", result["message"]["content"])
        self.assertNotEqual(result["message"]["answer_validation"]["status"], "verified")

    def test_given_leg_lengths_override_the_illustration_in_later_area_request(self):
        figure = self.run_tasks(
            "Cho tam giác ABC vuông tại C, AC = 9 và BC = 16. Vẽ phác tam giác ABC.",
            {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "C"], "drawing_mode": "sketch",
                "coordinates": {"A": [3, 0], "B": [0, 4], "C": [0, 0]},
            }},
        )
        triangle, = figure["canvas"]["add"]
        with patch.object(chat, "llm_client") as model:
            result = chat.xuly_thongtin(
                "Tính diện tích tam giác ABC dựa trên dữ kiện của đề bài.",
                self.conversation, selected_object_ids=[triangle["id"]],
            )
        model.generate_json.assert_not_called()
        self.assertIn("72", result["message"]["content"])
        self.assertEqual(self.state()["canvas_objects"][triangle["id"]]["coordinates"]["A"], [3, 0])

    def test_two_given_lengths_and_a_right_looking_sketch_do_not_determine_area(self):
        figure = self.run_tasks(
            "Cho tam giác ABC có AC = 9 và BC = 16. Vẽ phác tam giác ABC.",
            {"operation": "draw_polygon_2d", "input": {
                "vertices": ["A", "B", "C"], "drawing_mode": "sketch",
                "coordinates": {"A": [3, 0], "B": [0, 4], "C": [0, 0]},
            }},
        )
        triangle, = figure["canvas"]["add"]
        result = self.run_tasks(
            "Tính diện tích tam giác ABC.",
            {"operation": "answer", "input": {}}, selected=[triangle["id"]],
        )
        self.assertIn("Chưa đủ dữ kiện", result["message"]["content"])
        self.assertNotEqual(result["message"]["answer_validation"]["status"], "verified")
