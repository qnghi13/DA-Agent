# 30. Kiểm tra schema agent đọc, và gom biến thể chính tả

Câu hỏi ban đầu: agent đã đọc cấu trúc dữ liệu đủ tốt chưa, có nên đưa thêm mô tả cột,
relationships, profile vào schema không? Bài học: **đọc lỗi thật trước khi thêm ngữ cảnh**. Thứ
trông có vẻ hữu ích chưa chắc là thứ đang làm agent sai. (ADR 0056.)

## Phân tích lỗi trước, không đoán

- Lấy 48 câu sai hoặc bỏ qua của lần chạy `regression` mới nhất (+67), đọc SQL agent đã viết, rồi
  truy vấn thẳng dữ liệu đã build để tìm nguyên nhân thật. Không tốn tiền, vì không gọi model.
- Kết quả:

| Nhóm | Số câu |
|---|---|
| Không gom được các trạng thái cùng nghĩa (nhiều cách ghi "hoàn thành") | 15 |
| Logic nhiều bước (công nợ, tồn kho, quy đổi đơn vị) | 13 |
| Hiểu sai câu hỏi ("ca sáng" thành "cà phê") | 11 |
| Biến thể chính tả của tên sản phẩm | 3 |
| Kỳ thời gian, định dạng, cột bị ẩn | 6 |

- Một thước đo trực tiếp của việc đọc schema: trong 150 câu agent chỉ gọi sai tên cột 7 lần.
  Agent đọc schema khá tốt.
- Mô tả cột do model viết: 22% trống, 55% chỉ dịch lại tên cột, có chỗ sai (cột "CK", tức chiết
  khấu, được mô tả là "credit amount"). Thêm vào chỉ tốn token và có thể dẫn sai. Ý tưởng hợp lý bị loại
  nhờ số liệu, không nhờ tranh luận.

## Vì sao không dùng so khớp mờ (fuzzy matching)

- Cách dễ nghĩ tới là gom các tên gần giống nhau theo khoảng cách chỉnh sửa (edit distance).
- Đo trên dữ liệu dev: 425 cặp tên chỉ khác 1–2 ký tự. Chỉ 40 cặp là cùng một thứ ("500ml" và
  "500 ml"). Còn lại là hai thứ khác nhau: size M và L, ống D21 và D27, hai họ người chỉ khác
  một chữ ("Phạm" và "Phan").
- Gom nhầm thì lặng lẽ cộng hai sản phẩm vào nhau, tệ hơn nhiều so với bỏ sót. Đây là trade-off
  precision và recall: ở bước làm sạch dữ liệu, ưu tiên precision.

## Cách làm: so các giá trị trong cùng một cột (key collision)

- Không cần từ điển tiếng Việt. Mỗi giá trị được tính một **khoá**; hai giá trị cùng khoá là một.
  OpenRefine gọi cách này là "key collision clustering".
- **Khoá chính xác:** viết thường, bỏ mọi dấu cách, đặt dấu thanh cùng một cách ("hoà" và "hòa",
  "huỷ" và "hủy"). Cùng khoá thì luôn gom, về cách viết phổ biến nhất.
- **Khoá lỏng:** bỏ luôn mọi dấu. Một tên gõ **hoàn toàn không dấu** chỉ được gom khi có **đúng
  một** cách viết có dấu cùng khoá lỏng. "Le Van An" mà có cả "Lê Văn An" và "Lệ Văn An" thì
  không gom, vì code không đoán.
- Dấu thanh trong Unicode là ký tự kết hợp (combining): huyền U+0300, sắc U+0301, ngã U+0303,
  hỏi U+0309, nặng U+0323. Mũ, trăng, móc (â, ă, ơ, ư) đổi nguyên âm nên vẫn giữ trong khoá chính
  xác. Chữ `đ` không phải ký tự kết hợp, phải đổi sang `d` bằng tay.

## Ba tầng, mỗi tầng một người quyết định

1. **Code** gom những gì chắc chắn là một (tầng này, ADR 0056).
2. **Agent** quyết định khi một phép lọc text không ra dòng nào: tool gợi ý giá trị gần nhất (việc
   tiếp theo).
3. **Người dùng** quyết định phần còn lại trên màn hình duyệt, và có thể giữ nguyên một cột
   (`keep_spellings`). Model không đặt được trường này, giống `sensitive` ở ADR 0053.

## Thứ tự trong pipeline quan trọng

- Gom sau fill-down và trước dedupe. Hai dòng chỉ khác chữ hoa mà trùng mã đơn và số dòng là bản
  chép, nên dedupe phải thấy chúng là trùng.
- Luật loại dòng và kiểm tra trùng file vẫn đọc ô thô, nên không đổi hành vi.

## Đo thế nào

- Build lại 24 dev shop từ spec đã lưu bằng hai image: `HEAD` (đối chứng) và code mới. Không gọi
  model.
- Lần đầu bản đối chứng lỗi hết: host mới gửi trường `keep_spellings` sang sandbox cũ, và sandbox
  cũ từ chối trường lạ. Bài học: khi so hai phiên bản, cả host lẫn sandbox phải cùng phiên bản.
  Chạy bản đối chứng từ một `git worktree` của `HEAD`.
- Kết quả, không tốn tiền: 24/24 shop build được ở cả hai bản. 25 cột đổi, 89.570 ô được viết
  lại, bớt 1.053 giá trị trùng, không bảng nào đổi số dòng. Đọc tay 60 nhóm gom ngẫu nhiên: không
  nhóm nào gom nhầm.
- Chạy lại cả 407 câu SQL của lần chạy +67 trên hai bản: với cùng SQL, 4 câu sai thành đúng, không
  câu đúng nào đổi. Đây chưa phải điểm số, vì trên dữ liệu mới agent có thể viết SQL khác; muốn
  biết điểm thì phải chạy eval.
- Trên 8 shop v2 (không dùng khi thiết kế), code chỉ gom các mã bị đệm dấu cách không ngắt
  (`\xa0`): một shop có 18.453 mã đơn thành 16.563, nghĩa là gần 1.900 đơn từng bị tách đôi; một
  bảng lương có 680 mã nhân viên thành 300. Lỗi này lộ ra nhờ đo: bản đầu chọn cách viết phổ biến
  nhất làm chuẩn, mà đôi khi bản phổ biến nhất lại là bản có dấu cách thừa.

## Tầng 2: gợi ý "có phải ý bạn là" (ADR 0058)

- Khi `run_sql` ra kết quả rỗng và một bộ lọc text nêu một giá trị không có trong cột, code gửi kèm
  vài giá trị gần nhất, kèm số dòng. Agent tự chọn; code không sửa SQL.
- So khớp theo hai cách khác nhau: với `=`, so cả chuỗi (giống hệt sau khi bỏ dấu, chứa, rồi
  Jaro-Winkler); với `LIKE`, literal chỉ là một mảnh nên chỉ tìm giá trị **chứa** mảnh đó. Dùng
  Jaro-Winkler cho mảnh "da mi" từng gợi ý nhầm một tên khách hàng.
- Đo trên 57 câu rỗng của lần chạy +67 ($0): 38 câu có gợi ý, 24 chỉ đúng giá trị cần tìm, 14
  báo đúng là không có giá trị gần, không gợi ý nào sai.
