"""Response modes and default answer structures shared with the answer prompt."""

from typing import Literal

ResponseMode = Literal["auto", "concise", "standard", "detailed"]

RESPONSE_SECTIONS = {
    "definition": "Định nghĩa → Ví dụ → Lưu ý",
    "explain_property": "Kiến thức → Giải thích → Kết luận",
    "compute": "Dữ kiện → Công thức → Tính toán → Đáp số",
    "solve_equation": "Điều kiện → Biến đổi → Nghiệm → Kiểm tra",
    "prove": "Giả thiết → Lập luận → Kết luận",
    "draw": "Dữ kiện → Hình vẽ → Giải thích",
    "draw_and_compute": "Hình vẽ → Kiến thức → Lời giải → Đáp số",
    "other": "Trả lời trực tiếp theo yêu cầu",
}
