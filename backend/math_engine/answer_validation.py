"""Kiểm tra các mệnh đề toán trong lời giải bằng phép tính độc lập."""

import ast
import math
import re

import numpy as np
import sympy as sp
from scipy.special import comb
from sympy.solvers.solveset import NonlinearError

from geometry_validator.constraint_dispatcher import ConstraintDispatcher


MAX_CHECKS = 32
_FUNCTIONS = {
    "sqrt": sp.sqrt, "abs": sp.Abs, "sin": sp.sin, "cos": sp.cos,
    "tan": sp.tan, "exp": sp.exp, "log": sp.log,
}
_CONSTANTS = {"pi": sp.pi, "E": sp.E}
_BINARY = {
    ast.Add: sp.Add, ast.Sub: lambda a, b: sp.Add(a, sp.Mul(-1, b, evaluate=False), evaluate=False),
    ast.Mult: sp.Mul, ast.Div: lambda a, b: sp.Mul(a, sp.Pow(b, -1, evaluate=False), evaluate=False),
}
_MATH_SPAN = re.compile(
    r"\$\$([^$]+)\$\$|(?<!\$)\$([^$\n]+)\$(?!\$)|\\\[(.*?)\\\]|\\\((.*?)\\\)"
    r"|(\\begin\{aligned\*?\}.*?\\end\{aligned\*?\})",
    re.DOTALL,
)
_INTEGER_FRACTION = re.compile(r"\\[dt]?frac\s*\{\s*([+-]?\d+)\s*\}\s*\{\s*([+-]?\d+)\s*\}")
_INTEGER_BINOMIAL = re.compile(r"\\[dt]?binom\s*\{\s*(\d+)\s*\}\s*\{\s*(\d+)\s*\}")
_NUMERIC_FRACTION = re.compile(r"[+-]?\d+/[+-]?\d+")
_FORMULA_CHECKS = frozenset({
    "identity", "function_value", "derivative", "tangent", "combinatorics",
    "hypergeometric_probability", "binomial_probability", "pyramid_volume", "horizontal_asymptote",
})
_NUMBER = r"[+-]?\d+(?:\.\d+|/\d+)?"
_INTERVAL = re.compile(rf"([\[(])\s*({_NUMBER}|-∞)\s*[,;]\s*({_NUMBER}|\+?∞)\s*([\])])")
_VECTOR3 = re.compile(rf"\(\s*({_NUMBER})\s*[,;]\s*({_NUMBER})\s*[,;]\s*({_NUMBER})\s*\)")
_INTEGER_EXPONENT = re.compile(r"\^\{\s*([+-]?\d+)\s*\}")
_ALIGNED = re.compile(r"\\begin\{aligned\*?\}(.*?)\\end\{aligned\*?\}", re.DOTALL)
_ALIGNMENT_ROW = re.compile(r"\\\\(?:\s*\[[^\]\n]*\])?")
_MATH_SPACING = re.compile(r"\\(?:[,;:! ]|(?:q?quad|enspace|thinspace)\b)")
_SUBSCRIPT = re.compile(
    r"_\s*(?:\{\s*\\(?:text|mathrm|textnormal)\s*\{([^{}]+)\}\s*\}"
    r"|\\(?:text|mathrm|textnormal)\s*\{([^{}]+)\}|\{\s*([^{}]+?)\s*\}|([\w]))"
)
_SUBSCRIPT_DIGITS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_QUANTITY_LABEL = re.compile(r"[A-Za-z](?:_\{[^{}]+\})?")
_LENGTH_UNIT_SUFFIX = re.compile(
    r"(?:\s*\\(?:text|mathrm|textrm)\s*\{\s*((?:mm|cm|dm|km|m)(?:\^[123]|[²³])?)\s*\}"
    r"|((?:\s*(?:mm|cm|dm|km)|\s+m)(?:\^[123]|[²³])?))(?:\s*(\^[123]|[²³]))?$"
)
_DERIVATIVE_OPERATOR = re.compile(
    r"\\[dt]?frac\s*\{d\}\s*\{d[a-z]\}\s*(?:\\left)?\((?:[^\\]|\\(?:cdot|times|left|right)\b)*\)"
)
_LATEX_ARGUMENT = r"(?:\{([^{}]+)\}|([0-9a-zA-Z]))"
_LATEX_FRACTION = re.compile(r"\\[dt]?frac(?![A-Za-z])\s*" + _LATEX_ARGUMENT + r"\s*" + _LATEX_ARGUMENT)
_LATEX_SQRT = re.compile(r"\\sqrt(?![A-Za-z])\s*" + _LATEX_ARGUMENT)
_LATEX_FUNCTION = re.compile(r"\\(sin|cos|tan|exp|log|ln)(?![A-Za-z])")
_ESCAPED_MATH_COMMAND = re.compile(
    r"(?<!\\)\\\\(?=(?:begin|end|[dt]?frac|[dt]?binom|sqrt|pi|sin|cos|tan|exp|log|ln|"
    r"cdot|times|left|right|bigl|bigr|Bigl|Bigr)(?![A-Za-z]))"
)
_FUNCTION_RESULT = re.compile(r"([a-z])('{0,2})\((.+)\)")


class CannotVerify(ValueError):
    """Dữ liệu hoặc phạm vi của bộ kiểm định chưa đủ để kết luận."""


