# 33. Phân tích số dư: model chọn phát sinh, code cộng đến hết ngày

Công nợ, tồn kho, phần còn lại của một lô hàng đều là **số dư**: cộng mọi phát sinh có dấu đến
hết một ngày. Trong lần `regression` +76, 8 trên 12 câu loại này chưa đúng, và 6 câu bỏ trống vì
hết token sau 7–9 lượt khám phá. Bài học: **khi model hay sai ở phần cơ học của một phép tính quen
thuộc, hãy tách phần ý nghĩa (model làm) khỏi phần số học (code làm).** (ADR 0060.)

## Hệ thống lớn làm thế nào

- Phần mềm kho (Odoo), sổ cái kế toán, báo cáo tuổi nợ (QuickBooks, Xero) đều lưu **phát sinh có
  dấu**: nhập là +, bán là −; tiền đơn là +, tiền trả là −. Số dư tại một ngày là tổng các phát
  sinh đến ngày đó.
- BI gọi loại này là *semi-additive measure*: cộng được theo khách, theo hàng, nhưng **không**
  cộng dồn theo thời gian như doanh thu (Power BI `CLOSINGBALANCE`, SSAS `LastNonEmpty`).
- Điểm chung: ý nghĩa nằm ở việc chọn phát sinh nào, còn phép cộng đến mốc là quy tắc cố định.

## Chia việc

- **Model**: viết một truy vấn trả mỗi dòng một phát sinh (ngày, số tiền có dấu, đơn hoặc mặt
  hàng, khách). Bỏ đơn COD hay đơn huỷ là quy tắc của cửa hàng, nằm trong tài liệu, nên model
  quyết.
- **Code**: cắt ở cuối ngày `as_of` (cột có giờ hay không đều đúng), cộng theo từng mục, chỉ giữ
  mục còn dư trên 0, cộng theo nhóm, chia tuổi nợ.
- Nhờ vậy code không biết gì về một cửa hàng cụ thể, nhưng vẫn loại được những lỗi cơ học mà
  model hay mắc: mốc cuối ngày, đếm, bù trừ.

## Vì sao chỉ giữ mục trên 0

- Một đơn trả thừa 20 nghìn không làm khách bớt nợ ở đơn khác. Nếu cộng thẳng mọi phát sinh của
  một khách, tổng có thể đúng về số học nhưng sai về nghĩa.
- Code tính số dư theo **mục** (đơn, lô) trước, bỏ mục âm (kèm ghi chú), rồi mới cộng theo
  **nhóm** (khách). Đây là cách báo cáo tuổi nợ làm: số dư mở của từng hoá đơn.

## Kiểm tra khả năng diễn đạt trước khi tốn tiền

- Trước khi cho model chạy thật, tôi tự viết SQL phát sinh cho 4 câu đang sai rồi chạy qua
  `balance` ($0). Cả 4 ra đúng đáp án: số khách còn nợ, top 3 khách nợ, nợ theo tuổi, lô gần hết
  hạn nhất.
- Bước này trả lời câu hỏi "công cụ có đủ để diễn đạt không?". Nó **không** trả lời câu hỏi "model
  có dùng đúng không?". Đó là hai câu hỏi khác nhau, nên đo riêng.

## Những gì test bắt được

- Test sandbox thật (Docker) báo lỗi ngay: Dockerfile copy từng file trong `storage/` riêng lẻ,
  và chưa có `balance.py`. Test đơn vị chạy trong tiến trình nên không thấy lỗi này. **Mỗi lớp
  ranh giới cần ít nhất một test đi qua nó thật.**
- Phá thử code (bỏ giới hạn số câu mỗi cửa hàng) mà test vẫn pass, tức là test quá yếu. Siết lại
  test cho đến khi nó bắt được lỗi.
- `at` là từ khoá trong DuckDB. Chỉ dẫn cho model không gợi ý tên cột này.
