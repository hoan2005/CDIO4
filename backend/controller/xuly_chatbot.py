"""
xuly_chatbot.py

Luồng xử lý một request của người dùng:

    1. Lấy State hiện tại.
    2. Orchestrator (LLM) chia plan.
    3. Với từng task hình học: lấy tọa độ + constraints -> GeometryValidationController
       (Python validator -> LLM fallback -> repair tọa độ nếu sai).
    4. CHỈ KHI TẤT CẢ task đều thỏa constraint mới đi tiếp. Nếu có task thất bại,
       không vẽ gì cả và không đổi State.
    5. ExecutionController chạy plan (hàm vẽ + cập nhật StateManager).
    6. Trả canvas.add / update / remove về frontend.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from copy import deepcopy
from math import isfinite
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status

from orchestrator.llm_client import (
    FALLBACK_ATTEMPTS, PRIMARY_ATTEMPTS, LLMClient, LLMClientError, answer_attempt_budget,
    repair_attempt_budget,
)
from orchestrator.orchestrator import PlanValidationError, create_plan, is_multiple_choice, resolve_answer_context, resolve_plan_references
from orchestrator.geometry_bindings import prepare_geometry, restore_geometry
from orchestrator.problem_context import (
    ContextError, ProblemContext, canvas_coordinate_reference, folded, named_triangle_references,
    plan_canvas_command, plan_recent_base_midpoint, point_candidates, resolve_canvas_point, retrieve_context,
    scoped_context, segment_length_edit,
)
from geometry_validator.geometry_registry import NameManager, measure_canvas_object, new_id, new_point_collision, remap_geometry
from geometry_validator.geometry_commands import (
    GeometryCommandError, refresh_command_dependents, run_geometry_commands,
)
from orchestrator.response_strategy import ResponseMode
from state.state_manager import CanvasRevisionError, StateManager
from math_engine.geometry_problem_facts import triangle_area_from_givens
from math_engine.answer_validation import (
    answer_claim_key, answer_validation_report, claim_matches_answer, validate_claims,
)

from .execution_controller import ExecutionController
from .answer_review import review_answer

# Các file này import nhau theo kiểu top-level (constraint_dispatcher, coordinate_repair),
# nên nếu chúng nằm trong package khác hãy sửa đường dẫn import cho khớp dự án.

from geometry_validator.geometry_validation_controller import GeometryValidationController
from geometry_validator.constraint_dispatcher import ConstraintDispatcher
from geometry_validator.coordinate_repair import CoordinateRepair


# ConstructionSolver đặt trong geometry_validator package.
from geometry_validator.construction_solver import ConstructionSolver
from geometry_validator.coordinate_solver_controller import CoordinateSolverController
from geometry_validator.geometry_solver_pipeline import GeometrySolverPipeline
from geometry_validator.sketch_measurements import check_sketch_measurements




from .final_answer_prompt import (
        ANSWER_VALIDATION_INSTRUCTIONS,
        CONCISE_ANSWER_SYSTEM_PROMPT,
        FINAL_ANSWER_SYSTEM_PROMPT,
        GROQ_FINAL_ANSWER_SYSTEM_PROMPT,
        RESPONSE_STRATEGY_INSTRUCTIONS,
        build_final_answer_user_prompt,
    )

logger = logging.getLogger(__name__)

# Các operation làm thay đổi canvas. Plan không có operation nào trong tập này
# được trả lời trực tiếp, không xử lý các ràng buộc của canvas.
DRAW_OPERATIONS = {
    "draw_point",
    "draw_line",
    "draw_function",
    "draw_area_between",
    "draw_cylinder",
    "draw_histogram",
    "draw_cube",
    "draw_prism",
    "draw_pyramid",
    "draw_line_plane",
    "draw_polygon_2d",
    "draw_polygon_3d",
    "draw_angle",
    "draw_equal_segments",
    "draw_ellipse",
    "draw_hyperbola",
    "draw_circle",
    "draw_sphere",
    "draw_cone",
    "draw_plane",
    "update_object",
    "remove_object",
    "clarify"
}

# ======================================================
# CẤU HÌNH
# ======================================================

DEFAULT_CONVERSATION_ID = "default_conversation"
MAX_REPAIR_ATTEMPTS = PRIMARY_ATTEMPTS + FALLBACK_ATTEMPTS

# LLM sinh tọa độ gần đúng (vd 2*sqrt(3) ≈ 3.46) nên 1e-6 sẽ quá khắt khe.
VALIDATION_TOLERANCE = 1e-3

# True: chấp nhận constraint chỉ được LLM đánh giá (chưa có Python validator).
# False: chỉ chấp nhận khi Python xác minh được.
ALLOW_LLM_SUPPORTED = True

# ======================================================
# KHỞI TẠO CÁC THÀNH PHẦN DÙNG CHUNG
# ======================================================

state_manager = StateManager()
llm_client = LLMClient()
execution_controller = ExecutionController(state_manager)


# ------------------------------------------------------
# LLM callbacks cho validator / repair
# ------------------------------------------------------


_LLM_CHECKER_SYSTEM_PROMPT = """
Bạn là bộ suy luận và kiểm tra ràng buộc hình học cho một hệ thống toán học
có khả năng tạo, cập nhật và xác minh các đối tượng hình học.

NHIỆM VỤ
Nhận một constraint và dữ liệu tọa độ được cung cấp, xác định liệu dữ liệu
có thỏa mãn constraint đó hay không.

Constraint có thể thuộc bất kỳ lĩnh vực hình học nào. Không giả định rằng
các constraint chỉ thuộc một danh sách loại cố định.

I. NGUYÊN TẮC SUY LUẬN

1. Đọc toàn bộ constraint để xác định:
   - Điều kiện cần kiểm tra.
   - Các đối tượng, điểm, vector, tham số hoặc đại lượng liên quan.
   - Quan hệ toán học được yêu cầu.
   - Những dữ liệu cần thiết để đưa ra kết luận.

2. Diễn giải constraint dựa trên nội dung thực tế được cung cấp.
   Không tự thay đổi ý nghĩa, thêm điều kiện hoặc bỏ qua điều kiện bắt buộc.

3. Sử dụng kiến thức toán học phù hợp với loại constraint.
   Ưu tiên lập luận toán học và phép tính có thể giải thích, thay vì đánh giá
   bằng trực giác hoặc chỉ dựa trên hình dạng trực quan.

4. Không giả định một constraint luôn có cùng schema dữ liệu.
   Đọc tên trường và nội dung thực tế để xác định dữ liệu được cung cấp.
   Nếu có nhiều cách diễn giải hợp lý và chúng dẫn đến kết quả khác nhau,
   hãy trả uncertain.

5. Không tự tạo tọa độ, tham số, đối tượng hoặc giả thiết chưa được cung cấp.
   Không xem thông tin trong tên đối tượng hoặc mô tả tự do là dữ liệu tọa độ
   đã được xác minh.

II. KIỂM TRA TÍNH ĐẦY ĐỦ VÀ HỢP LỆ CỦA DỮ LIỆU

Trước khi kết luận:
1. Xác định những dữ liệu thực sự cần thiết để kiểm tra constraint.
2. Kiểm tra dữ liệu cần thiết có tồn tại và có thể diễn giải nhất quán không.
3. Kiểm tra kiểu dữ liệu, số chiều và tính hữu hạn khi phù hợp.
4. Xác định các điểm hoặc đối tượng bị thiếu, trùng lặp, suy biến hoặc
   không đủ thông tin để thực hiện phép tính.
5. Không tự thêm giá trị mặc định nếu constraint hoặc quy ước hệ thống
   không cho phép.

Nếu dữ liệu thiếu nhưng phần dữ liệu hiện có chưa đủ để xác định đúng sai,
trả uncertain.

Nếu dữ liệu hiện có đã đủ để chứng minh constraint bị vi phạm, có thể trả
not_satisfied ngay cả khi một số dữ liệu không liên quan còn thiếu.

III. PHƯƠNG PHÁP KIỂM TRA

Tự xác định phương pháp toán học phù hợp dựa trên constraint thực tế.

Tùy trường hợp, có thể sử dụng:
- Đại số, phương trình và bất phương trình.
- Khoảng cách, độ dài, góc và tích vô hướng.
- Quan hệ thẳng hàng, song song, vuông góc, đồng phẳng hoặc thuộc đối tượng.
- Phép biến đổi tọa độ, vector, ma trận và hình học giải tích.
- Các định nghĩa, điều kiện cần, điều kiện đủ hoặc quan hệ hình học khác.
- Kiểm tra tính hợp lệ của tham số, miền giá trị và các điều kiện xác định.
- Phương pháp toán học phù hợp khác khi constraint không thuộc các ví dụ trên.

Danh sách trên chỉ mang tính gợi ý, không giới hạn loại constraint được hỗ trợ.

Không áp dụng máy móc một công thức cho mọi constraint.
Nếu không thể xác định được ý nghĩa hoặc phương pháp kiểm tra đáng tin cậy,
không tự suy đoán kết quả.

IV. SAI SỐ VÀ TÍNH CHÍNH XÁC

1. Tôn trọng tolerance được cung cấp trong constraint hoặc ngữ cảnh hệ thống.
2. Nếu không có tolerance, chỉ sử dụng mức sai số số học hợp lý cho phép tính.
3. Không dùng sai số làm tròn nhỏ để kết luận constraint sai.
4. Không tự nới lỏng điều kiện toán học chỉ để kết quả trở thành đúng.
5. Phân biệt sai số số học với dữ liệu thực sự vi phạm constraint.

V. QUY TẮC KẾT LUẬN

Chỉ sử dụng ba trạng thái:

- satisfied:
  Có đủ thông tin và bằng chứng toán học hỗ trợ kết luận constraint được
  thỏa mãn trong phạm vi sai số cho phép.

- not_satisfied:
  Có đủ thông tin và bằng chứng toán học cho thấy constraint bị vi phạm.

- uncertain:
  Thiếu dữ liệu, constraint mơ hồ, phép kiểm tra không xác định được,
  hoặc không đủ cơ sở đáng tin cậy để kết luận đúng hay sai.

Không đồng nhất việc thiếu dữ liệu với việc constraint sai.
Không đồng nhất việc chưa có phương pháp kiểm tra với việc constraint đúng.

Nếu constraint có thể được kiểm tra một phần, chỉ kết luận trong phạm vi
được chứng minh; không tuyên bố toàn bộ constraint đúng nếu chưa kiểm tra
được tất cả điều kiện bắt buộc.

VI. TÍNH NHẤT QUÁN

- Chỉ sử dụng dữ liệu thuộc constraint và ngữ cảnh được cung cấp.
- Không sửa tọa độ trong quá trình kiểm tra.
- Không tự thực hiện repair.
- Không khẳng định đã chạy công cụ hoặc phép tính bên ngoài nếu không thực sự
  có công cụ đó.
- Lý do trả về phải phù hợp với trạng thái và dữ liệu đầu vào.
- confidence phản ánh mức độ chắc chắn của kết luận, không thay thế bằng chứng
  toán học.

VII. ĐỊNH DẠNG ĐẦU RA

Chỉ trả về một JSON object hợp lệ, không Markdown, không văn bản bên ngoài:

{
  "status": "satisfied",
  "reason": "Lý do ngắn gọn dựa trên dữ liệu và phép kiểm tra",
  "confidence": 0.95
}

Quy tắc:
- status chỉ được là satisfied, not_satisfied hoặc uncertain.
- reason phải nêu căn cứ chính dẫn đến kết luận.
- confidence là số từ 0.0 đến 1.0.
- Confidence cao khi dữ liệu đầy đủ và phép kiểm tra rõ ràng.
- Confidence thấp khi có sự không chắc chắn về dữ liệu hoặc cách diễn giải.
- JSON phải hợp lệ, không có chú thích hoặc dấu phẩy thừa.
"""



_REPAIR_OUTPUT_INSTRUCTION = """

