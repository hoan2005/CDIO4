## Phép dựng điểm (construction)

- Dùng `draw_point` với `input.name` và
  `input.constructions={tên_điểm:{"construct":loại,"depends_on":[tên_điểm_nguồn],"params":{}}}`.
  Giữ tọa độ điểm nguồn đã cho trong canvas hoặc task nguồn.
- Thứ tự điểm nguồn theo phép dựng: midpoint [A,B], line_intersection
  [A,B,C,D], parallel_point [A,B,P], perpendicular_point [A,B,P] trong 2D
  hoặc [A,B,P,R] trong 3D, angle_bisector [A,B,C] với đỉnh B và
  tangent_point [O,D] (3D cần params.plane_normal). Dùng `circle_boundary`
  với `depends_on:["O"]`, `params:{"radius":3,"angle_degrees":0}` để đặt
  một điểm trên đường tròn 2D. `angle_degrees` là góc đo từ chiều dương Ox
  và có thể bỏ qua nếu đề cho phép tự chọn vị trí.
- Chỉ dựng giao điểm khi các đường cắt nhau. Trong 3D cần phân biệt đường
  song song, trùng hoặc chéo nhau. Tách task điểm phụ thuộc nếu cần và cho
  task dùng điểm phụ thuộc vào task dựng. Để backend tính điểm dẫn xuất.
- Ví dụ constraint `{"type":"midpoint","point":"M","segment":["A","B"]}`,
  `{"type":"parallel_lines","line_1":["A","B"],"line_2":["C","D"]}` và
  `{"type":"equal_length","segment_1":["A","B"],"segment_2":["C","D"]}`.

## Dựng từ hình đã có

- Tham chiếu ID của điểm hoặc hình đã được truy xuất. Dùng input.point_refs
  cho các điểm dùng chung giữa các nhóm. Ghi task.depends_on cho điểm tạo
  trong chính kế hoạch. Các tọa độ minh họa thuộc dữ liệu Canvas.
- Khi dựng trung điểm cạnh đáy, dùng base_edge đã xác định hoặc hai đầu
  mút người dùng chỉ định. Nếu còn nhiều cạnh có thể dùng, hỏi cạnh nào.
