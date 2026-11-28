"""Danh sách chờ khi hết khung (P3: UC21, BR-12, FR-WL-01..04, AC-21, AC-22; docs mục 5.8).

Lời mời là khoảng bận có hạn trong Scheduling Engine: người khác không thấy, không đặt được khung
đang giữ; người được mời đặt qua đúng `AppointmentService.book`. Worker được gọi trực tiếp
(`Matcher`) thay vì chờ APScheduler.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import time, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_sessionmaker
from app.core.timeutil import local_datetime
from app.db.enums import (
    Channel,
    NotificationType,
    OfferStatus,
    UserRole,
    WaitlistStatus,
)
from app.db.models.appointments import Appointment, Notification
from app.db.models.schedule import TimeOff
from app.db.models.waitlist import SlotOffer, WaitlistEntry
from app.modules.notifications.service import NotificationSender
from app.modules.scheduling.engine import Slot
from app.modules.waitlist.jobs import match_waitlist, sweep_waitlist
from app.modules.waitlist.service import Matcher
from tests.integration.agent_support import (
    ScriptedModel,
    agent_settings,
    call,
    parse_sse,
    say,
    use_agent,
)
from tests.integration.conftest import MutableClock
from tests.integration.factories import (
    APP_SETTINGS,
    MONDAY,
    Clinic,
    add_appointment,
    add_time_off,
    at,
    bearer,
    build_clinic,
)
from tests.integration.test_notifications import FakeMailer

pytestmark = pytest.mark.integration

FIRST = 0  # bệnh nhân đăng ký chờ trước
SECOND = 1  # đăng ký sau
OTHER = 2  # người thứ ba, không chờ
FILLERS = range(3, 13)  # 10 bệnh nhân lấp kín sáng thứ Hai của bác sĩ 0


@pytest.fixture
async def clinic(app_client: AsyncClient, db: AsyncSession) -> Clinic:
    clinic = await build_clinic(db, patients=40)
    # Sáng thứ Hai 08:00–11:30 của bác sĩ 0 kín: 10 lịch 20 phút 08:00 … 11:00
    for offset, patient in enumerate(FILLERS):
        await add_appointment(
            db, clinic, patient_index=patient, start=_slot(offset), code=f"LH-261012-F{offset:03d}"
        )
    return clinic


def _slot(index: int) -> time:
    minutes = 8 * 60 + 20 * index
    return time(minutes // 60, minutes % 60)


def join_body(clinic: Clinic, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "service_id": clinic.service_id,
        "doctor_id": clinic.doctor_ids[0],
        "date_from": MONDAY.isoformat(),
        "date_to": MONDAY.isoformat(),
        "part_of_day": "MORNING",
    }
    body.update(overrides)
    return body


async def join(client: AsyncClient, clinic: Clinic, patient: int, **overrides: Any) -> Any:
    return await client.post(
        "/api/v1/waitlist",
        json=join_body(clinic, **overrides),
        headers=bearer(clinic.patient_ids[patient], UserRole.PATIENT),
    )


async def cancel_filler(client: AsyncClient, clinic: Clinic, db: AsyncSession, offset: int) -> int:
    """Một bệnh nhân lấp chỗ hủy lịch của mình: khung `offset` của sáng thứ Hai trống ra."""
    start = local_datetime(MONDAY, _slot(offset))
    from app.db.models.appointments import Appointment

    appointment_id = (
        await db.execute(select(Appointment.id).where(Appointment.start_at == start))
    ).scalar_one()
    await db.commit()
    patient = clinic.patient_ids[FILLERS[offset]]
    response = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel",
        json={},
        headers=bearer(patient, UserRole.PATIENT),
    )
    assert response.status_code == 200, response.text
    return appointment_id


def matcher(clock: MutableClock, settings: Settings = APP_SETTINGS) -> Matcher:
    return Matcher(get_sessionmaker(), clock, settings)


async def offers(db: AsyncSession) -> list[SlotOffer]:
    stmt = select(SlotOffer).order_by(SlotOffer.id).execution_options(populate_existing=True)
    rows = list((await db.execute(stmt)).scalars())
    await db.commit()
    return rows


async def entries(db: AsyncSession) -> list[WaitlistEntry]:
    stmt = (
        select(WaitlistEntry).order_by(WaitlistEntry.id).execution_options(populate_existing=True)
    )
    rows = list((await db.execute(stmt)).scalars())
    await db.commit()
    return rows


async def my_waitlist(client: AsyncClient, clinic: Clinic, patient: int) -> Any:
    response = await client.get(
        "/api/v1/waitlist/me", headers=bearer(clinic.patient_ids[patient], UserRole.PATIENT)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def book(client: AsyncClient, clinic: Clinic, patient: int, start: str) -> Any:
    return await client.post(
        "/api/v1/appointments",
        json={
            "service_id": clinic.service_id,
            "doctor_id": clinic.doctor_ids[0],
            "start_at": start,
        },
        headers=bearer(clinic.patient_ids[patient], UserRole.PATIENT),
    )


# ---------------------------------------------------------------------------- đăng ký chờ
async def test_join_only_when_the_condition_is_full(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """FR-WL-01: còn khung (bác sĩ bất kỳ có bác sĩ 1 rảnh) thì WAITLIST_NOT_NEEDED kèm khung để
    đặt ngay; điều kiện kín thì được chờ; đăng ký lại đúng điều kiện trả lượt cũ."""
    response = await join(app_client, clinic, FIRST, doctor_id=None)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "WAITLIST_NOT_NEEDED"
    assert len(body["details"]["slots"]) == 3
    assert body["details"]["slots"][0]["doctor_id"] == clinic.doctor_ids[1]

    first = await join(app_client, clinic, FIRST)
    assert first.status_code == 201, first.text
    entry = first.json()
    assert entry["status"] == "ACTIVE" and entry["part_of_day"] == "MORNING"
    assert entry["doctor"]["id"] == clinic.doctor_ids[0] and entry["offer"] is None
    again = await join(app_client, clinic, FIRST)
    assert again.json()["id"] == entry["id"]
    mine = await my_waitlist(app_client, clinic, FIRST)
    assert [e["id"] for e in mine["items"]] == [entry["id"]] and mine["max_active"] == 3


async def test_join_limits_and_ranges(app_client: AsyncClient, clinic: Clinic) -> None:
    """BR-12: tối đa 3 lượt chờ; khoảng tối đa 14 ngày, không bắt đầu trong quá khứ."""
    for part in ("MORNING", "ANY", "AFTERNOON"):  # chiều thứ Hai không có ca: cũng là kín
        assert (await join(app_client, clinic, FIRST, part_of_day=part)).status_code == 201
    fourth = await join(app_client, clinic, FIRST, part_of_day="EVENING")
    assert fourth.status_code == 409
    assert fourth.json()["code"] == "WAITLIST_LIMIT"

    too_long = await join(
        app_client, clinic, SECOND, date_to=(MONDAY + timedelta(days=14)).isoformat()
    )
    assert too_long.status_code == 422
    past = await join(
        app_client, clinic, SECOND, date_from=(MONDAY - timedelta(days=5)).isoformat()
    )
    assert past.status_code == 422
    wrong_doctor_role = await app_client.post(
        "/api/v1/waitlist", json=join_body(clinic), headers=bearer(clinic.admin_id, UserRole.ADMIN)
    )
    assert wrong_doctor_role.status_code == 403


# ---------------------------------------------------------------------------- lời mời
async def test_cancellation_offers_the_slot_to_the_earliest_registration(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """AC-21: hủy một lịch thì người chờ đăng ký sớm nhất nhận lời mời ở lượt worker kế tiếp;
    trong 15 phút giữ, người khác không thấy và không đặt được khung; người được mời đặt bằng một
    lần bấm, bấm lại không đặt thêm."""
    await join(app_client, clinic, FIRST)
    clock.advance(minutes=1)
    await join(app_client, clinic, SECOND)
    await cancel_filler(app_client, clinic, db, offset=2)  # 08:40–09:00 trống ra

    assert await matcher(clock).match_freed() == 1
    [offer] = await offers(db)
    assert offer.patient_id == clinic.patient_ids[FIRST]
    assert offer.start_at == local_datetime(MONDAY, time(8, 40))
    assert offer.expires_at == clock.now() + timedelta(minutes=15)
    mine = await my_waitlist(app_client, clinic, FIRST)
    assert mine["items"][0]["offer"]["start_at"] == at(MONDAY, 8, 40)
    assert (await my_waitlist(app_client, clinic, SECOND))["items"][0]["offer"] is None
    queued = (
        await db.execute(select(Notification).where(Notification.slot_offer_id == offer.id))
    ).scalar_one()
    await db.commit()
    assert queued.type is NotificationType.WAITLIST_OFFER

    availability = await app_client.get(
        "/api/v1/availability",
        params={
            "service_id": clinic.service_id,
            "doctor_id": clinic.doctor_ids[0],
            "date_from": MONDAY.isoformat(),
        },
    )
    starts = [s["start_at"] for s in availability.json()["days"][0]["slots"]]
    assert at(MONDAY, 8, 40) not in starts
    taken = await book(app_client, clinic, OTHER, at(MONDAY, 8, 40))
    assert taken.status_code == 409
    assert taken.json()["code"] == "SLOT_TAKEN"

    accepted = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={"reason": "Nổi mẩn đỏ"},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert accepted.status_code == 200, accepted.text
    appointment = accepted.json()
    assert appointment["start_at"] == at(MONDAY, 8, 40) and appointment["status"] == "BOOKED"
    again = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert again.status_code == 200 and again.json()["id"] == appointment["id"]
    first_entry = (await entries(db))[0]
    assert first_entry.status is WaitlistStatus.FULFILLED
    assert first_entry.appointment_id == appointment["id"]
    assert (await offers(db))[0].status is OfferStatus.ACCEPTED


async def test_expired_offer_goes_to_the_next_patient(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """AC-21: hết 15 phút mà chưa đặt thì lời mời hết hạn (kể cả khi chưa có worker, khung tự hết
    bị giữ) và người kế tiếp được mời; người cũ vẫn chờ, không được mời lại đúng khung đó."""
    await join(app_client, clinic, FIRST)
    clock.advance(minutes=1)
    await join(app_client, clinic, SECOND)
    await cancel_filler(app_client, clinic, db, offset=0)
    await matcher(clock).match_freed()
    [offer] = await offers(db)

    clock.advance(minutes=16)
    late = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT, clock.now()),
    )
    assert late.status_code == 409
    assert late.json()["code"] == "OFFER_EXPIRED"

    assert await matcher(clock).match_freed() == 1
    first, second = await offers(db)
    assert first.status is OfferStatus.EXPIRED
    assert second.patient_id == clinic.patient_ids[SECOND]
    assert second.start_at == offer.start_at
    assert (await entries(db))[0].status is WaitlistStatus.ACTIVE

    clock.advance(minutes=16)  # người thứ hai cũng để hết hạn: không còn ai để mời đúng khung đó
    assert await matcher(clock).match_freed() == 0


async def test_declining_hands_the_slot_on(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    await join(app_client, clinic, FIRST)
    clock.advance(minutes=1)
    await join(app_client, clinic, SECOND)
    await cancel_filler(app_client, clinic, db, offset=1)
    await matcher(clock).match_freed()
    [offer] = await offers(db)
    declined = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/decline",
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert declined.status_code == 200 and declined.json()["status"] == "ACTIVE"
    stranger = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[OTHER], UserRole.PATIENT),
    )
    assert stranger.status_code == 403
    assert await matcher(clock).match_freed() == 1
    assert (await offers(db))[1].patient_id == clinic.patient_ids[SECOND]


async def test_cancelling_the_entry_releases_its_offer(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    cancelled = await app_client.post(
        f"/api/v1/waitlist/{entry['id']}/cancel",
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert (await offers(db))[0].status is OfferStatus.DECLINED
    other = await app_client.post(
        f"/api/v1/waitlist/{entry['id']}/cancel",
        headers=bearer(clinic.patient_ids[SECOND], UserRole.PATIENT),
    )
    assert other.status_code == 403
    # khung trống lại: người khác đặt được ngay
    assert (await book(app_client, clinic, OTHER, at(MONDAY, 9))).status_code == 201


async def test_rescheduling_away_frees_the_old_slot(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    from app.db.models.appointments import Appointment

    await join(app_client, clinic, FIRST)
    start = local_datetime(MONDAY, _slot(5))
    moved_id = (
        await db.execute(select(Appointment.id).where(Appointment.start_at == start))
    ).scalar_one()
    await db.commit()
    response = await app_client.patch(
        f"/api/v1/appointments/{moved_id}/reschedule",
        json={"start_at": at(MONDAY, 8, 0), "doctor_id": clinic.doctor_ids[1]},
        headers=bearer(clinic.patient_ids[FILLERS[5]], UserRole.PATIENT),
    )
    assert response.status_code == 200, response.text
    assert await matcher(clock).match_freed() == 1
    assert (await offers(db))[0].start_at == start


async def test_held_slot_survives_twenty_concurrent_bookings(
    wide_pool: None,
    app_client: AsyncClient,
    clinic: Clinic,
    db: AsyncSession,
    clock: MutableClock,
) -> None:
    """BR-12 cùng BR-01: 20 người khác cùng đặt khung đang giữ đều nhận SLOT_TAKEN; người được mời
    vẫn đặt được."""
    await join(app_client, clinic, FIRST)
    await cancel_filler(app_client, clinic, db, offset=4)
    await matcher(clock).match_freed()
    [offer] = await offers(db)
    results = await asyncio.gather(
        *(book(app_client, clinic, patient, at(MONDAY, 9, 20)) for patient in range(13, 33))
    )
    assert {r.status_code for r in results} == {409}
    accepted = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert accepted.status_code == 200, accepted.text


async def test_sweep_finds_slots_freed_without_a_cancellation(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Quản trị gỡ ngày nghỉ (không có dòng history hủy): job quét 10 phút vẫn mời được; lượt chờ
    qua ngày cuối thì kết thúc."""
    saturday = MONDAY + timedelta(days=5)
    await add_time_off(db, clinic, doctor_index=1, day=saturday, start=time(8), end=time(12))
    entry = (
        await join(
            app_client,
            clinic,
            FIRST,
            doctor_id=clinic.doctor_ids[1],
            date_from=saturday.isoformat(),
            date_to=saturday.isoformat(),
        )
    ).json()
    assert entry["status"] == "ACTIVE"
    assert await matcher(clock).sweep() == 0
    async with db.begin():
        await db.execute(delete(TimeOff))
    assert await matcher(clock).sweep() == 1
    assert (await offers(db))[0].start_at == local_datetime(saturday, time(8))

    await join(app_client, clinic, SECOND)  # chờ sáng thứ Hai
    clock.advance(days=3)
    await matcher(clock).sweep()
    statuses = {e.patient_id: e.status for e in await entries(db)}
    assert statuses[clinic.patient_ids[SECOND]] is WaitlistStatus.EXPIRED


