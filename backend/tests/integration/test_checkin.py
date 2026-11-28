"""Check-in và hàng đợi tại phòng khám (P3: UC22, BR-13, FR-CHK-01..04, AC-23, AC-24, NFR-16).

Hôm nay trong test là Thứ Bảy 10/10/2026, 09:00; bác sĩ làm 08:00–11:30.
"""

import asyncio
import json
from datetime import date, time, timedelta
from typing import Any

import pytest
from httpx import AsyncClient, Response
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.config import get_settings
from app.core.events import CHANNEL, Event, EventType, _publish, hub
from app.core.security import CurrentUser, actor_of
from app.db.enums import UserRole
from app.db.models.users import User
from app.modules.checkin import router as checkin_router
from tests.integration.agent_support import parse_sse
from tests.integration.conftest import MutableClock
from tests.integration.factories import (
    APP_SETTINGS,
    MONDAY,
    Clinic,
    add_appointment,
    bearer,
    build_clinic,
)

pytestmark = pytest.mark.integration

TODAY = date(2026, 10, 10)
REASON = "Ngứa da kéo dài"


@pytest.fixture
async def clinic(app_client: AsyncClient, db: AsyncSession) -> Clinic:
    return await build_clinic(db, patients=3)


async def today_appointment(db: AsyncSession, clinic: Clinic, patient: int, at: time) -> int:
    appointment_id = await add_appointment(
        db, clinic, patient_index=patient, day=TODAY, start=at, code=f"LH-261010-Q{patient}{at:%H}"
    )
    return appointment_id


async def arrive(client: AsyncClient, clinic: Clinic, appointment_id: int) -> None:
    response = await client.patch(
        f"/api/v1/appointments/{appointment_id}/status",
        json={"status": "ARRIVED"},
        headers=bearer(clinic.admin_id, UserRole.ADMIN),
    )
    assert response.status_code == 200, response.text


async def lookup(client: AsyncClient, clinic: Clinic, code: str) -> Response:
    return await client.post(
        "/api/v1/admin/check-in/lookup",
        json={"code": code},
        headers=bearer(clinic.admin_id, UserRole.ADMIN),
    )


