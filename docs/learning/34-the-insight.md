# 34. Thẻ insight: model gọi tên vai trò, code quét và xếp hạng

Người không làm dữ liệu thường không biết nên hỏi gì. Thẻ insight đưa ra vài phát hiện ngay khi bộ
dữ liệu sẵn sàng, ví dụ "doanh thu tháng 10 giảm 12%, chủ yếu ở chi nhánh Q1", kèm một nút để hỏi
tiếp. Bài học: **muốn quét dữ liệu một cách có hệ thống, trước hết phải biết cột nào là chỉ số. Đó
là phần cần phán đoán, phần còn lại là thống kê cố định.** (ADR 0061.)

## Ba câu hỏi trước khi quét

- **Bảng nào, ngày nào, chỉ số nào?** Code không đoán được chắc chắn: cột tiền có thể là đơn giá,
  cột ngày có thể là ngày giao. Một lần gọi model trả lời các câu này, và code kiểm tra từng tên với
  bản build.
- **Đơn nào được tính?** Dùng lại nhóm trạng thái (ADR 0057). Model chọn nhóm theo tài liệu của
  cửa hàng; code biến lựa chọn đó thành điều kiện lọc.
- **Tách theo chiều nào?** Tối đa 4 cột chữ, như chi nhánh, kênh, nhóm hàng.
- Vai trò được lưu trong spec, nên mọi lần build lại không cần gọi model nữa. Đây là cách Tableau
  Pulse làm: định nghĩa chỉ số trước, tìm insight sau.

## Thà ít thẻ còn hơn thẻ nhiễu

- Mỗi loại thẻ có ngưỡng: tháng thay đổi ít nhất 10%, xu hướng phải có ý nghĩa thống kê, ngày bất
  thường phải lệch rất xa. Tối đa 3 thẻ, xếp theo điểm.
- Shop tổng hợp dạy một bài cụ thể. Ngưỡng 3,5 của phép tìm ngoại lai bắt được cả các ngày tháng 12
  (bán chạy theo mùa) bên cạnh một ngày đột biến thật. Quy tắc "1–5 ngày" thấy 6 ngày nên bỏ cả
  thẻ, mất luôn ngày đột biến thật. Thẻ cần ngưỡng **khắt khe hơn** phép phân tích (|z| ≥ 6): phân
  tích cho người đang hỏi có thể rộng tay, còn thông báo tự động thì phải chắc.
- Ngưỡng này được đặt sau khi xem dữ liệu tổng hợp, và ADR ghi rõ điều đó. Dữ liệu thật sẽ là phép
  thử tiếp theo.

## Không ai viết số ngoài code

- SQL do code viết từ các tên đã kiểm tra, có ngoặc kép. Không có chữ nào của model trở thành SQL.
- Lời trên thẻ là mẫu song ngữ trên web, dùng lại các tiêu đề phân tích đã có. Model không viết
  câu chữ.
- Nếu bất kỳ bước nào lỗi, bộ dữ liệu chỉ không có thẻ, chứ không bị đánh dấu là lỗi.

## Kiểm tra bằng dữ liệu cài sẵn đáp án

- Shop tổng hợp có các hiệu ứng biết trước. Thẻ tìm lại được tháng 10 giảm do Q1 và ngày đột biến
  21/02, và không ra thẻ nào sai.
- Hiệu ứng "đồ uống tăng đều" không thành thẻ vì bản đầu chỉ quét tổng. Một thẻ trống đúng lúc tốt
  hơn một thẻ bịa.
