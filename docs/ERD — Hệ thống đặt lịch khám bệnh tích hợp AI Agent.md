# ERD — Hệ thống đặt lịch khám bệnh tích hợp AI Agent

Oct 10, 2026 · @Viet · Cập nhật 26/10/2026: thêm nhóm Danh sách chờ và cột xác nhận tham dự (P3)

## 1. Sơ đồ ERD

Cơ sở dữ liệu PostgreSQL 16 gồm 19 bảng chia 6 nhóm, xoay quanh bảng `appointments` (bản cập nhật 26/10/2026 thêm nhóm Danh sách chờ cho phần mở rộng P3); sơ đồ dưới đây dùng Mermaid nên có thể chép nguyên vào `docs/database/erd.md`, GitHub sẽ tự vẽ.

```mermaid
erDiagram
    users ||--o| patient_profiles : "hồ sơ bệnh nhân"
    users ||--o| doctors : "hồ sơ bác sĩ"
    specialties ||--o{ doctors : "thuộc khoa"
    specialties ||--o{ services : "gồm"
    doctors ||--o{ doctor_services : "thực hiện"
    services ||--o{ doctor_services : "do"
    doctors ||--o{ shifts : "có ca"
    doctors ||--o{ time_offs : "nghỉ"
    users ||--o{ appointments : "bệnh nhân đặt"
    doctors ||--o{ appointments : "khám"
    services ||--o{ appointments : "dịch vụ"
    appointments ||--o{ appointment_history : "lịch sử"
    users |o--o{ appointment_history : "người thao tác"
    appointments ||--o| reviews : "được đánh giá"
    appointments ||--o{ notifications : "email"
    users ||--o{ conversations : "chat"
    conversations ||--o{ messages : "gồm"
    conversations ||--o{ agent_proposals : "đề xuất"
    appointments |o--o{ agent_proposals : "liên quan"
    conversations ||--o{ tool_call_logs : "ghi log"
    users ||--o{ support_requests : "gửi"
    conversations |o--o{ support_requests : "từ hội thoại"
    users ||--o{ waitlist_entries : "đăng ký chờ"
    services ||--o{ waitlist_entries : "chờ dịch vụ"
    doctors |o--o{ waitlist_entries : "chờ bác sĩ"
    appointments |o--o| waitlist_entries : "đặt được nhờ lời mời"
    waitlist_entries ||--o{ slot_offers : "lời mời"
    doctors ||--o{ slot_offers : "giữ khung"
    slot_offers |o--o{ notifications : "email lời mời"

    users {
        bigint id PK
        varchar email UK
        varchar password_hash
        user_role role
        varchar full_name
        varchar phone
        boolean is_active
        smallint failed_login_count
        timestamptz locked_until
        timestamptz created_at
        timestamptz updated_at
    }
    patient_profiles {
        bigint user_id PK, FK
        date date_of_birth
        gender gender
    }
    doctors {
        bigint user_id PK, FK
        bigint specialty_id FK
        varchar title
        text bio
        gender gender
    }
    specialties {
        bigint id PK
        varchar name UK
        text description
        boolean is_active
    }
    services {
        bigint id PK
        bigint specialty_id FK
        varchar name
        text scope_description
        smallint duration_min
        integer ref_price_vnd
        boolean is_active
    }
    doctor_services {
        bigint doctor_id PK, FK
        bigint service_id PK, FK
    }
    shifts {
        bigint id PK
        bigint doctor_id FK
        smallint weekday
        time start_time
        time end_time
        date valid_from
        date valid_to
    }
    time_offs {
        bigint id PK
        bigint doctor_id FK
        timestamptz start_at
        timestamptz end_at
        varchar reason
        bigint created_by FK
    }
    appointments {
        bigint id PK
        varchar code UK
        bigint patient_id FK
        bigint doctor_id FK
        bigint service_id FK
        timestamptz start_at
        timestamptz end_at
        appointment_status status
        channel channel
        varchar reason
        varchar cancel_reason
        varchar doctor_note
        boolean needs_attention
        timestamptz attendance_confirmed_at
        timestamptz created_at
        timestamptz updated_at
    }
    appointment_history {
        bigint id PK
        bigint appointment_id FK
        bigint actor_id FK
        channel channel
        history_action action
        jsonb old_value
        jsonb new_value
        timestamptz created_at
    }
    reviews {
        bigint id PK
        bigint appointment_id FK, UK
        smallint rating
        varchar comment
        timestamptz created_at
    }
    notifications {
        bigint id PK
        bigint appointment_id FK
        bigint slot_offer_id FK
        notification_type type
        varchar recipient_email
        notification_status status
        smallint attempts
        timestamptz scheduled_at
        timestamptz sent_at
        text last_error
    }
    conversations {
        uuid id PK
        bigint patient_id FK
        timestamptz created_at
        timestamptz last_message_at
    }
    messages {
        bigint id PK
        uuid conversation_id FK
        message_role role
        text content
        timestamptz created_at
    }
    agent_proposals {
        uuid id PK
        uuid conversation_id FK
        proposal_type type
        bigint appointment_id FK
        jsonb payload
        proposal_status status
        timestamptz expires_at
        timestamptz decided_at
        timestamptz created_at
    }
    tool_call_logs {
        bigint id PK
        uuid conversation_id FK
        varchar tool_name
        jsonb args
        jsonb result
        boolean success
        integer latency_ms
        timestamptz created_at
    }
    support_requests {
        bigint id PK
        bigint patient_id FK
        uuid conversation_id FK
        text summary
        support_status status
        bigint handled_by FK
        timestamptz created_at
        timestamptz handled_at
    }
    waitlist_entries {
        bigint id PK
        bigint patient_id FK
        bigint service_id FK
        bigint doctor_id FK
        date date_from
        date date_to
        day_part part_of_day
        waitlist_status status
        channel channel
        bigint appointment_id FK, UK
        timestamptz created_at
        timestamptz closed_at
    }
    slot_offers {
        bigint id PK
        bigint waitlist_entry_id FK
        bigint patient_id FK
        bigint doctor_id FK
        timestamptz start_at
        timestamptz end_at
        offer_status status
        timestamptz expires_at
        timestamptz created_at
        timestamptz decided_at
    }
```

