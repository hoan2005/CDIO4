## Hình chiếu vuông góc (projection)

- Trong Construction Plan, nếu đề cho phương trình mặt phẳng, dùng
  `create_plane_from_normal` với `origin` là tọa độ một điểm thuộc mặt phẳng
  và `normal` là pháp tuyến. Ví dụ `z=0` dùng `origin:[0,0,0]` và `normal:[0,0,1]`.
  Nếu đề cho ba điểm xác định mặt phẳng, truyền ba ID hoặc `@key` vào
  `create_plane.points`. Dùng ID hoặc `@key` của điểm nguồn trong
  `create_projection.points` và của mặt phẳng trong `create_projection.objects`.
  Dùng kết quả chiếu làm đầu mút của `create_segment`. Điểm nguồn tự do dùng
  `create_point` với `coordinates` ban đầu, giữ `fixed=false`.
- Dựng hình chiếu bằng `draw_point`, trường `name` là tên chân chiếu.
  Khai báo phép dựng trong map `input.constructions`. Ví dụ hình chiếu H
  của P lên (ABC) dùng
  `{"name":"H","constructions":{"H":{"construct":"plane_perpendicular_foot","depends_on":["P","A","B","C"],"params":{}}}}`.
- Nếu mặt phẳng đã có tên và được khai báo bằng phương trình hoặc điểm gốc
  và pháp tuyến, dùng `depends_on:["M"]` với `params:{"plane":"P"}`.
  Task dựng H phụ thuộc task tạo M và task tạo mặt phẳng P nếu chúng được
  tạo trong cùng kế hoạch.
  Với hình chiếu lên đường AB, dùng `perpendicular_foot` với
  `depends_on=["P","A","B"]`. Thứ tự đầu vào là điểm cần chiếu rồi các
  điểm xác định đường hoặc mặt.
- Phép chiếu lên đường thẳng AB cho phép H nằm ngoài đoạn AB. Nếu cần ghi
  ràng buộc thuộc đường, dùng `point_on_line` cho H và AB. Với tam giác ABC
  tù tại A, hình chiếu của C lên AB nằm trên phần kéo dài qua A.
- Cung cấp tọa độ của điểm nguồn, dùng điểm hiện có, hoặc khai báo task
  nguồn trước. Tên điểm trong `constructions.*.depends_on` là tên điểm
  hình học. Mã task nguồn đặt trong `task.depends_on`. Để backend tính H.
- Nếu phù hợp, vẽ đoạn PH bằng `draw_line` với `extent="segment"` và
  phụ thuộc task dựng H. Với yêu cầu tính tọa độ hay khoảng cách, thêm
  task `answer` dù người dùng không dùng từ “vẽ”.
