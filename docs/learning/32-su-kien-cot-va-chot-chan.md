# 32. Sự kiện về cột và chốt chặn bằng code: cho agent thấy điều dữ liệu đã biết

Sau ba bước sửa dữ liệu (gộp chính tả, nhóm trạng thái, gợi ý giá trị), lần `regression` còn 42
câu chưa đúng. Đọc từng câu thì thấy khoảng 8 câu sai theo những cách mà **code nhìn thấy được trên
mọi bộ dữ liệu**, không cần hiểu nghiệp vụ. Bài học: **trước khi thêm ngữ cảnh do model viết, hãy
xem dữ liệu đã tính sẵn những gì mà agent chưa được thấy.** (ADR 0059.)

## Mô tả bằng chữ không đủ, con số thì đủ

- Bảng `sales` của một shop đã có mô tả "Sales transaction line", nhưng agent vẫn đếm đơn huỷ
  bằng `SUM(CASE ... THEN 1)`, tức là đếm dòng hàng, nên tỉ lệ ra gần gấp đôi.
- Build report đã có `distinct` cho từng cột từ lâu (ADR 0034), chỉ là prompt không đọc. Giờ
  schema ghi `order_id:VARCHAR 14992 distinct` trong bảng 33.332 dòng: model thấy ngay mã đơn
  lặp lại.
- Đây cũng là điều các hệ thống text-to-SQL làm: đưa khoá chính, số giá trị khác nhau vào schema,
  vì một con số khó hiểu sai hơn một câu mô tả.

## Giá trị giữ chỗ: kiểm tra quy tắc trên dữ liệu chưa thấy

- "Khách lẻ" không phải một khách hàng, nhưng nó chiếm 40% số dòng nên luôn đứng đầu bảng xếp
  hạng khách.
- Quy tắc đầu tiên, "giá trị đầu gấp 10 lần giá trị thứ hai", bắt được 8 shop dev và trông rất
  đẹp. Đến khi chạy trên public test v2 thì không bắt được shop nào: ở đó khách lẻ được viết ba
  cách ("vãng lai", "k.lẻ", "khách vãng lai"), mỗi cách khoảng 13%, nên không cách nào gấp 10
  lần cách kia. Xem lại dev thì thấy 4 shop cũng bị như vậy ("Khách lẻ", "kl", "lẻ").
- Quy tắc mới so mỗi giá trị với **giá trị thứ năm**. Giá trị giữ chỗ gấp ít nhất 19,7 lần, còn
  giá trị thật phổ biến như đơn vị "gói" hay phiếu nhập đầu tiên chỉ gấp 7–10 lần. Ngưỡng 15 nằm
  giữa hai mức đó.
- Có hai bài học. Thứ nhất, **một con số đẹp trên dữ liệu dev chưa chứng minh được gì**: phải
  chạy trên dữ liệu chưa thấy. Thứ hai, sau khi đã sửa theo v2 thì v2 không còn là dữ liệu chưa
  thấy cho quy tắc này nữa, và phải ghi rõ điều đó vào ADR.
- Một lỗi nhỏ cũng đáng nhớ: lúc đầu tôi tính sai biên còn 24 lần. Test dùng đúng số liệu thật
  của biz_117 nên bắt được ngay (19,7 lần, dưới ngưỡng 20 đã chọn). **Dùng số thật trong test, đừng
  dùng số tròn.**

## Chốt chặn bằng code: nhắc, không sửa hộ

- `timestamp <= '2026-08-14'` so với nửa đêm, nên bỏ mất phần còn lại của ngày 14 (68 dòng ở một
  shop). Code đọc SQL bằng sqlglot và **ghi chú vào kết quả**, chứ không tự viết lại SQL. Nếu
  code tự sửa, người dùng không biết truy vấn đã bị đổi, và có lúc ý định thật lại khác.
- Câu trả lời dạng chữ "2025-01-30" được đổi sang kiểu `date`, vì giá trị đó không thể hiểu theo
  cách nào khác. Riêng `1/2/2025` thì giữ nguyên, vì không biết ngày hay tháng đứng trước.
- `number` cho câu hỏi có "%" thì verify **trả về một lần**, không tự đổi sang `percent`, vì
  0,0116 có thể là phân số.

## Chỉ trả về một lần

- Mọi chốt chặn có thể sai đều chỉ trả về tối đa một lần mỗi lượt. Nếu model vẫn giữ câu trả lời,
  câu đó được chấp nhận.
- Lý do: verify trả về mãi thì lượt chạy hết số lần sửa rồi bỏ trống. Một chốt chặn dễ báo nhầm
  không được phép biến câu đúng thành câu bỏ trống.
- "Một lần" vẫn chưa đủ, và lỗ hổng này do reviewer độc lập tìm ra. Nếu câu trả lời đến khi đã
  hết lượt sửa, hoặc ở lượt cuối, thì chốt chặn vẫn trả về, nhưng model không còn cơ hội trả lời
  lại, nên câu trả lời bị bỏ. Cách sửa: chốt chặn chỉ chạy khi còn ít nhất một lần sửa và hai
  lượt. **Một bất biến viết trong tài liệu cần có test ở đúng biên của nó:** ở đây là
  `max_repairs=0` và lượt cuối.
- Cũng nhờ review: một truy vấn đúng, `CAST(ts AS DATE) AS ts` trong CTE, từng bị đánh dấu vì
  code tra tên cột trên cả cây SQL. Giờ code tra trong đúng câu SELECT chứa phép so sánh.

## Đo trước khi tốn tiền

- Chạy lại các SQL và câu trả lời đã lưu của lần +76 tốn $0. Ghi chú cột có giờ chạm 3 câu, cả 3
  đều là câu sai. Kiểm tra kiểu bắt đủ 3 câu sai kiểu. Không câu đúng nào bị chạm.
- Phần schema (đếm dòng thành đếm đơn, bỏ khách lẻ) chỉ đo được khi model chạy thật, nên cần một
  lần chạy agent.