def _expression(value, *, positive_symbols=()):
    """Chỉ chuyển cú pháp toán được hỗ trợ sang SymPy."""
    if type(value) not in (str, int, float):
        raise CannotVerify("Cần một biểu thức dạng chuỗi hoặc số.")
    source = str(value).strip()
    if len(source) > 220:
        raise CannotVerify("Biểu thức vượt giới hạn độ dài.")
    span = _MATH_SPAN.fullmatch(source)
    if span:
        source = next(part for part in span.groups() if part is not None)
    source = _calculator_notation(source)
    if not re.fullmatch(r"[0-9A-Za-z .+*/(),\-]+", source):
        raise CannotVerify("Biểu thức không đúng cú pháp hoặc vượt giới hạn.")
    tree = ast.parse(source, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 65:
        raise CannotVerify("Biểu thức vượt giới hạn độ phức tạp.")

    def convert(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            literal = ast.get_source_segment(source, node)
            if not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)", literal) or len(literal) > 18:
                raise CannotVerify("Chỉ hỗ trợ số nguyên hoặc số thập phân tối đa 18 ký tự.")
            return sp.Rational(literal)
        if isinstance(node, ast.Name):
            if node.id in _CONSTANTS:
                return _CONSTANTS[node.id]
            if re.fullmatch(r"[a-z]", node.id):
                if node.id in positive_symbols:
                    return sp.Symbol(node.id, positive=True)
                return sp.Symbol(node.id, real=True)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = convert(node.operand)
            return operand if isinstance(node.op, ast.UAdd) else sp.Mul(-1, operand, evaluate=False)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Pow):
                exponent = node.right
                sign = 1
                if isinstance(exponent, ast.UnaryOp) and isinstance(exponent.op, ast.USub):
                    sign, exponent = -1, exponent.operand
                if not isinstance(exponent, ast.Constant) or type(exponent.value) is not int or abs(exponent.value) > 12:
                    raise CannotVerify("Lũy thừa chỉ hỗ trợ số mũ nguyên từ -12 đến 12. Dùng sqrt cho căn bậc hai.")
                return sp.Pow(convert(node.left), sign * exponent.value, evaluate=False)
            operation = _BINARY.get(type(node.op))
            if operation is not None:
                left, right = convert(node.left), convert(node.right)
                if operation in (sp.Add, sp.Mul):
                    return operation(left, right, evaluate=False)
                return operation(left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            function = _FUNCTIONS.get(node.func.id)
            if function is sp.log and len(node.args) == 2:
                base = _evaluate_real(convert(node.args[1]), {})
                if base.is_positive is not True or base == 1:
                    raise ValueError("Cơ số logarit phải dương và khác 1.")
                return sp.log(convert(node.args[0]), evaluate=False) / sp.log(base)
            if function is not None and len(node.args) == 1:
                argument = convert(node.args[0])
                if function is sp.sqrt:
                    return sp.Pow(argument, sp.S.Half, evaluate=False)
                return function(argument, evaluate=False)
        raise CannotVerify("Cú pháp toán chưa hợp lệ. Dùng dấu * khi nhân và tên hàm được hỗ trợ.")

    expr = convert(tree.body)
    # Giới hạn số mũ lồng nhau trước khi SymPy triển khai hoặc đơn giản hóa.
    def power_cost(part):
        cost = sum(power_cost(arg) for arg in part.args) or 1
        if part.is_Pow:
            cost *= max(1, abs(part.exp))
        if cost > 180:
            raise CannotVerify("Biểu thức vượt giới hạn tính toán.")
        return cost

    power_cost(expr)
    return expr


def _variable(data):
    name = data.get("variable", "x")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z]", name):
        raise ValueError("Tên biến phải là một chữ thường.")
    return sp.Symbol(name, real=True)


def _real(value):
    expr = _expression(value)
    if expr.free_symbols:
        raise ValueError("Cần một giá trị thực hữu hạn.")
    return _evaluate_real(expr, {})


def _compare(actual, expected, description):
    if any(
        expr.is_finite is False or expr.is_real is False or expr.has(sp.nan, sp.zoo)
        for expr in (actual, expected)
    ):
        return False, "Biểu thức không xác định hoặc không hữu hạn."
    different = sp.simplify(actual - expected)
    if different.is_zero is True:
        return True, ""
    if different.is_zero is False:
        return False, f"{description} tính được {actual}, khác giá trị trong lời giải {expected}."
    # Một phản ví dụ chính xác đủ để bác bỏ đồng nhất thức. Khớp ở vài điểm
    # không đủ để xác nhận, nên trường hợp còn lại được đánh dấu chưa kiểm định.
    for sample in (0, 1, -1, 2, -2, 3):
        if sample <= 0 and any(symbol.is_positive for symbol in different.free_symbols):
            continue
        value = different.subs({symbol: sample for symbol in different.free_symbols})
        if value.is_finite is True and value.is_zero is False:
            return False, f"{description} không khớp khi thay các biến bằng {sample}."
    raise CannotVerify("Chưa kết luận được hai biểu thức có bằng nhau trên miền xét.")


def _identity(data):
    if any(isinstance(data[side], str) and "=" in data[side] for side in ("left", "right")):
        raise CannotVerify("identity cần hai biểu thức riêng, mỗi biểu thức không chứa dấu =. Dùng tangent để kiểm tra phương trình tiếp tuyến.")
    positive_symbols = data.get("positive_symbols", [])
    if not isinstance(positive_symbols, list) or len(positive_symbols) > 26 or not all(
        isinstance(name, str) and re.fullmatch(r"[a-z]", name) for name in positive_symbols
    ):
        raise CannotVerify("positive_symbols phải là danh sách tên biến dương, mỗi tên là một chữ thường.")
    left, right = (
        _expression(data[side], positive_symbols=positive_symbols) for side in ("left", "right")
    )
    if not left.free_symbols and not right.free_symbols:
        return _compare(_evaluate_real(left, {}), _evaluate_real(right, {}), "Hai vế")
    return _compare(left, right, "Hai vế")


def _pyramid_volume(data):
    base_area, height, expected = (_expression(data[field]) for field in ("base_area", "height", "expected"))
    if base_area.is_positive is False or height.is_positive is False:
        return False, "Diện tích đáy và chiều cao phải dương."
    return _compare(base_area * height / 3, expected, "Thể tích hình chóp")


def _function(data):
    var = _variable(data)
    expr = _expression(data["expression"])
    if expr.free_symbols - {var}:
        raise CannotVerify("Bộ kiểm định này cần hàm một biến với hệ số đã biết.")
    return var, expr


def _horizontal_asymptote(data):
    if "expression" in data:
        var, expr = _function(data)
        numerator, denominator = _rational_parts(expr, var)
        if numerator.degree() > denominator.degree():
            return False, "Hàm số không có tiệm cận ngang."
        height = numerator.LC() / denominator.LC() if numerator.degree() == denominator.degree() else sp.S.Zero
    else:
        point = data["point_on_asymptote"]
        if not isinstance(point, list) or len(point) != 2:
            raise CannotVerify("Cần một điểm có hai tọa độ thuộc đường tiệm cận ngang.")
        _, height = map(_real, point)
    return _compare(height, _real(data["expected"]), "Tung độ tiệm cận ngang")


def _plane_normal(data):
    axes = sp.symbols("x y z", real=True)
    expr = _expression(data["expression"])
    if expr.free_symbols - set(axes):
        raise CannotVerify("Cần phương trình mặt phẳng theo x, y, z với các hệ số đã biết.")
    try:
        plane = sp.Poly(expr, *axes)
    except sp.PolynomialError:
        raise CannotVerify("Vế trái của phương trình mặt phẳng phải là biểu thức bậc nhất.") from None
    if plane.total_degree() != 1:
        raise CannotVerify("Vế trái của phương trình mặt phẳng phải là biểu thức bậc nhất.")
    vector = data["vector"]
    if not isinstance(vector, list) or len(vector) != 3:
        raise CannotVerify("Cần vectơ có ba thành phần.")
    vector = sp.Matrix([_real(part) for part in vector])
    if vector.is_zero_matrix:
        return False, "Vectơ pháp tuyến phải khác vectơ không."
    normal = sp.Matrix([plane.coeff_monomial(axis) for axis in axes])
    for component in normal.cross(vector):
        verified, reason = _compare(component, sp.S.Zero, "Tích có hướng của hai vectơ")
        if not verified:
            return False, reason
    return True, ""


