"""Nghiệp vụ của module checkin (UC22, FR-CHK-01..04, docs mục 5.9, 8.5).

Check-in không có đường ghi riêng: lễ tân tra mã ở đây rồi giao diện gọi
`PATCH /appointments/{id}/status` với ARRIVED, dùng lại chuyển trạng thái và giới hạn thời điểm đã
có (docs mục 5.5). Module chỉ đọc; hàng đợi và giờ vào dự kiến tính bằng hàm thuần của scheduling.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.actor import Actor
from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import AppError, forbidden, not_found
from app.core.events import Event, EventType
from app.core.timeutil import local_datetime, to_local
from app.db.enums import AppointmentStatus, UserRole
from app.db.models.appointments import Appointment
from app.modules.appointments import policy
from app.modules.appointments.schemas import ServiceRef
from app.modules.catalog.schemas import DoctorRef
from app.modules.checkin import repository as repo
from app.modules.checkin.schemas import (
    CheckinCodeOut,
    CheckinLookupOut,
    DisplayDoctor,
    DisplayOut,
    QueueOut,
)
from app.modules.scheduling.queue import Finished, Waiting, estimate_queue

APPOINTMENT_CODE = re.compile(r"^LH-\d{6}-[0-9A-Z]{4}$")
DISPLAY_NEXT = 5
SUFFIX_LENGTH = 4


# ---------------------------------------------------------------------------- lỗi
def checkin_code_invalid(message: str = "Mã check-in không hợp lệ.") -> AppError:
    return AppError("CHECKIN_CODE_INVALID", message, status=400)


def code_suffix(code: str) -> str:
    """4 ký tự cuối của mã lịch: đủ để bệnh nhân nhận ra mình trên màn hình chờ, không định danh
    được ai (AC-24)."""
    return code[-SUFFIX_LENGTH:]


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    return local_datetime(day, time(0)), local_datetime(day + timedelta(days=1), time(0))


@dataclass(frozen=True, slots=True)
class DoctorQueue:
    waiting: list[Appointment]  # Đã đến, theo giờ hẹn
    places: dict[int, tuple[int, datetime | None]]  # id lịch → (thứ tự, giờ vào dự kiến)


def build_queue(arrived: list[Appointment], finished: list[Finished], now: datetime) -> DoctorQueue:
    waiting = sorted(arrived, key=lambda a: (a.start_at, a.id))
    estimates = estimate_queue(
        [Waiting(a.id, a.start_at, a.end_at) for a in waiting], finished, now
    )
    return DoctorQueue(
        waiting,
        {p.appointment_id: (p.position, p.estimated_start_at) for p in estimates},
    )


# ---------------------------------------------------------------------------- service
class CheckinService:
    def __init__(self, session: AsyncSession, clock: Clock, settings: Settings) -> None:
        self._session = session
        self._clock = clock
        self._settings = settings

    async def checkin_code(self, actor: Actor, appointment_id: int) -> CheckinCodeOut:
        """Mã QR của lịch Đã đặt, cho chủ lịch (FR-CHK-01). Mã chỉ hợp lệ trong ngày khám."""
        patient_id = policy.ensure_can_list_own(actor)
        async with self._session.begin():
            appointment = await self._session.get(Appointment, appointment_id)
        if appointment is None:
            raise not_found("Không tìm thấy lịch hẹn.")
        if appointment.patient_id != patient_id:
            raise forbidden()
        if appointment.status is not AppointmentStatus.BOOKED:
            raise policy.invalid_transition(
                "Chỉ lịch hẹn Đã đặt mới có mã check-in.", appointment.status
            )
        day = to_local(appointment.start_at).date()
        key = links.signing_key(self._settings)
        return CheckinCodeOut(code=links.checkin_code(key, appointment.id, day), valid_on=day)

    async def lookup(self, actor: Actor, code: str) -> CheckinLookupOut:
        """Lễ tân quét QR hoặc gõ mã lịch (UC22 bước 2, FR-CHK-02). QR sai chữ ký, sai định dạng
        hoặc không phải của hôm nay: CHECKIN_CODE_INVALID; mã gõ tay chỉ tìm trong lịch hôm nay."""
        policy.ensure_admin(actor)
        today = to_local(self._clock.now()).date()
        start, end = _day_bounds(today)
        value = code.strip().upper()
        async with self._session.begin():
            if value.startswith(f"{links.CHECKIN_PREFIX}."):
                claim = links.read_checkin_code(links.signing_key(self._settings), value)
                if claim is None:
                    raise checkin_code_invalid()
                if claim.day != today:
                    raise checkin_code_invalid("Mã check-in này không phải của hôm nay.")
                row = await repo.lookup_by_id(self._session, claim.appointment_id)
                if row is None or to_local(row.appointment.start_at).date() != today:
                    raise checkin_code_invalid("Mã check-in này không phải của hôm nay.")
            elif APPOINTMENT_CODE.match(value):
                row = await repo.lookup_by_code(self._session, value, start, end)
                if row is None:
                    raise not_found("Không có lịch hẹn hôm nay với mã này.")
            else:
                raise checkin_code_invalid()
            arrived = await repo.status_changed_at(
                self._session, [row.appointment.id], AppointmentStatus.ARRIVED
            )
        appointment = row.appointment
        return CheckinLookupOut(
            appointment_id=appointment.id,
            code=appointment.code,
            status=appointment.status,
            service=ServiceRef(id=appointment.service_id, name=row.service_name),
            doctor=DoctorRef(id=appointment.doctor_id, name=row.doctor_name),
            start_at=to_local(appointment.start_at),
            end_at=to_local(appointment.end_at),
            patient_name=row.patient_name,
            attendance_confirmed_at=(
                to_local(appointment.attendance_confirmed_at)
                if appointment.attendance_confirmed_at
                else None
            ),
            checked_in_at=(
                to_local(arrived[appointment.id]) if appointment.id in arrived else None
            ),
        )

    async def patient_queue(self, actor: Actor, appointment_id: int) -> QueueOut:
        """Thứ tự chờ và giờ vào dự kiến của chủ lịch (FR-CHK-04); lịch chưa check-in thì không có
        thứ tự."""
        patient_id = policy.ensure_can_list_own(actor)
        now = self._clock.now()
        async with self._session.begin():
            appointment = await self._session.get(Appointment, appointment_id)
            if appointment is None:
                raise not_found("Không tìm thấy lịch hẹn.")
            if appointment.patient_id != patient_id:
                raise forbidden()
            names = await repo.doctor_names(self._session, [appointment.doctor_id])
            queue = await self._queues(
                [appointment.doctor_id], to_local(appointment.start_at).date(), now
            )
        doctor_queue = queue.get(appointment.doctor_id, DoctorQueue([], {}))
        position, estimated = doctor_queue.places.get(appointment.id, (None, None))
        return QueueOut(
            appointment_id=appointment.id,
            status=appointment.status,
            doctor=DoctorRef(id=appointment.doctor_id, name=names.get(appointment.doctor_id, "")),
            position=position,
            estimated_start_at=to_local(estimated) if estimated else None,
            waiting=len(doctor_queue.waiting),
        )

    async def display(self, doctor_ids: list[int] | None) -> DisplayOut:
        """Màn hình chờ công khai (FR-CHK-04, AC-24): mỗi bác sĩ có lịch hôm nay một cột, chỉ mã
        rút gọn. Schema không có trường nào khác của lịch hay bệnh nhân."""
        now = self._clock.now()
        today = to_local(now).date()
        start, end = _day_bounds(today)
        async with self._session.begin():
            todays = await repo.day_appointments(
                self._session,
                start,
                end,
                doctor_ids=doctor_ids,
                statuses=(
                    AppointmentStatus.BOOKED,
                    AppointmentStatus.ARRIVED,
                    AppointmentStatus.COMPLETED,
                ),
            )
            working = sorted({a.doctor_id for a in todays})
            names = await repo.doctor_names(self._session, working)
            queues = await self._queues(working, today, now)
        doctors: list[DisplayDoctor] = []
        for doctor_id in working:
            doctor_queue = queues.get(doctor_id, DoctorQueue([], {}))
            suffixes = [code_suffix(a.code) for a in doctor_queue.waiting]
            doctors.append(
                DisplayDoctor(
                    id=doctor_id,
                    name=names.get(doctor_id, ""),
                    in_room=suffixes[0] if suffixes else None,
                    next=suffixes[1 : 1 + DISPLAY_NEXT],
                    waiting=len(suffixes),
                )
            )
        return DisplayOut(generated_at=to_local(now), doctors=doctors)

    async def _queues(
        self, doctor_ids: list[int], day: date, now: datetime
    ) -> dict[int, DoctorQueue]:
        """Hàng đợi trong ngày của từng bác sĩ. Chạy trong transaction của người gọi."""
        start, end = _day_bounds(day)
        rows = await repo.day_appointments(
            self._session,
            start,
            end,
            doctor_ids=doctor_ids,
            statuses=(AppointmentStatus.ARRIVED, AppointmentStatus.COMPLETED),
        )
        completed = [a for a in rows if a.status is AppointmentStatus.COMPLETED]
        finished_at = await repo.status_changed_at(
            self._session, [a.id for a in completed], AppointmentStatus.COMPLETED
        )
        result: dict[int, DoctorQueue] = {}
        for doctor_id in doctor_ids:
            arrived = [
                a
                for a in rows
                if a.doctor_id == doctor_id and a.status is AppointmentStatus.ARRIVED
            ]
            finished = [
                Finished(a.end_at, finished_at[a.id])
                for a in completed
                if a.doctor_id == doctor_id and a.id in finished_at
            ]
            result[doctor_id] = build_queue(arrived, finished, now)
        return result


# ---------------------------------------------------------------------------- lọc sự kiện SSE
def visible_event(event: Event, actor: Actor, today: str) -> dict[str, object] | None:
    """Phần sự kiện người đang nghe được nhận (docs mục 8.5); None là không gửi. Bệnh nhân không
    bao giờ nhận id lịch của người khác; tín hiệu hàng đợi hôm nay (chỉ id bác sĩ và ngày, như màn
    hình chờ công khai) thì ai cũng nhận, nên lịch vừa đặt hay vừa check-in sau khi mở luồng vẫn
    được cập nhật."""
    if actor.role is UserRole.ADMIN:
        if event.type is EventType.OFFER_CREATED:
            return None
        return _public(event, with_appointment=True)
    if actor.role is UserRole.DOCTOR:
        if event.type is EventType.OFFER_CREATED or event.doctor_id != actor.user_id:
            return None
        return _public(event, with_appointment=True)
    if actor.role is UserRole.PATIENT:
        own = event.patient_id is not None and event.patient_id == actor.user_id
        if event.type is EventType.OFFER_CREATED:
            return {"offer_id": event.offer_id} if own else None
        if event.type is EventType.APPOINTMENT_CHANGED:
            return {"appointment_id": event.appointment_id} if own else None
        if event.type is EventType.QUEUE_CHANGED and event.day == today:
            return _public(event, with_appointment=False)
    return None


def display_event(event: Event, today: str) -> dict[str, object] | None:
    """Luồng công khai của màn hình chờ: chỉ tín hiệu hàng đợi hôm nay theo bác sĩ."""
    if event.type is EventType.QUEUE_CHANGED and event.day == today:
        return _public(event, with_appointment=False)
    return None


def _public(event: Event, *, with_appointment: bool) -> dict[str, object]:
    data: dict[str, object] = {"doctor_id": event.doctor_id, "day": event.day}
    if with_appointment and event.appointment_id is not None:
        data["appointment_id"] = event.appointment_id
    return data
