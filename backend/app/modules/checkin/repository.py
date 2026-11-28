"""Truy vấn của module checkin: chỉ đọc lịch hẹn, lịch sử, người dùng (docs mục 5.9).

Không ra quyết định nghiệp vụ (docs mục 4.2). Hàng đợi một ngày của bác sĩ dùng chỉ mục
`appointments (doctor_id, start_at)`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.enums import AppointmentStatus, HistoryAction
from app.db.models.appointments import Appointment, AppointmentHistory
from app.db.models.catalog import Service
from app.db.models.users import User


@dataclass(frozen=True, slots=True)
class LookupRow:
    appointment: Appointment
    service_name: str
    doctor_name: str
    patient_name: str


def _lookup() -> Select[Appointment, str, str, str]:
    doctor = aliased(User, name="doctor_user")
    return (
        select(Appointment, Service.name, doctor.full_name, User.full_name)
        .join(Service, Service.id == Appointment.service_id)
        .join(doctor, doctor.id == Appointment.doctor_id)
        .join(User, User.id == Appointment.patient_id)
    )


async def lookup_by_id(session: AsyncSession, appointment_id: int) -> LookupRow | None:
    row = (await session.execute(_lookup().where(Appointment.id == appointment_id))).one_or_none()
    return LookupRow(*row) if row else None


async def lookup_by_code(
    session: AsyncSession, code: str, start: datetime, end: datetime
) -> LookupRow | None:
    """Mã lịch gõ tay: chỉ tìm trong lịch của ngày [start, end) (hôm nay)."""
    stmt = _lookup().where(
        Appointment.code == code, Appointment.start_at >= start, Appointment.start_at < end
    )
    row = (await session.execute(stmt)).one_or_none()
    return LookupRow(*row) if row else None


async def status_changed_at(
    session: AsyncSession, appointment_ids: Sequence[int], status: AppointmentStatus
) -> dict[int, datetime]:
    """Lúc gần nhất mỗi lịch chuyển sang `status` (history STATUS_CHANGE)."""
    if not appointment_ids:
        return {}
    stmt = (
        select(AppointmentHistory.appointment_id, AppointmentHistory.created_at)
        .where(
            AppointmentHistory.appointment_id.in_(appointment_ids),
            AppointmentHistory.action == HistoryAction.STATUS_CHANGE,
            AppointmentHistory.new_value["status"].astext == status.value,
        )
        .order_by(AppointmentHistory.created_at)
    )
    return {aid: at for aid, at in (await session.execute(stmt)).all()}


async def day_appointments(
    session: AsyncSession,
    start: datetime,
    end: datetime,
    *,
    doctor_ids: Sequence[int] | None = None,
    statuses: Sequence[AppointmentStatus],
) -> list[Appointment]:
    """Lịch của các bác sĩ bắt đầu trong [start, end) ở các trạng thái cho trước."""
    stmt = select(Appointment).where(
        Appointment.start_at >= start,
        Appointment.start_at < end,
        Appointment.status.in_(statuses),
    )
    if doctor_ids is not None:
        stmt = stmt.where(Appointment.doctor_id.in_(doctor_ids))
    return list((await session.execute(stmt.order_by(Appointment.start_at))).scalars())


async def doctor_names(session: AsyncSession, doctor_ids: Sequence[int]) -> dict[int, str]:
    if not doctor_ids:
        return {}
    stmt = select(User.id, User.full_name).where(User.id.in_(doctor_ids))
    return {doctor_id: name for doctor_id, name in (await session.execute(stmt)).all()}
