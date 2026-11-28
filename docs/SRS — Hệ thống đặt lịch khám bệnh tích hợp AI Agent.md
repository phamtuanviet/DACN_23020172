# SRS — Hệ thống đặt lịch khám bệnh tích hợp AI Agent

Oct 10, 2026 · @Viet · Phiên bản 1.1 (26/10/2026: thêm ba use case mở rộng mức P3)

## 1. Giới thiệu

Tài liệu này đặc tả yêu cầu phần mềm (SRS) phiên bản 1.1 cho hệ thống đặt lịch khám bệnh trực tuyến tích hợp AI Agent, chi tiết hóa PRD 0.2 thành các yêu cầu có thể thiết kế, lập trình và kiểm thử. Bản 1.1 (26/10/2026) thêm ba tính năng mở rộng mức P3: danh sách chờ (UC21), check-in tại phòng khám (UC22), xác nhận tham dự và theo dõi nguy cơ vắng mặt (UC23); phần còn lại giữ nguyên bản 1.0.

**1.1 Mục đích**: làm căn cứ chung cho thiết kế database, API, giao diện, Agent và test case; là tài liệu xin ý kiến giảng viên trước khi viết code.

**1.2 Phạm vi**: một phòng khám, ba vai trò (bệnh nhân, bác sĩ, quản trị viên), kênh web và kênh AI Agent dạng chat. Các nội dung ngoài phạm vi giữ nguyên như mục 4 của PRD (không chẩn đoán, không thanh toán, không nhiều chi nhánh, chỉ dữ liệu giả lập).

**1.3 Quy ước**: yêu cầu dùng từ **"phải"** là bắt buộc; mỗi yêu cầu có mã và mức ưu tiên P0/P1/P2/P3 kế thừa từ PRD.

**1.4 Thuật ngữ**

| Thuật ngữ | Nghĩa |
| --- | --- |
| Ca làm (shift) | Khoảng thời gian bác sĩ làm việc, lặp theo thứ trong tuần, ví dụ thứ Hai 08:00–11:30 |
| Ngày nghỉ (time-off) | Khoảng thời gian bác sĩ không nhận lịch, ghi đè lên ca làm |
| Dịch vụ khám | Loại khám thuộc một chuyên khoa, có thời lượng cố định, ví dụ "Khám da liễu tổng quát – 20 phút" |
| Khung giờ trống (slot) | Khoảng thời gian bắt đầu hợp lệ cho một dịch vụ với một bác sĩ, được tính động, không lưu sẵn |
| Lịch hẹn (appointment) | Một bệnh nhân, một bác sĩ, một dịch vụ, một thời điểm bắt đầu và kết thúc |
| Đề xuất (proposal) | Thao tác đặt/đổi/hủy do Agent chuẩn bị, chờ bệnh nhân xác nhận, có thời hạn |
| Tool | Hàm backend mà Agent được phép gọi |
| Scheduling Engine | Module backend tính khung giờ trống và kiểm tra xung đột |
| Lượt chờ (waitlist entry) | Đăng ký của bệnh nhân chờ một điều kiện đã kín: dịch vụ, bác sĩ hoặc bất kỳ, khoảng ngày, buổi (P3) |
| Lời mời giữ khung (slot offer) | Khung vừa trống được giữ riêng cho một người chờ trong 15 phút; người khác không đặt được trong thời gian này (P3) |
| Mã check-in | Chuỗi có chữ ký của một lịch hẹn, hiện dạng QR, chỉ hợp lệ trong ngày khám; lễ tân quét để ghi nhận Đã đến (P3) |
| Màn hình chờ | Trang công khai đặt ở sảnh, hiện lịch đang khám và kế tiếp của từng bác sĩ bằng 4 ký tự cuối của mã lịch (P3) |
| Nhãn nguy cơ vắng mặt | Thấp, Vừa hoặc Cao, tính từ lịch sử đến khám và việc xác nhận, luôn kèm lý do; chỉ quản trị thấy (P3) |

**1.5 Tài liệu tham chiếu**: PRD 0.2 (10/10/2026, cập nhật 26/10/2026); email hướng dẫn đồ án của giảng viên; repository `DACN_23020172`.

## 2. Mô tả tổng quan

Hệ thống là một modular monolith: một backend FastAPI duy nhất phục vụ cả giao diện web lẫn AI Agent, nên mọi quy tắc nghiệp vụ chỉ được cài đặt một lần.

&#91;embedded content: sơ đồ ngữ cảnh · 3 tác nhân, 2 tầng ứng dụng, 3 hệ thống ngoài\]

Agent không truy cập database trực tiếp: tool của nó gọi cùng Scheduling Engine và module lịch hẹn mà giao diện web dùng.

**2.1 Tác nhân**

| Tác nhân | Loại | Quyền hạn chính |
| --- | --- | --- |
| Khách (chưa đăng nhập) | Người | Xem chuyên khoa, dịch vụ, bác sĩ; đăng ký, đăng nhập; xem màn hình chờ (P3) |
| Bệnh nhân | Người | Đặt/đổi/hủy lịch của mình qua web hoặc Agent; xem lịch sử; đánh giá; đăng ký chờ, xác nhận tham dự, xem thứ tự chờ (P3) |
| Bác sĩ | Người | Xem lịch của mình; cập nhật trạng thái, ghi chú |
| Quản trị viên | Người | Quản lý danh mục, ca làm, ngày nghỉ, mọi lịch hẹn; xử lý yêu cầu chuyển nhân viên; xem thống kê; check-in bệnh nhân, xem nhãn nguy cơ vắng mặt (P3) |
| AI Agent | Hệ thống nội bộ | Gọi tool đọc dữ liệu và tạo đề xuất, thay mặt bệnh nhân đang đăng nhập |
| Bộ lập lịch nền | Hệ thống nội bộ | Gửi email nhắc lịch, hết hạn đề xuất; mời người chờ khi có khung trống, hết hạn lời mời (P3) |
| Dịch vụ LLM | Hệ thống ngoài | Hiểu ngôn ngữ, chọn tool |
| Dịch vụ email (SMTP) | Hệ thống ngoài | Gửi email xác nhận và nhắc lịch |

**2.2 Môi trường vận hành**: trình duyệt Chrome, Edge, Firefox, Safari bản hiện hành, trên desktop và điện thoại (từ 360 px); máy chủ chạy Docker Compose gồm frontend, backend, PostgreSQL 16 và một tiến trình chạy tác vụ nền.

**2.3 Ràng buộc**

- Stack: React + TypeScript + Tailwind, Python FastAPI, PostgreSQL, SQLAlchemy + Alembic, LangGraph hoặc OpenAI Agents SDK.
- Một người phát triển, 8 tuần; ngân sách gọi LLM cá nhân.
- Toàn bộ dữ liệu là dữ liệu giả lập; không lưu thông tin y tế nhạy cảm ngoài ghi chú ngắn của bác sĩ.
- Múi giờ duy nhất Asia/Ho\_Chi\_Minh; ngôn ngữ giao diện và Agent là tiếng Việt.