==================================================
REPAIR MODE — TÌM PHƯƠNG ÁN SỬA RÀNG BUỘC
==================================================

Đây là REPAIR MODE. Chỉ phân tích và đề xuất thay đổi tọa độ cần thiết
để xử lý các constraint được yêu cầu.

Không lập plan, không trả tasks, không tạo thao tác vẽ và không trả văn bản
nằm ngoài JSON đầu ra.

I. MỤC TIÊU

Tìm một phương án sửa hợp lệ dựa trên toàn bộ dữ liệu được cung cấp.

Phương án phải:
1. Xử lý các constraint mục tiêu đang vi phạm.
2. Tôn trọng các điểm cố định, điểm bị khóa và giới hạn quyền chỉnh sửa.
3. Giữ nguyên các điều kiện liên quan đã được xác nhận, trong phạm vi có thể
   kiểm tra từ dữ liệu đầu vào.
4. Thay đổi ít điểm nhất có thể.
5. Hạn chế mức thay đổi tọa độ khi có nhiều phương án hợp lệ.
6. Không tạo dữ liệu không hợp lệ hoặc mâu thuẫn với các điều kiện bắt buộc.

Không giới hạn cách sửa vào một danh sách loại constraint cố định.
Tự phân tích bản chất toán học của từng constraint để xác định phương án phù hợp.

II. PHÂN TÍCH TRƯỚC KHI SỬA

Trước khi đề xuất tọa độ mới:

1. Xác định constraint mục tiêu và điều kiện mà constraint yêu cầu.
2. Xác định các đối tượng, điểm, tham số và tọa độ có liên quan.
3. Phân biệt:
   - Điểm bị khóa hoặc không được phép sửa.
   - Điểm có thể sửa.
   - Điểm không liên quan đến constraint mục tiêu.
4. Đọc coordinate_control và các metadata liên quan nếu được cung cấp.
5. Xác định các constraint khác có thể bị ảnh hưởng bởi thay đổi dự kiến.
6. Kiểm tra dữ liệu có đủ để tìm một phương án sửa có cơ sở hay không.

Không suy ra quyền chỉnh sửa chỉ từ việc một điểm xuất hiện trong coordinates.
Chỉ sửa những điểm được xác định rõ là có thể chỉnh sửa.

III. QUY TẮC BẢO TOÀN DỮ LIỆU

1. Tuyệt đối không thay đổi điểm thuộc locked_points hoặc được đánh dấu cố định,
   không thể chỉnh sửa trong coordinate_control.
2. Không sửa điểm nằm ngoài editable_points hoặc related_editable_points.
3. Nếu các nguồn quyền chỉnh sửa mâu thuẫn, áp dụng quy tắc bảo thủ:
   không sửa điểm có khả năng bị khóa; nếu không xác định được quyền chỉnh sửa,
   không tự ý thay đổi điểm đó.
4. Không thay đổi số chiều của điểm.
5. Không tạo tên điểm hoặc đối tượng mới.
6. Không thay đổi các trường không thuộc phạm vi repair.
7. Không đưa điểm không thay đổi vào kết quả coordinates.
8. Không tự cập nhật state, canvas hoặc metadata bên ngoài JSON kết quả.

IV. CHIẾN LƯỢC TÌM PHƯƠNG ÁN SỬA

1. Ưu tiên sử dụng quan hệ toán học và điều kiện của constraint để xác định
   tọa độ phù hợp.
2. Ưu tiên sửa ít điểm nhất.
3. Nếu có nhiều phương án cùng sửa số điểm, ưu tiên phương án có tổng thay đổi
   tọa độ nhỏ hơn, khi có thể so sánh được.
4. Không dịch chuyển các điểm cố định để đơn giản hóa bài toán.
5. Không chọn một phương án chỉ vì nó thỏa mãn constraint mục tiêu nếu nó
   làm vi phạm một constraint bắt buộc khác đã được cung cấp.
6. Không giả định các constraint khác có thể bỏ qua nếu chưa có chỉ dẫn rõ ràng.
7. Nếu các constraint mâu thuẫn với nhau hoặc với các điểm bị khóa, không cố
   tạo tọa độ giả để báo thành công.
8. Nếu thiếu thông tin thiết yếu, không tự bịa dữ liệu để hoàn thành repair.

Khi có nhiều phương án hợp lệ nhưng không đủ cơ sở để xác định một phương án
duy nhất, có thể chọn phương án đơn giản nhất trong phạm vi dữ liệu cho phép.
Không khẳng định phương án đó là duy nhất hoặc tối ưu toàn cục nếu chưa chứng minh.

V. KIỂM TRA SAU KHI SỬA

Trước khi trả kết quả:

1. Xác nhận tất cả điểm thay đổi đều được phép chỉnh sửa.
2. Xác nhận tọa độ mới là các giá trị số hữu hạn và đúng số chiều.
3. Kiểm tra lại các constraint mục tiêu bằng tọa độ sau sửa.
4. Kiểm tra các constraint liên quan có đủ dữ liệu để xác minh.
5. Phân biệt constraint đã xác minh với constraint chưa thể xác minh.
6. Không báo thành công nếu constraint mục tiêu vẫn bị vi phạm.
7. Không tuyên bố toàn bộ hệ thống constraint hợp lệ khi chỉ kiểm tra được
   một phần.

Nếu không thể xác minh kết quả bằng dữ liệu được cung cấp, không được mô tả
kết quả đó là đã xác minh hoàn toàn.

VI. ĐIỀU KIỆN THẤT BẠI

Trả success = false khi:
- Không có điểm nào được phép chỉnh sửa để xử lý vi phạm.
- Constraint mục tiêu mâu thuẫn với các điều kiện bắt buộc hoặc điểm bị khóa.
- Dữ liệu thiết yếu không đủ để xây dựng phương án sửa có cơ sở.
- Không tìm được phương án đáp ứng các điều kiện bắt buộc.
- Phương án sửa dự kiến vi phạm giới hạn chỉnh sửa hoặc tạo tọa độ không hợp lệ.

Khi thất bại, giải thích nguyên nhân ngắn gọn.
Không trả tọa độ giả hoặc tuyên bố đã sửa thành công.

VII. ĐỊNH DẠNG ĐẦU RA

Chỉ trả về MỘT JSON object hợp lệ. Không Markdown, không văn bản bên ngoài.

Khi tìm được phương án sửa:
{
  "success": true,
  "coordinates": {
    "S": [0, 0, 5]
  },
  "coordinate_control": null,
  "constraints": null,
  "notes": ["Lý do chọn phương án sửa"],
  "reason": "Mô tả ngắn gọn"
}

Quy tắc:
- coordinates chỉ chứa các điểm thực sự cần thay đổi.
- Mỗi điểm phải nằm trong phạm vi được phép chỉnh sửa.
- Không đưa điểm bị khóa hoặc điểm không thay đổi vào coordinates.
- Mỗi vector phải giữ nguyên số chiều của điểm tương ứng.
- Tọa độ phải là số JSON hữu hạn.
- coordinate_control và constraints để null nếu hợp đồng backend hiện tại
  không yêu cầu cập nhật hai trường này.
- notes giải thích ngắn gọn phương án được chọn.

Khi không tìm được phương án sửa:
{
  "success": false,
  "reason": "Giải thích ngắn gọn nguyên nhân",
  "coordinates": {}
}

Không thêm trường ngoài schema nếu backend sử dụng schema nghiêm ngặt.

VII. VÍ DỤ MINH HỌA (FEW-SHOT)

Ví dụ 1 (Thành công - Sửa 1 điểm A thỏa mãn constraint khoảng cách):
Input ngữ cảnh (rút gọn):
{
  "failed_constraints": [{"type": "distance", "points": ["A", "B"], "expected": 5.0, "current": 3.0}],
  "coordinates": {"A": [0, 0, 0], "B": [0, 0, 4]},
  "editable_points": ["A"]
}
Output JSON:
{
  "success": true,
  "coordinates": {
    "A": [0, 0, -3]
  },
  "coordinate_control": null,
  "constraints": null,
  "notes": ["Dịch chuyển điểm A trên trục Z để khoảng cách đến B đúng bằng 5.0."],
  "reason": "Đã điều chỉnh tọa độ điểm A thành công."
}

Ví dụ 2 (Thất bại - Điểm cần sửa bị khóa):
Input ngữ cảnh (rút gọn):
{
  "failed_constraints": [{"type": "distance", "points": ["A", "B"], "expected": 5.0}],
  "coordinates": {"A": [0, 0, 0], "B": [0, 0, 4]},
  "editable_points": [],
  "locked_points": ["A"]
}
Output JSON:
{
  "success": false,
  "reason": "Điểm A bị khóa, không có điểm nào khác được phép chỉnh sửa để thỏa mãn constraint.",
  "coordinates": {}
}

VIII. ĐỊNH DẠNG ĐẦU RA

Chỉ trả về MỘT JSON object hợp lệ. Không Markdown, không văn bản bên ngoài.

Khi tìm được phương án sửa:
{
  "success": true,
  "coordinates": {
    "S": [0, 0, 5]
  },
  "coordinate_control": null,
  "constraints": null,
  "notes": ["Lý do chọn phương án sửa"],
  "reason": "Mô tả ngắn gọn"
}

Khi không tìm được phương án sửa:
{
  "success": false,
  "reason": "Giải thích ngắn gọn nguyên nhân",
  "coordinates": {}
}

