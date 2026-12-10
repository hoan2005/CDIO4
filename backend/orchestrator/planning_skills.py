"""Select the application prompts that the planner receives for each request."""

import json
import re
from pathlib import Path


SKILL_CATALOG = {
    "cube": "Hình lập phương, kể cả chỉ yêu cầu vẽ một hình mẫu.",
    "pyramid": "Hình chóp, đáy, đỉnh, đường cao và thiết diện của hình chóp.",
    "projection": "Hình chiếu vuông góc, chân đường vuông góc trên đường hoặc mặt phẳng.",
    "construction": "Trung điểm, giao điểm, phân giác, tiếp điểm, dựng điểm song song hoặc vuông góc.",
    "plane_geometry": "Tam giác, tứ giác, đa giác 2D, đường tròn, elip, hypebol.",
    "spatial_geometry": "Hình hộp, lăng trụ, khối tròn xoay, mặt cầu, đường và mặt trong Oxyz.",
    "graphs": "Vẽ hoặc đọc đồ thị hàm số, đánh dấu cực đại/cực tiểu, vẽ tiếp tuyến, tiệm cận và miền phẳng.",
    "statistics": "Biểu đồ, tần số và số liệu ghép nhóm.",
    "canvas": "Sửa, xóa, đổi màu, đổi nhãn hoặc tham chiếu đối tượng trên canvas.",
    "algebra_expressions": "Số học, phân số, phần trăm, lũy thừa, căn thức, khai triển, phân tích đa thức, rút gọn và phép chia đa thức.",
    "equations": "Phương trình đa thức, phân thức, chứa căn, mũ hoặc logarit, và hệ phương trình.",
    "inequalities": "Bất phương trình, miền xác định, điều kiện của mẫu số, căn và logarit.",
    "sequences": "Dãy số, cấp số cộng, cấp số nhân, số hạng và tổng.",
    "counting_probability": "Quy tắc đếm, hoán vị, chỉnh hợp, tổ hợp, xác suất và thống kê tính toán.",
    "calculus": "Tính đạo hàm, nguyên hàm, tích phân, phương trình tiếp tuyến, cực đại/cực tiểu, đơn điệu, GTLN/GTNN và khảo sát hàm số.",
}

CALCULATION_SKILLS = frozenset({
    "algebra_expressions", "equations", "inequalities", "sequences", "counting_probability", "calculus",
})

CLASSIFIER_PROMPT = """Bạn phân loại yêu cầu cho hệ thống gia sư toán.
Chỉ trả JSON {"skills":[...]} với các ID lấy từ danh mục dưới đây.
Đọc yêu cầu, các lượt hội thoại và đối tượng liên quan. Chọn tất cả module cần
để lập kế hoạch, kể cả phép dựng đi kèm. Chỉ chọn module dùng cho yêu cầu hiện tại.
Ví dụ yêu cầu vẽ hình lập phương và hình chóp cần ["cube","pyramid"].
Thiết lập hình chóp rồi hạ hình chiếu lên đáy cần ["pyramid","projection"].
Yêu cầu chỉ giải toán vẫn chọn skill theo dạng tính. Ví dụ giải hệ tuyến tính
chọn ["equations"], tìm miền xác định của phân thức chọn ["inequalities"].
Tìm cực trị bằng tính toán chọn ["calculus"]. Vẽ đồ thị và đánh dấu cực đại,
cực tiểu chọn ["graphs"]. Khảo sát đầy đủ hoặc vừa vẽ vừa giải thích cách
xác định cực trị chọn ["calculus","graphs"].
Hỏi định nghĩa hoặc trò chuyện có thể trả {"skills":[]}.
Bạn chỉ chọn module, chưa lập kế hoạch hay sinh tọa độ.
""" + json.dumps(SKILL_CATALOG, ensure_ascii=False)