**2.4 Giả định và phụ thuộc**: có API LLM hỗ trợ tool calling; có tài khoản SMTP thử nghiệm (ví dụ Mailtrap hoặc Gmail app password); giảng viên chấp nhận phạm vi trong PRD.

## 3. Danh sách use case

Hệ thống có 23 use case; 15 use case P0 tạo thành phạm vi bắt buộc của đồ án, 3 use case P3 (UC21–UC23) là phần mở rộng thêm ngày 26/10/2026.

| Mã | Use case | Tác nhân chính | User story (PRD) | Ưu tiên |
| --- | --- | --- | --- | --- |
| UC01 | Đăng ký tài khoản | Khách | US-01 | P0 |
| UC02 | Đăng nhập, đăng xuất | Mọi người dùng | US-01 | P0 |
| UC03 | Tra cứu chuyên khoa, dịch vụ, bác sĩ | Khách, bệnh nhân | US-02 | P0 |
| UC04 | Xem khung giờ trống | Khách, bệnh nhân | US-03 | P0 |
| UC05 | Đặt lịch trên web | Bệnh nhân | US-04 | P0 |
| UC06 | Đổi lịch trên web | Bệnh nhân | US-05 | P0 |
| UC07 | Hủy lịch trên web | Bệnh nhân | US-05 | P0 |
| UC08 | Xem lịch sắp tới và lịch sử | Bệnh nhân | US-06 | P0 |
| UC09 | Đặt lịch qua Agent | Bệnh nhân, AI Agent | US-07, 08, 09, 10 | P0 |
| UC10 | Đổi, hủy lịch qua Agent | Bệnh nhân, AI Agent | US-09 | P0 |
| UC11 | Chuyển yêu cầu sang nhân viên | Bệnh nhân, AI Agent | US-10, 14 | P0 |
| UC12 | Xem lịch khám của bác sĩ | Bác sĩ | US-11 | P0 |
| UC13 | Quản lý chuyên khoa và dịch vụ | Quản trị | US-12 | P0 |
| UC14 | Quản lý bác sĩ | Quản trị | US-12 | P0 |
| UC15 | Quản lý ca làm và ngày nghỉ | Quản trị | US-13 | P0 |
| UC16 | Quản lý lịch hẹn và yêu cầu chuyển nhân viên | Quản trị | US-14 | P0 |
| UC17 | Gửi email xác nhận và nhắc lịch | Bộ lập lịch nền | US-15 | P1 |
| UC18 | Cập nhật trạng thái và ghi chú sau khám | Bác sĩ | US-16 | P1 |
| UC19 | Xem dashboard thống kê | Quản trị | US-17 | P2 |
| UC20 | Đánh giá bác sĩ | Bệnh nhân | US-18 | P2 |
| UC21 | Đăng ký chờ và nhận lời mời | Bệnh nhân, bộ lập lịch nền | US-19 | P3 |
| UC22 | Check-in tại phòng khám | Quản trị (lễ tân) | US-20 | P3 |
| UC23 | Xác nhận tham dự, theo dõi nguy cơ vắng mặt | Bệnh nhân, quản trị | US-21 | P3 |

Bốn luồng cốt lõi trong kế hoạch ban đầu tương ứng: đặt lịch thông thường = UC05, đặt qua Agent = UC09, thay đổi lịch = UC06/UC10, quản lý lịch bác sĩ = UC15.

## 4. Đặc tả use case chi tiết

Phần này đặc tả 5 use case có nhiều quy tắc nhất và 3 use case mở rộng (P3); các use case CRUD còn lại được mô tả đủ qua yêu cầu chức năng ở mục 5.

### UC05 — Đặt lịch trên web

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Bệnh nhân |
| Tiền điều kiện | Đã đăng nhập; có ít nhất một bác sĩ có ca làm cho dịch vụ được chọn |
| Hậu điều kiện | Một lịch hẹn trạng thái Đã đặt được lưu; khung giờ đó không còn hiện là trống |
| Quy tắc | BR-01, BR-02, BR-03, BR-07, BR-09 |

**Luồng chính**

1. Bệnh nhân chọn chuyên khoa, rồi chọn dịch vụ.
2. Hệ thống hiển thị danh sách bác sĩ thực hiện dịch vụ, kèm lựa chọn "Bác sĩ bất kỳ".
3. Bệnh nhân chọn bác sĩ và một ngày trong 30 ngày tới.
4. Hệ thống tính và hiển thị các khung giờ trống của ngày đó.
5. Bệnh nhân chọn khung giờ, nhập lý do khám (tùy chọn, tối đa 500 ký tự).
6. Hệ thống hiển thị màn hình tóm tắt: dịch vụ, bác sĩ, ngày, giờ bắt đầu–kết thúc.
7. Bệnh nhân bấm Xác nhận.
8. Hệ thống kiểm tra lại khung giờ trong transaction và lưu lịch hẹn.
9. Hệ thống hiển thị mã lịch hẹn và chuyển về danh sách lịch sắp tới.

**Luồng thay thế**

- 2a. Bệnh nhân chọn "Bác sĩ bất kỳ": bước 4 gộp khung giờ trống của mọi bác sĩ thực hiện dịch vụ; khi xác nhận, hệ thống gán bác sĩ còn trống có ít lịch nhất trong ngày.
- 4a. Ngày đã chọn không còn khung trống: hệ thống gợi ý 3 ngày gần nhất còn khung trống.

**Ngoại lệ**

- 8a. Khung giờ vừa bị người khác đặt: không lưu gì, báo "Khung giờ vừa được đặt" và tải lại danh sách khung trống (BR-03).
- 8b. Bệnh nhân đã có lịch trùng giờ hoặc đã đủ 3 lịch đang chờ: từ chối kèm lý do (BR-09).

### UC06 — Đổi lịch trên web

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Bệnh nhân |
| Tiền điều kiện | Lịch hẹn thuộc bệnh nhân, trạng thái Đã đặt, còn hơn 2 giờ trước giờ khám |
| Hậu điều kiện | Lịch hẹn mang thời điểm mới và giữ nguyên mã; nếu thất bại, lịch cũ không đổi |
| Quy tắc | BR-01, BR-04, BR-05, BR-08 |

**Luồng chính**

1. Bệnh nhân mở lịch hẹn trong danh sách sắp tới, bấm Đổi lịch.
2. Hệ thống hiển thị khung giờ trống cho cùng dịch vụ; mặc định cùng bác sĩ, cho phép chọn bác sĩ khác.
3. Bệnh nhân chọn khung mới; hệ thống hiển thị so sánh cũ → mới.
4. Bệnh nhân bấm Xác nhận.
5. Trong một transaction, hệ thống khóa lịch hẹn, kiểm tra khung mới, cập nhật thời điểm và ghi lịch sử thay đổi.
6. Hệ thống báo thành công.

**Ngoại lệ**

