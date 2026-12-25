# 36. Benchmark thứ hai: InfiAgent-DABench

Mọi điểm số trước đây đều đo trên DataMate, tức số liệu bán hàng của shop Việt Nam. Một agent tự
nhận là "phân tích được mọi file tải lên" mà chỉ được đo trên một lĩnh vực thì chưa chứng minh được
điều đó. Bài học: **muốn biết hệ thống tổng quát đến đâu, hãy đo nó trên dữ liệu nó chưa từng được
làm cho hợp, và giữ agent nguyên như cũ khi đo.** (ADR 0063.)

## Vì sao chọn InfiAgent-DABench

- Benchmark này công khai (ICML 2024), có 257 câu hỏi trên 52 file CSV tiếng Anh, thuộc nhiều lĩnh
  vực: tài chính, y tế, dân số, năng lượng, khoa học...
- Đáp án là dạng đóng `@name[value]`, nên chấm bằng code được, không cần LLM làm giám khảo.
- Có bảng xếp hạng sẵn (gpt-4 79%, gpt-3.5 61%, claude-2.1 47%...), nên con số của mình có chỗ
  để đặt cạnh.

## Vì sao chia dev/test theo file

- Nếu chia theo câu hỏi, dev và test sẽ dùng chung file. Khi đó, sửa một lỗi đọc file mà mình thấy
  trên dev cũng sửa luôn câu test của file ấy. Điểm test tăng, nhưng đó là rò rỉ chứ không phải
  tổng quát hóa.
- Chia theo file thì một bản sửa học được từ dev chỉ giúp test nếu nó đúng với file lạ.
- Bản chia được cố định (seed 20261223) trước khi nhìn thấy kết quả nào. Với tập test, mình chỉ
  xem con số tổng hợp, không bao giờ đọc trace hay câu trả lời từng câu.

## Vì sao cần thêm một bước định dạng lại

- Agent trả lời bằng số, bảng, hoặc văn bản. Benchmark lại so chuỗi `@name[value]` theo đúng
  từng ký tự.
- Paper cũng làm như vậy: một lần gọi gpt-3.5 định dạng lại câu trả lời của mọi model. Theo paper,
  bỏ bước này thì gpt-4 mất khoảng 6 điểm.
- Bước định dạng của mình không thấy dữ liệu và không thấy đáp án, nên không thể tự tính ra câu
  trả lời. Phiên bản của nó được khóa trước lần chấm đầu tiên.
- Bộ chấm tách lỗi "định dạng" khỏi lỗi "sai giá trị". Nếu không tách, điểm số có thể chỉ đo khả
  năng định dạng mà mình lại tưởng là đo khả năng phân tích.
- Chính bước này cũng có lỗi: giới hạn 256 token là quá ít cho một model có suy luận nội bộ, nên 8
  câu bị rỗng. Một con số đo phải kèm lỗi của chính dụng cụ đo.

## Con số nói gì, và không nói gì

- **38,9%** (100/257) là khi mọi câu đều được tính. Script chấm gốc lại bỏ các câu không có câu
  trả lời ra khỏi mẫu số, và cho **57,1%** trên cùng dữ liệu. Hai con số khớp nhau từng chữ số,
  nên bộ chấm của mình đúng. Nhưng khi so với paper, phải nói rõ mình dùng mẫu số nào.
- So với paper chỉ để tham khảo. Agent của paper chạy Python, còn agent này chỉ có SQL và vài phân
  tích cố định. Model cũng khác thế hệ, và chỉ chạy một lần.
- Theo loại câu: tương quan 47% và thống kê mô tả 44%, nhưng phân phối 17% và ML 0%. Agent không
  có kiểm định chuẩn, không huấn luyện được model. Đó là ranh giới công cụ, không phải lỗi.
- Phát hiện quan trọng nhất không phải là điểm số. Benchmark lộ ra lỗi **ingestion** mà DataMate
  không bao giờ cho thấy:
  - Số dạng `12.345` bị đọc thành 12345 theo kiểu hàng nghìn Việt Nam, trong khi `12.34` cùng cột
    vẫn đúng. 66/66 cột như vậy trên 21/52 file bị đọc sai.
  - Nhiều dạng ngày tháng tiếng Anh không parse được.

  Bộ dữ liệu một miền đã che đi lỗi này, vì ở Việt Nam `12.345` gần như luôn là mười hai nghìn.
- Trên dev, các file có cột bị đọc sai chỉ đạt 30% (17/56), các file khác đạt 52% (32/62). Đây là
  tương quan chứ chưa phải nhân quả, nhưng đủ để chọn lỗi cần sửa trước.

## Thứ tự làm việc

- Đo trước, báo cáo trước, rồi mới sửa. Con số 38,9% là mốc "trước".
- Bản sửa được chỉnh trên dev, rồi chạy test một lần. Nếu đổi phiên bản bước định dạng thì con số
  test phải ghi là chạy lại.