async def test_patient_gets_a_signed_code_for_the_exam_day(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """FR-CHK-01: chỉ chủ lịch lấy được mã; mã chỉ cho ngày khám."""
    appointment_id = await add_appointment(db, clinic, start=time(9, 0))
    owner = await app_client.get(
        f"/api/v1/appointments/{appointment_id}/checkin-code",
        headers=bearer(clinic.patient_ids[0], UserRole.PATIENT),
    )
    assert owner.status_code == 200
    assert owner.json()["valid_on"] == MONDAY.isoformat()
    assert links.read_checkin_code(links.signing_key(APP_SETTINGS), owner.json()["code"])
    other = await app_client.get(
        f"/api/v1/appointments/{appointment_id}/checkin-code",
        headers=bearer(clinic.patient_ids[1], UserRole.PATIENT),
    )
    assert other.status_code == 403


async def test_reception_scans_a_valid_code_today_and_rejects_others(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """AC-23: QR hợp lệ trong ngày khám thì tra được, check-in qua chuyển trạng thái có sẵn; mã của
    ngày khác hoặc bị sửa bị từ chối; mã lịch gõ tay chỉ tìm trong hôm nay."""
    key = links.signing_key(APP_SETTINGS)
    today_id = await today_appointment(db, clinic, 0, time(9, 20))
    monday_id = await add_appointment(db, clinic, start=time(9, 0), patient_index=1)

    found = await lookup(app_client, clinic, links.checkin_code(key, today_id, TODAY))
    assert found.status_code == 200, found.text
    summary = found.json()
    assert summary["appointment_id"] == today_id and summary["status"] == "BOOKED"
    assert summary["patient_name"] == "Bệnh Nhân 0" and summary["checked_in_at"] is None

    await arrive(app_client, clinic, today_id)
    again = await lookup(app_client, clinic, summary["code"])  # gõ tay mã lịch
    assert again.json()["status"] == "ARRIVED"
    assert again.json()["checked_in_at"] == "2026-10-10T09:00:00+07:00"

    other_day = await lookup(app_client, clinic, links.checkin_code(key, monday_id, MONDAY))
    assert other_day.status_code == 400
    assert other_day.json()["code"] == "CHECKIN_CODE_INVALID"
    forged = links.checkin_code(key, monday_id, TODAY)[:-3] + "AAA"
    assert (await lookup(app_client, clinic, forged)).status_code == 400
    typed_other_day = await lookup(app_client, clinic, "LH-TEST-1209000" + "1")
    assert typed_other_day.status_code in (400, 404)


async def test_queue_positions_and_estimates_follow_appointment_times(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """FR-CHK-04: người đầu hàng đang khám; người sau biết mình thứ mấy và giờ vào dự kiến; bác sĩ
    bấm Đã khám thì người kế tiếp lên đầu."""
    first = await today_appointment(db, clinic, 0, time(9, 20))
    second = await today_appointment(db, clinic, 1, time(9, 40))
    await arrive(app_client, clinic, second)  # đến trước nhưng hẹn sau
    await arrive(app_client, clinic, first)

    async def queue(appointment_id: int, patient: int) -> Response:
        return await app_client.get(
            f"/api/v1/appointments/{appointment_id}/queue",
            headers=bearer(clinic.patient_ids[patient], UserRole.PATIENT, clock.now()),
        )

    head = (await queue(first, 0)).json()
    assert head["position"] == 0 and head["estimated_start_at"] is None and head["waiting"] == 2
    waiting = (await queue(second, 1)).json()
    assert waiting["position"] == 1
    assert waiting["estimated_start_at"] == "2026-10-10T09:40:00+07:00"

    clock.advance(minutes=45)  # bác sĩ trễ: người đầu khám xong lúc 09:45 thay vì 09:40
    done = await app_client.patch(
        f"/api/v1/appointments/{first}/status",
        json={"status": "COMPLETED"},
        headers=bearer(clinic.doctor_ids[0], UserRole.DOCTOR, clock.now()),
    )
    assert done.status_code == 200, done.text
    assert (await queue(second, 1)).json()["position"] == 0
    stranger = await queue(second, 0)
    assert stranger.status_code == 403


async def test_public_display_shows_only_code_suffixes(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """AC-24: màn hình chờ và đường dẫn công khai không chứa họ tên, số điện thoại, lý do khám."""
    first = await add_appointment(
        db, clinic, patient_index=0, day=TODAY, start=time(9, 20), code="LH-261010-1P5E"
    )
    second = await add_appointment(
        db, clinic, patient_index=1, day=TODAY, start=time(9, 40), code="LH-261010-7KQ2"
    )

    from app.db.models.appointments import Appointment

    async with db.begin():
        await db.execute(update(Appointment).values(reason=REASON))
    await arrive(app_client, clinic, first)
    await arrive(app_client, clinic, second)

    response = await app_client.get("/api/v1/queue/display")
    assert response.status_code == 200
    [column] = [d for d in response.json()["doctors"] if d["id"] == clinic.doctor_ids[0]]
    assert column["in_room"] == "1P5E" and column["next"] == ["7KQ2"] and column["waiting"] == 2
    text = response.text
    for secret in ("Bệnh Nhân", "0900000000", REASON, "LH-261010", "benhnhan"):
        assert secret not in text
    filtered = await app_client.get(
        "/api/v1/queue/display", params={"doctor_id": clinic.doctor_ids[1]}
    )
    assert filtered.json()["doctors"] == []


async def test_status_changes_reach_listeners_through_valkey_after_commit(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """NFR-16, docs mục 8.5: đổi trạng thái phát appointment.changed và queue.changed lên Valkey
    sau commit; hub của tiến trình chia cho các luồng SSE. Sự kiện không có dữ liệu cá nhân."""
    appointment_id = await today_appointment(db, clinic, 0, time(9, 20))
    valkey = Redis.from_url(get_settings().valkey_url.get_secret_value(), decode_responses=True)
    pubsub = valkey.pubsub()
    await pubsub.subscribe(CHANNEL)
    await pubsub.get_message(timeout=1)  # xác nhận đã đăng ký
    async with hub.listen() as queue:
        await asyncio.sleep(0.3)  # hub kịp SUBSCRIBE
        await arrive(app_client, clinic, appointment_id)
        published: list[dict[str, object]] = []
        while len(published) < 2:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=3)
            assert message is not None, "không nhận được sự kiện trong 3 giây"
            published.append(json.loads(message["data"]))
        received = await asyncio.wait_for(queue.get(), timeout=3)
    await pubsub.aclose()
    await valkey.aclose()

    assert {e["type"] for e in published} == {"appointment.changed", "queue.changed"}
    changed = next(e for e in published if e["type"] == "appointment.changed")
    assert changed["appointment_id"] == appointment_id
    assert changed["day"] == TODAY.isoformat()
    assert set(changed) <= {"type", "doctor_id", "day", "appointment_id", "patient_id"}
    assert received.type in (EventType.APPOINTMENT_CHANGED, EventType.QUEUE_CHANGED)


async def test_failed_write_publishes_nothing(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """Rollback thì không phát: chuyển trạng thái sai sơ đồ không sinh sự kiện."""
    appointment_id = await add_appointment(db, clinic, start=time(9, 0))  # thứ Hai, chưa tới ngày
    valkey = Redis.from_url(get_settings().valkey_url.get_secret_value(), decode_responses=True)
    pubsub = valkey.pubsub()
    await pubsub.subscribe(CHANNEL)
    await pubsub.get_message(timeout=1)
    response = await app_client.patch(
        f"/api/v1/appointments/{appointment_id}/status",
        json={"status": "ARRIVED"},
        headers=bearer(clinic.admin_id, UserRole.ADMIN),
    )
    assert response.status_code == 409
    assert await pubsub.get_message(ignore_subscribe_messages=True, timeout=1) is None
    await pubsub.aclose()
    await valkey.aclose()


async def _next_events(stream: Any, count: int) -> list[Any]:
    return [await asyncio.wait_for(anext(stream), timeout=3) for _ in range(count)]


def open_events(
    clock: MutableClock,
    user_id: int,
    role: UserRole,
    token_left: timedelta = timedelta(minutes=30),
) -> Any:
    """Gọi thẳng endpoint `/events` như FastAPI sau khi đã giải mã access token còn `token_left`."""
    user = CurrentUser(user_id, role, "Người dùng thử", clock.now() + token_left)
    return checkin_router.events(
        user=user, actor=actor_of(user), key=f"test-{user_id}", clock=clock
    )


async def test_event_streams_filter_by_role_end_to_end(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Docs mục 8.5 qua hub và Valkey thật: bệnh nhân chỉ nhận id lịch, lời mời của chính mình và
    mọi tín hiệu hàng đợi hôm nay; bác sĩ chỉ nhận lịch, hàng đợi của mình; quản trị không nhận lời
    mời; màn hình chờ chỉ nhận hàng đợi."""
    me, other = clinic.patient_ids[0], clinic.patient_ids[1]
    doctor = clinic.doctor_ids[0]
    today = TODAY.isoformat()
    patient = open_events(clock, me, UserRole.PATIENT)
    doctor_stream = open_events(clock, doctor, UserRole.DOCTOR)
    admin = open_events(clock, clinic.admin_id, UserRole.ADMIN)
    display = checkin_router.display_events(key="test-display", clock=clock)
    streams = (patient, doctor_stream, admin, display)
    try:
        for stream in streams:
            [ready] = await _next_events(stream, 1)
            assert ready.event == "ready"
        await asyncio.sleep(0.3)  # hub kịp SUBSCRIBE
        await _publish(
            [
                Event(EventType.OFFER_CREATED, doctor, today, patient_id=other, offer_id=9),
                Event(
                    EventType.APPOINTMENT_CHANGED, doctor, today, appointment_id=1, patient_id=other
                ),
                Event(EventType.QUEUE_CHANGED, doctor, "2026-10-11"),  # ngày khác
                Event(EventType.QUEUE_CHANGED, clinic.doctor_ids[1], today),
                Event(EventType.OFFER_CREATED, doctor, today, patient_id=me, offer_id=7),
                Event(
                    EventType.APPOINTMENT_CHANGED, doctor, today, appointment_id=2, patient_id=me
                ),
            ]
        )
        got = await _next_events(patient, 3)
        assert [(e.event, e.data) for e in got] == [
            ("queue.changed", {"doctor_id": clinic.doctor_ids[1], "day": today}),
            ("offer.created", {"offer_id": 7}),
            ("appointment.changed", {"appointment_id": 2}),
        ]
        got = await _next_events(doctor_stream, 3)
        assert [(e.event, e.data) for e in got] == [
            ("appointment.changed", {"doctor_id": doctor, "day": today, "appointment_id": 1}),
            ("queue.changed", {"doctor_id": doctor, "day": "2026-10-11"}),
            ("appointment.changed", {"doctor_id": doctor, "day": today, "appointment_id": 2}),
        ]
        got = await _next_events(admin, 4)
        assert [e.event for e in got] == [
            "appointment.changed",
            "queue.changed",
            "queue.changed",
            "appointment.changed",
        ]
        [shown] = await _next_events(display, 1)
        assert (shown.event, shown.data) == (
            "queue.changed",
            {"doctor_id": clinic.doctor_ids[1], "day": today},
        )
    finally:
        for stream in streams:
            await stream.aclose()


async def test_patient_stream_follows_the_day_across_midnight(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Luồng mở từ tối: qua nửa đêm, tín hiệu hàng đợi của ngày cũ bị bỏ, của ngày mới được gửi
    ("hôm nay" tính tại lúc có sự kiện, docs mục 8.5)."""
    doctor = clinic.doctor_ids[0]
    clock.advance(hours=14, minutes=59)  # 23:59 ngày 10/10
    stream = open_events(clock, clinic.patient_ids[0], UserRole.PATIENT)
    try:
        await _next_events(stream, 1)  # ready
        await asyncio.sleep(0.3)  # hub kịp SUBSCRIBE
        await _publish([Event(EventType.QUEUE_CHANGED, doctor, "2026-10-10")])
        [before] = await _next_events(stream, 1)
        assert before.data == {"doctor_id": doctor, "day": "2026-10-10"}
        clock.advance(minutes=2)  # 00:01 ngày 11/10
        await _publish(
            [
                Event(EventType.QUEUE_CHANGED, doctor, "2026-10-10"),
                Event(EventType.QUEUE_CHANGED, doctor, "2026-10-11"),
            ]
        )
        [after] = await _next_events(stream, 1)
        assert after.data == {"doctor_id": doctor, "day": "2026-10-11"}
    finally:
        await stream.aclose()


async def test_stream_of_a_locked_account_stops_before_the_next_event(
    app_client: AsyncClient,
    clinic: Clinic,
    db: AsyncSession,
    clock: MutableClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Docs mục 4.6: tài khoản bị khóa thì luồng đang mở không nhận thêm sự kiện sau lần đọc lại
    tài khoản kế tiếp (mỗi phút; ở đây đọc lại trước mọi sự kiện)."""
    monkeypatch.setattr(checkin_router, "RECHECK_S", 0.0)
    me = clinic.patient_ids[0]
    mine = Event(
        EventType.APPOINTMENT_CHANGED,
        clinic.doctor_ids[0],
        TODAY.isoformat(),
        appointment_id=1,
        patient_id=me,
    )
    stream = open_events(clock, me, UserRole.PATIENT)
    try:
        await _next_events(stream, 1)  # ready
        await asyncio.sleep(0.3)
        await _publish([mine])
        [got] = await _next_events(stream, 1)
        assert got.data == {"appointment_id": 1}
        async with db.begin():
            await db.execute(update(User).where(User.id == me).values(is_active=False))
        await _publish([mine])
        with pytest.raises(StopAsyncIteration):
            await _next_events(stream, 1)
    finally:
        await stream.aclose()


async def test_stream_does_not_outlive_the_access_token(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Luồng đóng khi access token đã mở nó hết hạn; client nối lại bằng token mới (docs 8.5)."""
    stream = open_events(
        clock, clinic.patient_ids[0], UserRole.PATIENT, token_left=timedelta(seconds=1)
    )
    try:
        [ready] = await _next_events(stream, 1)
        assert ready.data == {"max_age_s": 1}
        with pytest.raises(StopAsyncIteration):
            await _next_events(stream, 1)
    finally:
        await stream.aclose()


async def test_event_stream_over_http_closes_when_the_token_expires(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Qua HTTP thật (dependency xác thực, trần luồng): token còn 1 giây thì luồng mở, báo
    `max_age_s` 1 rồi tự đóng; token hết hạn thì 401 để client refresh rồi nối lại."""
    headers = bearer(clinic.patient_ids[0], UserRole.PATIENT)
    clock.advance(minutes=29, seconds=59)
    response = await asyncio.wait_for(app_client.get("/api/v1/events", headers=headers), timeout=5)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert parse_sse(response.text) == [("ready", {"max_age_s": 1})]
    clock.advance(seconds=1)
    assert (await app_client.get("/api/v1/events", headers=headers)).status_code == 401


async def test_fourth_stream_of_one_user_is_refused_until_one_closes(
    app_client: AsyncClient, clinic: Clinic, clock: MutableClock
) -> None:
    """Mỗi người tối đa 3 luồng (docs mục 8.5): luồng thứ tư nhận 429 ngay; luồng đóng thì trả
    chỗ. Token còn 1 giây nên mỗi luồng tự đóng sau 1 giây."""
    headers = bearer(clinic.patient_ids[0], UserRole.PATIENT)
    clock.advance(minutes=29, seconds=59)
    responses = await asyncio.wait_for(
        asyncio.gather(*(app_client.get("/api/v1/events", headers=headers) for _ in range(4))),
        timeout=5,
    )
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 429]
    [refused] = [r for r in responses if r.status_code == 429]
    assert refused.json()["code"] == "RATE_LIMITED"
    again = await asyncio.wait_for(app_client.get("/api/v1/events", headers=headers), timeout=5)
    assert again.status_code == 200