- 1a. Còn dưới 2 giờ trước giờ khám: nút Đổi lịch bị vô hiệu, hiển thị số điện thoại phòng khám (BR-08).
- 5a. Khung mới đã có người đặt: rollback, lịch cũ giữ nguyên, quay lại bước 2 (BR-04).

### UC09 — Đặt lịch qua Agent

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Bệnh nhân; AI Agent (hệ thống) |
| Tiền điều kiện | Bệnh nhân đã đăng nhập và mở khung chat |
| Hậu điều kiện | Nếu bệnh nhân xác nhận: lịch hẹn được lưu như UC05. Nếu không: không có dữ liệu lịch hẹn nào thay đổi |
| Quy tắc | BR-01 đến BR-03, BR-06, BR-07, BR-09 |

&#91;embedded content: luồng UC09 · 10 bước giữa bệnh nhân, Agent và backend\]

Bước 8 đi thẳng từ giao diện tới backend, không qua Agent: mô hình ngôn ngữ không thể tự xác nhận thay bệnh nhân.

**Luồng chính**

1. Bệnh nhân gửi yêu cầu, ví dụ "Tôi muốn khám da liễu sáng thứ Bảy tuần sau".
2. Agent xác định dịch vụ (gọi `search_services`), đổi mốc thời gian tương đối thành ngày cụ thể (17/10/2026) và buổi (07:00–12:00).
3. Nếu thiếu thông tin bắt buộc (dịch vụ hoặc thời gian), Agent hỏi lại tối đa từng câu một.
4. Agent gọi `find_available_slots` và trình bày tối đa 5 khung phù hợp, kèm tên bác sĩ.
5. Bệnh nhân chọn một khung bằng lời hoặc bằng cách bấm.
6. Agent gọi `propose_booking`; backend tạo đề xuất hết hạn sau 10 phút và giao diện hiển thị thẻ xác nhận ghi rõ ngày, giờ, bác sĩ, dịch vụ.
7. Bệnh nhân bấm Xác nhận trên thẻ.
8. Backend thực hiện như bước 8 của UC05 và đánh dấu đề xuất đã dùng.
9. Agent thông báo kết quả kèm mã lịch hẹn.

**Luồng thay thế**

- 2a. Bệnh nhân mô tả triệu chứng thay vì dịch vụ: Agent nêu rõ không chẩn đoán, liệt kê dịch vụ khớp từ khóa kèm phạm vi khám, hoặc đề nghị chuyển nhân viên (UC11).
- 4a. Không có khung đúng yêu cầu: Agent gợi ý tối đa 3 phương án gần nhất (buổi khác cùng ngày, ngày gần nhất, bác sĩ khác).
- 7a. Bệnh nhân bấm Hủy hoặc không phản hồi quá 10 phút: đề xuất hết hạn, không ghi gì.

**Ngoại lệ**

- 8a. Khung giờ đã bị đặt trong lúc chờ xác nhận: báo lỗi, Agent tự tìm lại khung trống mới (BR-03).
- Tool hoặc LLM lỗi, quá thời gian 30 giây: Agent báo lỗi ngắn và gợi ý dùng giao diện đặt lịch thông thường.

### UC10 — Đổi, hủy lịch qua Agent

Giống UC09, khác ở chỗ: Agent gọi `get_my_appointments` để xác định lịch cần thao tác (hỏi lại nếu có nhiều lịch khớp); đề xuất mang loại `reschedule` hoặc `cancel`; khi xác nhận, backend thực hiện như UC06 hoặc UC07, gồm cả kiểm tra mốc 2 giờ (BR-08).

### UC15 — Quản lý ca làm và ngày nghỉ

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Quản trị viên |
| Tiền điều kiện | Bác sĩ đã tồn tại |
| Hậu điều kiện | Khung giờ trống của bác sĩ phản ánh ngay ca làm và ngày nghỉ mới |
| Quy tắc | BR-02, BR-10 |

**Luồng chính**

1. Quản trị chọn bác sĩ, mở lịch tuần.
2. Quản trị thêm ca làm: thứ trong tuần, giờ bắt đầu, giờ kết thúc, ngày hiệu lực từ–đến.
3. Hệ thống kiểm tra ca không chồng ca khác của cùng bác sĩ, rồi lưu.
4. Quản trị thêm ngày nghỉ: khoảng thời gian và lý do.
5. Hệ thống liệt kê các lịch hẹn Đã đặt nằm trong khoảng nghỉ, nếu có.
6. Quản trị xác nhận lưu ngày nghỉ; các lịch bị ảnh hưởng được gắn cờ "cần xử lý" để quản trị đổi hoặc hủy từng lịch (BR-10).

**Ngoại lệ**

- 3a. Ca chồng ca đã có, hoặc giờ kết thúc không sau giờ bắt đầu: từ chối, báo lỗi tại trường nhập.
- Xóa hoặc thu hẹp ca làm khi đã có lịch hẹn trong ca: xử lý như ngày nghỉ ở bước 5–6.

### UC21 — Đăng ký chờ và nhận lời mời (P3)

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Bệnh nhân; bộ lập lịch nền (hệ thống) |
| Tiền điều kiện | Bệnh nhân đã đăng nhập; điều kiện muốn khám (dịch vụ, bác sĩ, khoảng ngày, buổi) hiện không còn khung trống |
| Hậu điều kiện | Lượt chờ được lưu; khi có khung khớp, bệnh nhân nhận lời mời giữ khung và đặt được như UC05 |
| Quy tắc | BR-06, BR-07, BR-09, BR-12 |

**Luồng chính**

1. Ở bước chọn giờ của UC05 hoặc trên hồ sơ bác sĩ, ngày đã kín hiện nút "Báo cho tôi khi có chỗ".
2. Bệnh nhân chọn dịch vụ, bác sĩ cụ thể hoặc "Bác sĩ bất kỳ", khoảng ngày (tối đa 14 ngày, trong cửa sổ đặt trước 30 ngày) và buổi (sáng, chiều, tối hoặc cả ngày), rồi bấm Đăng ký chờ.
3. Hệ thống lưu lượt chờ và hiện nó trong mục "Đang chờ chỗ" của Lịch của tôi.
4. Một lịch khớp điều kiện bị hủy hoặc dời sang giờ khác. Trong vòng 60 giây, bộ lập lịch nền tìm người chờ khớp điều kiện có lượt chờ đăng ký sớm nhất.
5. Hệ thống giữ khung đó riêng cho người được mời trong 15 phút, gửi email lời mời và hiện thẻ lời mời có đếm ngược trong Lịch của tôi.
6. Bệnh nhân bấm Đặt ngay trên thẻ. Hệ thống đặt lịch như UC05 bước 8, đánh dấu lượt chờ đã xong và kết thúc lời mời.

**Luồng thay thế**

