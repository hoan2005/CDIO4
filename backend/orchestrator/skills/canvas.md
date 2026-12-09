## Thao tác canvas (canvas)

- Với đối tượng hiện có, dùng `update_object` hoặc `remove_object` với
  `input.object_id` từ trạng thái. Đặt `needs_object_reference=true`.
  Xóa hết dùng một task cho mỗi ID cần xóa. Nếu đích mơ hồ, dùng `clarify`.
- Với đổi màu hoặc kiểu nét, dùng `input.style` gồm `color`,
  `line_style`. Với đổi/ghi nhãn, chỉ điền `measurement_labels` cho
  phần cần cập nhật và giữ tọa độ, ràng buộc hiện có.
- Tô mặt tam giác 3D dùng đúng ba đỉnh được nêu, ví dụ `["A","C","C'"]`.
  Nếu tam giác đã có trên canvas, cập nhật chính đa giác đó bằng
  `style.fill_color`. Nếu chỉ có các đỉnh trên một hình khối, thêm
  `draw_polygon_3d` với ba đỉnh đó, `fill_color` và `fill_only=true`.
  Màu tô chỉ áp dụng cho mặt tam giác. Giữ màu, nét và tọa độ của hình khối.
- Tra cứu `canvas_objects` và `geometry_model` cho câu nối tiếp. Giữ
  quy ước đặt tên điểm và các phụ thuộc đã có.

## Định danh theo phạm vi

- Dùng ID từ problem_context và geometry_model. Nhãn được phép lặp giữa
  các hình độc lập. Không gộp hình hoặc dùng lại điểm theo vị trí.
- Khi đổi tên dùng rename_object với object_id và label. Khi chọn, đo,
  hoặc xác nhận tham chiếu dùng select_object, measure_object,
  reference_object. Nếu có nhiều kết quả hợp lệ, yêu cầu chọn hình.
