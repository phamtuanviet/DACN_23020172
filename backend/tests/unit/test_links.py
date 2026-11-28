"""Mã check-in và liên kết trong email (BR-13, docs mục 5.9, 5.10): ký, đọc, chặn mã bị sửa."""

from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import SecretStr

from app.core import links
from app.core.config import Environment, Settings

VN = ZoneInfo("Asia/Ho_Chi_Minh")
KEY = b"khoa-thu-nghiem"
DAY = date(2026, 10, 17)
START = datetime(2026, 10, 17, 8, 0, tzinfo=VN)


def test_checkin_code_round_trips_and_fits_qr_alphanumeric_mode() -> None:
    code = links.checkin_code(KEY, 4120, DAY)
    assert code.startswith("C1.4120.20261017.")
    # Chỉ chữ in hoa, chữ số, dấu chấm: QR dùng chế độ chữ-số nên mã nhỏ
    assert all(ch.isdigit() or ch.isupper() or ch == "." for ch in code)
    assert len(code) <= 50
    assert links.read_checkin_code(KEY, code) == links.CheckinClaim(4120, DAY)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda c: c.replace("4120", "4121"),  # đổi lịch
        lambda c: c.replace("20261017", "20261018"),  # đổi ngày
        lambda c: c[:-1] + ("A" if c[-1] != "A" else "B"),  # sửa chữ ký
        lambda c: c.replace("C1", "A1"),  # sai mục đích
        lambda c: c.rsplit(".", 1)[0],  # thiếu chữ ký
        lambda _: "rác",
    ],
)
def test_tampered_checkin_codes_are_rejected(tamper: Callable[[str], str]) -> None:
    code = links.checkin_code(KEY, 4120, DAY)
    assert links.read_checkin_code(KEY, tamper(code)) is None


def test_checkin_code_from_another_key_is_rejected() -> None:
    code = links.checkin_code(b"khoa-khac", 4120, DAY)
    assert links.read_checkin_code(KEY, code) is None


def test_attendance_token_round_trips_and_carries_the_signed_start() -> None:
    token = links.attendance_token(KEY, 77, START)
    claim = links.read_attendance_token(KEY, token)
    assert claim is not None
    assert claim.appointment_id == 77
    assert claim.start_at == START  # cùng thời điểm, khác múi giờ biểu diễn


def test_codes_are_not_interchangeable() -> None:
    """Mục đích nằm trong phần được ký: mã check-in không dùng làm liên kết email và ngược lại."""
    code = links.checkin_code(KEY, 77, DAY)
    token = links.attendance_token(KEY, 77, START)
    assert links.read_attendance_token(KEY, code) is None
    assert links.read_checkin_code(KEY, token) is None
    swapped = "A1" + code[2:]
    assert links.read_attendance_token(KEY, swapped) is None


def test_signing_key_prefers_its_own_secret_and_otherwise_derives_from_jwt() -> None:
    own = Settings(
        _env_file=None,
        app_env=Environment.DEVELOPMENT,
        link_signing_key=SecretStr("rieng"),
    )
    derived = Settings(_env_file=None, app_env=Environment.DEVELOPMENT)
    assert links.signing_key(own) == b"rieng"
    key = links.signing_key(derived)
    assert len(key) == 32
    # Không trùng khóa ký JWT, và ổn định giữa các lần gọi
    assert key != derived.jwt_keys.get_secret_value().encode()
    assert key == links.signing_key(derived)