def _evaluate_real(expr, substitutions):
    # Tính từng toán hạng trước để giữ điều kiện xác định của biểu thức gốc.
    if expr.args:
        result = expr.func(*(_evaluate_real(arg, substitutions) for arg in expr.args))
    else:
        result = substitutions.get(expr, expr)
    if result.is_real is not True or result.is_finite is not True:
        raise ValueError("Biểu thức không có giá trị thực hữu hạn.")
    return result


def _value_at(expr, var, at):
    try:
        return _evaluate_real(expr, {var: at})
    except ValueError as exc:
        raise ValueError(f"Hàm số không có giá trị thực hữu hạn tại {var} = {at}.") from exc


def _function_value(data):
    var, expr = _function(data)
    at = _real(data["at"])
    return _compare(_value_at(expr, var, at), _real(data["expected"]), f"Giá trị hàm tại {var} = {at}")


def _derivative(data):
    var, expr = _function(data)
    order = data.get("order", 1)
    if type(order) is not int or order not in (1, 2):
        raise ValueError("Bậc đạo hàm phải là 1 hoặc 2.")
    return _compare(sp.diff(expr, var, order), _expression(data["expected"]), "Đạo hàm")


def _tangent(data):
    var, expr = _function(data)
    at = _real(data["at"])
    line_expression = data["line"]
    if isinstance(line_expression, str):
        line_expression = re.sub(r"^\s*y\s*=", "", line_expression, count=1)
    line = _expression(line_expression)
    try:
        is_line = sp.Poly(line, var, domain=sp.EX).total_degree() <= 1
    except sp.PolynomialError:
        is_line = False
    if line.free_symbols - {var} or not is_line:
        return False, "Tiếp tuyến cần có dạng y = m*x + b với hệ số thực."
    height = _value_at(expr, var, at)
    # Miền giải tích quanh điểm xét đủ để sử dụng công thức đạo hàm.
    if expr.func is sp.Abs:
        inside = expr.args[0]
        if inside.subs(var, at).is_zero is True and sp.diff(inside, var).subs(var, at).is_nonzero is True:
            return False, "Đạo hàm một phía trái và phải khác nhau tại điểm gấp khúc."
    for part in sp.preorder_traversal(expr):
        if part.func is sp.Abs and part.args[0].subs(var, at).is_zero is not False:
            raise CannotVerify("Cần xét đạo hàm một phía tại điểm gấp khúc.")
        if part.func is sp.log and part.args[0].subs(var, at).is_positive is not True:
            raise CannotVerify("Chưa xác định được miền của logarit quanh điểm tiếp xúc.")
        if part.is_Pow and part.exp.is_integer is not True and part.base.subs(var, at).is_positive is not True:
            raise CannotVerify("Cần xét tiếp tuyến và miền xác định tại biên của căn thức.")
    slope = _value_at(sp.diff(expr, var), var, at)
    on_curve, reason = _compare(height, _value_at(line, var, at), "Tung độ điểm tiếp xúc")
    if not on_curve:
        return False, reason
    return _compare(slope, _value_at(sp.diff(line, var), var, at), "Hệ số góc tiếp tuyến")


def _polynomial_roots(data):
    var, expr = _function(data)
    try:
        poly = sp.Poly(expr, var, domain=sp.QQ)
    except (sp.PolynomialError, sp.CoercionFailed):
        raise CannotVerify("Chỉ hỗ trợ kiểm tra đủ tập nghiệm của đa thức hệ số hữu tỉ.") from None
    if poly.is_zero or poly.degree() > 8:
        raise CannotVerify("Chỉ hỗ trợ đa thức khác 0, bậc tối đa 8.")
    claimed = data["roots"]
    if not isinstance(claimed, list) or len(claimed) > 8:
        raise ValueError("Tập nghiệm phải là danh sách tối đa 8 giá trị.")
    roots = sp.FiniteSet(*(_real(root) for root in claimed))
    if any(poly.eval(root).simplify().is_zero is False for root in roots):
        return False, "Có giá trị được liệt kê không phải nghiệm của phương trình."
    actual = sp.FiniteSet(*poly.real_roots())
    if len(actual) != len(roots):
        return False, f"Phương trình có {len(actual)} nghiệm thực phân biệt."
    for root in roots:
        if poly.eval(root).simplify().is_zero is not True:
            raise CannotVerify("Không xác nhận được giá trị nghiệm ở dạng đã cho.")
    return True, ""


def _binomial_probability(data):
    n, k = data["n"], data["k"]
    if type(n) is not int or type(k) is not int or not 0 <= k <= n <= 200:
        raise ValueError("Cần 0 ≤ k ≤ n ≤ 200, với n và k là số nguyên.")
    p = _real(data["p"])
    if (p >= 0) != sp.true or (p <= 1) != sp.true:
        raise ValueError("Xác suất mỗi phép thử phải thuộc [0, 1].")
    actual = comb(n, k, exact=True) * p**k * (1 - p)**(n - k)
    return _compare(actual, _real(data["expected"]), "Xác suất nhị thức")


def _substitution(data):
    expression = _expression(data["expression"])
    values = data["values"]
    if not isinstance(values, dict) or any(
        not isinstance(name, str) or not re.fullmatch(r"[a-z]", name) for name in values
    ):
        raise ValueError("values phải là map tên biến sang giá trị.")
    substitutions = {sp.Symbol(name, real=True): _real(value) for name, value in values.items()}
    missing = expression.free_symbols - substitutions.keys()
    if missing:
        raise ValueError("Thiếu giá trị của biến: " + ", ".join(sorted(map(str, missing))))
    return _compare(_evaluate_real(expression, substitutions), _real(data["expected"]), "Giá trị biểu thức")


def _rational_parts(expr, var):
    if expr.free_symbols - {var} or expr.has(sp.Function):
        raise CannotVerify("Cần biểu thức hữu tỉ một biến với hệ số hữu tỉ.")
    try:
        numerator, denominator = sp.fraction(sp.cancel(expr))
        parts = tuple(sp.Poly(part, var, domain=sp.QQ) for part in (numerator, denominator))
    except (sp.PolynomialError, sp.CoercionFailed):
        raise CannotVerify("Cần biểu thức hữu tỉ một biến với hệ số hữu tỉ.") from None
    if max(part.degree() for part in parts) > 4:
        raise CannotVerify("Phép giải này hỗ trợ tử và mẫu bậc tối đa 4.")
    return parts


_RELATIONS = {
    "<": sp.Lt, "<=": sp.Le, ">": sp.Gt, ">=": sp.Ge,
    "=": sp.Eq, "!=": sp.Ne,
}


