# 35. Phân tích sâu: lập kế hoạch, chia phần, mỗi phần một run có kiểm tra

Câu hỏi mở như "Tình hình kinh doanh thế nào?" không có một con số trả lời. Cần vài câu trả lời
(tổng và mức thay đổi, thay đổi ở đâu, xu hướng, ngày bất thường), rồi một báo cáo ngắn gom lại.
Bài học: **khi gom nhiều câu trả lời thành một báo cáo, đừng bỏ phần kiểm tra của từng câu. Hãy
để mỗi phần là một run đầy đủ, và để code kiểm tra báo cáo dựa trên các phần.** (ADR 0062.)

## Ai làm gì

- **Lập kế hoạch:** một lần gọi model chia câu hỏi thành 1 đến 6 phần. Code kiểm tra số phần, độ
  dài, câu lặp, và loại phân tích. Không lập được kế hoạch thì dùng chính câu hỏi làm một phần.
- **Trả lời từng phần:** mỗi phần là một run bình thường, có đủ verify, repair, chốt chặn, và
  phân tích cố định. Phần sau thấy câu trả lời của các phần trước, nên có thể đào sâu vào điều phần
  trước tìm ra.
- **Viết báo cáo:** một lần gọi model viết tóm tắt, mỗi phần một nhận xét, và một câu về điều dữ
  liệu không cho biết. Model chỉ được chép số, không được tính số mới.
- Đây là mẫu orchestrator và worker của Deep Research, nhưng worker ở đây là graph đã được kiểm
  tra kỹ, không phải một agent mới.

## Kiểm tra số trong văn bản

- Câu trả lời có cấu trúc (số, bảng) thì dễ kiểm tra. Báo cáo là văn bản, nên code phải tự đọc
  số: "82,4 tr", "1.234.567", "18%". Một số có thể đọc theo hai cách ("1,234" là 1,234 hoặc 1234),
  và chỉ cần một cách khớp.
- Ngày, tháng, năm, và khoảng thời gian ("12 tháng") không phải số liệu, nên được bỏ qua.
- Số nào không có trong kết quả của các phần thì gửi lại cho model sửa một lần. Vẫn sai thì code tự
  viết báo cáo dự phòng từ câu trả lời của từng phần. Thà báo cáo khô còn hơn báo cáo bịa.
- Phép kiểm tra cố ý dễ dãi (không so dấu, không so đơn vị). Nó bắt số bịa, chứ không bắt số thật
  gắn sai ý. Vì vậy mỗi phần luôn mở ra xem được.

## Chạy lâu thì phải chạy tiếp được

- Phân tích sâu chạy vài phút, nên worker có thể chết giữa chừng. Graph sâu dùng cùng checkpointer
  Postgres với run, và mỗi phần có thread riêng. Chạy lại thì không lập lại kế hoạch, không chạy
  lại phần đã xong, và phần đang dở tiếp tục từ bước cuối của nó.
- Provider lỗi tạm thời không được coi là "kế hoạch hỏng": lỗi được đẩy lên để job thử lại. Nếu
  không làm vậy, một lần mạng chập chờn sẽ biến kế hoạch 5 phần thành 1 phần mãi mãi.
- Hết tiền hoặc hết giờ thì bỏ các phần còn lại nhưng vẫn viết báo cáo từ những gì đã có. Người
  dùng bấm dừng thì dừng hẳn, không viết báo cáo.

## Kết quả vẫn là một run

- Báo cáo là câu trả lời dạng văn bản. Các bước và truy vấn của mọi phần được nối lại, và khoá
  `deep` ghi phần nào sở hữu đoạn nào. Nhờ vậy huỷ, đánh giá, xuất dữ liệu, báo cáo HTML, và bộ
  nhớ hội thoại chạy được mà không phải sửa.

## Bài học từ lần chạy thật

- Lần chạy đầu, 2 trên 5 báo cáo rơi về bản dự phòng vì **bộ kiểm tra sai**, không phải vì model
  bịa. Một lần, model viết "5 753 750" (dấu cách ngăn hàng nghìn). Lần kia, model nói một phần
  "không đủ dữ liệu", mà code lại cấm. Cassette ghi lại câu trả lời của model, nên sửa xong có thể
  chấm lại miễn phí.
- Một báo cáo nêu số thật nhưng **sai trọng tâm**: nó dựa vào kết quả của một phần chưa trả lời
  xong. Bài học: chỉ phần nào có câu trả lời mới được trích, và phần chưa xong không gửi số cho
  model viết báo cáo.
- Kiểm tra số không bắt được **nhận định không có số**. Ví dụ "tăng nhẹ so với quý trước" trong
  khi dữ liệu không có quý trước. Prompt đã cấm, nhưng đó chỉ là prompt. Người dùng vẫn cần mở
  từng phần để đối chiếu.