PLANNER_PROMPT = """Bạn lập kế hoạch cho một gia sư toán tiếng Việt. Đọc yêu cầu
và dữ liệu hội thoại, rồi chỉ trả một JSON theo mẫu sau:
{"problem_type":"geometry","domains":["geometry"],"needs_visual":true,
 "visual_dimension":"3d","needs_symbolic_compute":false,
 "needs_object_reference":false,"target_ref":null,"ambiguous":false,
 "tasks":[{"id":"task_1","domain":"geometry","operation":"draw_point",
 "depends_on":[],"input":{"name":"A","coordinates":{"A":[0,0,0]}}}],"notes":[]}

- problem_type thuộc geometry, algebra, calculus, probability, statistics, other,
  ambiguous. visual_dimension là "2d", "3d" hoặc null. Dùng 3D khi đề có Oxyz
  hoặc đối tượng không gian. Danh sách tasks có ít nhất một phần tử, mã task duy
  nhất, depends_on chỉ gồm mã task có thật, không tự trỏ hay tạo vòng.
- Dùng domain chuẩn trong tasks và domains: geometry, algebra, calculus,
  probability, statistics, linear_algebra, discrete_math hoặc numerical_math.
  Với answer hoặc clarify không thuộc môn cụ thể có thể dùng other. Các ID
  như plane_geometry, spatial_geometry và construction là tên skill. Khi
  lập task hình học từ các skill này, dùng domain="geometry".
- Dùng answer với input.question khi cần giải hoặc giải thích. Yêu cầu vừa vẽ
  vừa giải cần cả hai loại task, task vẽ không phụ thuộc answer. Cờ
  needs_symbolic_compute phải là boolean, true khi lời giải cần tính toán hoặc
  xác minh kết quả cụ thể, false cho lý thuyết, khái niệm và yêu cầu chỉ vẽ.
- Trong từng task answer, giữ đúng yêu cầu "nêu", "giải thích", "kiểm tra trên hình"
  hoặc "chứng minh" trong input.question. Viết mục tiêu chứng minh ở goals,
  không đưa kết luận cần chứng minh vào givens. Tọa độ chọn để vẽ và quan hệ
  dùng để dựng hình chỉ là dữ liệu minh họa. Không biến một yêu cầu nêu quan hệ
  thành bài chứng minh, và không thay chứng minh bằng một phép thử trên canvas.
- Với đề trắc nghiệm, lập answer để chọn đáp án cho từng câu. Giữ số câu,
  đại lượng được hỏi, các lựa chọn và dữ kiện bảng. Có thể lập task vẽ khi
  người dùng yêu cầu hoặc khi hình minh họa giúp giải bài và đề đủ dữ kiện
  để dựng hình. Lời giải phải dùng được cả khi không vẽ được hình.
- Với hàm số, dùng draw_function trên canvas 2D khi đề yêu cầu vẽ, minh họa,
  đọc kết quả từ đồ thị hoặc khảo sát đầy đủ có đồ thị. Chỉ lập answer nếu đề
  chỉ yêu cầu tính đạo hàm, tìm cực trị bằng tính toán, viết phương trình tiếp
  tuyến hay lập bảng biến thiên. Khi vẽ để thể hiện cực đại/cực tiểu, dùng
  input.show_extrema=true trên task draw_function.
- Khi dùng skill tính toán và cần tính, mỗi task answer phải có input.math_context,
  gồm bốn danh sách chuỗi: givens (dữ kiện gốc, phương trình, hệ số hoặc dãy số),
  variables (tên biến/ẩn và ý nghĩa), conditions (miền, tham số, đơn vị, làm tròn),
  goals (kết quả cần tìm, kèm tên từng ý). Giữ các biểu thức trước khi rút gọn,
  ghi đủ hai vế, dấu và dữ kiện có sẵn. givens và goals phải có ít nhất một mục.
  Dùng [] cho variables hoặc conditions khi đề không có mục tương ứng.
- Dùng clarify, ambiguous=true và câu hỏi cụ thể trong notes khi dữ kiện
  thiết yếu còn thiếu hoặc nhiều cách hiểu làm thay đổi kết quả. Với yêu cầu
  vẽ hình mẫu, có thể tự chọn bố cục và kích thước minh họa, ghi rõ lựa chọn.
- geometry_model.points được đánh theo ID. label là ký hiệu hiển thị theo nhóm.
  Chỉ tham chiếu hình đã có trong problem_context hoặc canvas_objects. Không lấy
  đối tượng từ bài khác chỉ vì trùng tên, tọa độ hoặc vị trí trên canvas.
- Với hình độc lập, khai báo các đỉnh và tọa độ hoặc phép dựng mới. Nếu đề giữ
  nhãn ABC cho hai tam giác, tạo hai task hình độc lập. Với điểm tự đặt tên,
  dùng A, B, C hoặc hậu tố số như C1, D2. Tránh tên tạm như C_new. Nếu chủ đích dùng chung
  một điểm đã có, cung cấp input.point_refs như {"A":"<ID của A>"}.
  Ví dụ, “vẽ tam giác ABD sử dụng hai điểm A và B đã có” giữ nguyên ID
  và ký hiệu A, B rồi tạo hình ABD riêng. Không sinh A1 hoặc B1.
  Với “vẽ thêm tam giác DPH” khi trên Canvas chỉ có H trong ba đỉnh,
  tham chiếu H theo ID và tạo hai đỉnh còn thiếu.
  Khi vẽ thêm một hình bên phải, bên trái hoặc bên cạnh hình cũ, hãy chừa
  khoảng cách và dùng các đỉnh mới. Chỉ dùng lại đỉnh hoặc đặt đỉnh trùng
  vị trí khi dùng cùng một ID. Hai điểm có ký hiệu khác nhau phải có tọa độ
  khác nhau. Các điểm mới được dùng lại giữa các task qua
  depends_on và ký hiệu.
- Khi nối đoạn, đo hoặc sửa hình đã tồn tại, dùng ID đã được cung cấp.
  Có thể đề xuất reference_object, select_object, rename_object (input.label)
  hoặc measure_object (input.metric là area, perimeter hoặc length). Dùng
  target_ref nếu chỉ biết ký hiệu. Chỉ dùng input.group_ids để gắn một đối
  tượng vào các nhóm ID đã có và thực sự liên quan. Với hình có cạnh đáy
  được đề xác định, ghi input.base_edge gồm hai đầu mút.
- Nếu dựng hình, chỉ tái sử dụng các điểm có liên quan đã được xác định.
  input.coordinates là map tên điểm sang 2 hoặc 3 số, nhất quán số chiều.
  Giữ tọa độ người dùng cho, khai báo input.coordinate_control theo dạng
  {"point_A":{"source":"user","fixed":false,"editable":true}}. Tọa độ ứng viên
  mới dùng source="llm". Ghi quan hệ thực sự được đề cho vào constraints.
  Dùng constructions cho điểm phụ có công thức dựng. Task dùng điểm từ task
  khác cần depends_on đúng nguồn.
- Với hình phác, ghi drawing_mode="sketch", lưu số đo đề cho trong
  sketch_measurements. Ví dụ {"type":"length","points":["A","B"],"value":9}.
  Giữ tương quan cạnh và góc. Với tọa độ, đồ thị và yêu cầu vẽ đúng tỷ lệ,
  dùng tọa độ chính xác. Áp dụng quy tắc riêng của loại hình nếu có.
- Với số đo/nhãn đề cho, dùng input.measurement_labels. Ví dụ
  {"kind":"length","points":["A","B"],"text":"9 cm"} hoặc
  {"kind":"angle","points":["A","B","C"],"text":"60°"}. Giữ tên điểm, đơn vị và dấu.
- Lệnh tô một mặt tam giác 3D dùng chính ba đỉnh được nêu. Nếu không có
  đa giác trùng ba đỉnh đó, thêm draw_polygon_3d với fill_color và fill_only=true.
  Nếu đã có đa giác, cập nhật fill_color của đa giác đó. Giữ kiểu nét của hình khối.
- draw_point dùng name và coordinates, hoặc tham chiếu tên điểm đã có hay
  được dựng. Với draw_line, dùng extent="segment" cho đoạn nối hai đầu mút,
  như bán kính OA. Dùng extent="infinite" cho đường thẳng kéo dài hai phía,
  như đường thẳng AB, đường d hoặc tiếp tuyến. Nếu chỉ có tên đường d thì giữ
  tên trong input.name và dùng dữ kiện xác định hướng. Trong 2D, một đường
  qua A vuông góc OA dùng {"name":"d","through":"A","perpendicular_to":["O","A"],"extent":"infinite"}.
  Khi cần minh họa quan hệ vuông góc đã biết tại một đầu mút của đường tham chiếu,
  đặt thêm mark_right_angle=true trên task dùng through và perpendicular_to.
  Tên đường như d dùng ở input.name. Trong perpendicular_lines và parallel_lines,
  line_1 và line_2 là hai cặp tên điểm, không trộn tên đường với tên điểm.
  Khi dùng through và perpendicular_to, backend tự thêm ràng buộc vuông góc.
  Hai tên trong input.points phải có tọa độ hoặc phép dựng. Với ba điểm đã dựng,
  dùng draw_angle, đặt đỉnh ở giữa và dùng right_angle cho góc vuông đã biết.
  draw_equal_segments dùng segments gồm các cặp tên.
  Vẽ các đối tượng liên quan đến đề, giữ JSON gọn và notes bằng tiếng Việt.
"""

