"""Truy vấn của module waitlist: ghi `waitlist_entries`, `slot_offers`; đọc lịch hẹn, lịch sử, người
dùng, bác sĩ để ghép người chờ (docs mục 5.8). Không ra quyết định nghiệp vụ (docs mục 4.2).

Thứ tự khóa: lời mời → lượt chờ → bệnh nhân → bác sĩ → lịch hẹn, như xác nhận đề xuất của Agent.
Worker tạo lời mời khóa dòng bác sĩ `FOR UPDATE`, rồi chỉ khóa lượt chờ và lời mời có sẵn bằng
`SKIP LOCKED` (không bao giờ chờ), nên không có vòng chờ với luồng đặt lịch, hủy lượt chờ.
"""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.enums import AppointmentStatus, DayPart, HistoryAction, OfferStatus, WaitlistStatus
from app.db.models.appointments import Appointment, AppointmentHistory
from app.db.models.catalog import DoctorService, Service
from app.db.models.users import Doctor, User
from app.db.models.waitlist import SlotOffer, WaitlistEntry

_JOB_LOCK = 4_219  # khóa advisory của job (agent 4217, notifications 4218)


@dataclass(frozen=True, slots=True)
class Freed:
    """Một khoảng vừa trống của bác sĩ: lịch bị hủy, dời đi, hoặc lời mời vừa kết thúc."""

    doctor_id: int
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True, slots=True)
class EntryRow:
    entry: WaitlistEntry
    service_name: str
    doctor_name: str | None


# ---------------------------------------------------------------------------- khóa job
@asynccontextmanager
async def job_lock(sessions: async_sessionmaker[AsyncSession], key: int) -> AsyncGenerator[bool]:
    """Khóa advisory theo phiên giữ suốt một lượt job (nhiều transaction): replica worker khác đang
    chạy thì bỏ lượt này. Tiến trình chết thì kết nối đóng và khóa tự nhả."""
    async with sessions() as session:
        params = {"ns": _JOB_LOCK, "key": key}
        result = await session.execute(text("SELECT pg_try_advisory_lock(:ns, :key)"), params)
        acquired = bool(result.scalar_one())
        try:
            yield acquired
        finally:
            if acquired:
                await session.execute(text("SELECT pg_advisory_unlock(:ns, :key)"), params)
            await session.rollback()


# ---------------------------------------------------------------------------- lượt chờ
async def lock_patient(session: AsyncSession, patient_id: int) -> User | None:
    """`FOR UPDATE`: hai request của cùng bệnh nhân không cùng đếm thấy 2 lượt chờ rồi cùng thêm."""
    stmt = select(User).where(User.id == patient_id).with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def count_active(session: AsyncSession, patient_id: int) -> int:
    stmt = select(func.count()).where(
        WaitlistEntry.patient_id == patient_id, WaitlistEntry.status == WaitlistStatus.ACTIVE
    )
    return (await session.execute(stmt)).scalar_one()


class Criteria(Protocol):
    """Điều kiện chờ (WaitlistJoin của schemas), để repository không phụ thuộc DTO."""

    service_id: int
    doctor_id: int | None
    date_from: date
    date_to: date
    part_of_day: DayPart