- 2a. Bệnh nhân nhờ Agent: khi không còn khung phù hợp, Agent đề xuất đăng ký chờ bằng thẻ xác nhận; lượt chờ chỉ được lưu khi bệnh nhân bấm Xác nhận (BR-06).
- 3a. Bệnh nhân hủy lượt chờ bất cứ lúc nào; lượt chờ tự kết thúc khi qua ngày cuối của khoảng ngày.
- 5a. Hết 15 phút mà chưa đặt, hoặc bệnh nhân bấm Bỏ qua: lời mời kết thúc, khung được mời cho người kế tiếp. Lượt chờ của bệnh nhân vẫn còn cho các khung khác, nhưng không được mời lại đúng khung đó.

**Ngoại lệ**

- 2b. Bệnh nhân đã có 3 lượt chờ đang hiệu lực: từ chối kèm lý do (BR-12).
- 2c. Điều kiện vừa chọn vẫn còn khung trống: không lưu lượt chờ, hệ thống hiện các khung đó để đặt ngay.
- 6a. Khung không còn đặt được (ví dụ quản trị vừa thêm ngày nghỉ): báo lỗi, lời mời kết thúc, lượt chờ vẫn còn.
- 6b. Bệnh nhân đã có lịch trùng giờ hoặc đủ 3 lịch đang chờ: từ chối như UC05 ngoại lệ 8b (BR-09).

### UC22 — Check-in tại phòng khám (P3)

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Quản trị viên (lễ tân) |
| Tiền điều kiện | Lịch hẹn ở trạng thái Đã đặt, ngày khám là hôm nay; bệnh nhân mang mã QR của lịch (trong Lịch của tôi hoặc trang mở từ email nhắc) |
| Hậu điều kiện | Lịch chuyển Đã đến; lịch của bác sĩ, màn hình chờ và trang của bệnh nhân cập nhật trong 2 giây |
| Quy tắc | BR-05, BR-11, BR-13 |

**Luồng chính**

1. Lễ tân mở trang Tiếp đón; trình duyệt bật camera.
2. Bệnh nhân đưa mã QR. Hệ thống kiểm tra chữ ký và ngày của mã, rồi hiện tóm tắt: mã lịch, giờ hẹn, bác sĩ, dịch vụ, họ tên bệnh nhân.
3. Lễ tân đối chiếu với bệnh nhân và bấm Xác nhận đã đến.
4. Hệ thống chuyển lịch Đã đặt → Đã đến như FR-DOC-02 (ghi lịch sử, kênh ADMIN) và phát sự kiện đổi trạng thái.
5. Lịch ngày của bác sĩ hiện người vừa đến; màn hình chờ thêm mã rút gọn của lịch vào danh sách Kế tiếp; trang của bệnh nhân hiện thứ tự chờ và giờ vào dự kiến.
6. Mỗi khi bác sĩ chuyển một lịch sang Đã khám, thứ tự và giờ dự kiến của những người còn chờ được tính lại và cập nhật.

**Luồng thay thế**

- 1a. Không quét được (máy không có camera, mã mờ): lễ tân gõ mã lịch, ví dụ LH-261019-1P5E; các bước sau như trên.

**Ngoại lệ**

- 2a. Mã sai chữ ký hoặc của ngày khác: từ chối, không đổi gì (BR-13).
- 2b. Lịch không còn ở trạng thái Đã đặt (đã check-in, đã hủy, vắng mặt): báo trạng thái hiện tại, không ghi thêm.

### UC23 — Xác nhận tham dự, theo dõi nguy cơ vắng mặt (P3)

| Thuộc tính | Nội dung |
| --- | --- |
| Tác nhân | Bệnh nhân; quản trị viên |
| Tiền điều kiện | Lịch hẹn ở trạng thái Đã đặt; email nhắc đã gửi (UC17), hoặc bệnh nhân mở Lịch của tôi |
| Hậu điều kiện | Lịch được đánh dấu đã xác nhận, hoặc bị hủy như UC07; quản trị thấy trạng thái xác nhận và nhãn nguy cơ vắng mặt |
| Quy tắc | BR-08, BR-13, BR-14 |

**Luồng chính**

1. Bệnh nhân mở email nhắc và bấm "Tôi sẽ đến" hoặc "Không đến được".
2. Trình duyệt mở trang xác nhận (không cần đăng nhập) hiện mã lịch, giờ, bác sĩ, dịch vụ; trang chưa ghi gì.
3. Bệnh nhân bấm nút trên trang.
4. "Tôi sẽ đến": hệ thống ghi thời điểm xác nhận vào lịch và lịch sử thay đổi. "Không đến được": hệ thống hủy lịch như UC07, khung được trả lại và, nếu có người chờ khớp, được mời theo UC21.
5. Trang hiện kết quả; danh sách lịch hẹn của quản trị hiện Đã xác nhận hoặc Đã hủy.
6. Quản trị lọc "Nguy cơ cao, chưa xác nhận" để có danh sách gọi điện, xem lý do của từng nhãn và gọi trước cho bệnh nhân.

**Luồng thay thế**

- 1a. Bệnh nhân đã đăng nhập: bấm "Tôi sẽ đến" ngay trong Lịch của tôi; muốn hủy thì dùng nút Hủy lịch đã có.

**Ngoại lệ**

- 2a. Liên kết sai chữ ký, đã hết hạn (tới giờ khám) hoặc thuộc lịch đã đổi giờ: trang báo liên kết không còn hiệu lực và gợi ý đăng nhập để xem lịch (BR-13).
- 4a. Lịch đã được xác nhận trước đó: không ghi thêm, trang báo thời điểm đã xác nhận.
- 4b. Bấm "Không đến được" khi còn dưới 2 giờ trước giờ khám: không hủy, trang hiện số điện thoại phòng khám (BR-08).
- 4c. Lịch đã hủy, đã khám hoặc vắng mặt: trang báo trạng thái hiện tại, không ghi gì.

## 5. Yêu cầu chức năng

Có 57 yêu cầu chức năng chia theo 11 nhóm, trong đó 12 yêu cầu P3 ở mục 5.9–5.11; mỗi yêu cầu là một câu kiểm thử được.

### 5.1 Tài khoản và phân quyền (AUTH)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-AUTH-01 | Hệ thống phải cho khách đăng ký bằng họ tên, email, số điện thoại, ngày sinh, giới tính, mật khẩu (tối thiểu 8 ký tự, có chữ và số); email không trùng. | UC01 | P0 |
| FR-AUTH-02 | Hệ thống phải cho đăng nhập bằng email + mật khẩu và cấp access token (hết hạn 30 phút) cùng refresh token (7 ngày). | UC02 | P0 |
| FR-AUTH-03 | Hệ thống phải khóa đăng nhập 15 phút sau 5 lần sai mật khẩu liên tiếp. | UC02 | P0 |
| FR-AUTH-04 | Hệ thống phải phân 3 vai trò PATIENT, DOCTOR, ADMIN và kiểm tra quyền ở mọi API theo BR-05. | Tất cả | P0 |
| FR-AUTH-05 | Tài khoản bác sĩ và quản trị chỉ được tạo bởi quản trị (không tự đăng ký). | UC14 | P0 |
| FR-AUTH-06 | Người dùng phải đổi được mật khẩu và cập nhật thông tin cá nhân (trừ email). | UC02 | P0 |

