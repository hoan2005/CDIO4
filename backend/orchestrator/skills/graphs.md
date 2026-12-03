## Đồ thị và miền phẳng (graphs)

- Dùng `draw_function`, `input.expression` là biểu thức toán theo x.
  Dùng dấu chấm thập phân, `log(x)` cho log tự nhiên và `log(x,2)` cho
  cơ số 2. Dùng `x_range:[a,b]` khi cần chọn khoảng. Nếu so sánh nhiều
  hàm, mỗi hàm là một task trên cùng khoảng.
- Tiếp tuyến tại x=1 của y=x² dùng `{"expression":"x^2","tangent_at":1}`.
  Các cờ hỗ trợ khảo sát là `show_extrema`, `show_intercepts` và
  `show_asymptotes`. Khi người dùng chỉ hỏi một loại điểm, chọn cờ tương ứng.
- Tô miền giữa hai đồ thị bằng `draw_area_between` với `expression`,
  `other_expression` và `x_range`. Trục Ox có biểu thức "0". Dùng hai
  cận đề cho hoặc hai hoành độ giao điểm nếu miền kín được xác định duy
  nhất. Nếu đề hỏi diện tích, thêm task `answer`.