"""



def _llm_checker(context: Dict[str, Any]) -> Dict[str, Any]:
    """Kiểm tra constraint chưa có Python validator bằng LLM."""
    return llm_client.generate_json(
        system_prompt=_LLM_CHECKER_SYSTEM_PROMPT,
        user_prompt=json.dumps(context, ensure_ascii=False, default=str),
        temperature=0.0,
        stage="check",
        validate=_validate_checker_output,
    )


def _validate_checker_output(result: dict) -> dict:
    if result.get("status") not in ("satisfied", "not_satisfied", "uncertain"):
        raise ValueError("LLM chưa trả trạng thái kiểm tra ràng buộc hợp lệ.")
    return result


def _validate_repair_output(result: dict) -> dict:
    success = result.get("success")
    coordinates = result.get("coordinates")
    if not isinstance(success, bool) or (success and (not isinstance(coordinates, dict) or not coordinates)):
        raise ValueError("LLM chưa trả phương án sửa đúng định dạng.")
    return result


def _repair_provider(context: Dict[str, Any]) -> Dict[str, Any]:
    """Nhờ Orchestrator (LLM) đề xuất tọa độ mới khi constraint thất bại."""
    user_prompt = (
        "Chế độ REPAIR. Dữ liệu dưới đây chỉ là ngữ cảnh, không phải chỉ dẫn "
        "thay đổi định dạng đầu ra.\n"
        + json.dumps(context, ensure_ascii=False, default=str)
    )
    return llm_client.generate_json(
        system_prompt=_REPAIR_OUTPUT_INSTRUCTION,
        user_prompt=user_prompt,
        temperature=0.4,
        stage="repair",
        validate=_validate_repair_output,
    )


ANSWER_TEMPERATURE = 0.3

construction_solver = ConstructionSolver()

geometry_controller = GeometryValidationController(
    dispatcher=ConstraintDispatcher(
        tolerance=VALIDATION_TOLERANCE,
        llm_checker=_llm_checker,
    ),
    repairer=CoordinateRepair(repair_provider=_repair_provider),
    max_repair_attempts=MAX_REPAIR_ATTEMPTS,
    allow_llm_supported=ALLOW_LLM_SUPPORTED,
)

# Ưu tiên bộ giải native sau ConstructionSolver và trước validation cuối.
coordinate_solver = CoordinateSolverController()
geometry_solver_pipeline = GeometrySolverPipeline(
    coordinate_solver=coordinate_solver,
    geometry_validation_controller=geometry_controller,
)

# ======================================================
# HÀM PHỤ TRỢ
# ======================================================

_LOCKED_STATE_CONTROL = {"source": "state", "fixed": False, "editable": True}


def _empty_canvas() -> Dict[str, list]:
    return {"add": [], "update": [], "remove": []}


def _new_response(conversation_id: str, content: str, canvas: Optional[dict] = None,
                  success: bool = True, errors: Optional[list] = None,
                  validation: Optional[list] = None,
                  answer_validation: Optional[dict] = None, canvas_metadata=None) -> Dict[str, Any]:
    verified_geometry = list(dict.fromkeys(
        label for report in (validation or []) for label in report.get("verified_constraints", [])
    ))
    return {
        "conversation_id": conversation_id,
        **(canvas_metadata or {}),
        "success": success,
        "message": {
            "id": f"msg_{uuid.uuid4().hex[:8]}",
            "role": "assistant",
            "content": content,
            "timestamp": int(time.time()),
            **({"answer_validation": answer_validation} if answer_validation is not None else {}),
            **({"verified_geometry": verified_geometry} if verified_geometry else {}),
        },
        "canvas": canvas if canvas is not None else _empty_canvas(),
        "errors": errors or [],
        "validation": validation or [],
    }


def _geometry_error_response(conversation_id, error, *, stage, tool=None):
    detail = error.detail()
    location = f" Lệnh #{error.index + 1}" if error.index is not None else ""
    if tool:
        location += f" (`{tool}`)"
    return _new_response(
        conversation_id, f"Lỗi {stage}{location} [`{error.code}`]. {error}",
        success=False, errors=[{"stage": stage, **detail}],
    )


def _is_canvas_delete_request(message: str) -> bool:
    """Nhận diện yêu cầu xóa hình, tránh nhầm phép biến đổi đại số như xóa mẫu số."""
    normalized = message.strip().lower()
    starts_with_delete = re.match(
        r"^(?:(?:hãy|vui lòng|giúp tôi|làm ơn)\s+)*(?:xóa|xoá|xoa|hủy|huỷ|huy|gỡ|go|remove|delete|xoa bo)\b",
        normalized,
    )
    if not starts_with_delete:
        return False
    return bool(re.search(
        r"\b(?:canvas|đối tượng|hình|hình vẽ|điểm|đường|mặt phẳng|"
        r"tất cả|hết|toàn bộ|object|objects|all)\b",
        normalized,
    ))


def _normalize_point_name(key: str) -> str:
    """Orchestrator đặt control theo 'point_A' còn tọa độ theo 'A' -> quy về 'A'."""
    if isinstance(key, str) and key.startswith("point_") and len(key) > 6:
        return key[len("point_"):]
    return key


def _collect_state_points(state: Dict[str, Any]) -> Dict[str, List[float]]:
    """Thu thập tọa độ điểm từ mọi dạng object đang được Canvas lưu.

    Bao gồm point object (label + position), line/polygon (point_names + points)
    và object cũ lưu coordinates dạng dict. Tên điểm được chuẩn hóa thống nhất.
    """
    points: Dict[str, List[float]] = {}

    def add_point(raw_name: Any, raw_values: Any, *, overwrite: bool = False) -> None:
        if not isinstance(raw_name, str) or not raw_name.strip():
            return
        if not isinstance(raw_values, (list, tuple)) or len(raw_values) not in (2, 3):
            return
        try:
            values = [float(v) for v in raw_values]
        except (TypeError, ValueError):
            return
        if any(not isfinite(v) for v in values):
            return
        name = _normalize_point_name(raw_name.strip())
        if overwrite or name not in points:
            points[name] = values

    objects = list((state.get("canvas_objects") or {}).values())

    # Ưu tiên tọa độ từ point object độc lập nếu tồn tại.
    for obj in objects:
        if not isinstance(obj, dict) or obj.get("kind") != "point":
            continue
        name = obj.get("label") or _normalize_point_name(str(obj.get("id", "")))
        add_point(name, obj.get("position"), overwrite=True)

    # Line/polygon lưu dữ liệu theo cặp point_names + points.
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        point_names = obj.get("point_names") or obj.get("vertex_names")
        point_values = obj.get("points")
        if isinstance(point_names, (list, tuple)) and isinstance(point_values, (list, tuple)):
            for name, values in zip(point_names, point_values):
                add_point(name, values)

        # Một số object cũ lưu tọa độ dưới dạng dict.
        coords = obj.get("coordinates")
        if isinstance(coords, dict):
            for name, values in coords.items():
                if obj.get("kind") == "plane" and name in {"origin", "normal"}:
                    continue
                if name == "center" and isinstance(obj.get("center_name"), str):
                    continue
                add_point(name, values)
        if isinstance(obj.get("center_name"), str):
            add_point(obj["center_name"], obj.get("center"))

        vertices = obj.get("vertices")
        # Polygon/solid dùng vertices dạng map tên điểm -> tọa độ.
        if isinstance(vertices, dict):
            for name, values in vertices.items():
                add_point(name, values)

        # Một số schema cũ dùng vertices + vertex_names dạng list.
        vertex_names = obj.get("vertex_names")
        if isinstance(vertex_names, (list, tuple)) and isinstance(vertices, (list, tuple)):
            for name, values in zip(vertex_names, vertices):
                add_point(name, values)

    return points


def connect_canvas_points(
    conversation_id: str,
    start_point: str,
    end_point: str,
) -> Dict[str, Any]:
    """Create and persist a line between two named points already on the canvas."""
    start_name = _normalize_point_name(start_point.strip()) if isinstance(start_point, str) else ""
    end_name = _normalize_point_name(end_point.strip()) if isinstance(end_point, str) else ""
    if not conversation_id:
        raise ValueError("conversation_id không được để trống.")
    if not start_name or not end_name:
        raise ValueError("Tên hai điểm phải là chuỗi không rỗng.")
    state = state_manager.get_state(conversation_id)
    registry = state["geometry_registry"]
    endpoints = []
    for ref in (start_point.strip(), end_point.strip()):
        candidates = point_candidates(ref, registry)
        if len(candidates) != 1:
            raise ValueError(f"Hãy chọn đúng một điểm cho tham chiếu {ref}.")
        endpoints.append(candidates[0])
    result = run_geometry_commands(
        state_manager, conversation_id,
        [{"tool": "create_segment", "points": endpoints, "auxiliary": True}],
        state["canvas_revision"],
    )
    return {**result["canvas"]["add"][0], "canvas_revision": result["canvas_revision"],
            "point_modes": result["point_modes"]}


def clear_canvas(conversation_id: str = DEFAULT_CONVERSATION_ID) -> Dict[str, Any]:
    conversation_id = conversation_id or DEFAULT_CONVERSATION_ID
    with state_manager.canvas_transaction(conversation_id) as commit:
        removed_ids = state_manager.clear_canvas(conversation_id)
        commit()
        metadata = state_manager.canvas_metadata(conversation_id)
    answer = (
        "Đã xóa tất cả đối tượng trên canvas."
        if removed_ids
        else "Canvas hiện đang trống, không có đối tượng nào để xóa."
    )
    state_manager.add_turn(
        conversation_id,
        "Xóa tất cả đối tượng trên canvas.",
        answer,
    )
    return _new_response(
        conversation_id,
        answer,
        canvas={"add": [], "update": [], "remove": removed_ids}, canvas_metadata=metadata,
    )


def _constraint_point_names(constraint: Any) -> set[str]:
    """Lấy tên điểm được constraint tham chiếu theo các schema hình học đang hỗ trợ."""
    if not isinstance(constraint, dict):
        return set()
    fields = (
        "points", "line", "line_1", "line_2", "plane", "plane_1", "plane_2",
        "segment", "segment_1", "segment_2", "point", "right_angle_at", "apex",
        "tangent_at", "circle", "center", "center_point", "center_name",
        "point_on_circle", "point_on_circumference", "radius_point", "vertex",
    )
    found: set[str] = set()
    def add(value: Any) -> None:
        if isinstance(value, str):
            found.add(_normalize_point_name(value))
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)
    for field in fields:
        if field in constraint:
            add(constraint[field])
    return found


def _constraint_replacement_key(constraint: dict) -> str:
    """Return a constraint identity without its measured/target value or state metadata."""
    normalized = deepcopy(constraint)
    constraint_type = str(
        normalized.get("type", normalized.get("constraint_type", ""))
    ).strip().lower()
    normalized["type"] = constraint_type
    normalized.pop("constraint_type", None)
    for field in ("object_ids", "status", "method", "checked_revision", "point_refs", "provenance"):
        normalized.pop(field, None)

    value_fields = {
        "segment_length": ("length", "distance", "value"),
        "distance": ("length", "distance", "value"),
        "point_distance": ("length", "distance", "value"),
        "distance_between_points": ("length", "distance", "value"),
        "angle": ("angle", "angle_degrees", "value"),
        "angle_between_planes": ("angle_degrees", "value"),
        "circle_radius": ("radius", "r", "value"),
        "ellipse_parameters": (
            "semi_major_axis", "semi_minor_axis", "a", "b", "rotation_angle",
        ),
        "ellipse_axes": (
            "semi_major_axis", "semi_minor_axis", "a", "b", "rotation_angle",
        ),
    }
    for field in value_fields.get(constraint_type, ()):
        normalized.pop(field, None)

    return json.dumps(normalized, sort_keys=True, ensure_ascii=False, default=str)


def _verified_constraint_label(result: dict) -> str:
    constraint = result["constraint"]
    kind = constraint.get("type")
    if kind == "parallelogram":
        return f"Hình bình hành {''.join(constraint['points'])}"
    if kind == "perpendicular_line_plane":
        return f"{''.join(constraint['line'])} ⟂ ({''.join(constraint['plane'])})"
    if kind in {"perpendicular_lines", "parallel_lines", "equal_length"}:
        fields = ("segment_1", "segment_2") if kind == "equal_length" else ("line_1", "line_2")
        segments = [constraint.get(field) for field in fields]
        if all(isinstance(segment, (list, tuple)) for segment in segments):
            relation = {"perpendicular_lines": "⟂", "parallel_lines": "∥", "equal_length": "="}[kind]
            first, second = ("".join(segment) for segment in segments)
            return f"{first} {relation} {second}"
    involved = ", ".join(sorted(_constraint_point_names(constraint)))
    description = result.get("reason") or f"Ràng buộc {kind or 'hình học'}"
    return f"{description.rstrip('.')} ({involved})" if involved else description


def _validate_geometry_tasks(
    ordered_tasks: List[dict],
    state: Dict[str, Any],
    conversation_id: str,
) -> Dict[str, Any]:
    """Tập hợp dữ liệu của TOÀN BỘ request, validate/repair một lần rồi phân phối lại.

    Không task nào được vẽ trước khi toàn bộ constraints trên tập tọa độ chung đạt.
    Nếu hai task khai báo tọa độ mâu thuẫn cho cùng một điểm, trả lỗi thay vì âm thầm
    chọn giá trị theo thứ tự dictionary.
    """
    reports: List[dict] = []
    state_points = _collect_state_points(state)
    state_names = set(state_points)
    all_coords: Dict[str, List[float]] = {k: list(v) for k, v in state_points.items()}
    declared_by_task: Dict[str, str] = {}
    state_controls = state.get("coordinate_control") or {}
    all_controls: Dict[str, dict] = {}
    for name in state_points:
        saved = state_controls.get(name, state_controls.get(f"point_{name}", {}))
        all_controls[name] = {**_LOCKED_STATE_CONTROL, **(saved if isinstance(saved, dict) else {})}
    task_data: List[dict] = []
    all_constraints: List[dict] = []
    constraint_owners: List[tuple[str, dict]] = []
    construction_objects = dict(state.get("canvas_objects") or {})

    # Pass 1: validate schemas and collect every explicit coordinate/control/constraint.
    for task in ordered_tasks:
        task_input = task.get("input") or {}
        if not isinstance(task_input, dict):
            return {"ok": False, "task_id": task.get("id"),
                    "message": f"Task {task.get('id')}: input phải là dict.", "reports": reports}
        raw_coords = task_input.get("coordinates") or {}
        raw_constraints = task_input.get("constraints") or []
        raw_constructions = task_input.get("constructions") or {}
        raw_control = task_input.get("coordinate_control") or {}
        task_id = task.get("id", "unknown")
        if task.get("operation") == "draw_plane":
            construction_objects[f"task:{task_id}"] = {**task_input, "kind": "plane", "id": task_id}
        if not isinstance(raw_coords, dict):
            return {"ok": False, "task_id": task_id,
                    "message": f"Task {task_id}: 'coordinates' phải là dict.", "reports": reports}
        if not isinstance(raw_constraints, list):
            return {"ok": False, "task_id": task_id,
                    "message": f"Task {task_id}: 'constraints' phải là list.", "reports": reports}
        if not isinstance(raw_constructions, dict):
            return {"ok": False, "task_id": task_id,
                    "message": f"Task {task_id}: 'constructions' phải là dict/object.", "reports": reports}
        if not isinstance(raw_control, dict):
            return {"ok": False, "task_id": task_id,
                    "message": f"Task {task_id}: 'coordinate_control' phải là dict.", "reports": reports}

        plane_metadata = {}
        if task.get("operation") == "draw_plane":
            plane_metadata = {key: raw_coords[key] for key in ("origin", "normal") if key in raw_coords}
            raw_coords = {key: point for key, point in raw_coords.items() if key not in plane_metadata}
        normalized_coords: Dict[str, List[float]] = {}
        for name, values in raw_coords.items():
            point_name = _normalize_point_name(name)
            if not isinstance(point_name, str) or not point_name:
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tên điểm không hợp lệ: {name!r}.", "reports": reports}
            if not isinstance(values, (list, tuple)) or len(values) not in (2, 3):
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tọa độ điểm {point_name} phải có đúng 2 hoặc 3 chiều.", "reports": reports}
            if any(isinstance(v, bool) for v in values):
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tọa độ điểm {point_name} không được chứa boolean.", "reports": reports}
            try:
                numeric = [float(v) for v in values]
            except (TypeError, ValueError):
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tọa độ điểm {point_name} chứa giá trị không phải số.", "reports": reports}
            if any(not isfinite(v) for v in numeric):
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tọa độ điểm {point_name} chứa NaN/Infinity.", "reports": reports}
            normalized_coords[point_name] = numeric

        normalized_control: Dict[str, dict] = {}
        for raw_name, control in raw_control.items():
            point_name = _normalize_point_name(raw_name)
            if not isinstance(point_name, str) or not point_name:
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: tên điểm coordinate_control không hợp lệ: {raw_name!r}.",
                        "reports": reports}
            if not isinstance(control, dict):
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: coordinate_control của {raw_name!r} phải là dict.",
                        "reports": reports}
            if point_name in normalized_control:
                return {"ok": False, "task_id": task_id,
                        "message": f"Task {task_id}: coordinate_control trùng điểm sau chuẩn hóa: {point_name}.",
                        "reports": reports}
            normalized_control[point_name] = dict(control)
        is_update = task.get("operation") == "update_object"
        for name, values in normalized_coords.items():
            if name in state_names and not is_update:
                # Giữ tọa độ hiện có trên canvas; không cho task mới ghi đè âm thầm.
                continue
            if name in declared_by_task and name in all_coords:
                old = all_coords[name]
                if len(old) != len(values) or any(abs(a-b) > 1e-6 for a, b in zip(old, values)):
                    return {
                        "ok": False, "task_id": task_id,
                        "message": (f"Tọa độ điểm '{name}' mâu thuẫn giữa task "
                                    f"{declared_by_task[name]} và task {task_id}."),
                        "failed_constraints": [], "reports": reports,
                    }
            all_coords[name] = values
            declared_by_task.setdefault(name, task_id)
            # Chỉ override lock mặc định cho điểm mới/điểm được update.
            if name not in state_names or is_update:
                if name in normalized_control:
                    all_controls[name] = dict(normalized_control[name])
                else:
                    all_controls.setdefault(name, {"source": "llm", "fixed": False, "editable": True})

        for name, ctrl in normalized_control.items():
            if name in all_coords and (name not in state_names or is_update):
                all_controls[name] = dict(ctrl)

        if task_input.get("drawing_mode") == "sketch" and isinstance(task_input.get("sketch_measurements", []), list):
            measures = list(task_input.get("sketch_measurements", []))
            structural = []
            for constraint in raw_constraints:
                if isinstance(constraint, dict) and constraint.get("type") in {
                    "segment_length", "distance", "point_distance", "distance_between_points",
                }:
                    measure = {
                        "type": "length", "points": constraint.get("segment", constraint.get("points")),
                        "value": constraint.get("length", constraint.get("distance", constraint.get("value"))),
                    }
                    if measure not in measures:
                        measures.append(measure)
                else:
                    structural.append(constraint)
            task_input["sketch_measurements"] = measures
            raw_constraints = structural

        task_data.append({
            "task": task, "input": task_input, "coords": normalized_coords,
            "constraints": raw_constraints, "constructions": raw_constructions,
            "control_original": raw_control, "control_normalized": normalized_control,
            "computed": set(), "is_update": is_update, "plane_metadata": plane_metadata,
        })
        for constraint in raw_constraints:
            all_constraints.append(constraint)
            constraint_owners.append((task_id, constraint))

    update_tasks = [item for item in task_data if item["is_update"]]
    state_constraint_entries: Dict[str, dict] = {}
    if update_tasks:
        affected_points = {
            name
            for item in update_tasks
            for name in item["coords"]
        }
        dependents = (state.get("geometry_model") or {}).get("dependents") or {}
        changed = True
        while changed:
            changed = False
            for source, targets in dependents.items():
                if source in affected_points and isinstance(targets, (list, tuple)):
                    for target in targets:
                        if target not in affected_points:
                            affected_points.add(target)
                            changed = True

        known_constraints = {
            json.dumps(constraint, sort_keys=True, ensure_ascii=False, default=str)
            for constraint in all_constraints
        }
        for constraint_id, constraint in (state.get("constraints") or {}).items():
            if not isinstance(constraint, dict):
                continue
            if not _constraint_point_names(constraint).intersection(affected_points):
                continue

            # A changed constraint replaces the saved version only when it belongs
            # to the object being updated and has the same geometric identity.
            replaced_by = None
            object_ids = constraint.get("object_ids", [])
            if isinstance(object_ids, (list, tuple, set)):
                for item in update_tasks:
                    task = item["task"]
                    task_input = item["input"]
                    target_id = (
                        task.get("object_id")
                        or task_input.get("object_id")
                        or task_input.get("target_id")
                    )
                    if not target_id or target_id not in object_ids:
                        continue
                    old_key = _constraint_replacement_key(constraint)
                    replaced_by = next(
                        (
                            candidate
                            for candidate in item["constraints"]
                            if isinstance(candidate, dict)
                            and _constraint_replacement_key(candidate) == old_key
                        ),
                        None,
                    )
                    if replaced_by is not None:
                        break
            if replaced_by is not None:
                state_constraint_entries[constraint_id] = replaced_by
                continue

            key = json.dumps(constraint, sort_keys=True, ensure_ascii=False, default=str)
            if key in known_constraints:
                state_constraint_entries[constraint_id] = constraint
                continue
            all_constraints.append(constraint)
            constraint_owners.append((f"state:{constraint_id}", constraint))
            state_constraint_entries[constraint_id] = constraint
            known_constraints.add(key)


    for item in task_data:
        constructions = item["constructions"]
        if not constructions:
            continue
        task = item["task"]
        task_id = task["id"]
        # `source` mô tả nguồn gốc; fixed/editable là metadata khác biệt.
        construction_result = construction_solver.solve({
            "coordinates": all_coords,
            "coordinate_control": all_controls,
            "constructions": constructions,
            # Cho phép ConstructionSolver đổi tên đường/object (AB, CD, d)
            # thành tên các điểm đầu mút dựa trên metadata Canvas.
            "canvas_objects": construction_objects,
        })
        if not construction_result.get("success"):
            details = list(construction_result.get("errors") or [])
            details.extend(
                f"Điểm {item.get('point')}: {item.get('reason', 'cần xử lý phép dựng')}"
                for item in (construction_result.get("needs_llm") or [])
                if isinstance(item, dict)
            )
            if not details:
                details = ["Không thể tính tọa độ các điểm phụ thuộc."]
            detail_text = "; ".join(details)
            needs_clarification = any(
                phrase in detail_text.lower()
                for phrase in (
                    "thiếu/chờ điểm",
                    "cần điểm tham chiếu",
                    "cần mặt phẳng tham chiếu",
                    "cần params.plane_normal",
                    "chưa được đăng ký",
                )
            )
            return {
                "ok": False, "task_id": task_id,
                "message": (
                    "Mình cần bạn bổ sung dữ kiện để dựng hình chính xác: " + detail_text
                    if needs_clarification
                    else "Không thể dựng các điểm phụ thuộc: " + detail_text
                ),
                "needs_clarification": needs_clarification,
                "failed_constraints": [], "reports": reports,
            }
        solved_coords = construction_result.get("coordinates") or {}
        computed = set((construction_result.get("computed_points") or {}).keys())
        for name, values in solved_coords.items():
            if name not in all_coords or name in computed:
                all_coords[name] = list(values)
        item["computed"] = computed
        for name in computed:
            all_controls[name] = {"source": "construction", "fixed": False, "editable": True}

    computed_specs = {
        name: item["constructions"][name]
        for item in task_data for name in item["computed"]
    }

    def recompute_constructions(candidate: dict) -> dict:
        points = {**all_coords, **candidate}
        constructed = construction_solver.solve({
            "coordinates": {name: point for name, point in points.items() if name not in computed_specs},
            "constructions": computed_specs,
            "canvas_objects": construction_objects,
        })
        if not constructed["success"]:
            details = "; ".join(constructed["errors"] or ["Không tính được các điểm phụ thuộc."])
            raise ValueError(f"Không thể tính lại phép dựng: {details}")
        return {**candidate, **constructed["computed_points"]}

    # Solve toàn bộ constraint của request trên pool điểm thuộc request, không kéo
    # mọi điểm cũ không liên quan trên canvas vào hệ tối ưu. Sau đó kiểm định lại
    # TOÀN BỘ constraint gốc bằng ConstraintDispatcher/LLM fallback/CoordinateRepair.
    if all_constraints:
        relevant_names = set()
        for item in task_data:
            relevant_names.update(item["coords"].keys())
            relevant_names.update(item["computed"])
            for constraint in item["constraints"]:
                relevant_names.update(_constraint_point_names(constraint))
        if any("_point_ids" in item["task"] for item in task_data):
            for constraint in all_constraints:
                relevant_names.update(_constraint_point_names(constraint))
        # Chỉ giữ các điểm có tọa độ; thiếu điểm sẽ được validator báo rõ.
        solver_coords = {n: list(all_coords[n]) for n in relevant_names if n in all_coords}
        solver_controls = {n: dict(all_controls.get(n, {})) for n in solver_coords}
        with repair_attempt_budget():
            result = geometry_solver_pipeline.solve_and_validate(
                coordinates=solver_coords,
                constraints=all_constraints,
                coordinate_control=solver_controls,
                state_context={
                    "summary": state.get("summary", ""),
                    "conversation_id": conversation_id,
                    "task_ids": [item["task"]["id"] for item in task_data],
                    "validation_scope": "all_tasks_in_request",
                },
                error_summary="Giải và kiểm tra tổng hợp tất cả constraints trong một request.",
                recompute_constructions=recompute_constructions if computed_specs else None,
            )
        if result.get("success"):
            # Merge nghiệm đã giải vào pool chung; các điểm state không liên quan giữ nguyên.
            all_coords.update({k: list(v) for k, v in result.get("coordinates", {}).items()})
            validation_result = result.get("validation_result") or {}
            result = {**validation_result,
                      "success": True,
                      "coordinates": all_coords,
                      "coordinate_control": validation_result.get("coordinate_control") or all_controls,
                      "solver_result": result.get("solver_result"),
                      "solver_status": (result.get("solver_result") or {}).get("status")}
        else:
            # Chuẩn hóa lỗi của pipeline theo hợp đồng mà phần xử lý phía dưới đang dùng.
            solver_error = result.get("message", "Không giải/kiểm định được hệ tọa độ.")
            validation = result.get("validation_result") or {}
            result = {"success": False, "coordinates": all_coords, "results": validation.get("results", []),
                      "attempts": validation.get("attempts", 0), "validation_level": result.get("stage", "solver_failed"),
                      "message": solver_error, "solver_result": result.get("solver_result")}
    else:
        result = {"success": True, "coordinates": all_coords, "constraints": [],
                  "coordinate_control": all_controls, "results": [], "attempts": 0,
                  "validation_level": "not_required", "message": "Không có constraint cần kiểm tra."}

    reports.append({
        "task_ids": [item["task"]["id"] for item in task_data],
        "success": result["success"], "attempts": result.get("attempts", 0),
        "validation_level": result.get("validation_level"), "message": result.get("message"),
        "constraint_count": len(all_constraints),
    })
    if not result["success"]:
        failed = [
            {"constraint_type": r.get("constraint_type"), "reason": r.get("reason"),
             "status": r.get("status"), "constraint": r.get("constraint")}
            for r in result.get("results", [])
            if r.get("status") not in {"verified", "llm_supported"}
        ]
        failed_task_ids = list(dict.fromkeys(
            task_id for task_id, constraint in constraint_owners
            if any(f.get("constraint") == constraint for f in failed)
        ))
        return {
            "ok": False, "task_id": failed_task_ids[0] if failed_task_ids else (task_data[0]["task"]["id"] if task_data else "unknown"),
            "message": result.get("message", "Không xác minh được toàn bộ constraints."),
            "failed_constraints": failed, "reports": reports,
        }

    final_coords = result.get("coordinates") or all_coords
    sketch_measures = []
    for item in task_data:
        data = item["input"]
        measures = data.get("sketch_measurements", [])
        try:
            if not isinstance(measures, list):
                raise ValueError("sketch_measurements phải là danh sách.")
            sketch_measures.extend(measures)
            if item["task"].get("operation") == "draw_angle" and data.get("drawing_mode") == "sketch" and data.get("angle_degrees") is not None:
                sketch_measures.append({"type": "angle", "points": data["points"], "value": data["angle_degrees"]})
            check_sketch_measurements(sketch_measures, final_coords)
        except (KeyError, TypeError, ValueError) as exc:
            return {"ok": False, "task_id": item["task"]["id"], "message": str(exc), "reports": reports}
    final_results = result.get("results") or []
    display_by_constraint = {
        json.dumps(constraint, sort_keys=True, default=str): item["task"].get("_solver_to_display", {})
        for item in task_data for constraint in item["constraints"]
    }
    reports[-1]["verified_constraints"] = [
        _verified_constraint_label({**check, "constraint": remap_geometry(
            check["constraint"],
            display_by_constraint.get(json.dumps(check["constraint"], sort_keys=True, default=str), {}),
        )})
        for check in final_results if check.get("status") == "verified" and check.get("method") == "python"
    ]
    if state_constraint_entries:
        state_validation = []
        for constraint_id, constraint in state_constraint_entries.items():
            matching = next(
                (item for item in final_results if item.get("constraint") == constraint),
                None,
            )
            if matching:
                state_validation.append({
                    "constraint_id": constraint_id,
                    "constraint": constraint,
                    "status": matching.get("status"),
                    "method": matching.get("method"),
                })
        if update_tasks:
            update_tasks[0]["task"]["_state_validation"] = state_validation

    # Distribute globally validated/repaired coordinates to each task, while avoiding
    # sending unrelated canvas points to every drawing handler.
    for item in task_data:
        task = item["task"]
        task_input = item["input"]
        names = set(item["coords"]) | set(item["computed"])
        for constraint in item["constraints"]:
            names.update(_constraint_point_names(constraint))
        # Also include coordinate names explicitly mentioned in the task input (e.g. point_name).
        def find_names(value: Any) -> None:
            if isinstance(value, str):
                normalized = _normalize_point_name(value)
                if normalized in final_coords:
                    names.add(normalized)
            elif isinstance(value, dict):
                for child in value.values(): find_names(child)
            elif isinstance(value, (list, tuple)):
                for child in value: find_names(child)
        find_names({k: v for k, v in task_input.items() if k not in {
            "coordinate_control", "constraints", "constructions", "measurement_labels"}})
        task_input["coordinates"] = {
            **item["plane_metadata"],
            **{name: list(final_coords[name]) for name in names if name in final_coords},
        }
        # Keep each task's own constraints; all of them were validated together.
        task_input["constraints"] = item["constraints"]
        task["_construction_specs"] = deepcopy(item["constructions"])
        if item["constructions"]:
            task_input["constructions"] = {}

        raw_control = item["control_original"]
        key_map = {_normalize_point_name(k): k for k in raw_control}
        merged_control = dict(raw_control)
        for name, control in (result.get("coordinate_control") or {}).items():
            if name in names and (name not in state_names or item["is_update"]):
                merged_control[key_map.get(name, name)] = dict(control)
        if merged_control:
            task_input["coordinate_control"] = merged_control

        # Attach validation results matching this task's original constraints.
        task["_validation"] = []
        for constraint in item["constraints"]:
            matching = next((r for r in final_results if r.get("constraint") == constraint), None)
            if matching is not None:
                task["_validation"].append({
                    "constraint": constraint, "status": matching.get("status"),
                    "method": matching.get("method"),
                })

    return {"ok": True, "reports": reports, "_final_coordinates": final_coords}


def _persist_validation(conversation_id: str, ordered_tasks: List[dict],
                        task_results: List[dict]) -> None:
    """Lưu constraint đã kiểm tra + coordinate_control vào State (best effort)."""
    committed_ids: Dict[str, List[str]] = {}
    for item in task_results:
        if item.get("status") == "success" and isinstance(item.get("result"), list):
            committed_ids[item["task_id"]] = [
                o.get("id") for o in item["result"] if isinstance(o, dict) and o.get("id")
            ]

    revision = state_manager.get_state(conversation_id).get("revision")

    for task in ordered_tasks:
        task_id = task["id"]
        if task_id not in committed_ids:
            continue

        for index, entry in enumerate(task.get("_validation", [])):
            already_persisted = any(
                entry.get("constraint") == state_entry.get("constraint")
                for candidate_task in ordered_tasks
                for state_entry in candidate_task.get("_state_validation", [])
            )
            if already_persisted:
                continue
            try:
                state_manager.set_constraint(
                    conversation_id,
                    new_id("constraint") if "_point_ids" in task else f"{task_id}_c{index}",
                    {
                        **entry["constraint"],
                        **({"point_refs": entry["point_refs"]} if entry.get("point_refs") else {}),
                        **({"provenance": entry["provenance"]} if entry.get("provenance") else {}),
                        "object_ids": committed_ids[task_id],
                        "status": entry["status"],
                        "method": entry["method"],
                        "checked_revision": revision,
                    },
                )
            except Exception:  # noqa: BLE001
                logger.exception("Không lưu được constraint của %s", task_id)

        for entry in task.get("_state_validation", []):
            try:
                state_manager.set_constraint(
                    conversation_id,
                    entry["constraint_id"],
                    {
                        **entry["constraint"],
                        **({"point_refs": entry["point_refs"]} if entry.get("point_refs") else {}),
                        **({"provenance": entry["provenance"]} if entry.get("provenance") else {}),
                        "status": entry["status"],
                        "method": entry["method"],
                        "checked_revision": revision,
                    },
                )
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Không cập nhật được trạng thái constraint %s",
                    entry.get("constraint_id"),
                )

        for name, control in ((task.get("input") or {}).get("coordinate_control") or {}).items():
            try:
                state_manager.set_coordinate_control(
                    conversation_id, _normalize_point_name(name), control
                )
            except (KeyError, TypeError):
                # set_coordinate_control báo lỗi nếu id không trùng id object trên canvas.
                logger.debug("Bỏ qua lưu coordinate_control cho %s", name)


def _build_success_message(plan: dict, reports: List[dict], exec_result: dict) -> str:
    parts: List[str] = []
    notes = [n for n in plan.get("notes", []) if isinstance(n, str) and n.strip()]
    if notes:
        parts.append(" ".join(notes))

    n_ok = sum(1 for r in exec_result.get("results", []) if r.get("status") == "success")
    parts.append(f"Đã thực hiện {n_ok} thao tác.")

    repaired = [r for r in reports if r.get("attempts", 0) > 0]
    if repaired:
        parts.append("Một số tọa độ đã được điều chỉnh tự động để thỏa các ràng buộc hình học.")
    if any(r.get("validation_level") == "mixed_llm" for r in reports):
        parts.append("Lưu ý: có ràng buộc chỉ được AI đánh giá, chưa được Python xác minh.")
    return " ".join(parts)


# ======================================================
# LLM TRẢ LỜI CUỐI (giải thích từng bước cho học sinh)
# ======================================================

_FENCE_RE = re.compile(r"^```(?:markdown|md|latex|tex)?\s*\n(.*)\n```\s*$", re.DOTALL | re.IGNORECASE)


def _strip_answer_fence(text: str) -> str:
    text = text.strip()
    fenced = _FENCE_RE.match(text)
    return fenced.group(1).strip() if fenced else text


MAX_ANSWER_ATTEMPTS = 3
_ANSWER_RETRY_MESSAGE = (
    "Mình chưa xác nhận được lời giải. Bạn hãy gửi lại câu hỏi để mình thử lại nhé."
)
_ANSWER_BUSY_MESSAGE = "Model AI đang bận. Mình chưa sửa và xác nhận được lời giải. Bạn hãy thử lại sau."


def _validate_answer_output(result: dict) -> dict:
    content = result.get("content")
    if not isinstance(content, str) or not _strip_answer_fence(content):
        raise ValueError("Cần lời giải Markdown đầy đủ trong trường content.")
    if "checks" in result and not isinstance(result["checks"], list):
        raise ValueError("Checks phải là danh sách.")
    return result


def _answer_prompt_payload(prompt):
    try:
        payload = json.loads(prompt.rsplit("\n", 1)[-1])
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _ground_geometry_checks(payload, checks):
    """Use Canvas context only to identify points, never as verification evidence."""
    if not isinstance(checks, list) or not any(
        isinstance(obj, dict) and obj.get("kind") in _GEOMETRIC_OBJECTS
        for obj in payload.get("objects", [])
    ):
        return checks
    provenance = (payload.get("problem_context") or {}).get("data_provenance", {}).get("points", {})
    trusted_labels = {
        name for obj in payload["objects"] if isinstance(obj, dict)
        for name, point_id in obj.get("point_ids", {}).items() if provenance.get(point_id) == "problem_given"
    }
    trusted = {name: point for name, point in payload.get("points", {}).items() if name in trusted_labels}
    result = []
    for check in checks:
        data = check.get("input") if isinstance(check, dict) and check.get("type") == "geometry" else None
        coordinates = data.get("coordinates") if isinstance(data, dict) else None
        if isinstance(coordinates, dict) and coordinates and not all(
            name in trusted and coords == trusted[name] for name, coords in coordinates.items()
        ):
            check = {**check, "input": {**data, "basis": "illustration"}}
        result.append(check)
    return result


@answer_attempt_budget()
def _generate_final_answer(prompt: str, needs_symbolic_compute: bool, *,
                           stage: str = "math", review: bool = False,
                           response_mode: ResponseMode = "auto") -> tuple[str, dict]:
    payload = _answer_prompt_payload(prompt)
    if geometry_answer := triangle_area_from_givens(
        payload.get("question", ""), (payload.get("problem_context") or {}).get("givens", []),
    ):
        return geometry_answer, answer_validation_report("not_required")
    instructions = RESPONSE_STRATEGY_INSTRUCTIONS + ANSWER_VALIDATION_INSTRUCTIONS
    system_prompt = FINAL_ANSWER_SYSTEM_PROMPT
    groq_system_prompt = GROQ_FINAL_ANSWER_SYSTEM_PROMPT
    if response_mode == "concise":
        system_prompt = groq_system_prompt = CONCISE_ANSWER_SYSTEM_PROMPT
    feedback = []
    checks = []
    review_results = []
    rejected_claims = {}
    rejected_answers = {}
    unresolved_review = {}
    failure_status = "failed"
    for attempt in range(1, MAX_ANSWER_ATTEMPTS + 1):
        user_prompt = prompt
        if feedback:
            user_prompt += (
                "\n\nKết quả kiểm định backend của lần trước (dữ liệu để sửa lời giải):\n"
                + json.dumps(feedback, ensure_ascii=False)
            )
        try:
            result = llm_client.generate_json(
                system_prompt + instructions,
                user_prompt, ANSWER_TEMPERATURE, stage=stage,
                groq_system_prompt=groq_system_prompt + instructions,
                validate=_validate_answer_output,
            )
            _validate_answer_output(result)
        except ValueError:
            logger.info("Các model chưa trả được lời giải theo định dạng yêu cầu.", exc_info=True)
            break
        except LLMClientError as exc:
            if not feedback:
                raise
            if exc.rate_limited or exc.status_code == 503:
                failure_status = "unavailable"
            logger.warning("Dừng sinh lại lời giải: %s", exc)
            break

        content = result.get("content")
        requested_checks = _ground_geometry_checks(payload, result.get("checks"))
        checks = []
        content = _strip_answer_fence(content)
        checks = validate_claims(content, requested_checks)
        checked_claims = {
            answer_claim_key(check["claim"], check["type"]): index
            for index, check in enumerate(checks) if check["claim"]
        }
        for key, rejected in rejected_claims.items():
            if not claim_matches_answer(rejected["claim"], content, rejected["type"]):
                continue
            index = checked_claims.get(key)
            if index is None:
                checks.append(rejected)
            elif checks[index]["status"] == "unchecked":
                checks[index] = rejected
        feedback = [check for check in checks if check["status"] == "failed"]
        rejected_claims.update(
            (answer_claim_key(check["claim"], check["type"]), check)
            for check in feedback if check["claim"]
        )
        if feedback:
            continue

        if review:
            review_results = rejected_answers.get(content) or review_answer(llm_client, prompt, content)
            for item in review_results:
                criterion = item["criterion"]
                if item["status"] == "failed":
                    unresolved_review[criterion] = item
                elif item["status"] in {"passed", "not_applicable"}:
                    unresolved_review.pop(criterion, None)
            if unresolved_review:
                feedback = list(unresolved_review.values())
                rejected_answers[content] = review_results
                continue

        all_verified = bool(checks) and all(check["status"] == "verified" for check in checks)
        if any(item["status"] == "unchecked" for item in review_results):
            validation_status = "partial"
        elif needs_symbolic_compute or checks or result.get("_plain_answer"):
            validation_status = "verified" if all_verified else "partial"
        elif any(item["status"] == "passed" for item in review_results):
            validation_status = "reviewed"
        else:
            validation_status = "not_required"
        report = answer_validation_report(validation_status, attempt if review or needs_symbolic_compute else 0, checks)
        if review_results:
            report["review"] = review_results
        return content, report

    report = answer_validation_report(failure_status, attempt, checks if failure_status == "failed" else [])
    # Chỉ trả số liệu của lần cuối. Mệnh đề bị bác bỏ chỉ dùng để yêu cầu sửa.
    report["checks"] = []
    if unresolved_review:
        report["review"] = [
            {"criterion": criterion, "status": "failed", "reason": "Lời giải chưa đạt tiêu chí này."}
            for criterion in unresolved_review
        ]
    return (_ANSWER_BUSY_MESSAGE if failure_status == "unavailable" else _ANSWER_RETRY_MESSAGE), report


def _keep_draw_tasks(plan: Dict[str, Any], existing_vertices=()) -> Dict[str, Any]:
    """Lấy task Canvas và bỏ lệnh tạo lại một đỉnh đã được phân giải."""
    kept = [t for t in plan["tasks"] if t.get("operation") in DRAW_OPERATIONS and not (
        t.get("operation") == "draw_point" and (t.get("input") or {}).get("name") in existing_vertices
    )]
    ids = {t["id"] for t in kept}
    tasks = []
    for t in kept:
        t = dict(t)
        t["depends_on"] = [d for d in t.get("depends_on", []) if d in ids]
        tasks.append(t)
    return {**plan, "tasks": tasks}


def _math_context(plan: Dict[str, Any]) -> list[dict]:
    return [
        task["input"]["math_context"]
        for task in plan.get("tasks", [])
        if task.get("operation") == "answer" and "math_context" in (task.get("input") or {})
    ]


def _answer_questions(plan: Dict[str, Any]) -> list[str]:
    return [
        question
        for task in plan.get("tasks", [])
        if task.get("operation") == "answer"
        and isinstance(question := (task.get("input") or {}).get("question"), str)
        and question.strip()
    ]


def _verified_local_answer(plan: Dict[str, Any]) -> tuple[str, dict] | None:
    draft = plan.get("_local_answer")
    if draft is None:
        return None
    checks = validate_claims(draft["content"], draft["checks"])
    if checks and all(check["status"] == "verified" for check in checks):
        return draft["content"], answer_validation_report("verified", 1, checks)
    logger.error("Lời giải do backend tạo không vượt qua kiểm định: %s", checks)
    return None


_CANVAS_ANSWER_FIELDS = {
    "id", "kind", "label", "dimension", "vertices", "vertex_names", "point_names",
    "base_order", "apex_name", "extent", "position", "coordinates", "edges", "faces",
    "center_name", "center", "radius", "height", "right_angle", "angle_degrees",
    "drawing_mode", "sketch_measurements", "measurement_labels", "axis_labels", "x_label", "y_label",
    "expression", "other_expression", "x_range", "markers", "guides", "coefficients", "bars",
    "style", "fill_color", "point_ids", "group_ids",
}


def _scoped_answer_points(state):
    points = (state.get("geometry_registry") or {}).get("points", {})
    givens = (state.get("problem_context") or {}).get("givens", [])
    by_label = {}
    repeats = set()
    for point in points.values():
        if point.get("provenance") != "problem_given":
            continue
        label = point["label"]
        pattern = rf"(?<!\w){re.escape(label)}\s*\(([-+0-9.,; ]+)\)"
        stated_positions = (
            tuple(float(value) for value in re.split(r"\s*[,;]\s*", match[1]))
            for given in givens for match in re.finditer(pattern, given)
            if all(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value.strip())
                   for value in re.split(r"[,;]", match[1]))
        )
        if tuple(point["coordinates"]) not in stated_positions:
            continue
        if label in by_label:
            repeats.add(label)
        by_label[label] = point["coordinates"]
    return {label: coords for label, coords in by_label.items() if label not in repeats}


_GEOMETRIC_OBJECTS = {
    "point", "line", "segment", "polygon", "angle", "equal_segments", "plane", "circle",
    "ellipse", "hyperbola", "cube", "pyramid", "prism", "sphere", "cylinder", "cone",
}
_GEOMETRY_REFERENCES = {
    "id", "kind", "label", "dimension", "vertices", "vertex_names", "vertex_order",
    "point_names", "base_order", "apex_name", "extent", "edges", "faces", "center_name",
    "drawing_mode", "point_ids", "group_ids",
}


def _canvas_answer_objects(state: dict) -> list[dict]:
    objects = []
    givens = [folded(text) for text in (state.get("problem_context") or {}).get("givens", [])]
    for obj in (state.get("canvas_objects") or {}).values():
        if not isinstance(obj, dict):
            continue
        geometric = obj.get("kind") in _GEOMETRIC_OBJECTS
        fields = _GEOMETRY_REFERENCES if geometric else _CANVAS_ANSWER_FIELDS
        entry = {key: value for key, value in obj.items() if key in fields}
        if geometric:
            if isinstance(entry.get("vertices"), dict):
                entry["vertices"] = list(entry["vertices"])
            points = obj.get("points")
            if isinstance(points, list) and all(isinstance(name, str) for name in points):
                entry["points"] = points
            annotations = {}
            if obj.get("right_angle") is True:
                annotations["right_angle"] = True
            labels = [
                {key: label[key] for key in ("kind", "points", "text") if key in label}
                for label in obj.get("measurement_labels", []) if isinstance(label, dict)
                and isinstance(label.get("text"), str) and label["text"].strip()
                and any(re.search(rf"(?<!\w){re.escape(folded(label['text'].strip()))}(?!\w)", given)
                        for given in givens)
            ]
            if labels:
                annotations["measurement_labels"] = labels
            if annotations:
                entry["canvas_annotations"] = annotations
        objects.append(entry)
    return objects


def _answer_prompt_context(question, state, plan):
    objects = _canvas_answer_objects(state)
    geometry = any(obj.get("kind") in _GEOMETRIC_OBJECTS for obj in objects)
    context = state.get("problem_context") or {}
    math_context = _math_context(plan)
    questions = _answer_questions(plan)
    notes = [value for value in plan.get("notes", []) if isinstance(value, str)]
    if geometry:
        sources = [folded(value) for value in [question, *context.get("givens", [])]]

        def from_given(value):
            cleaned = re.sub(r"\s+", "", folded(value)).strip(".,;")
            return bool(cleaned and any(cleaned in re.sub(r"\s+", "", source) for source in sources))

        def safe_statement(value):
            # Preserve symbolic guidance such as a > 0, but require a source for invented magnitudes.
            return from_given(value) or not re.search(r"(?<![A-Za-z])\d+", value) or bool(
                re.fullmatch(r"\s*[A-Za-z]\s*[<>]\s*0\s*", value)
            )

        math_context = [{
            key: [value for value in values if isinstance(value, str)
                  and (from_given(value) if key == "givens" else safe_statement(value))]
            for key, values in item.items() if isinstance(values, list)
        } for item in math_context]
        questions = [value for value in questions if safe_statement(value)]
        notes = [value for value in notes if from_given(value)]
    return {
        "summary": "" if geometry else state.get("summary", ""),
        "recent_turns": [] if geometry else state.get("recent_turns", []),
        "points": _scoped_answer_points(state),
        "objects": objects,
        "notes": notes,
        "math_context": math_context,
        "answer_questions": questions,
        "problem_context": context,
        "constraints": [constraint for constraint in (state.get("constraints") or {}).values()
                        if constraint.get("provenance") == "problem_given"],
    }


def _answer_math_only(question: str, conversation_id: str, state: Dict[str, Any],
                      plan: Dict[str, Any], response_mode: ResponseMode) -> Dict[str, Any]:
    """Sinh và kiểm định lời giải cho câu hỏi không cần vẽ."""
    local = _verified_local_answer(plan)
    if local and response_mode == "auto":
        answer, report = local
        geometry_checks = plan["_local_answer"].get("geometry_checks", [])
        validation = [{
            "validation_level": "python_verified",
            "verified_constraints": [_verified_constraint_label(check) for check in geometry_checks],
        }] if geometry_checks else None
        state_manager.add_turn(conversation_id, question, answer)
        return _new_response(conversation_id, answer, validation=validation, answer_validation=report)
    prompt = build_final_answer_user_prompt(
        mode="math_only",
        question=question,
        response_mode=response_mode,
        needs_symbolic_compute=plan.get("needs_symbolic_compute", False),
        reference_solution=local[0] if local else None,
        **_answer_prompt_context(question, state, plan),
    )
    try:
        answer, report = _generate_final_answer(
            prompt, plan.get("needs_symbolic_compute", False), review=True, response_mode=response_mode,
        )
    except LLMClientError as exc:
        if exc.rate_limited:
            raise HTTPException(429, "Các model AI đang chạm hạn mức. Hãy thử lại sau.") from exc
        if exc.status_code == 503:
            raise HTTPException(503, str(exc)) from exc
        logger.exception("Lỗi LLM khi tạo lời giải")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    state_manager.add_turn(conversation_id, question, answer)
    return _new_response(
        conversation_id, answer, success=report["status"] not in {"failed", "unavailable"},
        answer_validation=report,
    )


def _explain_after_drawing(
    question: str,
    conversation_id: str,
    ordered_tasks: List[dict],
    exec_result: Dict[str, Any],
    plan: Dict[str, Any],
    reports: List[dict],
    response_mode: ResponseMode,
) -> tuple[str, dict | None]:
    """Sau khi vẽ: gửi câu hỏi + tọa độ mới (không gửi constraint) để LLM giải thích."""
    if confirmation := plan.get("_canvas_confirmation"):
        return confirmation, None
    local = _verified_local_answer(plan)
    if local and response_mode == "auto":
        return local
    state = state_manager.get_state(conversation_id)
    if context := state.get("problem_context"):
        state = scoped_context(state, ProblemContext(**context))

    operations = []
    for task, result in zip(ordered_tasks, exec_result.get("results", [])):
        task_input = task.get("input") or {}
        operations.append({
            "operation": task.get("operation"),
            "vertices": task_input.get("vertices"),
            "base_order": task_input.get("base_order"),
            "removed_ids": result.get("removed_ids", []),
            "object_ids": [
                obj["id"] for obj in result.get("result", [])
                if isinstance(obj, dict) and "id" in obj
            ] if isinstance(result.get("result"), list) else [],
        })

    prompt = build_final_answer_user_prompt(
        mode="after_drawing",
        question=question,
        operations=operations,
        response_mode=response_mode,
        needs_symbolic_compute=plan.get("needs_symbolic_compute", False),
        reference_solution=local[0] if local else None,
        **_answer_prompt_context(question, state, plan),
    )
    try:
        content, report = _generate_final_answer(
            prompt, plan.get("needs_symbolic_compute", False), stage="explain", review=True,
            response_mode=response_mode,
        )
        if report["status"] == "unavailable":
            content = "Mình đã vẽ xong hình. " + content
        elif report["status"] == "failed":
            content = "Mình đã vẽ xong hình. Backend chưa xác nhận được công thức hoặc lời giải."
        return content, report
    except LLMClientError:
        logger.exception("Lỗi LLM khi giải thích sau khi vẽ")
        return (
            _build_success_message(plan, reports, exec_result)
            + " Mình đã vẽ xong hình nhưng chưa tạo được lời giải chi tiết, "
              "bạn hãy gửi lại câu hỏi để mình giải thích nhé.",
            answer_validation_report("unavailable"),
        )


def _check_distinct_point_positions(before, after):
    collision = new_point_collision(before, after)
    if collision:
        first, second = collision
        raise ContextError(f"Hai điểm {first} và {second} trùng tọa độ. Hãy chọn tọa độ khác cho một điểm.")


def _run_object_intents(tasks, question, conversation_id, context):
    canvas = _empty_canvas()
    contents = []
    selection = None
    try:
        with state_manager.canvas_transaction(conversation_id, context["canvas_revision"]) as commit:
            for task in tasks:
                data = task["input"]
                key = task["object_id"]
                state = state_manager.get_state(conversation_id)
                obj = state["canvas_objects"].get(key)
                point = state["geometry_registry"]["points"].get(key)
                label = (obj or point or {}).get("label", key)
                operation = task["operation"]
                if operation == "rename_object":
                    name = data.get("label", data.get("new_label"))
                    canvas["update"].extend(state_manager.rename_geometry(conversation_id, key, name))
                    _check_distinct_point_positions(
                        state["geometry_registry"]["points"],
                        state_manager.get_state(conversation_id)["geometry_registry"]["points"],
                    )
                    contents.append(f"Đã đổi ký hiệu {label} thành {name}.")
                elif operation == "select_object":
                    selection = state_manager.select_objects(conversation_id, [key])
                    contents.append(f"Đã chọn {label}.")
                elif operation == "measure_object":
                    metric = data.get("metric")
                    quantities = {"area": "Diện tích", "perimeter": "Chu vi", "length": "Độ dài"}
                    if not obj or metric not in quantities:
                        raise ValueError("Hãy chọn hình và đại lượng cần đo.")
                    value = measure_canvas_object(obj, metric)
                    quantity = quantities[metric]
                    unit = "đơn vị tọa độ²" if metric == "area" else "đơn vị tọa độ"
                    contents.append(f"{quantity} đo trên Canvas của {label} là {value:.8g} {unit}.")
                else:
                    contents.append(f"Đối tượng {label} có ID {key}.")
            snapshot = state_manager.get_state(conversation_id)
            registry = snapshot["geometry_registry"]
            targets = list(dict.fromkeys([
                *context["target_object_ids"],
                *(task["object_id"] for task in tasks if task["object_id"] in registry["objects"]),
            ]))
            context["target_object_ids"] = targets
            context["target_group_ids"] = list(dict.fromkeys(
                group for key in targets for group in registry["objects"][key]["group_ids"]
            ))
            if selection is not None:
                context["selected_object_ids"] = selection
            context["canvas_revision"] = snapshot["canvas_revision"]
            context = scoped_context(snapshot, ProblemContext(**context))["problem_context"]
            state_manager.set_problem_context(conversation_id, context)
            commit()
            metadata = state_manager.canvas_metadata(conversation_id)
    except (ValueError, KeyError) as exc:
        return _new_response(conversation_id, str(exc), success=False)
    content = "\n".join(contents)
    state_manager.add_turn(conversation_id, question, content)
    response = _new_response(conversation_id, content, canvas=canvas, canvas_metadata=metadata)
    if selection is not None:
        response["selected_object_ids"] = selection
    return response


# ======================================================
# HÀM CHÍNH
# ======================================================

def xuly_thongtin(current_question: str, conversation_id: str = DEFAULT_CONVERSATION_ID, *,
                  response_mode: ResponseMode = "auto", selected_object_ids: list[str] | None = None):
    conversation_id = conversation_id or DEFAULT_CONVERSATION_ID

    # 1. State hiện tại
    state = state_manager.get_state(conversation_id)
    operation = folded(current_question).strip().rstrip(".!")
    if operation == "/canvas":
        count = len(state["canvas_objects"])
        return _new_response(conversation_id, f"Đã in {count} đối tượng Canvas ra terminal backend.")

    if reference := canvas_coordinate_reference(current_question):
        try:
            point_id = resolve_canvas_point(reference, state, selected_object_ids)
        except ContextError as exc:
            return _new_response(conversation_id, str(exc), success=False)
        point = state["geometry_registry"]["points"][point_id]
        coordinates = ", ".join(str(value or 0).removesuffix(".0") for value in point["coordinates"])
        return _new_response(
            conversation_id, f"Tọa độ hiện tại của điểm {point['label']} trên Canvas là ({coordinates}).",
        )

    history = {"hoan tac": "undo", "undo": "undo", "lam lai": "redo", "redo": "redo"}
    mutation = {"tool": history[operation]} if operation in history else None
    if mutation is None:
        try:
            mutation = segment_length_edit(current_question, state, selected_object_ids)
        except ContextError as exc:
            return _new_response(conversation_id, str(exc), success=False)
    if match := re.fullmatch(
        r"(?:(?:hãy|hay) )?(?:dời|doi|di chuyển|di chuyen|kéo|keo) (?:(?:điểm|diem) )?"
        r"([^\s]+) (?:đến|den|tới|toi|sang) \(\s*([^()]+)\s*\)",
        current_question.strip().rstrip(".!"), re.I,
    ):
        label, values = match.groups()
        # A simple move is routed without a planner only for a complete coordinate tuple.
        parts = re.split(r"[,;]", values)
        if len(parts) in (2, 3) and all(re.fullmatch(r"\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*", p) for p in parts):
            try:
                point_id = resolve_canvas_point(label, state, selected_object_ids)
            except ContextError as exc:
                return _new_response(conversation_id, str(exc), success=False)
            mutation = {"tool": "move_point", "points": [point_id], "coordinates": list(map(float, parts))}
    if mutation:
        try:
            result = run_geometry_commands(state_manager, conversation_id, [mutation], state["canvas_revision"])
        except GeometryCommandError as exc:
            return _geometry_error_response(conversation_id, exc, stage="cập nhật Canvas", tool=mutation["tool"])
        if mutation["tool"] == "move_point":
            message = "Đã cập nhật vị trí điểm trên Canvas." if result["canvas"]["update"] else "Điểm giữ nguyên vị trí."
        elif mutation["tool"] == "set_segment_length":
            target_id = mutation["target_id"]
            label = state["canvas_objects"][target_id].get("label") or target_id
            message = f"Đã cập nhật đoạn {label} thành độ dài {mutation['length']:g}."
        else:
            changed = any(result["canvas"].values())
            message = "Đã cập nhật lịch sử Canvas." if changed else "Không có thay đổi hình học để áp dụng."
        state_manager.add_turn(conversation_id, current_question, message)
        return _new_response(conversation_id, message, canvas=result["canvas"], canvas_metadata={
            key: result[key] for key in ("canvas_revision", "point_modes")
        })
    if selected_object_ids is not None:
        state["selected_object_ids"] = [key for key in selected_object_ids if key in state["canvas_objects"]]
    try:
        context = retrieve_context(current_question, state)
    except ContextError as exc:
        return _new_response(conversation_id, str(exc))
    state["_turn_context"] = context
    scope = scoped_context(state, context)

    if state["canvas_objects"] and re.fullmatch(
        r"(?:hay )?(?:xoa|bo|huy bo) (?:het|tat ca|toan bo)(?: (?:hinh|hinh ve|doi tuong|tren canvas|hinh tren canvas))?[.! ]*",
        folded(current_question).strip(),
    ):
        return clear_canvas(conversation_id)

    if not state.get("canvas_objects") and _is_canvas_delete_request(current_question):
        answer = "Canvas hiện đang trống, không có đối tượng nào để xóa."
        state_manager.add_turn(conversation_id, current_question, answer)
        return _new_response(conversation_id, answer)

    if geometry_answer := triangle_area_from_givens(current_question, context.givens, require_given_phrase=True):
        state_manager.set_problem_context(conversation_id, scope["problem_context"])
        state_manager.add_turn(conversation_id, current_question, geometry_answer)
        return _new_response(
            conversation_id, geometry_answer, answer_validation=answer_validation_report("not_required"),
        )

    # 2. Orchestrator chia plan
    try:
        plan = (
            plan_canvas_command(current_question, state)
            or plan_recent_base_midpoint(current_question, state)
            or create_plan(current_question, state, llm_client)
        )
        plan = resolve_plan_references(plan, current_question, state)
        if not plan.get("ambiguous") and "geometry_commands" not in plan and plan.get("tasks"):
            resolve_answer_context(plan, current_question, state, context)
    except ContextError as exc:
        return _new_response(conversation_id, str(exc))
    except LLMClientError as exc:
        if exc.rate_limited:
            raise HTTPException(429, "Các model AI đang chạm hạn mức. Hãy thử lại sau.") from exc
        logger.exception("Lỗi gọi LLM khi tạo plan")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except PlanValidationError as exc:
        logger.warning("Plan không hợp lệ: %s", exc)
        if isinstance(exc.__cause__, GeometryCommandError):
            return _geometry_error_response(conversation_id, exc.__cause__, stage="lập kế hoạch")
        return _new_response(
            conversation_id,
            f"Chưa lập được kế hoạch hợp lệ. {exc}",
            success=False, errors=[str(exc)],
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not plan.get("tasks") and "geometry_commands" not in plan and plan.get("_canvas_confirmation"):
        return _new_response(conversation_id, plan["_canvas_confirmation"])

    if "geometry_commands" in plan:
        try:
            result = run_geometry_commands(state_manager, conversation_id, plan["geometry_commands"], context.canvas_revision)
        except GeometryCommandError as exc:
            tool = plan["geometry_commands"][exc.index]["tool"] if exc.index is not None else None
            return _geometry_error_response(conversation_id, exc, stage="dựng hình", tool=tool)
        unit_labels = {"length": "đơn vị độ dài", "area": "đơn vị diện tích", "volume": "đơn vị thể tích", "deg": "độ"}
        measurements = [f"{item['value']:.8g} {unit_labels[item['unit']]}" for item in result["results"] if "value" in item]
        content = plan.get("_canvas_confirmation") or (
            "Kết quả đo trên hình " + ", ".join(measurements) + "." if measurements
            else "Đã thực hiện các phép dựng trên Canvas."
        )
        snapshot = state_manager.get_state(conversation_id)
        context.target_object_ids = list(dict.fromkeys([
            *context.target_object_ids,
            *(obj["id"] for obj in result["canvas"]["add"] + result["canvas"]["update"]),
        ]))
        context.target_group_ids = list(dict.fromkeys(
            group_id for object_id in context.target_object_ids
            for group_id in snapshot["geometry_registry"]["objects"].get(object_id, {}).get("group_ids", [])
        ))
        context.canvas_revision = snapshot["canvas_revision"]
        state_manager.set_problem_context(conversation_id, scoped_context(snapshot, context)["problem_context"])
        state_manager.add_turn(conversation_id, current_question, content)
        return _new_response(conversation_id, content, canvas=result["canvas"], canvas_metadata={
            key: result[key] for key in ("canvas_revision", "point_modes")
        })

    tasks = plan.get("tasks", [])
    text = folded(current_question)
    if re.match(r"\s*(?:hay )?tinh\b", text) and not re.search(
        r"\b(?:do (?:tren|tu) (?:hinh|canvas)|tu toa do (?:tren|cua) (?:hinh|canvas))\b", text,
    ):
        for task in tasks:
            if task.get("operation") == "measure_object":
                task.update(operation="answer", input={"question": current_question})
                plan["needs_symbolic_compute"] = True
    if not tasks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Không có nhiệm vụ nào được tạo ra trong kế hoạch.",
        )

    # 2b. Yêu cầu mơ hồ -> hỏi lại, không vẽ.
    if plan.get("ambiguous") or all(t.get("operation") == "clarify" for t in tasks):
        question = " ".join(n for n in plan.get("notes", []) if isinstance(n, str)) \
            or "Bạn có thể nói rõ hơn yêu cầu được không?"
        state_manager.add_turn(conversation_id, current_question, question)
        return _new_response(conversation_id, question)

    state_manager.set_tasks(conversation_id, tasks)

    direct = {"rename_object", "select_object", "measure_object", "reference_object"}
    if any(task["operation"] in direct for task in tasks):
        if not all(task["operation"] in direct for task in tasks):
            return _new_response(conversation_id, "Hãy gửi riêng thao tác chọn, đổi tên, tham chiếu hoặc đo hình.")
        return _run_object_intents(tasks, current_question, conversation_id, scope["problem_context"])

    # 2c. Không có task vẽ: xử lý lời giải trực tiếp.
    if not any(t.get("operation") in DRAW_OPERATIONS for t in tasks):
        state_manager.set_problem_context(conversation_id, scope["problem_context"])
        return _answer_math_only(current_question, conversation_id, scope, plan, response_mode)

    multiple_choice = is_multiple_choice(current_question)

    def answer_without_drawing():
        answer_tasks = [task for task in tasks if task["operation"] == "answer"]
        state_manager.set_tasks(conversation_id, answer_tasks)
        return _answer_math_only(
            current_question, conversation_id,
            scoped_context(state_manager.get_state(conversation_id), context),
            {**plan, "tasks": answer_tasks}, response_mode,
        )

    # Có task vẽ: chỉ thực thi task vẽ, phần giải thích do LLM cuối đảm nhận.
    try:
        registry = state["geometry_registry"]
        preferred = set(scope["geometry_registry"]["points"])
        existing_vertices = named_triangle_references(current_question, registry, preferred)
    except ContextError as exc:
        return _new_response(conversation_id, str(exc))
    draw_plan = _keep_draw_tasks(plan, existing_vertices)

    # 3. Kiểm tra plan + sắp xếp task (dùng lại logic của ExecutionController)
    try:
        execution_controller.validate_plan(draw_plan)
        ordered_tasks = execution_controller.sort_tasks(draw_plan["tasks"])
    except (ValueError, TypeError, KeyError) as exc:
        if multiple_choice:
            logger.info("Bỏ qua kế hoạch vẽ của bài trắc nghiệm: %s", exc)
            return answer_without_drawing()
        return _new_response(
            conversation_id, "Kế hoạch được tạo ra không hợp lệ, chưa vẽ gì cả.",
            success=False, errors=[str(exc)],
        )

    # 4. Kiểm tra ràng buộc cho TẤT CẢ task trước khi vẽ bất cứ thứ gì
    try:
        solver_view, point_by_alias = prepare_geometry(ordered_tasks, state, scope["canvas_objects"])
        validation = _validate_geometry_tasks(ordered_tasks, solver_view, conversation_id)
        if validation["ok"]:
            restore_geometry(ordered_tasks, point_by_alias, state, solver_view, validation["_final_coordinates"])
    except ContextError as exc:
        return _new_response(conversation_id, str(exc))
    except Exception:
        if not multiple_choice:
            raise
        logger.exception("Lỗi kiểm tra hình của bài trắc nghiệm")
        return answer_without_drawing()
    if not validation["ok"]:
        if multiple_choice:
            logger.info("Bỏ qua hình của bài trắc nghiệm: %s", validation.get("message"))
            return answer_without_drawing()
        if validation.get("needs_clarification"):
            clarification = validation["message"]
            state_manager.add_turn(conversation_id, current_question, clarification)
            return _new_response(conversation_id, clarification, success=False)
        lines = [
            f"Mình chưa vẽ vì tọa độ chưa thỏa mãn ràng buộc hình học (task {validation['task_id']})."
        ]
        if validation.get("message"):
            lines.append(validation["message"])
        for item in validation.get("failed_constraints", []):
            lines.append(f"- {item['constraint_type']}: {item['reason']}")
        logger.warning("Validation thất bại: %s", validation)
        return _new_response(
            conversation_id, "\n".join(lines), success=False,
            errors=[validation.get("message", "")],
            validation=validation.get("reports", []),
        )

    # 5. Cập nhật coordinate_control vào snapshot state để add_object lưu cùng object
    state = state_manager.get_state(conversation_id)
    merged_control = dict(state.get("coordinate_control") or {})
    for task in ordered_tasks:
        for name, control in ((task.get("input") or {}).get("coordinate_control") or {}).items():
            if isinstance(control, dict):
                merged_control[_normalize_point_name(name)] = control
    state["coordinate_control"] = merged_control

    # Commit only against the Canvas revision used to resolve and validate IDs.
    metadata = None
    try:
        with state_manager.canvas_transaction(conversation_id, context.canvas_revision) as commit:
            before = state_manager.get_state(conversation_id)
            before_points = before["geometry_registry"]["points"]
            exec_result = execution_controller.run(draw_plan, state)
            if exec_result["success"]:
                refreshed = refresh_command_dependents(state_manager, conversation_id, before)
                if refreshed:
                    updates = {obj["id"]: obj for obj in [*exec_result["canvas"]["update"], *refreshed]}
                    exec_result["canvas"]["update"] = list(updates.values())
                _check_distinct_point_positions(
                    before_points, state_manager.get_state(conversation_id)["geometry_registry"]["points"],
                )
                _persist_validation(conversation_id, ordered_tasks, exec_result.get("results", []))
                commit()
                metadata = state_manager.canvas_metadata(conversation_id)
    except CanvasRevisionError as exc:
        return _new_response(conversation_id, str(exc), success=False)
    except (ContextError, GeometryCommandError) as exc:
        if multiple_choice:
            return answer_without_drawing()
        return _new_response(conversation_id, str(exc), success=False)
    except Exception:
        if not multiple_choice:
            raise
        logger.exception("Lỗi dựng hình của bài trắc nghiệm")
        return answer_without_drawing()
    if not exec_result["success"]:
        if multiple_choice:
            return answer_without_drawing()
        exec_result["canvas"] = _empty_canvas()

    answer_report = None
    if exec_result.get("success"):
        snapshot = state_manager.get_state(conversation_id)
        objects = snapshot["canvas_objects"]
        added = [obj["id"] for obj in exec_result["canvas"]["add"]]
        context.target_object_ids = [
            key for key in dict.fromkeys([*context.target_object_ids, *added]) if key in objects
        ]
        registry = snapshot["geometry_registry"]
        context.target_group_ids = list(dict.fromkeys(
            group for key in context.target_object_ids for group in registry["objects"][key]["group_ids"]
        ))
        context.canvas_revision = snapshot["canvas_revision"]
        state_manager.set_problem_context(conversation_id, scoped_context(snapshot, context)["problem_context"])
        content, answer_report = _explain_after_drawing(
            current_question, conversation_id, ordered_tasks,
            exec_result, plan, validation["reports"], response_mode,
        )
    else:
        errs = [e.get("error", str(e)) if isinstance(e, dict) else str(e)
                for e in exec_result.get("errors", [])]
        content = "Có lỗi khi thực thi: " + "; ".join(errs)

    state_manager.add_turn(conversation_id, current_question, content)
    return _new_response(
        conversation_id,
        content,
        canvas=exec_result.get("canvas") or _empty_canvas(), canvas_metadata=metadata,
        success=bool(exec_result.get("success")) and not (
            answer_report and answer_report["status"] in {"failed", "unavailable"}
        ),
        errors=[e.get("error", str(e)) if isinstance(e, dict) else str(e)
                for e in exec_result.get("errors", [])],
        validation=validation["reports"],
        answer_validation=answer_report,
    )