def _rational_relation(expr, var, relation):
    if var not in expr.free_symbols:
        value = _evaluate_real(expr, {})
        result = _RELATIONS[relation](value, 0)
        if result not in (sp.true, sp.false):
            raise CannotVerify("Chưa xác định được dấu của giá trị.")
        return sp.S.Reals if result == sp.true else sp.S.EmptySet

    numerator, denominator = _rational_parts(expr, var)
    zeroes = sp.S.Reals if numerator.is_zero else sp.FiniteSet(*numerator.real_roots())
    poles = sp.FiniteSet(*denominator.real_roots())
    if relation == "=":
        return zeroes - poles
    if relation == "!=":
        return sp.S.Reals - (zeroes | poles)
    inequality = _RELATIONS[relation](numerator.as_expr() / denominator.as_expr(), 0)
    if inequality in (sp.true, sp.false):
        return (sp.S.Reals - poles) if inequality == sp.true else sp.S.EmptySet
    try:
        return sp.solve_univariate_inequality(inequality, var, relational=False)
    except NotImplementedError:
        raise CannotVerify("Chưa giải được tập nghiệm bất phương trình.") from None


def _expression_domain(expr, var):
    if expr.free_symbols - {var}:
        raise CannotVerify("Kiểm định miền xác định cần một biến và hệ số đã biết.")
    domain = sp.S.Reals
    # Duyệt từ trong ra ngoài để giữ các mẫu gốc trước khi rút gọn.
    for part in sp.postorder_traversal(expr):
        if domain == sp.S.EmptySet:
            break
        if part.is_Pow and part.exp.is_negative:
            base = part.base
            if base.is_Pow and base.exp == sp.S.Half:
                base = base.base
            domain &= _rational_relation(base, var, "!=")
        elif part.is_Pow and part.exp == sp.S.Half:
            domain &= _rational_relation(part.base, var, ">=")
        elif part.func is sp.log:
            domain &= _rational_relation(part.args[0], var, ">")
        elif part.func is sp.tan:
            if var in part.free_symbols:
                raise CannotVerify("Chưa hỗ trợ miền xác định tuần hoàn của tan.")
            try:
                _evaluate_real(part, {})
            except ValueError:
                return sp.S.EmptySet
    return domain


def _real_set(data):
    if not isinstance(data, dict) or not data.keys() <= {"intervals", "points"}:
        raise ValueError("Tập số thực cần object gồm intervals và/hoặc points.")
    intervals, points = data.get("intervals", []), data.get("points", [])
    if not isinstance(intervals, list) or not isinstance(points, list) or len(intervals) + len(points) > 16:
        raise ValueError("Cần danh sách tối đa 16 khoảng và điểm.")
    result = sp.FiniteSet(*(_real(point) for point in points))
    for interval in intervals:
        lo, hi = interval["lower"], interval["upper"]
        closed_left, closed_right = interval["left_closed"], interval["right_closed"]
        if type(closed_left) is not bool or type(closed_right) is not bool:
            raise ValueError("Hai cờ đóng/mở đầu mút phải là boolean.")
        if (lo is None and closed_left) or (hi is None and closed_right):
            raise ValueError("Đầu mút vô cực phải mở.")
        lo = -sp.oo if lo is None else _real(lo)
        hi = sp.oo if hi is None else _real(hi)
        if (lo < hi) != sp.true:
            raise ValueError("Cận dưới phải nhỏ hơn cận trên. Ghi điểm riêng trong points.")
        result |= sp.Interval(lo, hi, left_open=not closed_left, right_open=not closed_right)
    return result


def _compare_sets(actual, expected):
    difference = sp.SymmetricDifference(actual, expected)
    if difference.is_empty is None:
        raise CannotVerify("Chưa xác định được hai tập có bằng nhau hay không.")
    return difference.is_empty, "" if difference.is_empty else f"Tập đúng tính được là {actual}, khác {expected}."


def _logarithm_inequality(left, right, var, relation):
    # Isolate a logarithm multiplied by a constant, preserving its domain separately.
    if var not in left.free_symbols:
        left, right = right, left
        relation = relation.translate(str.maketrans("<>", "><"))
    factor, logarithm = left.as_independent(var, as_Add=False)
    if logarithm.func is not sp.log or right.free_symbols:
        raise CannotVerify("Cần một vế là logarit và vế còn lại là một hằng số.")
    if factor.is_negative is True:
        relation = relation.translate(str.maketrans("<>", "><"))
    elif factor.is_positive is not True:
        raise CannotVerify("Chưa xác định được tính đơn điệu của logarit.")
    exponent = sp.simplify(_evaluate_real(right, {}) / factor)
    if (abs(exponent) <= 60) != sp.true:
        raise CannotVerify("Số mũ sau khi khử logarit vượt giới hạn kiểm định.")
    bound = sp.exp(exponent)
    return _rational_relation(logarithm.args[0] - bound, var, relation)


def _equation_or_inequality(data, relation):
    var = _variable(data)
    left, right = _expression(data["left"]), _expression(data["right"])
    domain = _expression_domain(left, var) & _expression_domain(right, var)
    if "domain" in data:
        domain &= _real_set(data["domain"])
    # The input domain is computed before subtraction can cancel singularities.
    actual = domain
    if domain != sp.S.EmptySet:
        if relation != "=" and (left.has(sp.log) or right.has(sp.log)) and var in (left.free_symbols | right.free_symbols):
            actual &= _logarithm_inequality(left, right, var, relation)
        else:
            actual &= _rational_relation(left - right, var, relation)
    return _compare_sets(actual, _real_set(data["solution"]))


def _rational_equation(data):
    return _equation_or_inequality(data, "=")


def _inequality(data):
    relation = data["operator"]
    if relation not in ("<", "<=", ">", ">="):
        raise ValueError("Dấu bất phương trình phải là <, <=, > hoặc >=.")
    return _equation_or_inequality(data, relation)


def _domain_check(data):
    var, expression = _function(data)
    actual = _expression_domain(expression, var)
    return _compare_sets(actual, _real_set(data["solution"]))


def _radical_equation(data):
    var = _variable(data)
    radicand, other = _expression(data["radicand"]), _expression(data["other"])
    domain = _expression_domain(radicand, var) & _expression_domain(other, var)
    if domain != sp.S.EmptySet:
        domain &= _rational_relation(other, var, ">=")
    if domain != sp.S.EmptySet:
        domain &= _rational_relation(radicand - other**2, var, "=")
    return _compare_sets(domain, _real_set(data["solution"]))