Ký hiệu: `||` đúng một, `o|` không hoặc một, `o{` không hoặc nhiều. `PK` khóa chính, `FK` khóa ngoại, `UK` duy nhất.

## 2. Danh sách bảng

| Nhóm | Bảng | Mục đích | Số dòng seed (ước tính) |
| --- | --- | --- | --- |
| Người dùng | `users` | Tài khoản đăng nhập chung cho bệnh nhân, bác sĩ, quản trị | \~72 |
| Người dùng | `patient_profiles` | Thông tin riêng của bệnh nhân (1–1 với users) | 50 |
| Người dùng | `doctors` | Thông tin riêng của bác sĩ, thuộc một chuyên khoa | 20 |
| Danh mục | `specialties` | Chuyên khoa | 6 |
| Danh mục | `services` | Dịch vụ khám, có thời lượng và mô tả phạm vi khám cho Agent | \~20 |
| Danh mục | `doctor_services` | Bác sĩ nào thực hiện dịch vụ nào (N–N) | \~60 |
| Lịch làm việc | `shifts` | Ca làm lặp hằng tuần của bác sĩ | \~100 |
| Lịch làm việc | `time_offs` | Ngày/giờ nghỉ, ghi đè lên ca làm | \~10 |
| Lịch hẹn | `appointments` | Lịch hẹn, bảng trung tâm của hệ thống | \~300 |
| Lịch hẹn | `appointment_history` | Nhật ký mọi thay đổi của lịch hẹn | \~400 |
| Lịch hẹn | `reviews` | Đánh giá sau khám (P2) | \~50 |
| Lịch hẹn | `notifications` | Hàng đợi và nhật ký email (P1) | \~600 |
| AI Agent | `conversations` | Phiên chat của bệnh nhân với Agent | sinh khi chạy |
| AI Agent | `messages` | Tin nhắn trong phiên chat | sinh khi chạy |
| AI Agent | `agent_proposals` | Đề xuất đặt/đổi/hủy chờ xác nhận | sinh khi chạy |
| AI Agent | `tool_call_logs` | Log mỗi lần Agent gọi tool, phục vụ đánh giá | sinh khi chạy |
| AI Agent | `support_requests` | Yêu cầu chuyển sang nhân viên | sinh khi chạy |
| Danh sách chờ (P3) | `waitlist_entries` | Lượt chờ của bệnh nhân cho một điều kiện đã kín (dịch vụ, bác sĩ hoặc bất kỳ, khoảng ngày, buổi) | sinh khi chạy |
| Danh sách chờ (P3) | `slot_offers` | Lời mời giữ khung 15 phút cho người chờ, kể cả lời mời đã kết thúc | sinh khi chạy |