### 5.2 Danh mục (CAT)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-CAT-01 | Quản trị phải thêm, sửa, ẩn chuyên khoa (tên, mô tả). | UC13 | P0 |
| FR-CAT-02 | Quản trị phải thêm, sửa, ẩn dịch vụ (tên, chuyên khoa, mô tả phạm vi khám, thời lượng 10–120 phút, bội số 5, giá tham khảo). | UC13 | P0 |
| FR-CAT-03 | Quản trị phải gán mỗi bác sĩ vào một chuyên khoa và danh sách dịch vụ bác sĩ thực hiện. | UC14 | P0 |
| FR-CAT-04 | Khách và bệnh nhân phải tìm được dịch vụ, bác sĩ theo từ khóa không dấu và có dấu, lọc theo chuyên khoa. | UC03 | P0 |
| FR-CAT-05 | Danh mục đã có lịch hẹn chỉ được ẩn, không được xóa cứng. | UC13 | P0 |

### 5.3 Scheduling Engine (SCH)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-SCH-01 | Engine phải tính khung trống từ: ca làm hiệu lực, trừ ngày nghỉ, trừ lịch hẹn Đã đặt/Đã đến, theo thời lượng dịch vụ. | UC04 | P0 |
| FR-SCH-02 | Khung giờ bắt đầu từ đầu ca, cách nhau đúng bằng thời lượng dịch vụ; khi gặp một lịch đã đặt, khung kế tiếp bắt đầu ngay sau lịch đó. | UC04 | P0 |
| FR-SCH-03 | Engine phải loại khung đã qua và khung ngoài cửa sổ 30 ngày (BR-07). | UC04 | P0 |
| FR-SCH-04 | Engine phải hỗ trợ truy vấn theo: dịch vụ (bắt buộc), bác sĩ (tùy chọn), khoảng ngày, khoảng giờ trong ngày. | UC04, UC09 | P0 |
| FR-SCH-05 | Engine phải trả về các ngày gần nhất còn khung trống khi ngày được hỏi đã kín. | UC05, UC09 | P0 |
| FR-SCH-06 | Không trùng lịch phải được bảo đảm bằng ràng buộc exclusion trên khoảng thời gian theo bác sĩ trong PostgreSQL. | UC05, UC06 | P0 |

### 5.4 Lịch hẹn (APT)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-APT-01 | Bệnh nhân phải đặt lịch theo UC05; hệ thống sinh mã lịch hẹn dạng `LH-YYMMDD-XXXX`. | UC05 | P0 |
| FR-APT-02 | Bệnh nhân phải đổi lịch theo UC06 trong một transaction (BR-04). | UC06 | P0 |
| FR-APT-03 | Bệnh nhân phải hủy lịch kèm lý do (tùy chọn) khi còn hơn 2 giờ trước giờ khám. | UC07 | P0 |
| FR-APT-04 | Bệnh nhân phải xem danh sách lịch sắp tới và lịch sử, lọc theo trạng thái. | UC08 | P0 |
| FR-APT-05 | Mọi thay đổi trạng thái hoặc thời điểm phải ghi vào lịch sử thay đổi (ai, khi nào, kênh web/Agent, giá trị cũ → mới). | Tất cả | P0 |
| FR-APT-06 | Chuyển trạng thái phải tuân theo sơ đồ ở mục 6.2; chuyển không hợp lệ trả lỗi 409. | Tất cả | P0 |

### 5.5 AI Agent (AGT)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-AGT-01 | Bệnh nhân đã đăng nhập phải mở được khung chat trên mọi trang; lịch sử hội thoại giữ trong phiên. | UC09 | P0 |
| FR-AGT-02 | Agent chỉ được gọi 6 tool đã định nghĩa ở mục 6 của PRD; mọi tool chạy với danh tính bệnh nhân đang đăng nhập. | UC09–11 | P0 |
| FR-AGT-03 | Agent phải chuyển mốc thời gian tương đối thành ngày giờ cụ thể theo múi giờ Asia/Ho\_Chi\_Minh và nhắc lại ngày cụ thể khi đề xuất. | UC09 | P0 |
| FR-AGT-04 | Thao tác ghi chỉ thực hiện qua đề xuất + xác nhận từ giao diện; đề xuất hết hạn sau 10 phút và dùng được một lần (BR-06). | UC09, UC10 | P0 |
| FR-AGT-05 | Agent phải gợi ý tối đa 3 phương án thay thế khi không có khung đúng yêu cầu. | UC09 | P0 |
| FR-AGT-06 | Agent không chẩn đoán và không suy luận chuyên khoa từ triệu chứng; khi gặp triệu chứng phải nêu giới hạn và đưa lựa chọn tìm dịch vụ hoặc chuyển nhân viên. | UC09, UC11 | P0 |
| FR-AGT-07 | `handoff_to_staff` phải tạo yêu cầu hỗ trợ gồm tóm tắt hội thoại, hiện trong hàng chờ của quản trị. | UC11 | P0 |
| FR-AGT-08 | Mỗi lượt gọi tool phải được ghi log: hội thoại, tool, tham số, kết quả, thời gian xử lý. | UC09–11 | P0 |
| FR-AGT-09 | Mỗi bệnh nhân tối đa 50 tin nhắn gửi Agent mỗi ngày. | UC09 | P0 |

### 5.6 Bác sĩ (DOC)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-DOC-01 | Bác sĩ phải xem lịch khám của mình theo ngày và tuần, gồm tên bệnh nhân, tuổi, dịch vụ, giờ, lý do khám. | UC12 | P0 |
| FR-DOC-02 | Bác sĩ phải cập nhật trạng thái Đã đến, Đã khám, Vắng mặt cho lịch trong ngày. | UC18 | P1 |
| FR-DOC-03 | Bác sĩ phải lưu ghi chú sau khám tối đa 1.000 ký tự; bệnh nhân xem được ghi chú của lịch mình. | UC18 | P1 |

### 5.7 Quản trị (ADM)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-ADM-01 | Quản trị phải tạo, sửa, khóa tài khoản bác sĩ. | UC14 | P0 |
| FR-ADM-02 | Quản trị phải quản lý ca làm và ngày nghỉ theo UC15. | UC15 | P0 |
| FR-ADM-03 | Quản trị phải xem, lọc (ngày, bác sĩ, trạng thái, kênh) và đổi/hủy mọi lịch hẹn, không bị giới hạn mốc 2 giờ. | UC16 | P0 |
| FR-ADM-04 | Quản trị phải xem hàng chờ yêu cầu chuyển nhân viên và lịch "cần xử lý", đánh dấu đã xử lý. | UC16 | P0 |

