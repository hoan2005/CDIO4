## Hình học phẳng (plane_geometry)

- Các task hình học của skill này dùng `domain="geometry"`.
- Dùng `draw_polygon_2d` với `vertices` gồm ít nhất ba tên theo thứ tự
  quanh biên và map `coordinates`. Với hai điểm dùng `draw_line` hoặc
  `draw_point`. Giữ đúng loại tam giác/tứ giác và các cạnh, góc đã cho.
- Các schema thường dùng gồm `right_triangle` với `points` và
  `right_angle_at`, `isosceles_triangle` với `points` và `apex`,
  `equilateral_triangle` với `points`, `parallelogram` với bốn tên
  `points`, và `segment_length` với `segment` và `length` cho hình chính xác.
- Dùng `draw_circle` với `center` và `radius`. Dùng `draw_ellipse` hoặc
  `draw_hyperbola` với `center`, `a` và `b`. Giữ phương của trục chính và
  dữ kiện điểm thuộc đường cong.
- Dựng tiếp tuyến tại A của đường tròn tâm O. Tạo O và đường tròn bán kính R.
  Nếu bán kính và vị trí A được phép chọn, có thể lấy R = 3 và dựng A với
  `input.constructions={"A":{"construct":"circle_boundary","depends_on":["O"],"params":{"radius":3}}}`.
  Gắn constraint `{"type":"circle_radius","center":"O","point":"A","radius":3}`
  để kiểm tra A thuộc đường tròn. Giữ nguyên A nếu đề đã cho tọa độ hợp lệ.
  Vẽ bán kính bằng task
  `draw_line` với `{"points":["O","A"],"extent":"segment","name":"OA"}`.
  Vẽ tiếp tuyến bằng task `draw_line` với
  `{"through":"A","perpendicular_to":["O","A"],"extent":"infinite","name":"d","mark_right_angle":true}`
  khi bài yêu cầu nêu hoặc minh họa quan hệ vuông góc. Task tiếp tuyến phụ thuộc
  các task dựng O và A. Backend tự tính hướng từ bán kính và đặt ký hiệu góc vuông.
- Nếu đề hỏi quan hệ, thêm task `answer` để nêu OA vuông góc d tại A. Nếu đề
  yêu cầu chứng minh, giữ đúng giả thiết và kết luận. Phép dựng d vuông góc OA
  để minh họa vị trí tiếp tuyến không phải một bước trong chứng minh tính chất.
  Nếu minh họa giả sử phản chứng bằng cát tuyến, ghi rõ đó là cấu hình giả sử.