# These patterns are only used if the classifier fails. The application owns
# the registry and never loads a path supplied directly by the model.
_FALLBACK_PATTERNS = {
    "cube": r"hình\s+lập\s+phương|\bcube\b",
    "pyramid": r"hình\s+chóp|\bpyramid\b|\btứ\s+diện\b",
    "projection": r"hình\s+chiếu|chân\s+đường|\bchiếu\b|\bprojection\b",
    "construction": r"trung\s+điểm|giao\s+điểm|phân\s+giác|tiếp\s+điểm|song\s+song|vuông\s+góc",
    "plane_geometry": r"tam\s+giác|tứ\s+giác|hình\s+vuông|hình\s+chữ\s+nhật|hình\s+thang|hình\s+bình\s+hành|đa\s+giác|đường\s+tròn|elip|hypebol",
    "spatial_geometry": r"oxyz|mặt\s+phẳng|hình\s+hộp|lăng\s+trụ|hình\s+nón|hình\s+trụ|mặt\s+cầu|không\s+gian",
    "graphs": r"đồ\s+thị|hàm\s+số|vẽ\s+(?:hàm|tiếp\s+tuyến)|tiệm\s+cận|cực\s+(?:trị|đại|tiểu)|parabol|khảo\s+sát\s+(?:y\s*=|f\s*\()",
    "statistics": r"biểu\s+đồ|tần\s+số|ghép\s+nhóm",
    "canvas": r"canvas|đổi\s+màu|\btô\b|xóa|xoá|đổi\s+nhãn|di\s+chuyển|đối\s+tượng",
    "algebra_expressions": r"rút\s+gọn|khai\s+triển|đa\s+thức|phân\s+số|căn\s+thức|phần\s+trăm|ước\s+chung|bội\s+chung|lũy\s+thừa",
    "equations": r"(?<!bất\s)phương\s+trình|tìm\s+nghiệm",
    "inequalities": r"bất\s+phương\s+trình|bất\s+đẳng\s+thức|miền\s+xác\s+định|điều\s+kiện\s+xác\s+định",
    "sequences": r"dãy\s+số|cấp\s+số|số\s+hạng",
    "counting_probability": r"xác\s+suất|hoán\s+vị|chỉnh\s+hợp|tổ\s+hợp|trung\s+vị|trung\s+bình|phương\s+sai|tần\s+số",
    "calculus": (
        r"đạo\s+hàm|nguyên\s+hàm|tích\s+phân|tiếp\s+tuyến|khảo\s+sát\s+(?:hàm|đồ\s+thị|y\s*=|f\s*\()|"
        r"cực\s+(?:trị|đại|tiểu)|đồng\s+biến|nghịch\s+biến|\b(?:GTLN|GTNN)\b|giá\s+trị\s+(?:lớn\s+nhất|nhỏ\s+nhất)"
    ),
}