Số dòng seed `users` = 50 bệnh nhân + 20 bác sĩ + 2 quản trị.

## 3. Quan hệ và quy tắc xóa

Dữ liệu nghiệp vụ không bao giờ bị xóa cứng (dùng `is_active` hoặc trạng thái), nên hầu hết khóa ngoại để `RESTRICT`; chỉ dữ liệu chat là xóa theo hội thoại.

| Quan hệ | Bội số | Khóa ngoại | ON DELETE |
| --- | --- | --- | --- |
| users – patient\_profiles | 1 – 0..1 | patient\_profiles.user\_id | RESTRICT |
| users – doctors | 1 – 0..1 | doctors.user\_id | RESTRICT |
| specialties – doctors | 1 – N | doctors.specialty\_id | RESTRICT |
| specialties – services | 1 – N | services.specialty\_id | RESTRICT |
| doctors – services | N – N | doctor\_services (doctor\_id, service\_id) | CASCADE |
| doctors – shifts | 1 – N | shifts.doctor\_id | CASCADE |
| doctors – time\_offs | 1 – N | time\_offs.doctor\_id | CASCADE |
| users – time\_offs (người tạo) | 0..1 – N | time\_offs.created\_by (NULL = dữ liệu mẫu, hệ thống) | RESTRICT |
| users (bệnh nhân) – appointments | 1 – N | appointments.patient\_id | RESTRICT |
| doctors – appointments | 1 – N | appointments.doctor\_id | RESTRICT |
| services – appointments | 1 – N | appointments.service\_id | RESTRICT |
| appointments – appointment\_history | 1 – N | appointment\_history.appointment\_id | RESTRICT |
| users – appointment\_history | 0..1 – N | appointment\_history.actor\_id (NULL = hệ thống) | SET NULL |
| appointments – reviews | 1 – 0..1 | reviews.appointment\_id (UNIQUE) | RESTRICT |
| appointments – notifications | 1 – N | notifications.appointment\_id | RESTRICT |
| users – conversations | 1 – N | conversations.patient\_id | RESTRICT |
| conversations – messages | 1 – N | messages.conversation\_id | CASCADE |
| conversations – agent\_proposals | 1 – N | agent\_proposals.conversation\_id | CASCADE |
| appointments – agent\_proposals | 0..1 – N | agent\_proposals.appointment\_id | SET NULL |
| conversations – tool\_call\_logs | 1 – N | tool\_call\_logs.conversation\_id | CASCADE |
| users – support\_requests | 1 – N | support\_requests.patient\_id, handled\_by | RESTRICT |
| conversations – support\_requests | 0..1 – N | support\_requests.conversation\_id | SET NULL |
| users (bệnh nhân) – waitlist\_entries | 1 – N | waitlist\_entries.patient\_id | RESTRICT |
| services – waitlist\_entries | 1 – N | waitlist\_entries.service\_id | RESTRICT |
| doctors – waitlist\_entries | 0..1 – N | waitlist\_entries.doctor\_id (NULL = bác sĩ bất kỳ) | RESTRICT |
| appointments – waitlist\_entries | 0..1 – 0..1 | waitlist\_entries.appointment\_id (lịch đặt được nhờ lời mời) | RESTRICT |
| waitlist\_entries – slot\_offers | 1 – N | slot\_offers.waitlist\_entry\_id | RESTRICT |
| users (bệnh nhân) – slot\_offers | 1 – N | slot\_offers.patient\_id (chép từ lượt chờ để ràng buộc mỗi người một lời mời) | RESTRICT |
| doctors – slot\_offers | 1 – N | slot\_offers.doctor\_id | RESTRICT |
| slot\_offers – notifications | 0..1 – N | notifications.slot\_offer\_id (email lời mời) | RESTRICT |

