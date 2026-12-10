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

- Với yêu cầu chỉ dựng hình, dùng Construction Plan `geometry_commands` để
  bộ dựng Python tính tọa độ phụ thuộc. Tham chiếu điểm nguồn bằng ID trong
  `points`, đối tượng nguồn bằng ID trong `objects`, và kết quả lệnh trước
  bằng `@key`.
- Với đầu mút mới đã cho tọa độ, tạo từng điểm bằng `create_point` với
  `key` và `coordinates`. Sau đó dùng cùng hai chuỗi `@key` trong
  `points` của `create_segment` và `create_midpoint`.
- Với đường cao của tam giác, dùng `create_projection` để tìm chân trên
  đường thẳng chứa cạnh đối diện. Vẽ `create_segment` từ đỉnh đến chân và
  dùng `mark_right_angle` với thứ tự đỉnh, chân, một điểm trên cạnh đối diện.
  Có thể ẩn đường thẳng phụ và dùng `show_extension` cho phần cạnh kéo dài.
  Với trực tâm, dùng `create_intersection` qua hai cặp đỉnh và chân.
  Nếu tam giác vuông, dùng chính ID đỉnh góc vuông khi chân hoặc trực tâm
  trùng với đỉnh đó.
- Với tiếp tuyến tại A trên đường tròn, dùng `create_point_on_circle` để
  lấy A nếu A chưa có, rồi dùng `create_tangent` với ID A trong `points`
  và ID đường tròn trong `objects`.
- Tam giác vuông tại A từ A, B đã có dùng `create_right_triangle`; `length`
  là AC. Có thể ghép `create_line`, `create_perpendicular_line`,
  `create_point_on_object` và `create_triangle` khi người dùng yêu cầu hiển thị
  các đường dựng. Dùng `mark_right_angle` với thứ tự B, A, C để ký hiệu góc.
- Trong 3D, khai báo hướng hoặc pháp tuyến khi phép dựng cần để xác định
  nghiệm duy nhất. Nếu đề không xác định hướng, hỏi lại.

- Tham chiếu ID của điểm hoặc hình đã được truy xuất. Dùng input.point_refs
  cho các điểm dùng chung giữa các nhóm. Ghi task.depends_on cho điểm tạo
  trong chính kế hoạch. Các tọa độ minh họa thuộc dữ liệu Canvas.
- Khi dựng trung điểm cạnh đáy, dùng base_edge đã xác định hoặc hai đầu
  mút người dùng chỉ định. Nếu còn nhiều cạnh có thể dùng, hỏi cạnh nào.
