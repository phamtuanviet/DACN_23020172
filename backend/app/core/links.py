"""Ký và kiểm tra mã check-in, liên kết trong email nhắc (BR-13, TD-36, docs mục 5.9, 5.10).

Không lưu gì trong database: mã và liên kết là chuỗi có chữ ký HMAC-SHA256, phần được ký gồm mục
đích (`checkin`, `attend`), id lịch hẹn và ngày khám hoặc giờ bắt đầu. Đổi ngày, đổi giờ là mã cũ
tự hỏng; mục đích nằm trong phần được ký nên mã này không dùng thay mã kia được.

Chuỗi chỉ gồm chữ in hoa, chữ số và dấu chấm: QR dùng được chế độ chữ-số nên mã nhỏ, quét nhanh.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.core.config import Settings

CHECKIN_PREFIX = "C1"
ATTEND_PREFIX = "A1"
SIGNATURE_BYTES = 16  # 128 bit: đủ chống đoán, chuỗi vẫn ngắn
_DERIVE_CONTEXT = b"dacn-link-signing-v1"


def signing_key(settings: Settings) -> bytes:
    """Khóa ký riêng nếu đã cấu hình; không thì suy ra từ khóa JWT hiện tại bằng HMAC với một
    ngữ cảnh cố định, để khóa ký liên kết không trùng khóa ký token."""
    if settings.link_signing_key is not None:
        return settings.link_signing_key.get_secret_value().encode()
    current = settings.jwt_keys.get_secret_value().split(",")[0].strip()
    secret = current.partition(":")[2] or current
    return hmac.new(secret.encode(), _DERIVE_CONTEXT, hashlib.sha256).digest()


def _signature(key: bytes, message: str) -> str:
    digest = hmac.new(key, message.encode(), hashlib.sha256).digest()[:SIGNATURE_BYTES]
    return base64.b32encode(digest).decode().rstrip("=")


def _valid(key: bytes, message: str, signature: str) -> bool:
    return hmac.compare_digest(_signature(key, message), signature)


# ---------------------------------------------------------------------------- mã check-in
def checkin_code(key: bytes, appointment_id: int, day: date) -> str:
    """Mã QR của một lịch hẹn, chỉ hợp lệ trong ngày khám `day` (FR-CHK-01)."""
    stamp = f"{day:%Y%m%d}"
    signature = _signature(key, f"checkin|{appointment_id}|{stamp}")
    return f"{CHECKIN_PREFIX}.{appointment_id}.{stamp}.{signature}"


@dataclass(frozen=True, slots=True)
class CheckinClaim:
    appointment_id: int
    day: date


def read_checkin_code(key: bytes, code: str) -> CheckinClaim | None:
    """Đúng định dạng và đúng chữ ký thì trả lịch và ngày khám đã ký; người gọi so với hôm nay."""
    parts = code.strip().upper().split(".")
    if len(parts) != 4 or parts[0] != CHECKIN_PREFIX:
        return None
    _, raw_id, stamp, signature = parts
    if not raw_id.isdigit() or len(raw_id) > 18 or len(stamp) != 8 or not stamp.isdigit():
        return None
    if not _valid(key, f"checkin|{raw_id}|{stamp}", signature):
        return None
    try:
        day = datetime.strptime(stamp, "%Y%m%d").date()
    except ValueError:
        return None
    return CheckinClaim(int(raw_id), day)


# ---------------------------------------------------------------------------- liên kết email
def attendance_token(key: bytes, appointment_id: int, start_at: datetime) -> str:
    """Token của liên kết "Tôi sẽ đến", "Không đến được" trong email nhắc (FR-ATT-01): hết hạn
    lúc bắt đầu khám, hỏng khi lịch đổi giờ."""
    stamp = str(int(start_at.timestamp()))
    signature = _signature(key, f"attend|{appointment_id}|{stamp}")
    return f"{ATTEND_PREFIX}.{appointment_id}.{stamp}.{signature}"


@dataclass(frozen=True, slots=True)
class AttendanceClaim:
    appointment_id: int
    start_at: datetime  # giờ bắt đầu lúc ký; khác giờ hiện tại của lịch là lịch đã dời


def read_attendance_token(key: bytes, token: str) -> AttendanceClaim | None:
    parts = token.strip().split(".")
    if len(parts) != 4 or parts[0] != ATTEND_PREFIX:
        return None
    _, raw_id, stamp, signature = parts
    if not raw_id.isdigit() or len(raw_id) > 18 or not stamp.isdigit() or len(stamp) > 12:
        return None
    if not _valid(key, f"attend|{raw_id}|{stamp}", signature):
        return None
    return AttendanceClaim(int(raw_id), datetime.fromtimestamp(int(stamp), tz=UTC))
