## Hình chóp (pyramid)

- Trong Construction Plan, `create_square` chỉ dựng hình vuông 2D từ hai
  điểm nguồn. `generated_labels` đặt tên cho hai đỉnh được sinh thêm. Với
  đáy vuông trong 3D, dựng bốn đỉnh đáy 3D rồi lấy `create_midpoint` của
  hai đỉnh đối diện để có tâm O. Với đỉnh S thay đổi theo chiều cao, dựng
  đường thẳng vuông góc đáy qua O và dùng `create_point_on_object` để đặt S
  trên đường. Dùng `create_pyramid` với bốn đỉnh đáy rồi S, và
  `create_segment` với hai điểm S, O đã dựng.
- Dùng `draw_pyramid` trong 3D. `vertices` phải gồm tất cả đỉnh đáy và
  đúng một đỉnh chóp. `base_order` gồm các đỉnh đáy theo thứ tự quanh
  biên. Dùng `apex_name` để nhắc lại tên đỉnh chóp.
- Ví dụ hình chóp S.ABC có input
  `{"vertices":["S","A","B","C"],"base_order":["A","B","C"],"apex_name":"S","coordinates":{"A":[0,0,0],"B":[4,0,0],"C":[0,3,0],"S":[0,0,4]}}`.
  Đây là bố cục mẫu. Đặt đáy đúng loại hình đề yêu cầu và giữ nguyên các
  tọa độ đã cho. Đỉnh chóp phải nằm ngoài mặt phẳng đáy.
- Nếu SA vuông góc đáy ABC, đặt S theo phương pháp tuyến qua A. Khai báo
  ràng buộc `{"type":"perpendicular_line_plane","line":["S","A"],"plane":["A","B","C"]}`.
  Có thể dùng `draw_angle` với `["S","A","B"]` hoặc `["S","A","C"]`
  và `right_angle=true` khi góc đó được suy ra từ giả thiết.
- Khi vẽ thiết diện, dựng các điểm giao trước, sau đó dùng
  `draw_polygon_3d` với thứ tự điểm quanh biên. Task thiết diện phụ thuộc
  các task dựng giao điểm. Khi chỉ yêu cầu hình mẫu và chưa nêu loại đáy,
  có thể chọn đáy tam giác và ghi rõ lựa chọn.
