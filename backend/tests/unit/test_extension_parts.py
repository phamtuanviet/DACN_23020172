"""Các phần nhỏ của phần mở rộng P3: lọc sự kiện SSE theo vai trò (docs mục 8.5), nhãn lượt chờ,
tham số đề xuất WAITLIST của Agent, nội dung email lời mời và nút xác nhận trong email nhắc."""

import asyncio
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from starlette.requests import Request

from app.core.actor import Actor
from app.core.errors import AppError
from app.core.events import Event, EventType
from app.db.enums import Channel, DayPart, NotificationType, UserRole
from app.modules.agent.proposals import ProposeArgs, _waitlist_notice
from app.modules.checkin import router as checkin_router
from app.modules.checkin.service import code_suffix, display_event, visible_event
from app.modules.notifications.content import (
    AppointmentFacts,
    ClinicInfo,
    OfferFacts,
    build_email,
    build_offer_email,
)
from app.modules.notifications.mailer import render
from app.modules.waitlist.schemas import WaitlistEntryOut, WaitlistJoin
from app.modules.waitlist.service import _fully_taken, describe

VN = ZoneInfo("Asia/Ho_Chi_Minh")
TODAY = "2026-10-17"
ADMIN = Actor(1, UserRole.ADMIN, Channel.ADMIN)
DOCTOR = Actor(7, UserRole.DOCTOR, Channel.WEB)
PATIENT = Actor(20, UserRole.PATIENT, Channel.WEB)
CHANGED_OTHER = Event(
    EventType.APPOINTMENT_CHANGED, doctor_id=7, day=TODAY, appointment_id=99, patient_id=21
)
QUEUE = Event(EventType.QUEUE_CHANGED, doctor_id=7, day=TODAY)
OFFER_MINE = Event(EventType.OFFER_CREATED, doctor_id=7, day=TODAY, patient_id=20, offer_id=5)


# ---------------------------------------------------------------------------- sự kiện SSE
def test_events_survive_json_and_ignore_garbage() -> None:
    assert Event.from_json(CHANGED_OTHER.to_json()) == CHANGED_OTHER
    assert Event.from_json("không phải json") is None
    assert Event.from_json('{"type": "la"}') is None


@pytest.mark.parametrize(
    "raw",
    [
        '["queue.changed"]',
        '{"type": "queue.changed", "doctor_id": "<b>7</b>", "day": "2026-10-17"}',
        '{"type": "queue.changed", "doctor_id": {"a": 1}, "day": "2026-10-17"}',
        '{"type": "queue.changed", "doctor_id": true, "day": "2026-10-17"}',
        '{"type": "queue.changed", "doctor_id": 7, "day": "<script>"}',
        '{"type": "queue.changed", "doctor_id": 7, "day": 20261017}',
        '{"type": "queue.changed", "doctor_id": 7, "day": "٢٠٢٦-١٠-١٧"}',
        '{"type": "offer.created", "patient_id": "20", "offer_id": 5}',
        pytest.param(
            '{"type": "queue.changed", "x": ' + "[" * 100_000 + "]" * 100_000 + "}",
            id="json-long-qua-sau",
        ),
    ],
)
def test_events_with_wrong_types_are_dropped(raw: str) -> None:
    """Luồng công khai chép `doctor_id`, `day` ra ngoài: dữ liệu sai kiểu trên kênh thì bỏ."""
    assert Event.from_json(raw) is None


def test_admin_sees_appointment_and_queue_signals_but_not_offers() -> None:
    assert visible_event(CHANGED_OTHER, ADMIN, TODAY) == {
        "doctor_id": 7,
        "day": TODAY,
        "appointment_id": 99,
    }
    assert visible_event(OFFER_MINE, ADMIN, TODAY) is None


def test_doctor_only_hears_about_their_own_schedule() -> None:
    assert visible_event(CHANGED_OTHER, DOCTOR, TODAY) == {
        "doctor_id": 7,
        "day": TODAY,
        "appointment_id": 99,
    }
    assert visible_event(QUEUE, DOCTOR, TODAY) == {"doctor_id": 7, "day": TODAY}
    other_doctor = Event(EventType.QUEUE_CHANGED, doctor_id=8, day=TODAY)
    assert visible_event(other_doctor, DOCTOR, TODAY) is None
    # lời mời của người chờ chỉ gửi cho người được mời, kể cả khi đúng bác sĩ này
    assert visible_event(OFFER_MINE, DOCTOR, TODAY) is None