def _linear_system(data):
    names, equations = data["variables"], data["equations"]
    if not isinstance(names, list) or not 1 <= len(names) <= 4:
        raise ValueError("Cần từ 1 đến 4 ẩn.")
    variables = [_variable({"variable": name}) for name in names]
    if len(set(variables)) != len(variables) or not isinstance(equations, list) or not 1 <= len(equations) <= 6:
        raise ValueError("Tên ẩn cần phân biệt và hệ cần từ 1 đến 6 phương trình.")
    expressions = []
    for equation in equations:
        sides = [_expression(equation[key]) for key in ("left", "right")]
        for side in sides:
            if side.free_symbols - set(variables) or any(
                part.is_Pow and part.exp.is_negative and part.base.free_symbols
                for part in sp.preorder_traversal(side)
            ):
                raise CannotVerify("Chỉ hỗ trợ hệ tuyến tính với các ẩn đã khai báo và mẫu hằng.")
            for part in sp.preorder_traversal(side):
                if not part.free_symbols:
                    _evaluate_real(part, {})
        expressions.append(sp.expand(sides[0] - sides[1]))
    try:
        matrix, constants = sp.linear_eq_to_matrix(expressions, variables)
    except NonlinearError:
        raise CannotVerify("Chỉ hỗ trợ hệ tuyến tính.") from None
    if any(entry.is_Rational is not True for entry in (*matrix, *constants)):
        raise CannotVerify("Chỉ hỗ trợ hệ tuyến tính có hệ số hữu tỉ.")
    result = sp.linsolve((matrix, constants), variables)
    solution_type = data["solution_type"]
    if solution_type not in ("none", "infinite", "unique"):
        raise ValueError("solution_type phải là none, infinite hoặc unique.")
    if result == sp.S.EmptySet:
        return solution_type == "none", "Hệ vô nghiệm."
    solution, = result
    if any(value.free_symbols for value in solution):
        return solution_type == "infinite", "Hệ có vô số nghiệm."
    if solution_type != "unique":
        return False, "Hệ có nghiệm duy nhất."
    claimed = data["values"]
    if not isinstance(claimed, dict) or set(claimed) != set(names):
        raise ValueError("values phải chứa giá trị của tất cả ẩn.")
    for name, actual in zip(names, solution):
        verified, reason = _compare(actual, _real(claimed[name]), f"Giá trị của {name}")
        if not verified:
            return False, reason
    return True, ""


def _polynomial_division(data):
    var = _variable(data)
    try:
        dividend, divisor, quotient, remainder = (
            sp.Poly(_expression(data[key]), var, domain=sp.QQ)
            for key in ("dividend", "divisor", "quotient", "remainder")
        )
    except (sp.PolynomialError, sp.CoercionFailed):
        raise CannotVerify("Chỉ hỗ trợ chia đa thức một biến với hệ số hữu tỉ.") from None
    if divisor.is_zero:
        raise ValueError("Đa thức chia phải khác 0.")
    actual_quotient, actual_remainder = dividend.div(divisor)
    correct = (quotient, remainder) == (actual_quotient, actual_remainder)
    return correct, "" if correct else f"Thương là {actual_quotient.as_expr()}, dư là {actual_remainder.as_expr()}."


def _integer_arithmetic(data):
    values, operation = data["values"], data["operation"]
    if not isinstance(values, list) or not 2 <= len(values) <= 16 or any(
        type(value) is not int or not 1 <= value <= 10**9 for value in values
    ):
        raise ValueError("Cần từ 2 đến 16 số nguyên dương không quá 10^9.")
    if operation not in ("gcd", "lcm"):
        raise ValueError("operation phải là gcd hoặc lcm.")
    calculate = math.gcd if operation == "gcd" else math.lcm
    return _compare(sp.Integer(calculate(*values)), _real(data["expected"]), operation)


def _percentage(data):
    base, percent = _real(data["base"]), _real(data["percent"])
    operation = data["operation"]
    if operation not in ("of", "increase", "decrease"):
        raise ValueError("operation phải là of, increase hoặc decrease.")
    part = base * percent / 100
    actual = part if operation == "of" else base + (part if operation == "increase" else -part)
    return _compare(actual, _real(data["expected"]), "Giá trị phần trăm")


def _sequence(data):
    n, kind, target = data["n"], data["kind"], data["target"]
    if type(n) is not int or not 1 <= n <= 200 or kind not in ("arithmetic", "geometric") or target not in ("term", "sum"):
        raise ValueError("Cần loại cấp số, n từ 1 đến 200 và target là term hoặc sum.")
    first = _real(data["first"])
    step = _real(data["step"])
    if kind == "arithmetic":
        term = first + (n - 1) * step
        actual = term if target == "term" else n * (first + term) / 2
    elif target == "term":
        actual = first * step**(n - 1)
    else:
        actual = n * first if step == 1 else first * (1 - step**n) / (1 - step)
    return _compare(actual, _real(data["expected"]), "Kết quả cấp số")


def _combinatorics(data):
    n, k, operation = data["n"], data["k"], data["operation"]
    if type(n) is not int or type(k) is not int or not 0 <= k <= n <= 200:
        raise ValueError("Cần 0 ≤ k ≤ n ≤ 200, với n và k là số nguyên.")
    if operation not in ("combination", "arrangement"):
        raise ValueError("operation phải là combination hoặc arrangement.")
    calculate = math.comb if operation == "combination" else math.perm
    return _compare(sp.Integer(calculate(n, k)), _real(data["expected"]), "Số cách chọn")


def _hypergeometric_probability(data):
    total, marked, draws, hits = (data[key] for key in ("total", "marked", "draws", "hits"))
    if any(type(value) is not int for value in (total, marked, draws, hits)) or not (
        0 <= marked <= total <= 200 and 0 <= hits <= draws <= total
    ):
        raise ValueError("Cần số lượng nguyên, 0 ≤ marked ≤ total ≤ 200 và 0 ≤ hits ≤ draws ≤ total.")
    favorable = math.comb(marked, hits) * math.comb(total - marked, draws - hits)
    return _compare(sp.Rational(favorable, math.comb(total, draws)), _real(data["expected"]), "Xác suất rút không hoàn lại")


