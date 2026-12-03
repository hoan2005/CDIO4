## Hình học không gian (spatial_geometry)

- Mặt phẳng hữu hạn hoặc thiết diện dùng `draw_polygon_3d` với `vertices`
  theo thứ tự quanh biên; tọa độ các đỉnh phải đồng phẳng. Mặt phẳng vô hạn
  dùng `draw_plane` hoặc `draw_line_plane` với `coefficients:[a,b,c,d]`
  của ax+by+cz+d=0, hoặc `origin` và `normal`.
- Đường thẳng cho bằng tham số dùng `draw_line` với `origin`,
  `direction` và `extent="infinite"`. Đoạn thẳng dùng hai điểm đầu mút.
- `draw_prism` dùng `vertices`, `base_order` và `coordinates`. Xếp
  các điểm mặt trên tương ứng với thứ tự ở đáy. Dùng `draw_sphere` với
  `center` và `radius` hoặc `coefficients:[d,e,f,g]` của
  x²+y²+z²+dx+ey+fz+g=0. Dùng `draw_cone` với `apex`, `center`, `radius`.
  Dùng `draw_cylinder` với `radius`, `height` và `base_center` nếu cần.
- Với góc đường–mặt, dùng constraint `angle_line_plane` với `line`,
  `plane` và `angle_degrees`. Với góc giữa hai mặt dùng
  `angle_between_planes` với `plane_1`, `plane_2` và `angle_degrees`.