def test_patient_never_receives_other_patients_appointment_ids() -> None:
    assert visible_event(CHANGED_OTHER, PATIENT, TODAY) is None
    mine = Event(
        EventType.APPOINTMENT_CHANGED, doctor_id=7, day=TODAY, appointment_id=3, patient_id=20
    )
    assert visible_event(mine, PATIENT, TODAY) == {"appointment_id": 3}
    assert visible_event(OFFER_MINE, PATIENT, TODAY) == {"offer_id": 5}


def test_patient_hears_todays_queue_signals_like_the_public_display() -> None:
    """Tín hiệu hàng đợi chỉ có id bác sĩ và ngày, như màn hình chờ: bệnh nhân nào cũng nhận, kể cả
    lịch đặt hay check-in sau khi mở luồng; ngày khác thì không."""
    assert visible_event(QUEUE, PATIENT, TODAY) == {"doctor_id": 7, "day": TODAY}
    other_doctor = Event(EventType.QUEUE_CHANGED, doctor_id=8, day=TODAY)
    assert visible_event(other_doctor, PATIENT, TODAY) == {"doctor_id": 8, "day": TODAY}
    assert visible_event(QUEUE, PATIENT, "2026-10-18") is None


def test_public_display_only_gets_todays_queue_signals() -> None:
    assert display_event(QUEUE, TODAY) == {"doctor_id": 7, "day": TODAY}
    assert display_event(CHANGED_OTHER, TODAY) is None
    assert display_event(OFFER_MINE, TODAY) is None


async def test_concurrent_display_streams_cannot_exceed_the_cap() -> None:
    """Trần luồng công khai giữ chỗ ngay lúc kiểm: mở đồng thời không lọt quá trần; luồng đóng
    thì trả chỗ."""
    request = Request({"type": "http", "client": ("203.0.113.9", 4000), "headers": []})
    cap = checkin_router.DISPLAY_STREAMS_PER_IP
    streams = [checkin_router._display_stream(request) for _ in range(cap + 3)]
    results = await asyncio.gather(*(anext(s) for s in streams), return_exceptions=True)
    opened = [s for s, r in zip(streams, results, strict=True) if isinstance(r, str)]
    refused = [r for r in results if isinstance(r, AppError)]
    assert len(opened) == cap
    assert len(refused) == 3 and all(r.status == 429 for r in refused)

    await opened[0].aclose()
    again = checkin_router._display_stream(request)
    assert await anext(again) == "ip:203.0.113.9"
    for stream in [*opened[1:], again]:
        await stream.aclose()
    assert "ip:203.0.113.9" not in checkin_router._streams


def test_code_suffix_is_four_characters() -> None:
    assert code_suffix("LH-261019-1P5E") == "1P5E"


# ---------------------------------------------------------------------------- danh sách chờ
def test_waitlist_label_reads_like_the_card() -> None:
    join = WaitlistJoin(
        service_id=1,
        date_from=date(2026, 10, 17),
        date_to=date(2026, 10, 30),
        part_of_day=DayPart.MORNING,
    )
    assert describe(join) == "Sáng, Thứ Bảy 17/10 – Thứ Sáu 30/10"
    single = join.model_copy(update={"date_to": date(2026, 10, 17), "part_of_day": DayPart.ANY})
    assert describe(single) == "Cả ngày, Thứ Bảy 17/10"


def test_fully_taken_needs_the_whole_interval_covered() -> None:
    """Bước lọc nhanh của worker: chỉ bỏ qua khoảng đã bị lịch, lời mời phủ kín."""

    def t(hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 10, 12, hour, minute, tzinfo=VN)

    assert _fully_taken(t(9), t(10), [(t(9, 30), t(10)), (t(9), t(9, 30))])
    assert _fully_taken(t(9), t(10), [(t(8), t(11))])
    assert not _fully_taken(t(9), t(10), [(t(9), t(9, 30))])
    assert not _fully_taken(t(9), t(10), [(t(9), t(9, 20)), (t(9, 40), t(10))])
    assert not _fully_taken(t(9), t(10), [])


