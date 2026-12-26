# 38. Kiểm định thống kê

Người dùng hay hỏi "khác biệt này có thật không, hay chỉ là ngẫu nhiên?". SQL không trả lời được, vì
DuckDB không có hàm kiểm định. Bài học: **code chọn phép thử an toàn, nêu độ lớn trước p-value, và
khi hai phép thử trái nhau thì nói ra thay vì chọn hộ.** (ADR 0065.)

## Vì sao mặc định là Welch

- Phép t-test của Student giả định các nhóm có độ phân tán bằng nhau. Dữ liệu thật hiếm khi như vậy.
- Welch không cần giả định đó, và gần như không thua kém khi độ phân tán thật sự bằng nhau.
- Cách "kiểm tra phương sai trước rồi mới chọn phép thử" nghe hợp lý, nhưng các tác giả của bài báo
  về Welch khuyên không nên làm. Dùng Welch ngay từ đầu.

## Nêu độ lớn trước p-value

- p-value trả lời "có khó là ngẫu nhiên không?", không trả lời "có đáng quan tâm không?".
- Với 100.000 đơn hàng, chênh lệch 21 đồng cũng có thể "có ý nghĩa thống kê". Nếu chỉ đưa p-value,
  người đọc dễ tưởng đó là khác biệt lớn.
- Chiều ngược lại cũng nguy hiểm: p-value lớn nghĩa là dữ liệu **chưa cho thấy** khác biệt, không
  phải hai nhóm bằng nhau. Vì vậy câu trên web do code viết, không để model tự diễn đạt.

## Cho model chọn, nhưng không cho nó giấu

- Nếu đề yêu cầu ANOVA thì phải chạy ANOVA. Nhưng một tham số tự do cũng mở đường cho model điền sai,
  hoặc chọn phép cho ra p-value đẹp.
- Giải pháp: phép mặc định luôn chạy cạnh phép được nêu tên. Khi hai kết luận trái nhau, cả hai
  p-value hiện ra cho người dùng.
- Một chi tiết dễ sót: bước kiểm tra số chỉ đọc phần tóm tắt, không đọc ghi chú. Nếu p-value thứ hai
  chỉ nằm trong ghi chú, một câu trả lời đúng có thể bị chặn vì "số không có nguồn".

## Kiểm tra đáp án với chi phí 0 đồng

- Trước khi viết code, 14 câu hỏi được chạy thẳng bằng scipy. 13 đáp án khớp, nên ta biết phương pháp
  đúng và biết mức tăng tối đa.
- Đáp án còn lại ghi "phân phối chuẩn" trong khi mọi phép thử đều bác bỏ. Benchmark cũng có lỗi, nên
  đừng sửa code để khớp một đáp án sai.
- Bước này cũng lộ ra một lỗi của thư viện (`kstest` với `args`) trước khi nó thành lỗi của ta.

## Trường hợp biên quan trọng hơn công thức

- Welch ANOVA chia cho phương sai của từng nhóm. Một kênh không có đơn hủy nào có phương sai 0, và
  kết quả thành NaN. Đây là dữ liệu bình thường, không phải dữ liệu lạ.
- Cách chữa đầu tiên là quay về ANOVA cổ điển, và nó sai. Reviewer mô phỏng các nhóm có trung bình
  bằng nhau: chỉ cần một nhóm nhỏ xíu không biến thiên, 48% số lần báo "khác biệt thật". Phép
  Brown-Forsythe giữ con số này ở 5%. **Đường lui cũng phải an toàn như đường chính.**
- Mann-Whitney so sánh thứ hạng, không so sánh trung bình. Vài đơn rất lớn có thể khiến nhóm có thứ
  hạng thấp hơn lại có trung bình cao hơn, nên câu trả lời phải nói bằng trung vị.
- Khoảng thời gian (INTERVAL) đọc thành số sẽ ra nano giây, còn ô trống thành số nguyên nhỏ nhất.
  Code từ chối và chỉ cách đổi ra phút.
- Query đã lấy trung bình sẵn chỉ còn một dòng mỗi nhóm, nên không còn gì để kiểm định. Code từ chối
  và nói rõ cần trả từng dòng gốc.

## Điều chưa giải quyết

- Nếu query nối bảng làm một đơn lặp lại theo từng dòng hàng, số quan sát bị thổi phồng và p-value
  nhỏ hơn thực tế. Bước kiểm tra nối bảng hiện chỉ nhìn các phép SUM, AVG, COUNT nên chưa bắt được.
- Chưa chạy với model thật, nên chưa biết agent có gọi đúng loại phân tích mới hay không.
