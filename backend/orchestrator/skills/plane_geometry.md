## Hình học phẳng (plane_geometry)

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