Với `agent_proposals.appointment_id`: đề xuất BOOK để NULL cho tới khi xác nhận thành công thì gán lịch vừa tạo; RESCHEDULE và CANCEL bắt buộc có giá trị ngay từ đầu, WAITLIST (P3) luôn để NULL vì đề xuất tạo lượt chờ chứ không tạo lịch (ràng buộc CHECK ở mục 5).

Với `notifications`: từ bản cập nhật P3, mỗi dòng gắn đúng một trong hai, `appointment_id` (email của lịch hẹn) hoặc `slot_offer_id` (email lời mời của danh sách chờ), nên `appointment_id` cho phép NULL.

## 4. Kiểu enum

Các giá trị cố định được khai báo bằng `CREATE TYPE ... AS ENUM` để database tự từ chối giá trị sai.

| Enum | Giá trị | Dùng ở |
| --- | --- | --- |
| `user_role` | PATIENT, DOCTOR, ADMIN | users.role |
| `gender` | MALE, FEMALE, OTHER | patient\_profiles, doctors |
| `appointment_status` | BOOKED, ARRIVED, COMPLETED, CANCELLED, NO\_SHOW | appointments.status |
| `channel` | WEB, AGENT, ADMIN, SYSTEM | appointments.channel, appointment\_history.channel, waitlist\_entries.channel |
| `history_action` | CREATE, RESCHEDULE, CANCEL, STATUS\_CHANGE, NOTE\_UPDATE, FLAG, CONFIRM\_ATTENDANCE (P3) | appointment\_history.action |
| `notification_type` | BOOKED, RESCHEDULED, CANCELLED, REMINDER, WAITLIST\_OFFER (P3) | notifications.type |
| `notification_status` | PENDING, SENT, FAILED | notifications.status |
| `message_role` | USER, ASSISTANT, TOOL | messages.role |
| `proposal_type` | BOOK, RESCHEDULE, CANCEL, WAITLIST (P3) | agent\_proposals.type |
| `proposal_status` | PENDING, CONFIRMED, REJECTED, EXPIRED, FAILED | agent\_proposals.status |
| `support_status` | OPEN, DONE | support\_requests.status |
| `day_part` | MORNING, AFTERNOON, EVENING, ANY | waitlist\_entries.part\_of\_day (P3) |
| `waitlist_status` | ACTIVE, FULFILLED, CANCELLED, EXPIRED | waitlist\_entries.status (P3) |
| `offer_status` | OFFERED, ACCEPTED, DECLINED, EXPIRED | slot\_offers.status (P3) |

Tương ứng với SRS: BOOKED = Đã đặt, ARRIVED = Đã đến, COMPLETED = Đã khám, CANCELLED = Đã hủy, NO\_SHOW = Vắng mặt. Kênh ADMIN cho thao tác của quản trị, SYSTEM cho tác vụ nền (ví dụ hết hạn đề xuất).

Phần P3: lượt chờ ACTIVE = Đang chờ, FULFILLED = Đã đặt được nhờ lời mời, CANCELLED = Bệnh nhân hủy, EXPIRED = Đã qua khoảng ngày; lời mời OFFERED = Đang giữ, ACCEPTED = Đã đặt, DECLINED = Bệnh nhân bỏ qua, EXPIRED = Hết 15 phút hoặc khung không còn đặt được. `day_part` ánh xạ sang khoảng giờ cấu hình được như tham số buổi của Agent (sáng 07:00–12:00, chiều 12:00–17:00, tối 17:00–21:00), ANY là cả ngày. Giá trị mới của enum có sẵn được thêm bằng `ALTER TYPE … ADD VALUE` trong migration riêng.

## 5. Ràng buộc và chỉ mục

Quy tắc quan trọng nhất (BR-01, BR-09: không trùng lịch) được đặt ngay trong database bằng exclusion constraint, nên kể cả hai request chạy đồng thời cũng không thể tạo lịch chồng nhau.

