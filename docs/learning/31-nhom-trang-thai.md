# 31. Nhóm trạng thái: quyết định một lần lúc chuẩn bị dữ liệu, không quyết lại mỗi câu hỏi

Shop ghi một trạng thái theo nhiều cách: "Thành công", "đã lấy", "Đã hoàn thành" đều là đơn đã
xong; "Không giao được" là đơn huỷ. Agent thấy đủ các giá trị, prompt cũng dặn tự quyết giá trị
nào nghĩa là gì, nhưng vẫn sót và sai 15 câu trong lần phân tích lỗi. Bài học: **một quyết định
lặp lại ở mọi câu hỏi nên được đưa lên bước chuẩn bị dữ liệu, làm một lần, có kiểm tra và có
người duyệt.** (ADR 0057.)

## Vì sao không để agent tự gom

- Agent quyết lại ở mỗi câu, nên câu này gom đúng, câu sau sót "đã lấy". Kết quả không nhất quán
  giữa các lần chạy.
- Ở bước chuẩn bị, quyết định được làm một lần, code kiểm tra được, người dùng duyệt được, và
  mọi câu hỏi sau đều dùng chung.
- Đây cũng là cách của semantic layer (LookML, Cube): ánh xạ mã thô sang nhãn có nghĩa nằm trong
  định nghĩa dữ liệu, không nằm trong từng câu truy vấn.

## Bộ nhãn cố định thay vì để model tự đặt tên

- Năm nhãn: `completed`, `in_progress`, `cancelled`, `returned`, `other`. Model chỉ được chọn
  trong bộ này.
- Lợi ích: code kiểm được (mỗi giá trị đúng một nhãn, nhãn hợp lệ, ít nhất hai nhãn thật), các lần
  chạy so được với nhau, và prompt của agent dùng một từ vựng chung cho mọi shop.
- `other` là lối thoát: model không chắc thì gán `other` thay vì đoán.
- Nhãn chỉ nói **ý nghĩa**, không nói **có tính hay không**. Doanh thu có tính đơn đang giao hay
  không vẫn do tài liệu và định nghĩa chỉ số quyết định.

## Một bước nhỏ riêng, không nhét vào lần đề xuất spec

- Prompt đề xuất spec đã dài và làm nhiều việc (kiểu cột, luật loại dòng, quan hệ). Thêm việc vào
  đó có thể làm hỏng phần khác của model 20B, và phải đo lại mọi thứ.
- Bước riêng chỉ gửi các cột ứng viên và giá trị của chúng (sau khi đã gom chính tả), nên prompt
  nhỏ, đo riêng được, và hỏng thì dataset vẫn dùng được như cũ.

## Giữ nguyên prompt của các run khác

- Có một test băm toàn bộ request của một run để bảo vệ baseline eval. Sửa câu dặn chung về trạng
  thái làm đổi mã băm, tức là đổi hành vi của mọi run.
- Cách làm: giữ nguyên câu cũ, chỉ **thêm** đoạn hướng dẫn khi dataset có nhóm. Run không có nhóm
  gửi đúng những byte như trước, nên baseline cũ vẫn so được.

## Đo trước, nhãn tay viết trước khi chạy model

- Viết nhãn đúng cho mọi cột ứng viên của 24 dev shop trước lần chạy đầu: 24 cột trạng thái (115
  giá trị) và 82 cột không phải trạng thái (đơn vị, kênh bán, ngày lễ, phương thức thanh toán…).
  Viết sau khi thấy kết quả thì dễ vô tình chép theo model.
- Ba thước đo: giá trị gán đúng, cột trạng thái tìm thấy hoặc bỏ sót, cột không phải trạng thái bị
  gán nhầm; thêm độ nhất quán qua ba lần chạy.
- Kết quả, ba lần chạy `gpt-oss-20b` trên 24 dev shop: 115/115 giá trị đúng, 24/24 cột trạng
  thái tìm thấy, không cột nào khác bị gán nhầm, cả ba lần cho cùng một ánh xạ; mỗi shop một lệnh
  gọi, $0.0038 một lần chạy.
- Đọc kết quả cho đúng: định nghĩa nhãn được viết khi đã biết các shop này (ví dụ "đã lấy", "không
  giao được"), nên đây là mức trần trên dữ liệu quen. Dữ liệu người dùng mới mới là phép thử thật.
- Một prompt nhỏ, một việc, đầu ra bị ràng buộc trong một bộ nhãn cố định: model 20B làm tốt việc
  mà nó làm sai khi phải tự quyết trong lúc trả lời câu hỏi.

## Dữ liệu mới tìm ra hai lỗi mà dữ liệu quen không thấy

- Trên 8 shop mới của public test v2, hai shop không có cột trạng thái: trạng thái nằm trong cột
  **ghi chú**, chỉ ghi khi đơn huỷ, trả hoặc đang giao. Đơn bình thường để **trống**. Bản đầu coi ô
  trống là "không có nhóm", nên lọc `completed` sẽ ra 0 đơn ở một tiệm bánh có 25.021 dòng bình
  thường. Sửa: ô trống là một giá trị model được gán nhãn, có kèm số dòng trống; README của shop
  nói rõ nghĩa của nó.
- Model đôi khi trả lời **rỗng** (khoảng 1/5 lần gọi ở một shop). Gửi lời nhắc sửa cho một câu trả
  lời rỗng không giúp gì; hỏi lại đúng câu cũ thì được.
- Một từ lóng ("bom hàng": khách không nhận hàng COD) nhập nhằng giữa huỷ và trả. Không sửa định
  nghĩa theo kết quả v2, vì như vậy v2 không còn là dữ liệu kiểm tra độc lập; người dùng sửa nhãn
  trên màn hình duyệt.
- Sau hai sửa đổi: v2 đạt 16–17/17 giá trị, đủ 3/3 cột, không cột nào khác bị gán nhầm; dev vẫn
  115/115.
