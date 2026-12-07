## Hình lập phương (cube)

- Tạo khối bằng `draw_cube` và `visual_dimension="3d"`. Với yêu cầu chỉ vẽ
  lập phương cạnh 5, task là
  `{"id":"cube","domain":"geometry","operation":"draw_cube","depends_on":[],"input":{"side_length":5}}`.
  `side_length` là số dương lấy trực tiếp từ đề. Backend dựng đủ tám đỉnh
  theo đúng cạnh. Khi chỉ cần một hình mẫu và đề chưa nêu cạnh, có thể
  chọn `side_length: 1` để minh họa. Ghi rõ đây là kích thước quy ước.
- Khi bài nêu tên đỉnh hoặc các task sau dùng đỉnh, khai báo `vertices`
  gồm bốn đỉnh đáy theo thứ tự quanh biên rồi bốn đỉnh tương ứng trên mặt
  trên. Ví dụ `["A","B","C","D","A'","B'","C'","D'"]`. Nếu đề chỉ cho
  chiều dài và tên đỉnh, dùng cả `side_length` và `vertices`.
- Khi có tọa độ đã cho hoặc cần dựng theo đối tượng trên canvas, giữ dữ
  kiện đó. Mỗi tên trong `vertices` phải có tọa độ 3D từ `coordinates`,
  canvas, task nguồn hoặc một phép dựng đã khai báo. Với cạnh a, tọa độ
  chuẩn của hai mặt là (0,0,0), (a,0,0), (a,a,0), (0,a,0) và bốn điểm
  tương ứng ở z=a. Kiểm tra thứ tự và ba phương cạnh vuông góc.
- Khi dựng nhiều hình trong cùng plan, đặt tên khác nhau cho các đỉnh
  thuộc những hình độc lập. Tái sử dụng tên khi đề xác định chúng là cùng
  một điểm. Nếu đề còn hỏi tính toán, thêm task `answer`.
- Với yêu cầu vẽ đường chéo khối, tạo task `draw_line` có `extent="segment"`,
  dùng đúng hai đỉnh đề nêu và phụ thuộc task `draw_cube`. Nếu đề hỏi công
  thức theo cạnh `a`, thêm task `answer` với mục tiêu công thức tổng quát và
  điều kiện `a > 0` trong `math_context`. Kích thước dùng để vẽ chỉ minh họa.
