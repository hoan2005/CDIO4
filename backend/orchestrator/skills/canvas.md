## Thao tác canvas (canvas)

- Với đối tượng hiện có, dùng `update_object` hoặc `remove_object` với
  `input.object_id` từ trạng thái. Đặt `needs_object_reference=true`.
  Xóa hết dùng một task cho mỗi ID cần xóa. Nếu đích mơ hồ, dùng `clarify`.
- Với đổi màu hoặc kiểu nét, dùng `input.style` gồm `color`,
  `line_style`. Với đổi/ghi nhãn, chỉ điền `measurement_labels` cho
  phần cần cập nhật và giữ tọa độ, ràng buộc hiện có.
- Tra cứu `canvas_objects` và `geometry_model` cho câu nối tiếp. Giữ
  quy ước đặt tên điểm và các phụ thuộc đã có.