### 5.8 Thông báo, thống kê, đánh giá (NTF, RPT)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-NTF-01 | Hệ thống phải gửi email cho bệnh nhân sau khi đặt, đổi, hủy lịch (kể cả do quản trị thực hiện). | UC17 | P1 |
| FR-NTF-02 | Hệ thống phải gửi email nhắc 24 giờ trước giờ khám, mỗi lịch một lần. | UC17 | P1 |
| FR-NTF-03 | Gửi email lỗi không được làm hỏng thao tác đặt lịch; email lỗi được thử lại tối đa 3 lần. | UC17 | P1 |
| FR-RPT-01 | Dashboard phải hiển thị: số lịch theo ngày (30 ngày), tỷ lệ hủy, tỷ lệ vắng mặt, số lịch theo bác sĩ, tỷ lệ đặt qua web và Agent. | UC19 | P2 |
| FR-RPT-02 | Bệnh nhân phải đánh giá 1–5 sao và nhận xét tối đa 500 ký tự cho lịch Đã khám, một lần mỗi lịch. | UC20 | P2 |
| FR-RPT-03 | Trang bác sĩ phải hiện điểm trung bình và số lượt đánh giá. | UC20 | P2 |

### 5.9 Danh sách chờ (WL, P3)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-WL-01 | Bệnh nhân phải đăng ký chờ được theo dịch vụ (bắt buộc), bác sĩ cụ thể hoặc bất kỳ, khoảng ngày tối đa 14 ngày trong cửa sổ đặt trước, buổi sáng, chiều, tối hoặc cả ngày; chỉ khi điều kiện đó không còn khung trống; tối đa 3 lượt chờ đang hiệu lực; xem và hủy được lượt chờ của mình. | UC21 | P3 |
| FR-WL-02 | Khi một khung trống ra (hủy, đổi lịch, quản trị gỡ ngày nghỉ hoặc thêm ca), hệ thống phải mời trong 60 giây người chờ khớp điều kiện có lượt chờ đăng ký sớm nhất: giữ khung 15 phút, gửi email và hiện lời mời trong Lịch của tôi; mỗi bệnh nhân có tối đa một lời mời đang giữ. | UC21 | P3 |
| FR-WL-03 | Trong thời gian giữ, khung không hiện là trống với người khác và chỉ người được mời đặt được; bệnh nhân đặt bằng một lần bấm từ lời mời. Hết hạn hoặc bị bỏ qua thì lời mời kết thúc và khung được mời cho người kế tiếp. Dashboard hiện số khung được đặt lại nhờ lời mời. | UC21, UC19 | P3 |
| FR-WL-04 | Khi không còn khung phù hợp, Agent phải đề xuất được việc đăng ký chờ bằng thẻ xác nhận (đề xuất loại WAITLIST); lượt chờ chỉ được lưu khi bệnh nhân xác nhận (BR-06). | UC21 | P3 |

### 5.10 Check-in và hàng đợi (CHK, P3)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-CHK-01 | Mỗi lịch Đã đặt phải có mã check-in ký bằng khóa bí mật của hệ thống, chỉ hợp lệ trong ngày khám; bệnh nhân xem mã dạng QR trong Lịch của tôi và trên trang mở từ email nhắc. | UC22 | P3 |
| FR-CHK-02 | Quản trị phải check-in được bằng cách quét mã QR qua camera hoặc gõ mã lịch: hệ thống hiện tóm tắt lịch, chỉ chuyển Đã đặt → Đã đến khi lễ tân bấm xác nhận; mã sai chữ ký, của ngày khác hoặc của lịch không còn Đã đặt bị từ chối. | UC22 | P3 |
| FR-CHK-03 | Khi trạng thái một lịch đổi, lịch ngày của bác sĩ, màn hình chờ và trang thứ tự chờ của bệnh nhân phải cập nhật trong 2 giây mà không tải lại trang. | UC22 | P3 |
| FR-CHK-04 | Màn hình chờ công khai phải hiện theo từng bác sĩ lịch đang khám và các lịch kế tiếp, chỉ bằng 4 ký tự cuối của mã lịch; bệnh nhân đã check-in thấy mình đứng thứ mấy và giờ vào dự kiến, tính từ giờ hẹn và độ trễ thực tế trong ngày của bác sĩ. | UC22 | P3 |

### 5.11 Xác nhận tham dự và nguy cơ vắng mặt (ATT, P3)

| Mã | Yêu cầu | UC | Ưu tiên |
| --- | --- | --- | --- |
| FR-ATT-01 | Email nhắc phải có hai nút "Tôi sẽ đến" và "Không đến được"; mỗi nút mở trang xác nhận không cần đăng nhập, qua liên kết có chữ ký riêng cho lịch đó, hết hạn lúc bắt đầu khám. | UC23 | P3 |
| FR-ATT-02 | Mở trang xác nhận không được thay đổi dữ liệu; chỉ khi bấm nút trên trang: "Tôi sẽ đến" ghi thời điểm xác nhận (một lần), "Không đến được" hủy lịch như UC07, theo mốc BR-08. Bệnh nhân đã đăng nhập cũng xác nhận được trong Lịch của tôi; đổi giờ khám thì xác nhận cũ mất hiệu lực. | UC23 | P3 |
| FR-ATT-03 | Hệ thống phải tính nhãn nguy cơ vắng mặt Thấp, Vừa, Cao cho mỗi lịch Đã đặt sắp tới, kèm lý do tính ra nhãn (tỷ lệ vắng mặt trước đây, số ngày đặt trước, đã xác nhận chưa, lần khám đầu, khung giờ); chỉ quản trị thấy nhãn (BR-14). | UC23 | P3 |
| FR-ATT-04 | Danh sách lịch hẹn của quản trị phải có cột Xác nhận, nhãn nguy cơ và bộ lọc "Nguy cơ cao, chưa xác nhận"; lịch ngày của bác sĩ hiện dấu đã xác nhận; dashboard thêm tỷ lệ xác nhận và số lịch dự kiến vắng mặt ngày mai. | UC23, UC19 | P3 |

## 6. Yêu cầu dữ liệu

Mô hình dữ liệu khái niệm gồm 18 thực thể (bản 1.1 thêm WaitlistEntry, SlotOffer); ERD chi tiết (kiểu cột, chỉ mục) sẽ nằm ở `docs/database/erd.md`.

### 6.1 Thực thể chính

