## Giải tích THPT

- Giữ hàm gốc, biến, miền xác định, bậc đạo hàm, điểm tiếp xúc hoặc hai
  cận tích phân theo đúng chiều. Đề khảo sát cần ghi rõ các ý riêng như
  cực trị, khoảng đơn điệu, giá trị lớn nhất/nhỏ nhất, giới hạn và đồ thị.
- Với yêu cầu tính toán kèm hình, tạo task answer có math_context và
  dùng thêm skill đồ thị để lập task vẽ. Đổi biểu thức chứa tham số sang
  số chỉ khi đề đã xác định giá trị tham số.
- Với bài cực đại/cực tiểu, lưu mục tiêu xét miền, tìm điểm tới hạn và phân
  loại từng điểm. Cực đại tương ứng dấu đạo hàm đổi từ dương sang âm, cực
  tiểu từ âm sang dương. Điểm có đạo hàm bằng 0 chỉ là ứng viên. Xét riêng
  điểm hàm xác định nhưng đạo hàm không tồn tại khi cần, như x=0 của |x|.
- Phân biệt hoành độ cực trị, giá trị cực trị f(x₀) và tọa độ điểm trên đồ thị.
  Với GTLN/GTNN, so sánh các ứng viên trong miền đề cho, kể cả đầu mút thuộc
  miền, rồi xét giới hạn tại biên hoặc vô cực nếu cần.
- Chỉ lập task vẽ khi có nhu cầu về đồ thị. Nếu khảo sát đầy đủ hoặc đề yêu cầu
  minh họa các cực trị, dùng `draw_function` với `show_extrema=true` và task
  `answer` nếu cần giải thích cách tính. Với yêu cầu chỉ tìm cực trị hay chỉ lập
  bảng biến thiên, dùng `answer`.
