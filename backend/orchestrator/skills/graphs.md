## Đồ thị và miền phẳng (graphs)

- Dùng `draw_function`, `input.expression` là biểu thức toán theo x.
  Dùng dấu chấm thập phân, `log(x)` cho log tự nhiên và `log(x,2)` cho
  cơ số 2. Dùng `x_range:[a,b]` khi cần chọn khoảng. Nếu so sánh nhiều
  hàm, mỗi hàm là một task trên cùng khoảng.
- Tiếp tuyến tại x=1 của y=x² dùng `{"expression":"x^2","tangent_at":1}`.
- Nếu cần đánh dấu các điểm cực đại/cực tiểu trên đồ thị, dùng
  `input.show_extrema=true` để backend tính và đặt nhãn trên cùng đồ thị.
  Ví dụ vẽ y=x³−3x và đánh dấu cực trị dùng `draw_function` với
  `{"expression":"x^3-3*x","x_range":[-3,3],"show_extrema":true}`.
  Backend đánh dấu các cực trị trơn tìm được của đa thức và phân thức trong
  khoảng vẽ. Chọn khoảng đủ rộng để thấy hai phía của mỗi cực trị cần minh họa.
  Giữ nguyên khoảng nếu đề đã cho. Với hàm khác, marker tự động có thể không đầy
  đủ. Nếu đề còn hỏi tính hoặc chứng minh, dùng thêm `answer` để xét trực tiếp.
- Dùng `show_intercepts=true` để hiện giao điểm với trục, `show_asymptotes=true`
  để hiện tiệm cận của phân thức. Với khảo sát và vẽ đa thức/phân thức, chọn các
  cờ phù hợp với những đặc điểm cần giải thích. Với yêu cầu chỉ vẽ đường cong hoặc
  chỉ vẽ tiếp tuyến, bật thêm cờ khi đề cần đúng đặc điểm đó.
- Chỉ vẽ các đặc điểm theo miền xác định. Điểm uốn có tiếp tuyến ngang, điểm
  khuyết và tiệm cận đứng không phải là điểm cực trị. Mút của khoảng vẽ
  không tự tạo ra cực trị của hàm số.
- Tô miền giữa hai đồ thị bằng `draw_area_between` với `expression`,
  `other_expression` và `x_range`. Trục Ox có biểu thức "0". Dùng hai
  cận đề cho hoặc hai hoành độ giao điểm nếu miền kín được xác định duy
  nhất. Nếu đề hỏi diện tích, thêm task `answer`.