| Thực thể | Thuộc tính chính | Ghi chú |
| --- | --- | --- |
| User | id, email, password\_hash, role, full\_name, phone, is\_active | Dùng chung cho 3 vai trò |
| PatientProfile | user\_id, date\_of\_birth, gender | 1–1 với User vai trò PATIENT |
| Doctor | user\_id, specialty\_id, title, bio, gender | 1–1 với User vai trò DOCTOR |
| Specialty | id, name, description, is\_active |  |
| Service | id, specialty\_id, name, scope\_description, duration\_min, ref\_price, is\_active | `scope_description` dùng cho Agent |
| DoctorService | doctor\_id, service\_id | Bác sĩ thực hiện dịch vụ nào |
| Shift | id, doctor\_id, weekday, start\_time, end\_time, valid\_from, valid\_to | Ca lặp hằng tuần |
| TimeOff | id, doctor\_id, start\_at, end\_at, reason |  |
| Appointment | id, code, patient\_id, doctor\_id, service\_id, start\_at, end\_at, status, reason, channel (WEB/AGENT), needs\_attention, doctor\_note, attendance\_confirmed\_at (P3) | Exclusion constraint (doctor\_id, \[start\_at, end\_at)) khi status đang hiệu lực |
| AppointmentHistory | id, appointment\_id, actor\_id, channel, action, old\_value, new\_value, created\_at | Nhật ký thay đổi |
| AgentProposal | id, conversation\_id, patient\_id, type (BOOK/RESCHEDULE/CANCEL/WAITLIST), payload, expires\_at, status | Dùng một lần; WAITLIST thêm ở P3 |
| Conversation, Message | id, patient\_id, role, content, created\_at | Lịch sử chat |
| ToolCallLog | id, conversation\_id, tool\_name, args, result, latency\_ms, created\_at | Phục vụ đánh giá Agent |
| SupportRequest | id, patient\_id, conversation\_id, summary, status, handled\_by | Từ `handoff_to_staff` |
| Review | id, appointment\_id, rating, comment | P2, 1–1 với lịch Đã khám |
| WaitlistEntry | id, patient\_id, service\_id, doctor\_id (tùy chọn), date\_from, date\_to, part\_of\_day, status, channel, appointment\_id, created\_at | P3; tối đa 3 lượt đang hiệu lực mỗi bệnh nhân |
| SlotOffer | id, waitlist\_entry\_id, patient\_id, doctor\_id, start\_at, end\_at, status, expires\_at | P3; hai lời mời đang giữ không chồng giờ trên cùng bác sĩ; mỗi bệnh nhân một lời mời đang giữ |

### 6.2 Trạng thái lịch hẹn

&#91;embedded content: trạng thái lịch hẹn · 5 trạng thái, 6 chuyển đổi\]

Mọi chuyển đổi khác (ví dụ Đã hủy → Đã đặt) bị từ chối với mã 409 (FR-APT-06); khi lịch chuyển sang Đã hủy hoặc Vắng mặt, khung giờ được trả lại. Phần mở rộng P3 không thêm trạng thái: check-in (UC22) dùng chuyển Đã đặt → Đã đến; xác nhận tham dự (UC23) là một thời điểm ghi trên lịch, không phải trạng thái.

### 6.3 Quy định dữ liệu

- Mọi thời điểm lưu kiểu `timestamptz`; hiển thị theo Asia/Ho\_Chi\_Minh.
- Danh mục và tài khoản dùng xóa mềm (`is_active`); lịch hẹn không bao giờ bị xóa.
- Dữ liệu mẫu (seed): 6 chuyên khoa, khoảng 20 dịch vụ, 20 bác sĩ, 50 bệnh nhân giả, ca làm 4 tuần, khoảng 300 lịch hẹn.
- Lượt chờ và lời mời (P3) không bị xóa; lời mời đã kết thúc giữ lại làm lịch sử để đếm số khung được lấp lại và để không mời lại một người cho cùng khung.

## 7. Yêu cầu giao diện ngoài

Giao diện gồm 19 màn hình (bản 1.1 thêm trang xác nhận tham dự, màn hình chờ và trang Tiếp đón), một REST API dùng chung cho web và Agent, cùng hai kết nối ra ngoài là LLM và SMTP.

### 7.1 Màn hình

| Vai trò | Màn hình |
| --- | --- |
| Khách | Trang chủ + tìm kiếm; Danh sách chuyên khoa/dịch vụ; Hồ sơ bác sĩ; Đăng ký; Đăng nhập; Màn hình chờ ở sảnh (P3) |
| Bệnh nhân | Đặt lịch (chọn dịch vụ → bác sĩ → ngày → giờ → xác nhận; ngày kín có nút đăng ký chờ ở P3); Lịch của tôi (sắp tới, lịch sử, đổi, hủy; P3: lượt chờ, lời mời, mã QR check-in, thứ tự chờ, xác nhận tham dự); Hồ sơ cá nhân; Khung chat Agent (nổi trên mọi trang, có thẻ xác nhận); Trang xác nhận tham dự mở từ email, không cần đăng nhập (P3) |
| Bác sĩ | Lịch khám ngày/tuần (P3: tự cập nhật khi bệnh nhân check-in, dấu đã xác nhận); Chi tiết lịch hẹn (trạng thái, ghi chú) |
| Quản trị | Danh mục (chuyên khoa, dịch vụ); Bác sĩ; Ca làm và ngày nghỉ (dạng lịch tuần); Lịch hẹn + hàng chờ cần xử lý (P3: cột xác nhận, nhãn nguy cơ); Dashboard; Tiếp đón, quét QR (P3) |

Yêu cầu chung: responsive từ 360 px; mọi thao tác ghi có trạng thái đang xử lý và thông báo kết quả; lỗi hiển thị bằng tiếng Việt, không lộ thông tin kỹ thuật.

### 7.2 REST API

API theo chuẩn REST, JSON, tiền tố `/api/v1`, tài liệu OpenAPI tự sinh tại `/docs`. Lỗi trả dạng `{code, message, details}` với mã HTTP 400, 401, 403, 404, 409, 422, 429.

| Nhóm | Endpoint chính |
| --- | --- |
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `GET/PATCH /me` |
| Danh mục | `GET /specialties`, `GET /services?q=&specialty_id=`, `GET /doctors?q=&service_id=`, CRUD dưới `/admin/...` |
| Khung trống | `GET /availability?service_id=&doctor_id=&date_from=&date_to=&time_from=&time_to=` |
| Lịch hẹn | `POST /appointments`, `GET /appointments/me`, `PATCH /appointments/{id}/reschedule`, `POST /appointments/{id}/cancel`, `PATCH /appointments/{id}/status` |
| Lịch bác sĩ | `GET/POST/PATCH/DELETE /admin/doctors/{id}/shifts`, `.../time-offs`, `GET /doctor/schedule?from=&to=` |
| Agent | `POST /agent/chat` (trả lời dạng stream), `POST /agent/proposals/{id}/confirm`, `POST /agent/proposals/{id}/reject` |
| Quản trị | `GET /admin/appointments`, `GET/PATCH /admin/support-requests`, `GET /admin/stats` |
| Danh sách chờ (P3) | `POST /waitlist`, `GET /waitlist/me`, `POST /waitlist/{id}/cancel`, `POST /waitlist/offers/{id}/accept`, `POST /waitlist/offers/{id}/decline` |
| Check-in, hàng đợi (P3) | `GET /appointments/{id}/checkin-code`, `GET /appointments/{id}/queue`, `POST /admin/check-in/lookup`, `GET /queue/display` (công khai), `GET /events` và `GET /queue/display/events` (SSE) |
| Xác nhận tham dự (P3) | `POST /attendance/view`, `POST /attendance/confirm`, `POST /attendance/decline` (liên kết có chữ ký, không cần đăng nhập), `POST /appointments/{id}/attendance` |

