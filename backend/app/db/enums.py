"""Enum dùng chung, khớp các kiểu ENUM của PostgreSQL ở ERD mục 4."""

from enum import StrEnum


class UserRole(StrEnum):
    PATIENT = "PATIENT"
    DOCTOR = "DOCTOR"
    ADMIN = "ADMIN"


class Gender(StrEnum):
    MALE = "MALE"
    FEMALE = "FEMALE"
    OTHER = "OTHER"


class AppointmentStatus(StrEnum):
    BOOKED = "BOOKED"
    ARRIVED = "ARRIVED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class Channel(StrEnum):
    WEB = "WEB"
    AGENT = "AGENT"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"


class HistoryAction(StrEnum):
    CREATE = "CREATE"
    RESCHEDULE = "RESCHEDULE"
    CANCEL = "CANCEL"
    STATUS_CHANGE = "STATUS_CHANGE"
    NOTE_UPDATE = "NOTE_UPDATE"
    FLAG = "FLAG"
    CONFIRM_ATTENDANCE = "CONFIRM_ATTENDANCE"  # P3: bệnh nhân xác nhận sẽ đến (UC23)


class NotificationType(StrEnum):
    BOOKED = "BOOKED"
    RESCHEDULED = "RESCHEDULED"
    CANCELLED = "CANCELLED"
    REMINDER = "REMINDER"
    WAITLIST_OFFER = "WAITLIST_OFFER"  # P3: lời mời giữ khung của danh sách chờ (UC21)


class NotificationStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


class MessageRole(StrEnum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"
    TOOL = "TOOL"


class ProposalType(StrEnum):
    BOOK = "BOOK"
    RESCHEDULE = "RESCHEDULE"
    CANCEL = "CANCEL"
    WAITLIST = "WAITLIST"  # P3: đăng ký chờ khi hết khung (FR-WL-04)


class ProposalStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"


class SupportStatus(StrEnum):
    OPEN = "OPEN"
    DONE = "DONE"


# ---------------------------------------------------------------------------- phần mở rộng P3
class DayPart(StrEnum):
    """Buổi của lượt chờ; khoảng giờ cấu hình ở `scheduling.service.DAY_PARTS`."""

    MORNING = "MORNING"
    AFTERNOON = "AFTERNOON"
    EVENING = "EVENING"
    ANY = "ANY"


class WaitlistStatus(StrEnum):
    ACTIVE = "ACTIVE"  # đang chờ
    FULFILLED = "FULFILLED"  # đã đặt được nhờ lời mời
    CANCELLED = "CANCELLED"  # bệnh nhân hủy
    EXPIRED = "EXPIRED"  # đã qua khoảng ngày


class OfferStatus(StrEnum):
    OFFERED = "OFFERED"  # đang giữ khung
    ACCEPTED = "ACCEPTED"  # đã đặt
    DECLINED = "DECLINED"  # bệnh nhân bỏ qua, hoặc hủy lượt chờ
    EXPIRED = "EXPIRED"  # hết 15 phút, hoặc khung không còn đặt được
