"""Xác nhận tham dự và nguy cơ vắng mặt (P3: UC23, BR-13, BR-14, FR-ATT-01..04, AC-25, AC-26).

Liên kết trong email: mở không ghi gì, chỉ nút trên trang mới ghi; token có chữ ký, hết hạn lúc
bắt đầu khám, hỏng khi lịch đổi giờ. Nhãn nguy cơ chỉ quản trị thấy, luôn kèm lý do.
"""

from datetime import date, time, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.timeutil import local_datetime
from app.db.enums import AppointmentStatus, HistoryAction, UserRole
from app.db.models.appointments import AppointmentHistory
from tests.integration.conftest import MutableClock
from tests.integration.factories import (
    APP_SETTINGS,
    MONDAY,
    Clinic,
    add_appointment,
    at,
    bearer,
    build_clinic,
    fetch,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def clinic(app_client: AsyncClient, db: AsyncSession) -> Clinic:
    return await build_clinic(db, patients=3)


def token_for(appointment_id: int, day: date, at_time: time) -> str:
    return links.attendance_token(
        links.signing_key(APP_SETTINGS), appointment_id, local_datetime(day, at_time)
    )


async def post(client: AsyncClient, action: str, token: str) -> Any:
    return await client.post(f"/api/v1/attendance/{action}", json={"token": token})


async def confirmations(db: AsyncSession, appointment_id: int) -> int:
    stmt = select(func.count()).where(
        AppointmentHistory.appointment_id == appointment_id,
        AppointmentHistory.action == HistoryAction.CONFIRM_ATTENDANCE,
    )
    count = (await db.execute(stmt)).scalar_one()
    await db.commit()
    return count


async def test_opening_the_link_changes_nothing_and_confirming_writes_once(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """AC-25: mở trang chỉ đọc; "Tôi sẽ đến" ghi đúng một lần, bấm lại không ghi thêm."""
    appointment_id = await add_appointment(db, clinic, start=time(9, 0))
    token = token_for(appointment_id, MONDAY, time(9, 0))

    views = [await post(app_client, "view", token) for _ in range(3)]  # bộ quét thư mở nhiều lần
    assert {view.status_code for view in views} == {200}
    body = views[-1].json()
    assert body["attendance_confirmed_at"] is None and body["status"] == "BOOKED"
    assert body["can_cancel"] is True
    assert body["checkin_code"].startswith(f"C1.{appointment_id}.20261012.")
    assert "patient" not in body and "reason" not in body  # trang công khai: không họ tên, lý do
    assert (await fetch(db, appointment_id)).attendance_confirmed_at is None

    first = await post(app_client, "confirm", token)
    again = await post(app_client, "confirm", token)
    assert first.status_code == again.status_code == 200
    assert first.json()["attendance_confirmed_at"] == again.json()["attendance_confirmed_at"]
    assert await confirmations(db, appointment_id) == 1


async def test_declining_cancels_through_the_normal_rules(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock
) -> None:
    """ "Không đến được" hủy như UC07: đúng mốc 2 giờ (BR-08), lịch đã hủy thì không ghi gì nữa."""
    soon = await add_appointment(db, clinic, day=date(2026, 10, 10), start=time(10, 30))
    late = await post(app_client, "decline", token_for(soon, date(2026, 10, 10), time(10, 30)))
    assert late.status_code == 409
    assert late.json()["code"] == "CHANGE_DEADLINE_PASSED"

    appointment_id = await add_appointment(db, clinic, start=time(9, 0), patient_index=1)
    token = token_for(appointment_id, MONDAY, time(9, 0))
    declined = await post(app_client, "decline", token)
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "CANCELLED" and declined.json()["checkin_code"] is None
    cancelled = await fetch(db, appointment_id)
    assert cancelled.status is AppointmentStatus.CANCELLED
    assert cancelled.cancel_reason == "Hủy từ email nhắc lịch"
    after = await post(app_client, "confirm", token)
    assert after.status_code == 409
    assert after.json()["code"] == "INVALID_TRANSITION"


@pytest.mark.parametrize("problem", ["tampered", "expired", "moved", "other_purpose"])
async def test_bad_links_are_rejected_without_saying_why(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession, clock: MutableClock, problem: str
) -> None:
    """AC-25, BR-13: liên kết bị sửa, hết hạn (tới giờ khám), của lịch đã đổi giờ, hay mã check-in
    dùng thay liên kết đều là LINK_INVALID."""
    appointment_id = await add_appointment(db, clinic, start=time(9, 0))
    token = token_for(appointment_id, MONDAY, time(9, 0))
    if problem == "tampered":
        token = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    elif problem == "expired":
        clock.advance(days=2)  # thứ Hai 09:00 trở đi
    elif problem == "moved":
        moved = await app_client.patch(
            f"/api/v1/appointments/{appointment_id}/reschedule",
            json={"start_at": at(MONDAY, 10, 0), "doctor_id": clinic.doctor_ids[0]},
            headers=bearer(clinic.patient_ids[0], UserRole.PATIENT),
        )
        assert moved.status_code == 200, moved.text
    else:
        token = links.checkin_code(links.signing_key(APP_SETTINGS), appointment_id, MONDAY)
    response = await post(app_client, "view", token)
    assert response.status_code == 400
    assert response.json()["code"] == "LINK_INVALID"


async def test_logged_in_confirmation_and_reschedule_resets_it(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """FR-ATT-02: xác nhận trong Lịch của tôi; đổi giờ thì xác nhận cũ mất hiệu lực. Người khác
    không xác nhận hộ được."""
    appointment_id = await add_appointment(db, clinic, start=time(9, 0))
    owner = bearer(clinic.patient_ids[0], UserRole.PATIENT)
    stranger = await app_client.post(
        f"/api/v1/appointments/{appointment_id}/attendance",
        headers=bearer(clinic.patient_ids[1], UserRole.PATIENT),
    )
    assert stranger.status_code == 403
    confirmed = await app_client.post(
        f"/api/v1/appointments/{appointment_id}/attendance", headers=owner
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["attendance_confirmed_at"] == "2026-10-10T09:00:00+07:00"
    mine = await app_client.get("/api/v1/appointments/me", headers=owner)
    assert mine.json()["items"][0]["attendance_confirmed_at"] is not None

    moved = await app_client.patch(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        json={"start_at": at(MONDAY, 10, 0), "doctor_id": clinic.doctor_ids[0]},
        headers=owner,
    )
    assert moved.json()["attendance_confirmed_at"] is None
    detail = await app_client.get(f"/api/v1/appointments/{appointment_id}", headers=owner)
    actions = [entry["action"] for entry in detail.json()["history"]]
    assert "CONFIRM_ATTENDANCE" in actions


async def test_risk_labels_are_admin_only_and_always_explained(
    app_client: AsyncClient, clinic: Clinic, db: AsyncSession
) -> None:
    """AC-26, BR-14: lịch Đã đặt sắp tới có nhãn kèm lý do trong danh sách của quản trị; bộ lọc
    "Nguy cơ cao, chưa xác nhận"; bác sĩ, bệnh nhân không có trường này."""
    flaky = 1
    for days_ago in (3, 4, 5):  # bệnh nhân 1 vắng 3 lần gần đây
        past = date(2026, 10, 10) - timedelta(days=days_ago)
        await add_appointment(
            db,
            clinic,
            patient_index=flaky,
            day=past,
            start=time(8, 0),
            status=AppointmentStatus.NO_SHOW,
            code=f"LH-PAST-{days_ago}",
        )
    risky = await add_appointment(
        db,
        clinic,
        patient_index=flaky,
        day=MONDAY + timedelta(days=14),
        start=time(8, 0),
        created_at=local_datetime(date(2026, 10, 1), time(9)),
    )
    steady = await add_appointment(db, clinic, patient_index=0, start=time(9, 0))
    admin = bearer(clinic.admin_id, UserRole.ADMIN)
    listed = await app_client.get("/api/v1/admin/appointments", headers=admin)
    risks = {item["id"]: item["no_show_risk"] for item in listed.json()["items"]}
    assert risks[risky]["level"] == "HIGH"
    assert "đã vắng 3/3 lần hẹn trước" in risks[risky]["reasons"]
    assert risks[steady]["reasons"]
    assert all(risk is None for key, risk in risks.items() if key not in (risky, steady))

    call_list = await app_client.get(
        "/api/v1/admin/appointments",
        params={"risk": "HIGH", "confirmed": "false"},
        headers=admin,
    )
    assert [item["id"] for item in call_list.json()["items"]] == [risky]
    assert call_list.json()["total"] == 1

    doctor = await app_client.get(
        "/api/v1/doctor/schedule",
        params={"date_from": MONDAY.isoformat(), "date_to": MONDAY.isoformat()},
        headers=bearer(clinic.doctor_ids[0], UserRole.DOCTOR),
    )
    assert all("no_show_risk" not in item for item in doctor.json()["appointments"])
    mine = await app_client.get(
        "/api/v1/appointments/me", headers=bearer(clinic.patient_ids[flaky], UserRole.PATIENT)
    )
    assert all("no_show_risk" not in item for item in mine.json()["items"])
    stats = await app_client.get("/api/v1/admin/stats", headers=admin)
    extension = stats.json()["extension"]
    assert set(extension) == {
        "waitlist_filled",
        "attendance_confirmed_rate",
        "tomorrow_booked",
        "tomorrow_expected_no_show",
        "tomorrow_high_risk",
    }