async def find_duplicate(
    session: AsyncSession, patient_id: int, criteria: Criteria
) -> WaitlistEntry | None:
    """Lượt chờ đang hiệu lực đúng điều kiện này: đăng ký lại thì trả lượt cũ, không tạo thêm."""
    doctor = (
        WaitlistEntry.doctor_id.is_(None)
        if criteria.doctor_id is None
        else WaitlistEntry.doctor_id == criteria.doctor_id
    )
    stmt = select(WaitlistEntry).where(
        WaitlistEntry.patient_id == patient_id,
        WaitlistEntry.status == WaitlistStatus.ACTIVE,
        WaitlistEntry.service_id == criteria.service_id,
        doctor,
        WaitlistEntry.date_from == criteria.date_from,
        WaitlistEntry.date_to == criteria.date_to,
        WaitlistEntry.part_of_day == criteria.part_of_day,
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


async def add(session: AsyncSession, item: WaitlistEntry | SlotOffer) -> None:
    session.add(item)
    await session.flush()


async def active_entry_rows(session: AsyncSession, patient_id: int) -> list[EntryRow]:
    """Các lượt ACTIVE của một bệnh nhân, kèm tên dịch vụ, bác sĩ."""
    return await _entry_rows(
        session,
        WaitlistEntry.patient_id == patient_id,
        WaitlistEntry.status == WaitlistStatus.ACTIVE,
    )


async def entry_rows(session: AsyncSession, entry_id: int) -> list[EntryRow]:
    """Một lượt theo id, kèm tên dịch vụ, bác sĩ. Hai hàm đều bắt buộc phạm vi: không có đường gọi
    nào trả lượt chờ của mọi bệnh nhân (tool của Agent gọi thẳng service)."""
    return await _entry_rows(session, WaitlistEntry.id == entry_id)


async def _entry_rows(session: AsyncSession, *where: ColumnElement[bool]) -> list[EntryRow]:
    stmt = (
        select(WaitlistEntry, Service.name, User.full_name)
        .join(Service, Service.id == WaitlistEntry.service_id)
        .outerjoin(User, User.id == WaitlistEntry.doctor_id)
        .where(*where)
        .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
    )
    return [EntryRow(row[0], row[1], row[2]) for row in (await session.execute(stmt)).all()]


async def get_entry(session: AsyncSession, entry_id: int) -> WaitlistEntry | None:
    return await session.get(WaitlistEntry, entry_id)


async def entry_status(session: AsyncSession, entry_id: int) -> WaitlistStatus | None:
    """Đọc trạng thái mới nhất, không khóa (job quét, docs mục 5.8)."""
    stmt = select(WaitlistEntry.status).where(WaitlistEntry.id == entry_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def lock_entry(
    session: AsyncSession, entry_id: int, *, skip_locked: bool = False
) -> WaitlistEntry | None:
    """`FOR UPDATE`; worker dùng `skip_locked`: dòng đang bị request khác khóa thì để lượt sau."""
    stmt = (
        select(WaitlistEntry)
        .where(WaitlistEntry.id == entry_id)
        .with_for_update(skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def lock_active_entry(session: AsyncSession, entry_id: int) -> WaitlistEntry | None:
    """Worker trước khi tạo lời mời: lượt chờ còn ACTIVE, khóa `FOR SHARE SKIP LOCKED`. Request hủy
    lượt chờ hay đặt từ lời mời đang giữ dòng thì bỏ qua (không chờ); khóa giữ tới commit nên
    request hủy đến sau phải đợi và thấy lời mời vừa tạo để kết thúc nó."""
    stmt = (
        select(WaitlistEntry)
        .where(WaitlistEntry.id == entry_id, WaitlistEntry.status == WaitlistStatus.ACTIVE)
        .with_for_update(read=True, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


# ---------------------------------------------------------------------------- lời mời
async def open_offers(
    session: AsyncSession, entry_ids: Sequence[int], now: datetime
) -> dict[int, tuple[SlotOffer, str]]:
    """Lời mời đang giữ (OFFERED, chưa quá hạn) của các lượt chờ, kèm họ tên bác sĩ."""
    if not entry_ids:
        return {}
    stmt = (
        select(SlotOffer, User.full_name)
        .join(User, User.id == SlotOffer.doctor_id)
        .where(
            SlotOffer.waitlist_entry_id.in_(entry_ids),
            SlotOffer.status == OfferStatus.OFFERED,
            SlotOffer.expires_at > now,
        )
    )
    return {row[0].waitlist_entry_id: (row[0], row[1]) for row in (await session.execute(stmt))}


async def offer_owner(session: AsyncSession, offer_id: int) -> int | None:
    """Đọc không khóa: người không có quyền không giữ được khóa dòng lời mời của người khác."""
    stmt = select(SlotOffer.patient_id).where(SlotOffer.id == offer_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def lock_offer(session: AsyncSession, offer_id: int) -> SlotOffer | None:
    stmt = (
        select(SlotOffer)
        .where(SlotOffer.id == offer_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def decline_open_offers(session: AsyncSession, entry_id: int, now: datetime) -> int:
    """Hủy lượt chờ: lời mời OFFERED của nó → DECLINED. Chạy sau khi đã khóa lượt chờ, nên thấy cả
    lời mời worker vừa tạo; dòng đang bị khóa (bệnh nhân đang bấm Đặt ngay, hay job đang đóng lời
    mời mà người được mời đã tự đặt) thì bỏ qua, luồng đó thấy lượt chờ đã hủy và tự kết thúc lời
    mời."""
    due = (
        select(SlotOffer.id)
        .where(SlotOffer.waitlist_entry_id == entry_id, SlotOffer.status == OfferStatus.OFFERED)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    stmt = (
        update(SlotOffer)
        .where(SlotOffer.id.in_(due))
        .values(status=OfferStatus.DECLINED, decided_at=now)
        .returning(SlotOffer.id)
    )
    return len((await session.execute(stmt)).all())


def _fills_no_entry() -> ColumnElement[bool]:
    """Lịch chưa lấp lượt chờ nào. Một lịch chỉ lấp một lượt chờ (unique index trên
    `waitlist_entries.appointment_id`), nên lịch đã lấp lượt khác rồi được dời vào khung đang giữ
    thì không tính là nhận lời mời."""
    filled = aliased(WaitlistEntry)
    return ~exists().where(filled.appointment_id == Appointment.id)


async def offers_taken_by_holder(session: AsyncSession) -> list[tuple[SlotOffer, int]]:
    """Lời mời OFFERED mà chính người được mời đã có lịch Đã đặt, Đã đến đúng khung đó, đúng dịch vụ
    của lượt chờ (đặt qua trợ lý hay đặt thẳng thay vì bấm Đặt ngay), kèm id lịch; khóa lời mời
    `SKIP LOCKED`. Lịch dịch vụ khác hay đã lấp lượt chờ khác thì không khớp: lời mời tự hết hạn,
    Đặt ngay báo trùng giờ."""
    stmt = (
        select(SlotOffer, Appointment.id)
        .join(WaitlistEntry, WaitlistEntry.id == SlotOffer.waitlist_entry_id)
        .join(
            Appointment,
            and_(
                Appointment.patient_id == SlotOffer.patient_id,
                Appointment.doctor_id == SlotOffer.doctor_id,
                Appointment.start_at == SlotOffer.start_at,
                Appointment.service_id == WaitlistEntry.service_id,
                Appointment.status.in_((AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED)),
            ),
        )
        .where(SlotOffer.status == OfferStatus.OFFERED, _fills_no_entry())
        .with_for_update(of=SlotOffer, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return [(row[0], row[1]) for row in (await session.execute(stmt)).all()]


async def holder_booking(session: AsyncSession, offer: SlotOffer, service_id: int) -> int | None:
    """Lịch Đã đặt, Đã đến của người được mời đúng khung của lời mời này, đúng dịch vụ của lượt chờ
    và chưa lấp lượt chờ nào, nếu đã có."""
    stmt = select(Appointment.id).where(
        Appointment.patient_id == offer.patient_id,
        Appointment.doctor_id == offer.doctor_id,
        Appointment.start_at == offer.start_at,
        Appointment.service_id == service_id,
        Appointment.status.in_((AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED)),
        _fills_no_entry(),
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


async def expire_due_offers(session: AsyncSession, now: datetime) -> list[Freed]:
    """OFFERED đã quá hạn → EXPIRED; dòng đang bị khóa (bệnh nhân đang bấm Đặt ngay) để lượt sau.
    Trả khung của chúng để mời người kế tiếp."""
    due = (
        select(SlotOffer.id)
        .where(SlotOffer.status == OfferStatus.OFFERED, SlotOffer.expires_at <= now)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    stmt = (
        update(SlotOffer)
        .where(SlotOffer.id.in_(due))
        .values(status=OfferStatus.EXPIRED, decided_at=now)
        .returning(SlotOffer.doctor_id, SlotOffer.start_at, SlotOffer.end_at)
    )
    return [Freed(*row) for row in (await session.execute(stmt)).all()]


async def ended_offer_slots(session: AsyncSession, since: datetime) -> list[Freed]:
    """Khung của lời mời vừa bị bỏ qua hoặc hết hạn từ `since`: mời người kế tiếp."""
    stmt = select(SlotOffer.doctor_id, SlotOffer.start_at, SlotOffer.end_at).where(
        SlotOffer.status.in_((OfferStatus.DECLINED, OfferStatus.EXPIRED)),
        SlotOffer.decided_at > since,
    )
    return [Freed(*row) for row in (await session.execute(stmt)).all()]


async def freed_by_changes(session: AsyncSession, since: datetime) -> list[Freed]:
    """Khoảng cũ của lịch vừa hủy hoặc dời đi (history lưu bác sĩ và giờ cũ); dùng chỉ mục một phần
    `ix_appointment_history_freed`. Mỗi lượt đọc lại cả khoảng thời gian thay vì nhớ con trỏ, nên
    worker dừng hay hai transaction commit lệch thứ tự cũng không bỏ sót."""
    stmt = select(AppointmentHistory.old_value).where(
        AppointmentHistory.action.in_((HistoryAction.CANCEL, HistoryAction.RESCHEDULE)),
        AppointmentHistory.created_at > since,
    )
    freed: list[Freed] = []
    for (value,) in (await session.execute(stmt)).all():
        if not value:
            continue
        try:
            freed.append(
                Freed(
                    int(value["doctor_id"]),
                    datetime.fromisoformat(value["start_at"]),
                    datetime.fromisoformat(value["end_at"]),
                )
            )
        except (TypeError, KeyError, ValueError):
            continue
    return freed


async def taken_intervals(
    session: AsyncSession, doctor_id: int, start_at: datetime, end_at: datetime, now: datetime
) -> list[tuple[datetime, datetime]]:
    """Lịch Đã đặt, Đã đến và lời mời đang giữ của bác sĩ chồng khoảng này. Đọc không khóa, chỉ để
    bỏ qua sớm khoảng đã có người lấy, khỏi khóa dòng bác sĩ (docs mục 5.8)."""
    appointments = select(Appointment.start_at, Appointment.end_at).where(
        Appointment.doctor_id == doctor_id,
        Appointment.status.in_((AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED)),
        Appointment.start_at < end_at,
        Appointment.end_at > start_at,
    )
    held = select(SlotOffer.start_at, SlotOffer.end_at).where(
        SlotOffer.doctor_id == doctor_id,
        SlotOffer.status == OfferStatus.OFFERED,
        SlotOffer.expires_at > now,
        SlotOffer.start_at < end_at,
        SlotOffer.end_at > start_at,
    )
    rows = (await session.execute(appointments.union_all(held))).all()
    return [(row[0], row[1]) for row in rows]


async def lock_doctor(session: AsyncSession, doctor_id: int) -> bool:
    """`FOR UPDATE` như khi quản trị thêm ngày nghỉ: chờ các request đặt lịch đang giữ `FOR SHARE`
    commit xong, nên không tạo lời mời cho khung vừa có người đặt (docs mục 5.8)."""
    stmt = select(Doctor.user_id).where(Doctor.user_id == doctor_id).with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def matching_entries(session: AsyncSession, doctor_id: int, day: date) -> list[WaitlistEntry]:
    """Lượt chờ ACTIVE khớp một khung vừa trống của bác sĩ vào ngày `day`, đăng ký sớm nhất trước:
    dịch vụ bác sĩ thực hiện, bác sĩ trùng hoặc bất kỳ, ngày nằm trong khoảng, bệnh nhân chưa có
    lời mời đang giữ. Buổi kiểm ở service khi tính khung."""
    has_open_offer = exists().where(
        SlotOffer.patient_id == WaitlistEntry.patient_id, SlotOffer.status == OfferStatus.OFFERED
    )
    performs = exists().where(
        DoctorService.doctor_id == doctor_id, DoctorService.service_id == WaitlistEntry.service_id
    )
    stmt = (
        select(WaitlistEntry)
        .where(
            WaitlistEntry.status == WaitlistStatus.ACTIVE,
            or_(WaitlistEntry.doctor_id.is_(None), WaitlistEntry.doctor_id == doctor_id),
            WaitlistEntry.date_from <= day,
            WaitlistEntry.date_to >= day,
            performs,
            ~has_open_offer,
        )
        .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
    )
    return list((await session.execute(stmt)).scalars())


async def offered_before(
    session: AsyncSession, entry_id: int, doctor_id: int, start_at: datetime, end_at: datetime
) -> bool:
    """Lượt chờ này đã từng được mời một khung chồng khoảng này chưa: không mời lại đúng khung
    người đó đã bỏ qua hoặc để hết hạn (UC21 5a)."""
    stmt = select(SlotOffer.id).where(
        SlotOffer.waitlist_entry_id == entry_id,
        SlotOffer.doctor_id == doctor_id,
        SlotOffer.start_at < end_at,
        SlotOffer.end_at > start_at,
    )
    return (await session.execute(stmt.limit(1))).first() is not None


async def entries_waiting(session: AsyncSession) -> list[WaitlistEntry]:
    """Lượt chờ ACTIVE mà bệnh nhân chưa có lời mời đang giữ, đăng ký sớm nhất trước (job quét)."""
    has_open_offer = exists().where(
        SlotOffer.patient_id == WaitlistEntry.patient_id, SlotOffer.status == OfferStatus.OFFERED
    )
    stmt = (
        select(WaitlistEntry)
        .where(WaitlistEntry.status == WaitlistStatus.ACTIVE, ~has_open_offer)
        .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
    )
    return list((await session.execute(stmt)).scalars())


async def expire_past_entries(session: AsyncSession, today: date, now: datetime) -> int:
    """Lượt chờ đã qua ngày cuối → EXPIRED."""
    stmt = (
        update(WaitlistEntry)
        .where(WaitlistEntry.status == WaitlistStatus.ACTIVE, WaitlistEntry.date_to < today)
        .values(status=WaitlistStatus.EXPIRED, closed_at=now)
        .returning(WaitlistEntry.id)
    )
    return len((await session.execute(stmt)).all())


# ---------------------------------------------------------------------------- bệnh nhân (chỉ đọc)
@dataclass(frozen=True, slots=True)
class PatientState:
    email: str
    usable: bool  # tài khoản còn hoạt động, chưa ẩn danh


async def patient_state(session: AsyncSession, patient_id: int) -> PatientState | None:
    stmt = select(User.email, User.is_active, User.anonymized_at).where(User.id == patient_id)
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    return PatientState(row[0], bool(row[1]) and row[2] is None)


async def upcoming_booked(session: AsyncSession, patient_id: int, now: datetime) -> int:
    stmt = select(func.count()).where(
        Appointment.patient_id == patient_id,
        Appointment.status == AppointmentStatus.BOOKED,
        Appointment.start_at > now,
    )
    return (await session.execute(stmt)).scalar_one()


async def patient_busy(
    session: AsyncSession, patient_id: int, start_at: datetime, end_at: datetime, now: datetime
) -> tuple[bool, int]:
    """Bệnh nhân có lịch Đã đặt/Đã đến chồng khung này không (BR-09), và số lịch Đã đặt sắp tới."""
    overlap = select(Appointment.id).where(
        Appointment.patient_id == patient_id,
        Appointment.status.in_((AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED)),
        Appointment.start_at < end_at,
        Appointment.end_at > start_at,
    )
    upcoming = select(func.count()).where(
        Appointment.patient_id == patient_id,
        Appointment.status == AppointmentStatus.BOOKED,
        Appointment.start_at > now,
    )
    has_overlap = (await session.execute(overlap.limit(1))).first() is not None
    return has_overlap, (await session.execute(upcoming)).scalar_one()