def test_waitlist_notice_uses_the_configured_hold() -> None:
    entry = WaitlistEntryOut.model_validate(
        {
            "id": 1,
            "status": "ACTIVE",
            "service": {"id": 1, "name": "Khám da liễu tổng quát"},
            "doctor": None,
            "date_from": "2026-10-17",
            "date_to": "2026-10-17",
            "part_of_day": "MORNING",
            "channel": "AGENT",
            "created_at": "2026-10-10T09:00:00+07:00",
            "offer": None,
            "appointment_id": None,
        }
    )
    assert "giữ khung cho bạn 10 phút" in _waitlist_notice(entry, 10)


def test_waitlist_join_rejects_reversed_range() -> None:
    with pytest.raises(ValidationError):
        WaitlistJoin(service_id=1, date_from=date(2026, 10, 18), date_to=date(2026, 10, 17))


@pytest.mark.parametrize(
    ("args", "valid"),
    [
        (
            {
                "action": "WAITLIST",
                "service_id": 1,
                "date_from": "2026-10-17",
                "date_to": "2026-10-24",
            },
            True,
        ),
        (
            {
                "action": "WAITLIST",
                "service_id": 1,
                "doctor_id": 2,
                "date_from": "2026-10-17",
                "date_to": "2026-10-17",
                "part_of_day": "morning",
            },
            True,
        ),
        ({"action": "WAITLIST", "service_id": 1, "date_from": "2026-10-17"}, False),
        ({"action": "WAITLIST", "date_from": "2026-10-17", "date_to": "2026-10-24"}, False),
        (
            {
                "action": "WAITLIST",
                "service_id": 1,
                "date_from": "2026-10-17",
                "date_to": "2026-10-24",
                "part_of_day": "night",
            },
            False,
        ),
    ],
)
def test_waitlist_proposal_args(args: dict[str, object], valid: bool) -> None:
    if valid:
        ProposeArgs.model_validate(args)
    else:
        with pytest.raises(ValidationError):
            ProposeArgs.model_validate(args)


# ---------------------------------------------------------------------------- email
CLINIC = ClinicInfo(
    name="Phòng khám DACN",
    address="1 Đường Mẫu, Hà Nội",
    phone="024 0000 0000",
    base_url="https://app.example.com/",
    change_deadline_hours=2,
)
START = datetime(2026, 10, 17, 8, 0, tzinfo=VN)


def test_offer_email_states_the_hold_deadline_without_an_appointment_code() -> None:
    facts = OfferFacts(
        service_name="Khám da liễu tổng quát",
        doctor_name="ThS. BS. Trần Minh",
        start_at=START,
        end_at=datetime.combine(START.date(), time(8, 20), tzinfo=VN),
        expires_at=datetime(2026, 10, 16, 9, 15, tzinfo=VN),
    )
    content = build_offer_email(facts, CLINIC)
    assert content.subject == "Có chỗ trống Thứ Bảy 17/10 lúc 08:00, giữ cho bạn đến 09:15"
    assert content.links[0].label == "Đặt ngay"
    assert content.links[0].url == "https://app.example.com/me/appointments"
    email = render(content, "lan@example.com")
    assert "Mã lịch hẹn" not in email.html and "Mã lịch hẹn" not in email.text
    assert "09:15" in email.text


def test_reminder_with_a_token_offers_two_attendance_buttons_in_the_fragment() -> None:
    facts = AppointmentFacts(
        appointment_id=42,
        code="LH-261010-7KQ2",
        service_name="Khám da liễu tổng quát",
        doctor_name="ThS. BS. Trần Minh",
        start_at=START,
        end_at=datetime.combine(START.date(), time(8, 20), tzinfo=VN),
        attendance_token="A1.42.1792200000.ABC",
    )
    now = datetime(2026, 10, 16, 8, 15, tzinfo=VN)
    content = build_email(NotificationType.REMINDER, facts, CLINIC, now)
    labels = [link.label for link in content.links]
    assert labels == ["Tôi sẽ đến", "Không đến được", "Xem lịch hẹn"]
    # Token nằm sau dấu #: trình duyệt không gửi lên server khi mở trang (docs mục 5.10)
    assert content.links[0].url == (
        "https://app.example.com/attendance#t=A1.42.1792200000.ABC&a=confirm"
    )
    assert content.links[1].url.endswith("&a=decline")
    assert any("mã QR check-in" in note for note in content.notes)