async def test_offer_email_is_sent_once_and_skipped_after_the_hold_ends(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    await join(app_client, clinic, FIRST)
    await join(app_client, clinic, SECOND, part_of_day="ANY")
    await cancel_filler(app_client, clinic, db, offset=6)
    await matcher(clock).match_freed()
    async with db.begin():
        await db.execute(delete(Notification).where(Notification.appointment_id.is_not(None)))
    mailer = FakeMailer()
    await NotificationSender(get_sessionmaker(), clock, APP_SETTINGS, mailer).send_due()
    assert [e.to for e in mailer.sent] == [clinic.emails[clinic.patient_ids[FIRST]]]
    assert mailer.sent[0].subject.startswith("Có chỗ trống Thứ Hai 12/10 lúc 10:00")

    # Lời mời mới cho người thứ hai, nhưng đã hết hạn trước khi worker gửi email: bỏ qua
    clock.advance(minutes=16)
    await matcher(clock).match_freed()
    clock.advance(minutes=16)
    mailer = FakeMailer()
    await NotificationSender(get_sessionmaker(), clock, APP_SETTINGS, mailer).send_due()
    assert mailer.sent == []


# ---------------------------------------------------------------------------- Agent (AC-22)
@pytest.fixture
async def agent_config() -> AsyncIterator[Settings]:
    settings = agent_settings()
    valkey = Redis.from_url(settings.valkey_url.get_secret_value())
    await valkey.flushdb()
    yield settings
    await valkey.flushdb()
    await valkey.aclose()


async def propose_waitlist(
    app: FastAPI, client: AsyncClient, clinic: Clinic, patient: int, config: Settings
) -> dict[str, Any]:
    """Một lượt chat trợ lý gọi `propose_booking` WAITLIST cho sáng thứ Hai; trả thẻ đề xuất."""
    model = ScriptedModel(
        script=[
            call(
                "propose_booking",
                action="WAITLIST",
                service_id=clinic.service_id,
                doctor_id=clinic.doctor_ids[0],
                date_from=MONDAY.isoformat(),
                date_to=MONDAY.isoformat(),
                part_of_day="morning",
            ),
            say("Bạn bấm Xác nhận để đăng ký chờ nhé."),
        ]
    )
    use_agent(app, model, config)
    response = await client.post(
        "/api/v1/agent/chat",
        json={"message": "Hết chỗ thì cho tôi chờ"},
        headers=bearer(patient, UserRole.PATIENT),
    )
    assert response.status_code == 200, response.text
    card: dict[str, Any] = next(
        data for name, data in parse_sse(response.text) if name == "proposal"
    )
    return card


async def test_agent_proposes_waitlist_but_nothing_is_written_until_confirmed(
    app: FastAPI, app_client: AsyncClient, clinic: Clinic, db: AsyncSession, agent_config: Settings
) -> None:
    """AC-22, BR-06: tool chỉ tạo đề xuất WAITLIST; chưa bấm Xác nhận thì danh sách chờ không đổi;
    người khác bấm Xác nhận nhận 403; chủ đề xuất bấm thì lượt chờ kênh AGENT, bấm lại không tạo
    thêm."""
    patient = clinic.patient_ids[FIRST]
    card = await propose_waitlist(app, app_client, clinic, patient, agent_config)
    assert card["type"] == "WAITLIST"
    assert card["display"]["when"] == "Sáng, Thứ Hai 12/10"
    assert card["display"]["doctor"] == "BS. Bác Sĩ 0"
    count = (await db.execute(select(func.count()).select_from(WaitlistEntry))).scalar_one()
    await db.commit()
    assert count == 0

    stranger = await app_client.post(
        f"/api/v1/agent/proposals/{card['id']}/confirm",
        headers=bearer(clinic.patient_ids[OTHER], UserRole.PATIENT),
    )
    assert stranger.status_code == 403
    for _ in range(2):
        confirmed = await app_client.post(
            f"/api/v1/agent/proposals/{card['id']}/confirm",
            headers=bearer(patient, UserRole.PATIENT),
        )
        assert confirmed.status_code == 200, confirmed.text
        body = confirmed.json()
        assert body["appointment"] is None
        assert body["waitlist"]["status"] == "ACTIVE"
    [entry] = await entries(db)
    assert entry.channel is Channel.AGENT and entry.patient_id == patient


async def test_expired_waitlist_proposal_writes_nothing(
    app: FastAPI,
    app_client: AsyncClient,
    clinic: Clinic,
    db: AsyncSession,
    clock: MutableClock,
    agent_config: Settings,
) -> None:
    """Đề xuất WAITLIST quá hạn (10 phút, docs mục 6.4): bấm Xác nhận báo hết hạn, không có lượt
    chờ nào được tạo."""
    patient = clinic.patient_ids[FIRST]
    card = await propose_waitlist(app, app_client, clinic, patient, agent_config)
    clock.advance(minutes=agent_config.proposal_ttl_min + 1)
    confirmed = await app_client.post(
        f"/api/v1/agent/proposals/{card['id']}/confirm",
        headers=bearer(patient, UserRole.PATIENT),
    )
    assert confirmed.status_code == 409
    assert confirmed.json()["code"] == "PROPOSAL_EXPIRED"
    assert await entries(db) == []


async def test_agent_waitlist_proposal_reports_free_slots_instead(
    app: FastAPI, app_client: AsyncClient, clinic: Clinic, agent_config: Settings
) -> None:
    model = ScriptedModel(
        script=[
            call(
                "propose_booking",
                action="WAITLIST",
                service_id=clinic.service_id,
                date_from=MONDAY.isoformat(),
                date_to=MONDAY.isoformat(),
            ),
            say("Vẫn còn khung trống."),
        ]
    )
    use_agent(app, model, agent_config)
    response = await app_client.post(
        "/api/v1/agent/chat",
        json={"message": "Cho tôi chờ"},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    events = parse_sse(response.text)
    assert not [data for name, data in events if name == "proposal"]
    tool_end = next(data for name, data in events if name == "tool" and data.get("status") == "end")
    assert tool_end["ok"] is False


# ---------------------------------------------------------------------------- tình huống chồng nhau
async def test_booking_the_held_slot_directly_closes_the_offer(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Người được mời đặt thẳng đúng khung đang giữ (như khi trợ lý hiện khung đó cho họ) thay vì
    bấm Đặt ngay: lượt job sau đóng lời mời và lượt chờ, gắn đúng lịch vừa đặt."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    assert await matcher(clock).match_freed() == 1
    booked = await book(app_client, clinic, FIRST, at(MONDAY, 9))
    assert booked.status_code == 201, booked.text
    assert (await offers(db))[0].status is OfferStatus.OFFERED  # chưa tới lượt job

    await matcher(clock).match_freed()
    [offer] = await offers(db)
    assert offer.status is OfferStatus.ACCEPTED
    [closed] = [e for e in await entries(db) if e.id == entry["id"]]
    assert closed.status is WaitlistStatus.FULFILLED
    assert closed.appointment_id == booked.json()["id"]
    assert (await my_waitlist(app_client, clinic, FIRST))["items"] == []


async def test_accepting_after_booking_the_same_slot_returns_that_booking(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Bấm Đặt ngay ở thẻ cũ sau khi đã tự đặt đúng khung: trả lịch đã có, không báo trùng giờ."""
    await join(app_client, clinic, FIRST)
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    booked = await book(app_client, clinic, FIRST, at(MONDAY, 9))
    [offer] = await offers(db)
    accepted = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["id"] == booked.json()["id"]
    assert (await offers(db))[0].status is OfferStatus.ACCEPTED


async def cancel_entry_behind_the_offer(db: AsyncSession, entry_id: int) -> None:
    """Kết quả khi request hủy bỏ qua lời mời đang bị giao dịch khác khóa (SKIP LOCKED): lượt chờ
    đã hủy nhưng lời mời vẫn OFFERED."""
    async with db.begin():
        await db.execute(
            update(WaitlistEntry)
            .where(WaitlistEntry.id == entry_id)
            .values(status=WaitlistStatus.CANCELLED)
        )


async def test_offer_left_open_by_a_cancel_is_declined_even_if_the_holder_booked_it(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Job đóng lời mời mà người được mời đã tự đặt: lượt chờ đã hủy thì lời mời thành DECLINED như
    khi hủy, không thành ACCEPTED mà lượt chờ không gắn lịch; Đặt ngay ở thẻ cũ báo hết hiệu lực."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    assert (await book(app_client, clinic, FIRST, at(MONDAY, 9))).status_code == 201
    await cancel_entry_behind_the_offer(db, entry["id"])

    await matcher(clock).match_freed()
    [offer] = await offers(db)
    assert offer.status is OfferStatus.DECLINED
    [cancelled] = [e for e in await entries(db) if e.id == entry["id"]]
    assert cancelled.status is WaitlistStatus.CANCELLED and cancelled.appointment_id is None
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "OFFER_EXPIRED"


async def test_accepted_offer_without_a_booking_reports_expired_instead_of_failing(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Dữ liệu do bản trước ghi (lời mời ACCEPTED, lượt chờ đã hủy không gắn lịch): Đặt ngay trả
    OFFER_EXPIRED chứ không lỗi 500."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    await cancel_entry_behind_the_offer(db, entry["id"])
    async with db.begin():
        await db.execute(update(SlotOffer).values(status=OfferStatus.ACCEPTED))
    [offer] = await offers(db)
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "OFFER_EXPIRED"


async def test_another_patient_cannot_decline_or_take_an_offer(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Người khác bấm Bỏ qua hay Đặt ngay trên lời mời không phải của mình: 403, lời mời vẫn giữ
    khung cho đúng người; danh sách chờ của họ không có lượt chờ của người kia."""
    await join(app_client, clinic, FIRST)
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    [offer] = await offers(db)
    stranger = bearer(clinic.patient_ids[OTHER], UserRole.PATIENT)
    declined = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/decline", headers=stranger
    )
    accepted = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept", json={}, headers=stranger
    )
    assert (declined.status_code, accepted.status_code) == (403, 403)
    assert (await offers(db))[0].status is OfferStatus.OFFERED
    taken = await book(app_client, clinic, OTHER, at(MONDAY, 9))
    assert taken.status_code == 409 and taken.json()["code"] == "SLOT_TAKEN"
    assert (await my_waitlist(app_client, clinic, OTHER))["items"] == []
    assert len((await my_waitlist(app_client, clinic, FIRST))["items"]) == 1


async def test_someone_elses_booking_at_the_offered_time_does_not_close_the_offer(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Đối soát chỉ khớp lịch của chính người được mời: lịch của người khác đúng giờ đó (ghi thẳng
    vào database) không đóng lời mời, và Đặt ngay không trả lịch của người khác."""
    await join(app_client, clinic, FIRST)
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    await add_appointment(db, clinic, patient_index=OTHER, start=time(9, 0))
    await matcher(clock).match_freed()
    [offer] = await offers(db)
    assert offer.status is OfferStatus.OFFERED
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "SLOT_TAKEN"


async def test_cancel_does_not_wait_for_an_offer_another_transaction_holds(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Hủy lượt chờ khi dòng lời mời đang bị giao dịch khác khóa (job, tab khác đang bấm): hủy xong
    ngay, không chờ khóa; lời mời bị bỏ qua hết hiệu lực khi bấm Đặt ngay."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    [offer] = await offers(db)
    headers = bearer(clinic.patient_ids[FIRST], UserRole.PATIENT)
    async with get_sessionmaker()() as other, other.begin():
        await other.execute(select(SlotOffer).where(SlotOffer.id == offer.id).with_for_update())
        cancelled = await asyncio.wait_for(
            app_client.post(f"/api/v1/waitlist/{entry['id']}/cancel", headers=headers), timeout=5
        )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept", json={}, headers=headers
    )
    assert response.status_code == 409 and response.json()["code"] == "OFFER_EXPIRED"
    assert (await offers(db))[0].status is OfferStatus.EXPIRED


async def test_moving_a_waitlist_booking_into_another_held_slot_does_not_stall_the_job(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Lịch X đã lấp lượt chờ thứ nhất; bệnh nhân dời X vào đúng khung đang giữ cho lượt chờ thứ hai
    của mình (khung đó hiện trống với họ). Một lịch chỉ lấp một lượt chờ: job không gắn X vào lượt
    thứ hai, không lỗi, vẫn mời người khác vào khung X vừa rời; Đặt ngay báo khung đã có lịch."""
    headers = bearer(clinic.patient_ids[FIRST], UserRole.PATIENT)
    first = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    [held] = await offers(db)
    booked = await app_client.post(
        f"/api/v1/waitlist/offers/{held.id}/accept", json={}, headers=headers
    )
    assert booked.status_code == 200, booked.text
    second = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=5)
    assert await matcher(clock).match_freed() == 1  # khung 09:40 giữ cho lượt chờ thứ hai
    clock.advance(minutes=1)
    await join(app_client, clinic, SECOND)
    moved = await app_client.patch(
        f"/api/v1/appointments/{booked.json()['id']}/reschedule",
        json={"start_at": at(MONDAY, 9, 40), "doctor_id": clinic.doctor_ids[0]},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text

    assert await matcher(clock).match_freed() == 1  # khung 09:00 vừa rời: mời người kế tiếp
    by_entry = {offer.waitlist_entry_id: offer for offer in await offers(db)}
    assert by_entry[second["id"]].status is OfferStatus.OFFERED
    to_second = [o for o in by_entry.values() if o.patient_id == clinic.patient_ids[SECOND]]
    assert [o.start_at for o in to_second] == [local_datetime(MONDAY, _slot(3))]
    state = {e.id: (e.status, e.appointment_id) for e in await entries(db)}
    assert state[first["id"]] == (WaitlistStatus.FULFILLED, booked.json()["id"])
    assert state[second["id"]] == (WaitlistStatus.ACTIVE, None)
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{by_entry[second['id']].id}/accept", json={}, headers=headers
    )
    assert response.status_code == 409 and response.json()["code"] == "SLOT_TAKEN"
    assert response.json()["details"]["offer_status"] == "EXPIRED"


async def test_booking_another_service_in_the_held_slot_does_not_fulfil_the_entry(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Người được mời dùng khung đang giữ cho dịch vụ khác: lượt chờ (dịch vụ cũ) chưa được đáp ứng
    nên vẫn chờ; Đặt ngay báo khung đã có lịch thay vì gắn lịch dịch vụ khác vào lượt chờ."""
    headers = bearer(clinic.patient_ids[FIRST], UserRole.PATIENT)
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=9)  # 11:00–11:30 trống
    await matcher(clock).match_freed()
    other_service = await app_client.post(
        "/api/v1/appointments",
        json={
            "service_id": clinic.acne_service_id,
            "doctor_id": clinic.doctor_ids[0],
            "start_at": at(MONDAY, 11),
        },
        headers=headers,
    )
    assert other_service.status_code == 201, other_service.text

    await matcher(clock).match_freed()
    [offer] = await offers(db)
    assert offer.status is OfferStatus.OFFERED
    [waiting] = [e for e in await entries(db) if e.id == entry["id"]]
    assert waiting.status is WaitlistStatus.ACTIVE and waiting.appointment_id is None
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept", json={}, headers=headers
    )
    assert response.status_code == 409 and response.json()["code"] == "SLOT_TAKEN"
    assert (await offers(db))[0].status is OfferStatus.EXPIRED
    [still] = [e for e in await entries(db) if e.id == entry["id"]]
    assert still.status is WaitlistStatus.ACTIVE


async def test_offer_of_a_cancelled_entry_cannot_be_accepted(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Lượt chờ đã hủy thì lời mời của nó không còn hiệu lực, lượt chờ không bị "hồi sinh" thành
    FULFILLED, và khung trả lại cho người khác."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    async with db.begin():
        await db.execute(
            update(WaitlistEntry)
            .where(WaitlistEntry.id == entry["id"])
            .values(status=WaitlistStatus.CANCELLED)
        )
    [offer] = await offers(db)
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "OFFER_EXPIRED"
    assert (await offers(db))[0].status is OfferStatus.EXPIRED
    [still] = [e for e in await entries(db) if e.id == entry["id"]]
    assert still.status is WaitlistStatus.CANCELLED and still.appointment_id is None
    assert (await book(app_client, clinic, OTHER, at(MONDAY, 9))).status_code == 201


async def test_worker_skips_an_entry_another_request_is_holding(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Request khác đang khóa lượt chờ (đang hủy, đang đặt): worker bỏ qua ngay, không chờ, nên
    không mời người vừa thôi chờ và không có vòng chờ khóa; lượt sau mời bình thường."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    async with get_sessionmaker()() as other, other.begin():
        await other.execute(
            select(WaitlistEntry).where(WaitlistEntry.id == entry["id"]).with_for_update()
        )
        assert await asyncio.wait_for(matcher(clock).match_freed(), timeout=5) == 0
    assert await matcher(clock).match_freed() == 1


async def test_slots_starting_within_the_hold_are_not_offered(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """Khung bắt đầu trước khi hết 15 phút giữ thì không mời (để ai đặt thẳng cũng được); lời mời
    luôn hết hạn trước giờ khám."""
    await join(app_client, clinic, FIRST)
    clock.advance(days=1, hours=22, minutes=50)  # thứ Hai 07:50

    async def admin_cancel(offset: int) -> None:
        start = local_datetime(MONDAY, _slot(offset))
        appointment_id = (
            await db.execute(select(Appointment.id).where(Appointment.start_at == start))
        ).scalar_one()
        await db.commit()
        response = await app_client.post(
            f"/api/v1/appointments/{appointment_id}/cancel",
            json={},
            headers=bearer(clinic.admin_id, UserRole.ADMIN, clock.now()),
        )
        assert response.status_code == 200, response.text

    await admin_cancel(0)  # 08:00, chỉ còn 10 phút
    assert await matcher(clock).match_freed() == 0
    await admin_cancel(2)  # 08:40, còn 50 phút
    assert await matcher(clock).match_freed() == 1
    [offer] = await offers(db)
    hold_ends = clock.now() + timedelta(minutes=APP_SETTINGS.waitlist_hold_min)
    assert offer.expires_at == hold_ends
    assert offer.start_at >= hold_ends


async def test_waiting_patient_with_three_upcoming_bookings_is_skipped(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """BR-09 khi mời: người chờ đã đủ 3 lịch sắp tới thì chưa mời, khung mời người kế tiếp."""
    await join(app_client, clinic, FIRST)
    await join(app_client, clinic, SECOND)
    for hour in (8, 9, 10):  # ba lịch thứ Ba với bác sĩ khác
        await add_appointment(
            db,
            clinic,
            doctor_index=1,
            patient_index=FIRST,
            day=MONDAY + timedelta(days=1),
            start=time(hour, 0),
            code=f"LH-261013-B{hour:03d}",
        )
    await cancel_filler(app_client, clinic, db, offset=3)
    assert await matcher(clock).match_freed() == 1
    [offer] = await offers(db)
    assert offer.patient_id == clinic.patient_ids[SECOND]


async def test_accept_reports_why_booking_failed_and_keeps_waiting(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """`book` từ chối lúc bấm Đặt ngay (ở đây: vừa đủ 3 lịch): trả nguyên mã lỗi kèm trạng thái lời
    mời, lời mời kết thúc, lượt chờ vẫn còn cho khung khác."""
    entry = (await join(app_client, clinic, FIRST)).json()
    await cancel_filler(app_client, clinic, db, offset=3)
    await matcher(clock).match_freed()
    for hour in (8, 9, 10):
        await add_appointment(
            db,
            clinic,
            doctor_index=1,
            patient_index=FIRST,
            day=MONDAY + timedelta(days=1),
            start=time(hour, 0),
            code=f"LH-261013-C{hour:03d}",
        )
    [offer] = await offers(db)
    response = await app_client.post(
        f"/api/v1/waitlist/offers/{offer.id}/accept",
        json={},
        headers=bearer(clinic.patient_ids[FIRST], UserRole.PATIENT),
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "MAX_ACTIVE_APPOINTMENTS"
    assert body["details"]["offer_status"] == "EXPIRED"
    assert (await offers(db))[0].status is OfferStatus.EXPIRED
    [still] = [e for e in await entries(db) if e.id == entry["id"]]
    assert still.status is WaitlistStatus.ACTIVE


async def test_a_second_open_offer_for_one_entry_is_refused_by_the_database(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Hai worker chạy chồng: database chặn lời mời thứ hai của cùng lượt chờ, worker coi là đã có
    người mời trước chứ không lỗi (tên ràng buộc trong OFFER_CONSTRAINTS khớp migration)."""
    entry = (await join(app_client, clinic, FIRST)).json()
    worker = matcher(clock)

    def slot(doctor: int, hour: int) -> Slot:
        start = local_datetime(MONDAY, time(hour, 0))
        return Slot(clinic.doctor_ids[doctor], start, start + timedelta(minutes=20))

    async with get_sessionmaker()() as session, session.begin():
        stored = await session.get(WaitlistEntry, entry["id"])
        assert stored is not None
        email = "first@example.com"
        assert await worker._insert_offer(session, stored, slot(0, 15), email, clock.now())
        assert not await worker._insert_offer(session, stored, slot(1, 16), email, clock.now())


async def test_scheduled_jobs_run_end_to_end() -> None:
    """Hai hàm APScheduler gọi (đồng hồ, cấu hình thật) chạy được trên database trống."""
    assert await match_waitlist() is None
    assert await sweep_waitlist() is None