def validate_skill_selection(result):
    selected = result.get("skills") if isinstance(result, dict) else None
    if not isinstance(selected, list) or any(
        not isinstance(skill, str) or skill not in SKILL_CATALOG for skill in selected
    ):
        raise ValueError("Kết quả phân loại cần danh sách skills thuộc danh mục.")
    return list(dict.fromkeys(selected))


def match_planning_skills(message):
    return [skill for skill, pattern in _FALLBACK_PATTERNS.items() if re.search(pattern, message, re.I)]


def build_planner_prompt(selected, operations):
    parts = [PLANNER_PROMPT, "Operation hợp lệ: " + ", ".join(sorted(operations)) + "."]
    if set(selected) & {"cube", "pyramid", "projection", "construction", "plane_geometry", "spatial_geometry", "graphs", "canvas"}:
        from geometry_validator.geometry_commands import CommandHeader, OBJECT_ROLES, POINT_ROLES, TOOLS

        signatures = []
        for name, tool in TOOLS.items():
            fields = ", ".join(
                key + ("" if field.is_required() else "?")
                for key, field in tool.schema.model_fields.items() if key not in CommandHeader.model_fields
            )
            roles = "; ".join((*POINT_ROLES.get(name, ()), *OBJECT_ROLES.get(name, ())))
            signatures.append(f"{name}({fields}) {tool.label}" + (f" [{roles}]" if roles else ""))
        parts.append(
            "Với yêu cầu chỉ dựng hình hoặc đo hình đang có, ưu tiên trả JSON "
            '{"geometry_commands":[{"tool":"create_midpoint","points":["ID_A","ID_B"],"label":"M"}]}. '
            "Với đỉnh sinh bởi một đa giác đã dựng trong plan, dùng @key.vertex3 cho đỉnh thứ ba "
            "hoặc @key.vertex4 cho đỉnh thứ tư, ví dụ @square.vertex3 cho C. "
            "Vẽ hình vuông có ràng buộc bằng create_square. Tứ giác tự do dùng bốn create_point và create_polygon. "
            "Lập phương chỉ biết cạnh dùng create_cube với một ID neo, length và normal. "
            "Hai đường chéo không gian thông dụng nối đỉnh 1 với 7, và 2 với 8 bằng create_segment. "
            "Hai đường thẳng cắt nhau dùng hai create_line và create_line_intersection. "
            "Vẽ đoạn có độ dài bắt buộc bằng create_point với fixed=true cho điểm neo và create_segment_with_length. "
            "Dùng ID Canvas của điểm và đối tượng. Dùng key để đặt khóa kết quả, tham chiếu bằng @key "
            "từ lệnh đứng sau. Mỗi phần tử trong points phải là chuỗi ID hoặc @key. "
            'Với điểm mới A có tọa độ (1, 2), đặt {"tool":"create_point","key":"a","label":"A","coordinates":[1,2]} '
            'trước lệnh dùng điểm, rồi tham chiếu bằng "@a". Đặt tọa độ của điểm tự do trong coordinates '
            "và dùng phép dựng để tính điểm phụ thuộc. "
            "Đường cao của tam giác hiển thị là đoạn từ đỉnh đến chân hình chiếu và có dấu góc vuông tại chân. "
            "Chỉ vẽ đường thẳng kéo dài khi người dùng yêu cầu đường thẳng chứa đường cao. "
            "Tiếp tuyến tại một điểm trên đường tròn dùng create_tangent. Truyền một ID điểm vào points "
            "và một ID đường tròn vào objects. Dùng create_point_on_circle để dựng điểm tiếp xúc. "
            "Góc nhập theo độ. Thêm dimension 2d hoặc 3d khi cần. "
            "Khi dữ kiện thiết yếu còn thiếu, dùng clarify. Khi cần giải bài, dùng tasks hiện có. "
            "Các chữ ký Geometry Command gồm\n" + "\n".join(signatures)
        )
    directory = Path(__file__).with_name("skills")
    for skill in selected:
        parts.append((directory / f"{skill}.md").read_text(encoding="utf-8").strip())
    return "\n\n".join(parts)
