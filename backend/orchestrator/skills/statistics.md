## Biểu đồ thống kê (statistics)

- Với biểu đồ tần số của số liệu ghép nhóm, dùng `draw_histogram` với
  `input.groups=[[lower,upper,frequency],...]`. Giữ thứ tự các khoảng lớp
  và tần số của đề. Nếu còn yêu cầu tính trung bình, trung vị hoặc xác
  suất, thêm task `answer` và bật `needs_symbolic_compute`.
- Khi đề chỉ cho bảng rồi hỏi một đại lượng, lập task `answer` theo đúng
  đại lượng được hỏi và giữ nguyên bảng. Với phương sai và độ lệch chuẩn
  của mẫu ghép nhóm, dùng giá trị đại diện là trung điểm mỗi nhóm và tần số
  của nhóm. Nếu mọi tần số được nhân cùng một hệ số dương, các tần suất
  tương đối, trung bình, phương sai và độ lệch chuẩn giữ nguyên.
