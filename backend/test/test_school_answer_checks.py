import unittest

from math_engine.answer_validation import validate_claims


def interval(lower, upper, *, left_closed=False, right_closed=False):
    return {"lower": lower, "upper": upper, "left_closed": left_closed, "right_closed": right_closed}


class SchoolAnswerChecksTests(unittest.TestCase):
    def verify(self, kind, data, status):
        report, = validate_claims("Kết luận", [{"claim": "Kết luận", "type": kind, "input": data}])
        self.assertEqual(report["status"], status, report)

    def test_rational_equation_rejects_hole_and_honors_extra_domain(self):
        data = {"left": "(x^2-1)/(x-1)", "right": "2"}
        self.verify("rational_equation", {**data, "solution": {}}, "verified")
        self.verify("rational_equation", {**data, "solution": {"points": [1]}}, "failed")
        data = {"left": "x^2", "right": "4", "domain": {"intervals": [interval(0, None)]}}
        self.verify("rational_equation", {**data, "solution": {"points": [2]}}, "verified")
        self.verify("rational_equation", {**data, "solution": {"points": [-2, 2]}}, "failed")

    def test_rational_inequality_checks_open_pole_and_closed_zero(self):
        data = {"left": "(x-1)/(x+2)", "right": "0", "operator": ">="}
        correct = {"intervals": [interval(None, -2), interval(1, None, left_closed=True)]}
        wrong = {"intervals": [interval(None, -2, right_closed=True), interval(1, None, left_closed=True)]}
        self.verify("inequality", {**data, "solution": correct}, "verified")
        self.verify("inequality", {**data, "solution": wrong}, "failed")

    def test_logarithmic_inequality_checks_full_interval_and_matches_rendered_result(self):
        content = r"Điều kiện $x>1$. Tập nghiệm là $\left(1;9\right)$."
        check = {
            "claim": r"Tập nghiệm của bất phương trình $\log_2(x-1)<3$ là $(1,9)$.",
            "type": "inequality",
            "input": {"left": "log(x-1,2)", "operator": "<", "right": 3,
                      "solution": {"intervals": [interval(1, 9)]}},
        }
        self.assertEqual(validate_claims(content, [check])[0]["status"], "verified")
        self.assertEqual(validate_claims(content.replace("1;9", "1;7"), [check])[0]["status"], "unchecked")
        check["claim"] = "$(1,7)$"
        self.assertEqual(validate_claims("Tập nghiệm là $(1;7)$.", [check])[0]["status"], "unchecked")
        check["input"]["solution"] = {"intervals": [interval(1, 7)]}
        self.assertEqual(validate_claims("Tập nghiệm là $(1;7)$.", [check])[0]["status"], "failed")

    def test_logarithmic_inequality_preserves_domain_and_reverses_for_decreasing_base(self):
        data = {"left": "log(x-1,1/2)", "operator": ">", "right": -3}
        self.verify("inequality", {**data, "solution": {"intervals": [interval(1, 9)]}}, "verified")
        self.verify("inequality", {**data, "solution": {"intervals": [interval(None, 9)]}}, "failed")
        reverse = {"left": 3, "operator": ">", "right": "log(x-1)/log(2)"}
        self.verify("inequality", {**reverse, "solution": {"intervals": [interval(1, 9)]}}, "verified")

    def test_horizontal_asymptote_uses_rational_function_or_point_on_asymptote(self):
        check = {"claim": r"$y=\frac{1}{2}$", "type": "horizontal_asymptote",
                 "input": {"expression": "(x-1)/(2*x+2)", "expected": "1/2"}}
        self.assertEqual(validate_claims(r"Tiệm cận ngang là $y=\dfrac{1}{2}$.", [check])[0]["status"], "verified")
        self.verify("horizontal_asymptote", {"point_on_asymptote": [0, "1/2"], "expected": "1/2"}, "verified")
        self.verify("horizontal_asymptote", {"point_on_asymptote": [0, "1/2"], "expected": "-1/2"}, "failed")
        self.verify("horizontal_asymptote", {"expression": "1/x", "expected": 0}, "verified")
        self.verify("horizontal_asymptote", {"expression": "x^2/(x+1)", "expected": 0}, "failed")

    def test_plane_normal_checks_nonzero_proportional_vectors_and_matches_rendered_tuple(self):
        content = r"Do đó $\vec{n}=(1,-3,-1)$."
        check = {"claim": r"$\vec{n}_2=(1;-3;-1)$ là vectơ pháp tuyến của $(P)$.",
                 "type": "plane_normal", "input": {"expression": "x-3*y-z+8", "vector": [1, -3, -1]}}
        self.assertEqual(validate_claims(content, [check])[0]["status"], "verified")
        for vector, status in (([-2, 6, 2], "verified"), ([1, -3, 8], "failed"), ([0, 0, 0], "failed")):
            with self.subTest(vector=vector):
                self.verify("plane_normal", {"expression": "x-3*y-z+8", "vector": vector}, status)
        check["input"]["vector"] = [-2, 6, 2]
        self.assertEqual(validate_claims(content, [check])[0]["status"], "unchecked")

    def test_radical_equation_rejects_extraneous_root(self):
        data = {"radicand": "x+1", "other": "x-1"}
        self.verify("radical_equation", {**data, "solution": {"points": [3]}}, "verified")
        self.verify("radical_equation", {**data, "solution": {"points": [0, 3]}}, "failed")

    def test_domains_keep_source_exclusions(self):
        for expression, solution in [
            ("1/sqrt(x-1)", {"intervals": [interval(1, None)]}),
            ("log(x-1)+sqrt(5-x)", {"intervals": [interval(1, 5, right_closed=True)]}),
            ("(x-1)/(x-1)", {"intervals": [interval(None, 1), interval(1, None)]}),
            ("1/(x-x)", {}),
        ]:
            with self.subTest(expression=expression):
                self.verify("expression_domain", {"expression": expression, "solution": solution}, "verified")
        self.verify("expression_domain", {"expression": "tan(x)", "solution": {}}, "unchecked")

    def test_linear_system_checks_rank_and_all_unknowns(self):
        source = {"variables": ["x", "y"], "equations": [
            {"left": "x+y", "right": 4}, {"left": "x-y", "right": 2},
        ]}
        self.verify("linear_system", {**source, "solution_type": "unique", "values": {"x": 3, "y": 1}}, "verified")
        self.verify("linear_system", {**source, "solution_type": "unique", "values": {"x": 3, "y": 2}}, "failed")
        source["equations"] = [{"left": "x+y", "right": 4}]
        self.verify("linear_system", {**source, "solution_type": "infinite"}, "verified")
        source["equations"].append({"left": "x+y", "right": 5})
        self.verify("linear_system", {**source, "solution_type": "none"}, "verified")
        source["equations"] = [{"left": "x*y", "right": 4}]
        self.verify("linear_system", {**source, "solution_type": "unique"}, "unchecked")

    def test_exact_school_calculations(self):
        tests = [
            ("substitution", {"expression": "2*x+y^2", "values": {"x": 3, "y": -2}}, 10, -10),
            ("integer_arithmetic", {"values": [12, 18, 24], "operation": "lcm"}, 72, 144),
            ("percentage", {"base": 200, "percent": 15, "operation": "decrease"}, 170, 30),
            ("sequence", {"kind": "arithmetic", "first": 3, "step": 2, "n": 5, "target": "sum"}, 35, 11),
            ("sequence", {"kind": "geometric", "first": 3, "step": 1, "n": 5, "target": "sum"}, 15, 3),
            ("combinatorics", {"n": 5, "k": 2, "operation": "arrangement"}, 20, 10),
            ("hypergeometric_probability", {"total": 5, "marked": 3, "draws": 2, "hits": 1}, "3/5", "12/25"),
            ("descriptive_statistics", {"values": [4, 1, 2], "frequencies": [1, 1, 2], "measure": "mean"}, "9/4", "7/3"),
            ("descriptive_statistics", {"values": [8, 1, 4], "frequencies": [2, 1, 1], "measure": "median"}, 6, 4),
            ("descriptive_statistics", {"values": [1, 3], "frequencies": [3, 1], "measure": "variance"}, "3/4", 1),
            ("polynomial_integral", {"expression": "x^2", "lower": 2, "upper": 0}, "-8/3", "8/3"),
        ]
        for kind, data, correct, wrong in tests:
            with self.subTest(kind=kind, data=data):
                self.verify(kind, {**data, "expected": correct}, "verified")
                self.verify(kind, {**data, "expected": wrong}, "failed")

    def test_polynomial_division_checks_quotient_and_remainder(self):
        data = {"dividend": "x^2+1", "divisor": "x-1", "quotient": "x+1"}
        self.verify("polynomial_division", {**data, "remainder": 2}, "verified")
        self.verify("polynomial_division", {**data, "remainder": 0}, "failed")