def _descriptive_statistics(data):
    values = data["values"]
    if not isinstance(values, list) or not 1 <= len(values) <= 100:
        raise ValueError("Cần từ 1 đến 100 giá trị.")
    frequencies = data.get("frequencies", [1] * len(values))
    if not isinstance(frequencies, list) or len(frequencies) != len(values) or any(
        type(frequency) is not int or not 1 <= frequency <= 10000 for frequency in frequencies
    ):
        raise ValueError("Mỗi giá trị cần một tần số nguyên dương không quá 10000.")
    pairs = sorted(zip(map(_real, values), frequencies))
    total = sum(frequencies)
    measure = data["measure"]
    if measure == "median":
        positions = ((total + 1) // 2, total // 2 + 1)
        cumulative = 0
        middle = []
        for value, frequency in pairs:
            middle.extend(value for position in positions if cumulative < position <= cumulative + frequency)
            cumulative += frequency
        actual = sum(middle) / 2
    elif measure == "range":
        actual = pairs[-1][0] - pairs[0][0]
    elif measure in ("mean", "variance", "std_dev"):
        mean = sum(value * count for value, count in pairs) / total
        if measure == "mean":
            actual = mean
        else:
            variance = sum(count * (value - mean)**2 for value, count in pairs) / total
            actual = variance if measure == "variance" else sp.sqrt(variance)
    else:
        raise ValueError("measure phải là mean, median, range, variance hoặc std_dev.")
    return _compare(actual, _real(data["expected"]), "Thống kê")


def _polynomial_integral(data):
    var, expr = _function(data)
    try:
        poly = sp.Poly(expr, var, domain=sp.QQ)
    except (sp.PolynomialError, sp.CoercionFailed):
        raise CannotVerify("Chỉ hỗ trợ tích phân đa thức hệ số hữu tỉ.") from None
    primitive = poly.integrate()
    actual = primitive.eval(_real(data["upper"])) - primitive.eval(_real(data["lower"]))
    return _compare(actual, _real(data["expected"]), "Tích phân xác định")


_GEOMETRY = ConstraintDispatcher()


def _geometry(data):
    basis = data["basis"]
    if basis == "illustration":
        raise CannotVerify("Tọa độ minh họa chưa đủ để kiểm định kết luận hình học.")
    if basis != "problem_or_derivation":
        raise ValueError("Cần nêu nguồn tọa độ dùng để kiểm định.")
    constraint, points = data["constraint"], data["coordinates"]
    if not isinstance(constraint, dict) or not isinstance(constraint.get("type"), str):
        raise ValueError("Ràng buộc hình học phải có trường type.")
    if constraint["type"] not in _GEOMETRY.validators:
        raise CannotVerify("Chưa có bộ kiểm định cho quan hệ hình học này.")
    if not isinstance(points, dict) or not points or len(points) > 20:
        raise ValueError("Cần từ 1 đến 20 điểm tọa độ.")
    coordinates = {}
    dimension = None
    for name, point in points.items():
        if not isinstance(point, list) or len(point) not in (2, 3):
            raise ValueError("Tọa độ phải có 2 hoặc 3 thành phần.")
        if dimension is not None and len(point) != dimension:
            raise ValueError("Các điểm phải cùng số chiều.")
        dimension = len(point)
        vector = np.array([float(_real(component)) for component in point])
        if not np.isfinite(vector).all() or np.abs(vector).max() > 1e9:
            raise ValueError("Tọa độ phải hữu hạn và có độ lớn không quá 10^9.")
        coordinates[name] = tuple(vector.tolist())
    result = _GEOMETRY.validate(constraint, coordinates, allow_llm=False)
    if result["status"] == "unsupported":
        raise CannotVerify(result["reason"])
    return result["status"] == "verified", result.get("reason", "Quan hệ hình học không thỏa mãn.")


_VALIDATORS = {
    "identity": _identity, "function_value": _function_value, "derivative": _derivative,
    "pyramid_volume": _pyramid_volume,
    "tangent": _tangent, "polynomial_roots": _polynomial_roots,
    "binomial_probability": _binomial_probability, "geometry": _geometry,
    "substitution": _substitution, "rational_equation": _rational_equation,
    "inequality": _inequality, "expression_domain": _domain_check,
    "radical_equation": _radical_equation, "linear_system": _linear_system,
    "polynomial_division": _polynomial_division, "integer_arithmetic": _integer_arithmetic,
    "percentage": _percentage, "sequence": _sequence, "combinatorics": _combinatorics,
    "hypergeometric_probability": _hypergeometric_probability,
    "descriptive_statistics": _descriptive_statistics, "polynomial_integral": _polynomial_integral,
    "horizontal_asymptote": _horizontal_asymptote, "plane_normal": _plane_normal,
}


def _claim_formula(text: str, kind: str) -> str:
    if kind in _FORMULA_CHECKS:
        spans = list(_MATH_SPAN.finditer(text))
        if len(spans) == 1:
            return spans[0][0]
    return text


def answer_claim_key(text: str, kind: str = "") -> tuple[str, ...]:
    text = _claim_formula(text, kind)
    span = _MATH_SPAN.fullmatch(text.strip())
    if span:
        text = next(part for part in span.groups() if part is not None)
    elif "=" not in text:
        return (text,)
    text = _normalize_math_escapes(text).strip().rstrip(".,;")
    parts = []
    for part in text.split("="):
        part = _normalize_power_notation(part.strip())
        part = _MATH_SPACING.sub("", part)
        part = re.sub(r"\\(?:left|right|bigl|bigr|Bigl|Bigr)\b", "", part)
        part = re.sub(r"[₀-₉]+", lambda match: "_{" + match[0].translate(_SUBSCRIPT_DIGITS) + "}", part)
        part = _SUBSCRIPT.sub(lambda match: "_{" + next(g.strip() for g in match.groups() if g is not None) + "}", part)
        part = re.sub(r"\s*([+\-^])\s*", r"\1", part)
        fraction = _INTEGER_FRACTION.fullmatch(part)
        if fraction:
            part = f"{fraction[1]}/{fraction[2]}"
        part = re.sub(r"\\(?:cdot|times)(?![A-Za-z])|\\?\*|×", "·", part.replace("**", "^"))
        part = _INTEGER_BINOMIAL.sub(r"C(\1,\2)", part)
        part = re.sub(r"\s*([(),/·])\s*", r"\1", part)
        function = _FUNCTION_RESULT.fullmatch(part)
        if function and function[2]:
            argument = _expression_key(function[3])
            parts.append(f"{function[1]}{function[2]}({argument})")
        else:
            parts.append(_expression_key(part))
    return tuple(parts)


def _normalize_power_notation(text: str) -> str:
    text = text.replace("−", "-").replace("′", "'")
    return _INTEGER_EXPONENT.sub(lambda match: "^" + match[1].removeprefix("+"), text)


def _normalize_math_escapes(text: str) -> str:
    commands = _ESCAPED_MATH_COMMAND.sub(r"\\", text)
    if commands != text:
        commands = re.sub(r"(?<!\\)\\{4}(?!\\)", r"\\\\", commands)
    return re.sub(r"(?<!\\)\\n(?![A-Za-z]{2}|[eiu])", "\n", commands)


def _calculator_notation(text: str) -> str:
    text = _normalize_power_notation(_normalize_math_escapes(text))
    text = _MATH_SPACING.sub("", text)
    text = re.sub(r"\\(?:left|right|bigl|bigr|Bigl|Bigr)\b", "", text)
    text = re.sub(r"\\(?:cdot|times)(?![A-Za-z])|\\\*|[·×]", "*", text)
    text = re.sub(r"\\pi(?![A-Za-z])|π", " pi ", text)
    text = _LATEX_FUNCTION.sub(lambda match: " log " if match[1] == "ln" else f" {match[1]} ", text)
    if len(text) > 1000:
        return text
    # Consume innermost groups first. The existing AST parser checks the resulting expression.
    for _ in range(12):
        previous = text
        text = _LATEX_FRACTION.sub(lambda m: f"(({m[1] or m[2]})/({m[3] or m[4]}))", text)
        text = _LATEX_SQRT.sub(lambda m: f"sqrt({m[1] or m[2]})", text)
        if text == previous:
            break
    text = re.sub(r"\b(sin|cos|tan|exp|log)\s*\{([^{}]+)\}", r"\1(\2)", text)
    text = re.sub(r"\b(sin|cos|tan|exp|log|sqrt)\s+(?=\()", r"\1", text)
    text = re.sub(r"\b(sin|cos|tan|exp|log|sqrt)\s+(pi|[a-z]|\d+(?:\.\d+)?)(?![\w.])", r"\1(\2)", text)
    text = re.sub(r"(?<=[0-9)])\s*(?=[a-zA-Z(])|(?<=[a-zA-Z])\s+(?=[a-zA-Z])", "*", text)
    return text.replace("^", "**").strip()


def _expression_key(part: str) -> str:
    if len(part) > 220 or _DERIVATIVE_OPERATOR.fullmatch(part):
        return part
    source = _calculator_notation(part)
    if not re.fullmatch(r"[0-9A-Za-z .+*/(),\-]+", source):
        return part
    try:
        parsed = ast.parse(source, mode="eval")
        return ast.unparse(parsed).replace(" ", "").replace("**", "^")
    except (SyntaxError, RecursionError):
        return part


def _equations_in_answer(content):
    for span in _MATH_SPAN.finditer(content):
        body = next(part for part in span.groups() if part is not None)
        aligned = _ALIGNED.fullmatch(_normalize_math_escapes(body).strip())
        if not aligned:
            yield answer_claim_key(span[0])
            continue
        chain = ()
        for row in _ALIGNMENT_ROW.split(aligned[1]):
            if not row.strip():
                continue
            parts = answer_claim_key(row.replace("&", ""))
            if parts[0]:
                if chain:
                    yield chain
                chain = parts
            elif chain and all(parts[1:]):
                chain += parts[1:]
        if chain:
            yield chain


def _split_length_unit(part):
    unit = _LENGTH_UNIT_SUFFIX.search(part)
    if unit is None:
        return part, ""
    expression = part[:unit.start()].rstrip()
    if not expression or (not expression[-1].isdigit() and expression[-1] != ")"):
        return part, ""
    suffix = (unit[1] or unit[2]).strip() + (unit[3] or "")
    return expression, suffix.replace("²", "^2").replace("³", "^3")


def _equation_parts_match(target, shown):
    return all(
        expected == actual or (
            position > 0 and not _split_length_unit(expected)[1]
            and expected == _split_length_unit(actual)[0]
        )
        for position, (expected, actual) in enumerate(zip(target, shown))
    )


def _matching_equations(target, content, kind=""):
    if not all(target):
        return
    # So khớp các vế nguyên vẹn để tránh nhầm 3/5 với 3/50 hoặc 3/5 + x.
    for parts in _equations_in_answer(content):
        if (
            len(target) == 2 and len(parts) > 2 and _FUNCTION_RESULT.fullmatch(parts[0])
            and (parts[0], parts[-1]) == target
        ):
            yield parts
            continue
        # Giữ nhãn và đoạn cuối của chuỗi, ví dụ S_1 = AB + BC + … = 10 + … = 45.
        if (
            kind == "identity" and 3 <= len(target) < len(parts)
            and _QUANTITY_LABEL.fullmatch(target[0]) and target[0] == parts[0]
            and _equation_parts_match(target, (parts[0], *parts[1 - len(target):]))
        ):
            yield parts
            continue
        for index in range(len(parts) - len(target) + 1):
            if _equation_parts_match(target, parts[index:index + len(target)]):
                yield parts
                break


def _structured_results(text, pattern):
    text = _normalize_power_notation(text).replace(r"\infty", "∞")
    text = re.sub(r"\\(?:left|right)\b", "", _MATH_SPACING.sub("", text))
    text = _INTEGER_FRACTION.sub(r"\1/\2", text)
    return {match.groups() for match in pattern.finditer(text)}


def claim_matches_answer(claim: str, content: str, kind: str = "") -> bool:
    claim_math = _claim_formula(claim, kind)
    if claim in content and (kind not in _FORMULA_CHECKS or "=" not in claim_math):
        return True
    pattern = {"inequality": _INTERVAL, "plane_normal": _VECTOR3}.get(kind)
    if pattern is not None:
        results = _structured_results(claim, pattern)
        if len(results) == 1 and results <= _structured_results(content, pattern):
            return True
    target = answer_claim_key(claim_math)
    if len(target) > 1:
        if any(_matching_equations(target, content, kind)):
            return True
        if kind in _FORMULA_CHECKS:
            return any(answer_claim_key(line.strip()) == target for line in content.splitlines())
        return claim in content
    if claim in content or claim_math in content:
        return True
    return bool(_NUMERIC_FRACTION.fullmatch(target[0])) and any(
        parts[-1] == target[0] for parts in _equations_in_answer(content)
    )


def _check_result_matches_payload(claim, kind, data):
    if kind in {"function_value", "derivative"}:
        parts = answer_claim_key(claim, kind)
        function = _FUNCTION_RESULT.fullmatch(parts[0]) if len(parts) > 1 else None
        if not function:
            return
        _, primes, argument = function.groups()
        if kind == "function_value":
            same_argument = not primes and _compare(_real(argument), _real(data["at"]), "Hoành độ đã ghi")[0]
            same_result = _compare(_real(parts[-1]), _real(data["expected"]), "Giá trị đã ghi")[0]
        else:
            same_argument = len(primes) == data.get("order", 1) and argument == str(_variable(data))
            same_result = _compare(_expression(parts[-1]), _expression(data["expected"]), "Đạo hàm đã ghi")[0]
        if not same_argument or not same_result:
            raise CannotVerify("Điểm, bậc đạo hàm hoặc kết quả trong dữ liệu kiểm định khác công thức ghi trong lời giải.")
    elif kind == "inequality":
        intervals = _structured_results(claim, _INTERVAL)
        if len(intervals) == 1 and not any(union in claim for union in (r"\cup", "∪")):
            lo_bracket, lower, upper, hi_bracket = intervals.pop()
            shown = _real_set({"intervals": [{
                "lower": None if lower == "-∞" else lower,
                "upper": None if upper.endswith("∞") else upper,
                "left_closed": lo_bracket == "[", "right_closed": hi_bracket == "]",
            }]})
            if _compare_sets(shown, _real_set(data["solution"]))[0]:
                return
            raise CannotVerify("Tập nghiệm trong dữ liệu kiểm định khác tập nghiệm ghi trong lời giải.")
    elif kind == "plane_normal":
        vectors = _structured_results(claim, _VECTOR3)
        if len(vectors) == 1 and list(map(_real, vectors.pop())) != list(map(_real, data["vector"])):
            raise CannotVerify("Vectơ trong dữ liệu kiểm định khác vectơ ghi trong lời giải.")
    elif kind == "horizontal_asymptote":
        parts = answer_claim_key(claim, kind)
        if len(parts) == 2 and parts[0] == "y" and re.fullmatch(_NUMBER, parts[1]):
            if not _compare(_real(parts[1]), _real(data["expected"]), "Tung độ đã ghi")[0]:
                raise CannotVerify("Tung độ trong dữ liệu kiểm định khác tung độ ghi trong lời giải.")


def _legacy_function_check(claim, content, data):
    parts = answer_claim_key(claim, "identity")
    function = _FUNCTION_RESULT.fullmatch(parts[0]) if len(parts) > 1 else None
    if not function:
        return "identity", data
    name, primes, argument = function.groups()
    if primes:
        if not re.fullmatch(r"[a-z]", argument):
            return "identity", data
        kind = "derivative"
        parameters = {"order": len(primes)}
    else:
        try:
            _real(argument)
        except (ValueError, SyntaxError, ArithmeticError):
            return "identity", data
        kind = "function_value"
        parameters = {"at": argument}

    definitions = set()
    for equation in _equations_in_answer(content):
        definition = _FUNCTION_RESULT.fullmatch(equation[0])
        if len(equation) < 2 or not definition or definition[1] != name or definition[2]:
            continue
        variable = definition[3]
        if re.fullmatch(r"[a-z]", variable) and (not primes or variable == argument):
            definitions.add((variable, equation[1]))
    if "expression" in data:
        expression = data["expression"]
        variable = data.get("variable", argument if primes else "x")
    elif len(definitions) == 1:
        variable, expression = definitions.pop()
    elif primes:
        raise CannotVerify("Cần biểu thức hàm gốc để kiểm tra đạo hàm. Dùng loại derivative.")
    else:
        return "identity", data
    return kind, {**parameters, "expression": expression, "variable": variable, "expected": parts[-1]}


def _displayed_identity_error(claim, content, kind):
    target = answer_claim_key(claim, kind)
    if len(target) < 2:
        return ""
    for parts in _matching_equations(target, content, kind):
        for left, right in zip(parts, parts[1:]):
            left, left_unit = _split_length_unit(left)
            right, right_unit = _split_length_unit(right)
            if left_unit and right_unit and left_unit != right_unit:
                continue
            if re.fullmatch(r"[A-Za-z]", left):
                continue
            try:
                valid, reason = _compare(_real(left), _real(right), "Phép tính trong lời giải")
            except (ValueError, SyntaxError, ArithmeticError):
                continue
            if not valid:
                return reason
    return ""


def validate_claims(content, checks):
    """Chỉ kiểm định các mệnh đề được liên kết với một đoạn trong lời giải."""
    if not isinstance(checks, list):
        return []
    reports = {}
    for index, check in enumerate(checks):
        claim, kind, data = ("", "", None)
        if isinstance(check, dict):
            claim, kind, data = check.get("claim"), check.get("type"), check.get("input")
        kind = kind if isinstance(kind, str) and kind.strip() else ""
        check_type = kind if len(kind) <= 100 else kind[:100] + "…"
        if not isinstance(claim, str) or not claim.strip():
            reports[index] = {
                "claim": "", "type": check_type, "status": "unchecked",
                "reason": "LLM chưa cung cấp mệnh đề cần kiểm định.",
            }
            continue
        if len(claim) > 500 or not claim_matches_answer(claim, content, kind):
            proposed_claim = claim if len(claim) <= 500 else claim[:500] + "…"
            reason = (
                "Mệnh đề LLM gửi vượt giới hạn 500 ký tự."
                if len(claim) > 500 else "Mệnh đề LLM gửi không khớp với nội dung lời giải."
            )
            if kind and kind not in _VALIDATORS:
                reason += " Backend chưa hỗ trợ loại kiểm định này."
            reports[index] = {
                "claim": "", "proposed_claim": proposed_claim, "type": check_type,
                "status": "unchecked", "reason": reason,
            }
            continue
        if claim not in content:
            claim = _claim_formula(claim, kind)
        if index >= MAX_CHECKS:
            status, reason = "unchecked", f"Vượt giới hạn {MAX_CHECKS} mục kiểm định mỗi lời giải."
        elif not kind:
            status, reason = "unchecked", "LLM chưa cung cấp loại kiểm định."
        elif kind not in _VALIDATORS:
            status, reason = "unchecked", "Backend chưa hỗ trợ loại kiểm định này."
        elif not isinstance(data, dict):
            status, reason = "unchecked", "LLM chưa cung cấp dữ liệu đầu vào hợp lệ cho bộ kiểm định này."
        else:
            try:
                if kind == "identity":
                    kind, data = _legacy_function_check(claim, content, data)
                    check_type = kind
                verified, reason = _VALIDATORS[kind](data)
                if verified:
                    _check_result_matches_payload(claim, kind, data)
                if verified and kind in {"identity", "function_value"}:
                    reason = _displayed_identity_error(claim, content, kind)
                    verified = not reason
                status = "verified" if verified else "failed"
            except (CannotVerify, SyntaxError) as exc:
                status, reason = "unchecked", str(exc)
            except KeyError as exc:
                status, reason = "unchecked", f"Thiếu trường kiểm định {exc.args[0]}."
            except (ValueError, TypeError, ArithmeticError) as exc:
                status, reason = "failed", str(exc)
        key = answer_claim_key(claim, kind)
        previous = reports.get(key)
        if previous is None or status == "failed" or (status == "verified" and previous["status"] == "unchecked"):
            reports[key] = {"claim": claim, "type": check_type, "status": status, "reason": reason}
            label = check.get("label")
            if isinstance(label, str) and label.strip():
                reports[key]["label"] = label.strip()[:100]
    return list(reports.values())


def answer_validation_report(status, attempts=0, checks=()):
    passed = sum(check["status"] == "verified" for check in checks)
    total = len(checks)
    return {
        "status": status,
        "attempts": attempts,
        "passed": passed,
        "total": total,
        "ratio": passed / total if total else None,
        "checks": list(checks),
    }
