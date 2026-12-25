# 37. Đọc số và ngày theo từng cột

Benchmark thứ hai (ghi chú 36) cho thấy ingestion đọc số theo kiểu Việt Nam: `12.345` thành mười
hai nghìn, kể cả trong file tiếng Anh. Bài học: **đừng đoán cách đọc từng ô; hãy để cả cột chứng
minh. Khi bằng chứng mâu thuẫn, giữ cách cũ và để trống còn hơn đoán sai.** (ADR 0064.)

## Bằng chứng trước, đoán sau

- Một giá trị như `12.345` đọc được hai cách, nên một mình nó không nói gì. Nhưng `18.27`,
  `1,234,567` hay `0.125` chỉ đọc được một cách: dấu `.` là dấu thập phân. Tương tự, `2,5` và
  `1.350.000` chứng minh dấu `,`.
- Code đếm các giá trị như vậy trên **mọi dòng** của cột, không phải 5 mẫu như model thấy.
- Cột không có bằng chứng nào thì mượn dấu của các cột khác trong cùng dataset, nếu các cột đó
  thống nhất. Một file thường được viết theo một quy ước.
- Cách DuckDB dò CSV cũng vậy: thử các định dạng ngày rồi giữ định dạng khớp với cả cột.

## Vì sao số tròn nghìn không bao giờ mượn

- Ở Việt Nam, `22.000` là hai mươi hai nghìn. Chương trình máy tính khi ghi số thập phân thường
  bỏ số 0 ở cuối, nên `22.000` gần như luôn là số tròn nghìn.
- Nếu cột `22.000, 35.000` mượn dấu `.` từ cột khác, nó sẽ thành 22 và 35. Sai lặng lẽ, không
  báo lỗi.
- Reviewer cuối tìm ra hai lỗ hổng: giá `49.900` (không tròn nghìn) và `49.900đ` vẫn mượn được
  dấu `.` và thành 49,9. Quy tắc được nới: mọi nhóm ba chữ số **kết thúc bằng 0** đều coi là
  giá Việt Nam, và giá có hậu tố (`đ`, `k`, `tr`) luôn đọc theo cách cũ. 24 shop thật không lộ
  lỗi này vì không có cột nào như vậy, nên một reviewer đọc code bằng con mắt mới vẫn cần thiết.
- Cái giá: một file khoa học ghi cố định 3 chữ số thập phân (`14.000`, `27.450`) vẫn bị đọc sai
  ở 9 cột. Chấp nhận, vì sai một file benchmark rẻ hơn sai dữ liệu bán hàng của người dùng.
- Có một ngoại lệ tổng quát: không ai viết 500 thành `0.500`, nên `0.ddd` là bằng chứng của dấu
  thập phân. Quy tắc này tìm ra trên dev và được kiểm tra lại trên dữ liệu Việt Nam.

## Sai lặng lẽ tệ hơn để trống

- Khi model chọn "ngày trước tháng" cho dữ liệu tháng trước, `11/14/2015` không parse được (để
  trống), nhưng `11/03/2015` lại parse thành 10 tháng 2. Một nửa cột sai mà không ai biết.
- Bây giờ giá trị của cột quyết định: có số 13–31 ở vị trí đầu thì là ngày trước, ở vị trí hai
  thì là tháng trước. Không có bằng chứng thì vẫn theo spec.
- Dạng mới chạy **sau** các dạng cũ và chỉ nhận năm 4 chữ số, vì `%Y/%m` đọc `2/1` (ngày 2 tháng
  1) thành tháng 1 năm 2. Test cũ bắt được lỗi này ngay.

## Build lại với chi phí 0 đồng là test hồi quy

- Spec đã lưu không đổi, prompt không đổi, nên có thể build lại mọi dataset mà không gọi model.
  Hai image sandbox (code cũ và code mới) build từ cùng spec, rồi so sánh từng giá trị.
- Kết quả: 24 shop Việt Nam, 1.180 cột, **0 giá trị thay đổi**. Đây là bằng chứng mạnh hơn mọi
  unit test, vì nó chạy trên dữ liệu thật mà hệ thống được xây cho.
- So với bản build cũ đã lưu thì không được: chúng được build bằng code của nhiều tuần trước, nên
  sự khác biệt sẽ lẫn các thay đổi khác vào.

## Đọc kết quả một lần chạy

- Dev tăng từ 53 lên 69/118, test từ 54 lên 77/139. Agent và prompt giữ nguyên.
- Một lần chạy có nhiễu, nhưng cách các câu thay đổi kết quả cho biết nhiều hơn tổng số: 20 câu
  được và 4 câu mất đều nằm ở file có cột được sửa, còn 38 câu ở file khác không đổi câu nào.
- Bước định dạng lại cũng được tách riêng: chấm lại run 1 bằng reformat v2 cho thấy nó chỉ đóng
  góp +7 trong +46 câu.