Tool của Agent là lớp mỏng gọi đúng các service backend phía sau những endpoint trên, không truy cập database trực tiếp.

### 7.3 Giao diện LLM

- Gọi qua SDK của nhà cung cấp, hỗ trợ tool calling; tên mô hình và API key cấu hình bằng biến môi trường.
- Thời gian chờ tối đa 30 giây mỗi lượt, thử lại 1 lần khi lỗi mạng.
- Prompt hệ thống chứa: ngày giờ hiện tại, múi giờ, giới hạn hành vi, danh sách tool; không chứa dữ liệu bệnh nhân khác.

### 7.4 Giao diện email (P1)

Gửi qua SMTP cấu hình bằng biến môi trường; mẫu email HTML tiếng Việt cho 4 loại: xác nhận đặt, xác nhận đổi, xác nhận hủy, nhắc lịch. Bản 1.1 thêm loại thứ năm là lời mời của danh sách chờ (P3), và email nhắc có thêm hai nút xác nhận tham dự cùng đường dẫn tới mã check-in.

## 8. Yêu cầu phi chức năng

Mỗi yêu cầu có cách đo cụ thể để kiểm chứng ở tuần 7.

| Mã | Nhóm | Yêu cầu | Cách đo |
| --- | --- | --- | --- |
| NFR-01 | Hiệu năng | API `/availability` p95 < 500 ms với dữ liệu seed | Locust hoặc k6, 20 người dùng ảo, 5 phút |
| NFR-02 | Hiệu năng | Các API đọc khác p95 < 300 ms | Như NFR-01 |
| NFR-03 | Hiệu năng | Agent trả token đầu tiên < 5 s, hoàn tất một lượt < 15 s (p90) | Từ ToolCallLog và log thời gian chat |
| NFR-04 | Đồng thời | 20 yêu cầu đặt cùng khung giờ → đúng 1 lịch hẹn | Test pytest chạy song song |
| NFR-05 | Bảo mật | Mật khẩu băm bằng argon2 hoặc bcrypt; không có secret trong repo | Review code + gitleaks trên CI |
| NFR-06 | Bảo mật | Mọi endpoint cần đăng nhập trả 401 khi thiếu token, 403 khi sai quyền | Test tự động duyệt toàn bộ route |
| NFR-07 | Bảo mật | Giới hạn tốc độ: đăng nhập 10 lần/phút/IP; Agent theo FR-AGT-09 | Test trả 429 |
| NFR-08 | An toàn Agent | 0 thao tác ghi khi chưa xác nhận; 0 lần truy cập dữ liệu bệnh nhân khác | Bộ kịch bản đánh giá Agent, gồm kịch bản tấn công prompt injection |
| NFR-09 | Toàn vẹn | Đặt, đổi, hủy là nguyên tử; không có lịch hẹn mồ côi sau lỗi giữa chừng | Test giả lập lỗi trong transaction |
| NFR-10 | Khả dụng | Bệnh nhân mới đặt được lịch đầu tiên trên web trong ≤ 3 phút không cần hướng dẫn | Thử nghiệm với 5–10 người |
| NFR-11 | Tương thích | Giao diện dùng được ở chiều rộng 360 px trên Chrome, Safari di động | Playwright, viewport di động |
| NFR-12 | Khả năng bảo trì | Độ phủ test ≥ 70% cho Scheduling Engine và module lịch hẹn; lint và type check pass trên CI | Báo cáo coverage, GitHub Actions |
| NFR-13 | Triển khai | `docker compose up` dựng toàn hệ thống + seed trong ≤ 5 phút trên máy mới | Thử trên máy sạch |
| NFR-14 | Quan sát | Log có request id; lỗi 5xx ghi kèm stack trace | Kiểm tra log khi gây lỗi |
| NFR-15 | Chi phí | Tổng chi phí LLM trong đồ án ≤ ngân sách đặt ra (chờ chốt) | Bảng theo dõi usage của nhà cung cấp |
| NFR-16 | Thời gian thực (P3) | Từ lúc đổi trạng thái lịch tới lúc lịch bác sĩ, màn hình chờ, trang của bệnh nhân cập nhật: p95 ≤ 2 s, với 2 replica backend | Test e2e đo thời gian giữa check-in và thay đổi trên trang thứ hai |

## 9. Ma trận truy vết

Mọi user story trong PRD đều có use case, yêu cầu chức năng và tiêu chí nghiệm thu tương ứng; test case sau này sẽ thêm một cột vào bảng này.

| User story | Use case | Yêu cầu chức năng | Tiêu chí nghiệm thu (PRD) |
| --- | --- | --- | --- |
| US-01 | UC01, UC02 | FR-AUTH-01 đến 06 | AC-01, AC-05 |
| US-02 | UC03 | FR-CAT-04 | AC-01 |
| US-03 | UC04 | FR-SCH-01 đến 05 | AC-02 |
| US-04 | UC05 | FR-APT-01, FR-SCH-06 | AC-01, AC-03 |
| US-05 | UC06, UC07 | FR-APT-02, 03, 05, 06 | AC-04, AC-06 |
| US-06 | UC08 | FR-APT-04 | AC-01 |
| US-07 | UC09 | FR-AGT-01 đến 03, FR-SCH-04 | AC-10 |
| US-08 | UC09 | FR-AGT-05, FR-SCH-05 | AC-11 |
| US-09 | UC09, UC10 | FR-AGT-04 | AC-12, AC-13 |
| US-10 | UC09, UC11 | FR-AGT-06, 07 | AC-14 |
| US-11 | UC12 | FR-DOC-01 | AC-09 |
| US-12 | UC13, UC14 | FR-CAT-01 đến 03, 05; FR-ADM-01 | AC-07 |
| US-13 | UC15 | FR-ADM-02 | AC-07, AC-08 |
| US-14 | UC16 | FR-ADM-03, 04 | AC-08 |
| US-15 | UC17 | FR-NTF-01 đến 03 | AC-16 |
| US-16 | UC18 | FR-DOC-02, 03 | AC-17 |
| US-17 | UC19 | FR-RPT-01 | AC-18 |
| US-18 | UC20 | FR-RPT-02, 03 | AC-19 |
| US-19 | UC21 | FR-WL-01 đến 04 | AC-21, AC-22 |
| US-20 | UC22 | FR-CHK-01 đến 04 | AC-23, AC-24 |
| US-21 | UC23 | FR-ATT-01 đến 04 | AC-25, AC-26 |

Các yêu cầu không gắn với một user story riêng (FR-AGT-08, 09 và toàn bộ NFR) được kiểm chứng qua AC-15 (đánh giá Agent) và AC-20 (bàn giao); riêng NFR-16 (P3) được kiểm chứng cùng AC-23.