### 5.1 Chống trùng lịch

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE appointments
  ADD CONSTRAINT ck_appointments_time_order CHECK (end_at > start_at),
  -- BR-01: một bác sĩ không có hai lịch chồng thời gian
  ADD CONSTRAINT excl_doctor_overlap EXCLUDE USING gist (
    doctor_id WITH =,
    tstzrange(start_at, end_at, '[)') WITH &&
  ) WHERE (status IN ('BOOKED', 'ARRIVED')),
  -- BR-09: một bệnh nhân không có hai lịch trùng giờ
  ADD CONSTRAINT excl_patient_overlap EXCLUDE USING gist (
    patient_id WITH =,
    tstzrange(start_at, end_at, '[)') WITH &&
  ) WHERE (status IN ('BOOKED', 'ARRIVED'));
```

Phần mở rộng P3 thêm một exclusion constraint cùng kiểu cho lời mời giữ khung:

```sql
-- BR-12: hai lời mời đang giữ không chồng giờ trên cùng bác sĩ
ALTER TABLE slot_offers
  ADD CONSTRAINT ck_slot_offers_time_order CHECK (end_at > start_at),
  ADD CONSTRAINT excl_offer_overlap EXCLUDE USING gist (
    doctor_id WITH =,
    tstzrange(start_at, end_at, '[)') WITH &&
  ) WHERE (status = 'OFFERED');
```

Lời mời và lịch hẹn nằm ở hai bảng nên không constraint nào chặn chúng chồng nhau. Scheduling Engine coi lời mời OFFERED chưa quá `expires_at` là khoảng bận với mọi người trừ người được mời, và luồng tạo lời mời khóa dòng bác sĩ `FOR UPDATE` như khi thêm ngày nghỉ, nên không có lời mời cho khung vừa có người đặt (System Design mục 5.8). Điều kiện `expires_at > now` nằm ở truy vấn chứ không ở `WHERE` của constraint vì `now()` thay đổi; lời mời quá hạn tự hết tác dụng giữ khung kể cả khi tác vụ nền chưa kịp chuyển nó sang EXPIRED.

Khoảng `[)` cho phép lịch 08:00–08:20 và 08:20–08:40 nằm sát nhau. Khi vi phạm, PostgreSQL trả lỗi `23P01`; backend bắt lỗi này và trả HTTP 409 kèm gợi ý khung khác. Lịch Đã hủy, Vắng mặt, Đã khám không nằm trong điều kiện `WHERE` nên tự động trả lại khung giờ.

### 5.2 Ràng buộc khác

| Bảng | Ràng buộc | Lý do |
| --- | --- | --- |
| users | `UNIQUE (lower(email))` | Email không trùng, không phân biệt hoa thường |
| services | `CHECK (duration_min BETWEEN 10 AND 120 AND duration_min % 5 = 0)`, `CHECK (ref_price_vnd >= 0)`, `UNIQUE (specialty_id, name)` | FR-CAT-02 |
| shifts | `CHECK (weekday BETWEEN 1 AND 7)`, `CHECK (end_time > start_time)`, `CHECK (valid_to IS NULL OR valid_to >= valid_from)` | Ca hợp lệ; ca chồng ca kiểm tra ở tầng service |
| time\_offs | `CHECK (end_at > start_at)` |  |
| appointments | `UNIQUE (code)` | Mã lịch hẹn `LH-YYMMDD-XXXX` |
| reviews | `UNIQUE (appointment_id)`, `CHECK (rating BETWEEN 1 AND 5)` | Một đánh giá mỗi lịch |
| notifications | `UNIQUE (appointment_id, type) WHERE type = 'REMINDER'` | Mỗi lịch chỉ nhắc một lần (FR-NTF-02) |
| agent\_proposals | `CHECK (type IN ('BOOK', 'WAITLIST') OR appointment_id IS NOT NULL)` | Đổi/hủy phải chỉ rõ lịch nào; WAITLIST thêm ở P3 |
| notifications | `CHECK ((appointment_id IS NULL) <> (slot_offer_id IS NULL))` | Mỗi email thuộc đúng một lịch hẹn hoặc một lời mời (P3) |
| waitlist\_entries | `CHECK (date_to >= date_from AND date_to - date_from <= 13)`, `UNIQUE (appointment_id) WHERE appointment_id IS NOT NULL` | Khoảng ngày tối đa 14 ngày (FR-WL-01); một lịch chỉ lấp một lượt chờ |
| slot\_offers | `UNIQUE (patient_id) WHERE status = 'OFFERED'`, `UNIQUE (waitlist_entry_id) WHERE status = 'OFFERED'` | Mỗi bệnh nhân, mỗi lượt chờ có tối đa một lời mời đang giữ (BR-12) |

Tên ràng buộc theo quy ước của `backend/app/db/base.py`: `ck_<bảng>_<tên>`, `uq_<bảng>_<các cột>`, `fk_<bảng>_<cột>_<bảng đích>`; riêng hai exclusion constraint giữ tên ở mục 5.1 vì backend dựa vào tên để trả `SLOT_TAKEN`, `PATIENT_OVERLAP`.

Các quy tắc phụ thuộc thời điểm hiện tại (mốc 2 giờ, cửa sổ 30 ngày, tối đa 3 lịch đang chờ) không đặt bằng CHECK vì `now()` thay đổi; chúng kiểm tra ở tầng service trong cùng transaction. Giới hạn 3 lượt chờ đang hiệu lực (P3) cũng đếm ở service sau khi khóa dòng bệnh nhân, như giới hạn 3 lịch.

### 5.3 Chỉ mục

| Chỉ mục | Phục vụ |
| --- | --- |
| `appointments (doctor_id, start_at)` | Tính khung trống, lịch khám bác sĩ |
| `appointments (patient_id, start_at DESC)` | Lịch của tôi |
| `appointments (start_at) WHERE needs_attention` | Hàng chờ cần xử lý của quản trị |
| `shifts (doctor_id, weekday)` | Tính khung trống |
| `time_offs (doctor_id, start_at)` | Tính khung trống |
| `appointment_history (appointment_id, created_at)` | Xem lịch sử thay đổi |
| `notifications (scheduled_at) WHERE status = 'PENDING'` | Tác vụ nền gửi email |
| `agent_proposals (expires_at) WHERE status = 'PENDING'` | Tác vụ nền hết hạn đề xuất |
| `messages (conversation_id, created_at)` | Tải lịch sử chat |
| `tool_call_logs (conversation_id, created_at)`, `(tool_name)` | Đánh giá Agent |
| `agent_proposals (conversation_id)`, `support_requests (conversation_id)` | Job xóa hội thoại cũ (CASCADE, SET NULL) không quét cả bảng |
| `slot_offers (doctor_id, start_at) WHERE status = 'OFFERED'` | Engine coi khung đang giữ là bận (P3) |
| `slot_offers (expires_at) WHERE status = 'OFFERED'` | Tác vụ nền hết hạn lời mời (P3) |
| `slot_offers (waitlist_entry_id)` | Không mời lại đúng khung đã mời cho cùng lượt chờ (P3) |
| `waitlist_entries (created_at) WHERE status = 'ACTIVE'`, `waitlist_entries (patient_id) WHERE status = 'ACTIVE'` | Ghép lời mời theo thứ tự đăng ký; đếm lượt chờ của bệnh nhân (P3) |
| `appointment_history (created_at) WHERE action IN ('CANCEL', 'RESCHEDULE')` | Tác vụ nền tìm khung vừa trống để mời người chờ (P3) |

Tìm kiếm không dấu (FR-CAT-04) dùng extension `unaccent` với `ILIKE`; với khoảng 20 dịch vụ và 20 bác sĩ thì chưa cần chỉ mục trigram.

## 6. Quyết định thiết kế

| Quyết định | Lý do |
| --- | --- |
| Một bảng `users` cho cả 3 vai trò, thông tin riêng tách sang bảng hồ sơ 1–1 | Một cơ chế đăng nhập và phân quyền; bảng hồ sơ không có cột thừa |
| Không lưu bảng khung giờ (slot) | Khung trống tính động từ ca làm − ngày nghỉ − lịch hẹn, không phải đồng bộ khi quản trị sửa ca |
| Lịch hẹn lưu cả `start_at` và `end_at` | Exclusion constraint cần khoảng thời gian; đổi thời lượng dịch vụ sau này không làm sai lịch cũ |
| Đổi lịch là UPDATE trên cùng dòng | Giữ nguyên mã lịch hẹn (UC06); giá trị cũ nằm trong `appointment_history` |
| UUID cho `conversations` và `agent_proposals`, bigint cho bảng còn lại | Hai id này lộ ra giao diện và thẻ xác nhận, nên không được đoán được |
| `jsonb` cho payload đề xuất, tham số tool, giá trị cũ/mới | Cấu trúc thay đổi theo loại thao tác; chỉ dùng để thực thi đề xuất, ghi log và hiển thị |
| `reviews` không lưu `doctor_id` | Suy ra qua lịch hẹn, tránh hai nguồn dữ liệu lệch nhau |
| Không có bảng refresh token | JWT không trạng thái là đủ cho đồ án; nếu cần thu hồi token sẽ thêm sau |
| Lời mời giữ khung là bảng riêng `slot_offers`, không phải lịch hẹn ở trạng thái "giữ chỗ" (P3) | Không thêm trạng thái vào sơ đồ BR-11, không đụng exclusion constraint của lịch hẹn; lời mời hết tác dụng theo `expires_at` mà không cần tác vụ nền |
| Xác nhận tham dự là cột thời điểm `attendance_confirmed_at`, không phải trạng thái (P3) | Xác nhận không đổi việc lịch chiếm khung; đổi giờ khám thì cột về NULL để bệnh nhân xác nhận lại giờ mới |
| Mã check-in và liên kết trong email không lưu trong database (P3) | Ký HMAC từ id lịch cùng ngày khám hoặc giờ bắt đầu; đổi giờ là liên kết cũ tự mất hiệu lực, không cần bảng token hay thao tác thu hồi |
| Nhãn nguy cơ vắng mặt tính khi đọc, không lưu (P3) | Luôn theo dữ liệu mới nhất (bệnh nhân vừa xác nhận thì nhãn giảm ngay); không lưu thêm dữ liệu hồ sơ hóa bệnh nhân |

### Điểm khác so với SRS 1.0

ERD bổ sung một số chi tiết khi thiết kế ở mức bảng; SRS mục 6.1 cần cập nhật theo:

- Thêm bảng `notifications` (P1) để xếp hàng và thử lại email theo FR-NTF-02, 03, nên có 17 bảng thay vì 16 thực thể.
- Thêm cột `users.failed_login_count`, `users.locked_until` cho FR-AUTH-03; `appointments.cancel_reason` cho FR-APT-03; `time_offs.created_by`.
- Enum `channel` có thêm ADMIN và SYSTEM ngoài WEB, AGENT, để nhật ký phân biệt thao tác của quản trị và tác vụ nền.
- `agent_proposals` không lưu `patient_id`; bệnh nhân được xác định qua hội thoại.

### Cập nhật cho phần mở rộng P3 (26/10/2026)

SRS 1.1 mục 6.1 đã cập nhật theo các điểm dưới đây.

- Thêm nhóm Danh sách chờ: bảng `waitlist_entries`, `slot_offers` (UC21, BR-12), exclusion constraint `excl_offer_overlap`.
- Thêm cột `appointments.attendance_confirmed_at` (UC23) và `notifications.slot_offer_id`; `notifications.appointment_id` cho phép NULL.
- Thêm enum `day_part`, `waitlist_status`, `offer_status`; thêm giá trị WAITLIST\_OFFER, WAITLIST, CONFIRM\_ATTENDANCE vào enum có sẵn; nới CHECK của `agent_proposals` cho đề xuất WAITLIST.
- Check-in tại phòng khám (UC22) không thêm bảng hay cột: dùng trạng thái ARRIVED và lịch sử thay đổi đã có.
- Migration chỉ thêm (expand): bảng mới, cột cho phép NULL, giá trị enum mới, nới NOT NULL và CHECK; bản code trước đó vẫn chạy được với schema mới chừng nào chưa có dòng mang giá trị enum mới (rollback code sau khi đã có dữ liệu P3 thì dọn trước, System Design mục 7.3).
- Đã hiện thực ngày 27/10/2026 bằng migration 0002 (giá trị enum) và 0003 (bảng, cột, ràng buộc, chỉ mục); có test cho các ràng buộc viết tay.
