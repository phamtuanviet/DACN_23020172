"""Nghiệp vụ của module waitlist (UC21, BR-12, FR-WL-01..04, docs mục 5.8).

Lời mời là một khoảng bận có hạn trong Scheduling Engine: người khác không thấy và không đặt được
khung đang giữ, còn người được mời đặt qua đúng `AppointmentService.book` như mọi lịch khác, nên
mọi quy tắc đặt lịch chạy lại từ đầu. Hạn giữ nằm ở `expires_at` và được so khi đọc: worker có dừng
thì lời mời vẫn tự hết tác dụng, worker chỉ làm người chờ được mời chậm hơn.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol

import structlog
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.actor import Actor
from app.core.clock import Clock
from app.core.config import Settings
from app.core.db import outer_transaction, transaction
from app.core.errors import AppError, field_error, forbidden, not_found, violated_constraint
from app.core.events import Event, EventType, emit
from app.core.timeutil import format_day, format_slot, to_local
from app.db.enums import (
    DayPart,
    NotificationType,
    OfferStatus,
    WaitlistStatus,
)
from app.db.models.waitlist import SlotOffer, WaitlistEntry
from app.modules.appointments import policy
from app.modules.appointments.schemas import AppointmentOut, BookRequest, ServiceRef
from app.modules.appointments.service import AppointmentService, booking_window_error
from app.modules.catalog.schemas import DoctorRef
from app.modules.catalog.service import ServiceInfo, get_bookable_service, service_exists
from app.modules.notifications import outbox
from app.modules.scheduling.engine import Slot, compute_slots
from app.modules.scheduling.schemas import SlotOption
from app.modules.scheduling.service import (
    DAY_PARTS,
    BookingWindow,
    doctor_service_mismatch,
    load_snapshot,
    service_not_found,
)
from app.modules.waitlist import repository as repo
from app.modules.waitlist.schemas import (
    AcceptOfferRequest,
    OfferOut,
    WaitlistEntryOut,
    WaitlistJoin,
    WaitlistMine,
)

log = structlog.get_logger(__name__)

FREED_LOOKBACK = timedelta(minutes=5)  # mỗi lượt đọc lại khung vừa trống trong 5 phút gần nhất
SWEEP_ATTEMPTS = 20  # mỗi lượt chờ thử tối đa ngần này khung trong một lần quét
NOT_NEEDED_SLOTS = 3
MATCH_JOB_KEY, SWEEP_JOB_KEY = 1, 2
OFFER_CONSTRAINTS = {
    "excl_offer_overlap",
    "uq_slot_offers_patient_offered",
    "uq_slot_offers_entry_offered",
}
PART_LABELS = {
    DayPart.MORNING: "sáng",
    DayPart.AFTERNOON: "chiều",
    DayPart.EVENING: "tối",
    DayPart.ANY: "cả ngày",
}


# ---------------------------------------------------------------------------- lỗi
def waitlist_limit(limit: int) -> AppError:
    return AppError(
        "WAITLIST_LIMIT",
        f"Bạn đang có {limit} lượt chờ. Hãy hủy một lượt chờ rồi đăng ký thêm.",
        status=409,
        details={"limit": limit},
    )


def waitlist_not_needed(slots: list[SlotOption]) -> AppError:
    return AppError(
        "WAITLIST_NOT_NEEDED",
        "Vẫn còn khung trống phù hợp, bạn đặt lịch ngay được.",
        status=409,
        details={"slots": [s.model_dump(mode="json") for s in slots]},
    )


def offer_expired(status: OfferStatus) -> AppError:
    return AppError(
        "OFFER_EXPIRED",
        "Lời mời đã hết hạn hoặc không còn hiệu lực. Bạn vẫn đang trong danh sách chờ.",
        status=409,
        details={"offer_status": status.value},
    )


def entry_not_found() -> AppError:
    return not_found("Không tìm thấy lượt chờ.")


def offer_not_found() -> AppError:
    return not_found("Không tìm thấy lời mời.")


# ---------------------------------------------------------------------------- dùng chung
class _Span(Protocol):
    @property
    def date_from(self) -> date: ...
    @property
    def date_to(self) -> date: ...
    @property
    def part_of_day(self) -> DayPart: ...


def describe(data: _Span) -> str:
    """ "Sáng, Thứ Bảy 17/10 – Thứ Sáu 30/10": nhãn điều kiện chờ cho thẻ đề xuất, email."""
    part = PART_LABELS[DayPart(data.part_of_day)]
    days = (
        format_day(data.date_from)
        if data.date_from == data.date_to
        else f"{format_day(data.date_from)} – {format_day(data.date_to)}"
    )
    return f"{part.capitalize()}, {days}"


@dataclass(frozen=True, slots=True)
class JoinPreview:
    """Kết quả kiểm tra trước việc đăng ký chờ, chưa ghi gì: Agent dựng thẻ đề xuất từ đây."""

    service_id: int
    service_name: str
    doctor_id: int | None
    doctor_name: str | None
    label: str


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _offer_out(offer: SlotOffer, doctor_name: str) -> OfferOut:
    return OfferOut(
        id=offer.id,
        status=offer.status,
        doctor=DoctorRef(id=offer.doctor_id, name=doctor_name),
        start_at=to_local(offer.start_at),
        end_at=to_local(offer.end_at),
        expires_at=to_local(offer.expires_at),
    )


def _entry_out(row: repo.EntryRow, offer: tuple[SlotOffer, str] | None) -> WaitlistEntryOut:
    entry = row.entry
    return WaitlistEntryOut(
        id=entry.id,
        status=entry.status,
        service=ServiceRef(id=entry.service_id, name=row.service_name),
        doctor=(
            DoctorRef(id=entry.doctor_id, name=row.doctor_name or "")
            if entry.doctor_id is not None
            else None
        ),
        date_from=entry.date_from,
        date_to=entry.date_to,
        part_of_day=entry.part_of_day,
        channel=entry.channel,
        created_at=to_local(entry.created_at),
        offer=_offer_out(*offer) if offer is not None else None,
        appointment_id=entry.appointment_id,
    )


def _close_as_accepted(
    offer: SlotOffer, entry: WaitlistEntry, appointment_id: int, now: datetime
) -> None:
    """Lời mời thành ACCEPTED, lượt chờ (nếu còn chờ) thành FULFILLED gắn lịch vừa có."""
    offer.status = OfferStatus.ACCEPTED
    offer.decided_at = now
    if entry.status is WaitlistStatus.ACTIVE:
        entry.status = WaitlistStatus.FULFILLED
        entry.appointment_id = appointment_id
        entry.closed_at = now


def _fully_taken(
    start_at: datetime, end_at: datetime, taken: list[tuple[datetime, datetime]]
) -> bool:
    """Các khoảng `taken` phủ kín [start_at, end_at) chưa (không còn chỗ nào trống để mời)."""
    cursor = start_at
    for begin, end in sorted(taken):
        if begin > cursor:
            return False
        cursor = max(cursor, end)
        if cursor >= end_at:
            return True
    return cursor >= end_at


# ---------------------------------------------------------------------------- service
class WaitlistService:
    def __init__(self, session: AsyncSession, clock: Clock, settings: Settings) -> None:
        self._session = session
        self._clock = clock
        self._settings = settings

    # ------------------------------------------------------------ đăng ký chờ
    async def preview_join(self, actor: Actor, data: WaitlistJoin) -> JoinPreview:
        """Kiểm tra như `join` mà không ghi: đề xuất WAITLIST của Agent (FR-WL-04, docs 6.3)."""
        patient_id = policy.ensure_can_book(actor)
        window = BookingWindow.starting(self._clock.now(), self._settings)
        self._check_range(data, window)
        async with self._session.begin():
            preview = await self._check_criteria(patient_id, data, window)
            limit = self._settings.waitlist_max_active
            duplicate = await repo.find_duplicate(self._session, patient_id, data)
            if duplicate is None and await repo.count_active(self._session, patient_id) >= limit:
                raise waitlist_limit(limit)
        return preview

    async def join(self, actor: Actor, data: WaitlistJoin) -> WaitlistEntryOut:
        """Đăng ký chờ (FR-WL-01): chỉ khi điều kiện không còn khung trống, tối đa 3 lượt đang
        hiệu lực; đăng ký lại đúng điều kiện cũ thì trả lượt cũ. Chạy được trong `outer_transaction`
        (xác nhận đề xuất của Agent) nhờ `transaction()`."""
        patient_id = policy.ensure_can_book(actor)
        window = BookingWindow.starting(self._clock.now(), self._settings)
        self._check_range(data, window)
        async with transaction(self._session):
            patient = await repo.lock_patient(self._session, patient_id)
            if patient is None or not patient.is_active or patient.anonymized_at is not None:
                raise forbidden()
            await self._check_criteria(patient_id, data, window)
            entry = await repo.find_duplicate(self._session, patient_id, data)
            if entry is None:
                limit = self._settings.waitlist_max_active
                if await repo.count_active(self._session, patient_id) >= limit:
                    raise waitlist_limit(limit)
                entry = WaitlistEntry(
                    patient_id=patient_id,
                    service_id=data.service_id,
                    doctor_id=data.doctor_id,
                    date_from=data.date_from,
                    date_to=data.date_to,
                    part_of_day=data.part_of_day,
                    status=WaitlistStatus.ACTIVE,
                    channel=actor.channel,
                    created_at=window.now,
                )
                await repo.add(self._session, entry)
                log.info("waitlist.joined", entry_id=entry.id, channel=actor.channel.value)
            rows = await repo.entry_rows(self._session, entry_id=entry.id)
        return _entry_out(rows[0], None)

    def _check_range(self, data: WaitlistJoin, window: BookingWindow) -> None:
        if data.date_from < window.today:
            raise field_error("date_from", "Ngày bắt đầu đã qua.")
        if data.date_to > window.last_day:
            raise booking_window_error(self._settings.booking_window_days)
        limit = self._settings.waitlist_max_range_days
        if (data.date_to - data.date_from).days >= limit:
            raise field_error("date_to", f"Chỉ đăng ký chờ trong tối đa {limit} ngày.")

    async def _check_criteria(
        self, patient_id: int, data: WaitlistJoin, window: BookingWindow
    ) -> JoinPreview:
        """Dịch vụ còn nhận lịch, bác sĩ thực hiện dịch vụ, và điều kiện thật sự đã kín (khung
        đang giữ cho người khác tính là bận). Chạy trong transaction của người gọi."""
        service = await self._bookable_service(data.service_id)
        snapshot = await load_snapshot(
            self._session,
            [service.id],
            data.date_from,
            data.date_to,
            now=window.now,
            doctor_id=data.doctor_id,
            holder_id=patient_id,
        )
        if data.doctor_id is not None and data.doctor_id not in snapshot.doctors.names:
            raise doctor_service_mismatch()
        span = DAY_PARTS[data.part_of_day]
        slots = compute_slots(
            snapshot.doctors.shifts,
            snapshot.busy(),
            timedelta(minutes=service.duration_min),
            _days(data.date_from, data.date_to),
            window.now,
            window.end,
            *(span or (None, None)),
        )
        if slots:
            raise waitlist_not_needed(
                [
                    SlotOption(
                        doctor_id=s.doctor_id,
                        doctor_name=snapshot.doctors.names[s.doctor_id],
                        start_at=to_local(s.start),
                        end_at=to_local(s.end),
                        label=format_slot(s.start, s.end),
                    )
                    for s in slots[:NOT_NEEDED_SLOTS]
                ]
            )
        doctor_name = snapshot.doctors.names.get(data.doctor_id) if data.doctor_id else None
        return JoinPreview(service.id, service.name, data.doctor_id, doctor_name, describe(data))

    async def _bookable_service(self, service_id: int) -> ServiceInfo:
        service = await get_bookable_service(self._session, service_id)
        if service is not None:
            return service
        if await service_exists(self._session, service_id):
            raise doctor_service_mismatch()
        raise service_not_found()

    # ------------------------------------------------------------ xem, hủy
    async def list_mine(self, actor: Actor) -> WaitlistMine:
        patient_id = policy.ensure_can_list_own(actor)
        now = self._clock.now()
        async with self._session.begin():
            rows = await repo.active_entry_rows(self._session, patient_id)
            offers = await repo.open_offers(self._session, [r.entry.id for r in rows], now)
        return WaitlistMine(
            items=[_entry_out(row, offers.get(row.entry.id)) for row in rows],
            max_active=self._settings.waitlist_max_active,
        )

    async def get_own(self, actor: Actor, entry_id: int) -> WaitlistEntryOut:
        patient_id = policy.ensure_can_list_own(actor)
        now = self._clock.now()
        async with self._session.begin():
            rows = await repo.entry_rows(self._session, entry_id=entry_id)
            if not rows:
                raise entry_not_found()
            if rows[0].entry.patient_id != patient_id:
                raise forbidden()
            offers = await repo.open_offers(self._session, [entry_id], now)
        return _entry_out(rows[0], offers.get(entry_id))

    async def cancel(self, actor: Actor, entry_id: int) -> WaitlistEntryOut:
        """Hủy lượt chờ (UC21 3a); lời mời đang giữ của nó kết thúc, khung được mời tiếp.

        Khóa lượt chờ trước rồi mới kết thúc lời mời (bỏ qua dòng đang bị khóa): worker đang tạo
        lời mời cho lượt này thì request chờ worker commit và thấy lời mời đó; bệnh nhân đang bấm
        Đặt ngay ở tab khác thì luồng đặt thấy lượt chờ đã hủy và tự kết thúc lời mời."""
        patient_id = policy.ensure_can_list_own(actor)
        now = self._clock.now()
        async with self._session.begin():
            current = await repo.get_entry(self._session, entry_id)
            if current is None:
                raise entry_not_found()
            if current.patient_id != patient_id:
                raise forbidden()
            entry = await repo.lock_entry(self._session, entry_id)
            if entry is None:
                raise entry_not_found()
            if entry.status is WaitlistStatus.ACTIVE:
                entry.status = WaitlistStatus.CANCELLED
                entry.closed_at = now
                log.info("waitlist.cancelled", entry_id=entry_id)
            await self._session.flush()
            await repo.decline_open_offers(self._session, entry_id, now)
            rows = await repo.entry_rows(self._session, entry_id=entry_id)
        return _entry_out(rows[0], None)

    # ------------------------------------------------------------ lời mời
    async def accept_offer(
        self, actor: Actor, offer_id: int, data: AcceptOfferRequest
    ) -> AppointmentOut:
        """Đặt ngay từ lời mời (FR-WL-03): khóa lời mời rồi gọi `AppointmentService.book` trong
        SAVEPOINT của cùng transaction, nên bấm đúp không đặt hai lần. `book` từ chối (khung vừa
        thành ngày nghỉ, bệnh nhân đủ 3 lịch…) thì lời mời kết thúc, lượt chờ vẫn còn. Lượt chờ đã
        hủy thì lời mời hết hiệu lực; người được mời đã tự đặt đúng khung đó (qua trợ lý) thì trả
        luôn lịch ấy."""
        patient_id = policy.ensure_can_book(actor)
        now = self._clock.now()
        failure: AppError | None = None
        appointment: AppointmentOut | None = None
        existing: int | None = None
        async with outer_transaction(self._session):
            offer, entry = await self._lock_own_offer(patient_id, offer_id)
            if offer.status is OfferStatus.ACCEPTED:
                existing = entry.appointment_id  # bấm lại: trả lịch đã đặt
                if existing is None:  # dữ liệu cũ: lời mời ACCEPTED mà lượt chờ không gắn lịch
                    failure = offer_expired(offer.status)
            elif (
                offer.status is not OfferStatus.OFFERED
                or offer.expires_at <= now
                or entry.status is not WaitlistStatus.ACTIVE
            ):
                if offer.status is OfferStatus.OFFERED:
                    offer.status = OfferStatus.EXPIRED
                    offer.decided_at = now
                failure = offer_expired(offer.status)
            elif (
                booked := await repo.holder_booking(self._session, offer, entry.service_id)
            ) is not None:
                _close_as_accepted(offer, entry, booked, now)
                existing = booked
            else:
                appointments = AppointmentService(self._session, self._clock, self._settings)
                try:
                    appointment = await appointments.book(
                        actor,
                        BookRequest(
                            service_id=entry.service_id,
                            doctor_id=offer.doctor_id,
                            start_at=offer.start_at,
                            reason=data.reason,
                        ),
                    )
                except AppError as err:
                    offer.status = OfferStatus.EXPIRED
                    offer.decided_at = now
                    details = {**err.details, "offer_status": OfferStatus.EXPIRED.value}
                    failure = AppError(err.code, err.message, status=err.status, details=details)
                else:
                    _close_as_accepted(offer, entry, appointment.id, now)
        if failure is not None:
            log.info("waitlist.offer_failed", offer_id=offer_id, code=failure.code)
            raise failure
        if appointment is None:
            assert existing is not None  # nhánh không đặt mới mà không lỗi thì luôn có lịch sẵn
            log.info("waitlist.offer_accepted", offer_id=offer_id, appointment_id=existing)
            detail = await AppointmentService(self._session, self._clock, self._settings).get(
                actor, existing
            )
            return AppointmentOut.model_validate(
                detail.model_dump(include=set(AppointmentOut.model_fields))
            )
        log.info("waitlist.offer_accepted", offer_id=offer_id, appointment_id=appointment.id)
        return appointment

    async def decline_offer(self, actor: Actor, offer_id: int) -> WaitlistEntryOut:
        """Bỏ qua lời mời (UC21 5a): lượt chờ vẫn còn cho các khung khác; khung được mời tiếp."""
        patient_id = policy.ensure_can_book(actor)
        now = self._clock.now()
        async with self._session.begin():
            offer, entry = await self._lock_own_offer(patient_id, offer_id)
            if offer.status is OfferStatus.OFFERED:
                offer.status = OfferStatus.DECLINED
                offer.decided_at = now
                log.info("waitlist.offer_declined", offer_id=offer_id)
            await self._session.flush()
            rows = await repo.entry_rows(self._session, entry_id=entry.id)
        return _entry_out(rows[0], None)

    async def _lock_own_offer(
        self, patient_id: int, offer_id: int
    ) -> tuple[SlotOffer, WaitlistEntry]:
        """Chỉ người được mời (403); đọc chủ lời mời không khóa trước, như docs mục 5.4."""
        owner = await repo.offer_owner(self._session, offer_id)
        if owner is None:
            raise offer_not_found()
        if owner != patient_id:
            raise forbidden()
        offer = await repo.lock_offer(self._session, offer_id)
        if offer is None:
            raise offer_not_found()
        entry = await repo.lock_entry(self._session, offer.waitlist_entry_id)
        if entry is None:
            raise offer_not_found()
        if entry.patient_id != patient_id:  # database không ép lời mời và lượt chờ cùng một người
            raise forbidden()
        return offer, entry


# ---------------------------------------------------------------------------- ghép, mời (worker)
@dataclass
class _Locked:
    """Kết quả tính trong một transaction đang khóa dòng bác sĩ. Không ai đặt hay giữ thêm khung của
    bác sĩ đó tới khi commit, nên chỉ lời mời chính worker vừa tạo làm đổi khung trống: xóa `slots`
    sau mỗi lần mời."""

    services: dict[int, ServiceInfo | None] = field(default_factory=dict)
    slots: dict[tuple[int, DayPart, date], list[Slot]] = field(default_factory=dict)


class Matcher:
    """Mời người chờ cho khung vừa trống (FR-WL-02). Mỗi bác sĩ một transaction ngắn, khóa dòng bác
    sĩ `FOR UPDATE` trước khi tính khung, ai đăng ký trước được mời trước."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], clock: Clock, settings: Settings
    ) -> None:
        self._sessions = sessions
        self._clock = clock
        self._settings = settings

    def _not_before(self, now: datetime) -> datetime:
        """Chỉ mời khung bắt đầu sau khi hết thời gian giữ: lời mời không giữ khung tới lúc khám,
        khung sát giờ để ai đặt thẳng cũng được."""
        return now + timedelta(minutes=self._settings.waitlist_hold_min)

    async def match_freed(self) -> int:
        """Job `match_waitlist` (30 giây): đóng lời mời mà người được mời đã tự đặt đúng khung, hết
        hạn lời mời quá 15 phút, gom khung vừa trống (hủy, dời lịch, lời mời vừa kết thúc trong 5
        phút gần nhất) rồi mời người chờ."""
        async with repo.job_lock(self._sessions, MATCH_JOB_KEY) as acquired:
            if not acquired:
                return 0
            now = self._clock.now()
            try:
                await self._close_taken_offers(now)
            except SQLAlchemyError:
                # Đối soát lỗi (dữ liệu bất thường) không được chặn hết hạn và mời tiếp của cả
                # phòng khám; lời mời gây lỗi tự hết hạn trong 15 phút.
                log.exception("waitlist.close_taken_failed")
            async with self._sessions() as session, session.begin():
                expired = await repo.expire_due_offers(session, now)
            since = now - FREED_LOOKBACK
            async with self._sessions() as session, session.begin():
                freed = await repo.freed_by_changes(session, since)
                freed += await repo.ended_offer_slots(session, since)
            if expired:
                log.info("waitlist.offers_expired", count=len(expired))
            return await self._offer_for(freed + expired)

    async def sweep(self) -> int:
        """Job `sweep_waitlist` (10 phút): kết thúc lượt chờ đã qua ngày cuối; dò khung cho mọi lượt
        chờ chưa có lời mời, để bắt cả khung trống ra do quản trị gỡ ngày nghỉ hay thêm ca."""
        async with repo.job_lock(self._sessions, SWEEP_JOB_KEY) as acquired:
            if not acquired:
                return 0
            now = self._clock.now()
            window = BookingWindow.starting(now, self._settings)
            async with self._sessions() as session, session.begin():
                closed = await repo.expire_past_entries(session, window.today, now)
                entries = await repo.entries_waiting(session)
            if closed:
                log.info("waitlist.entries_expired", count=closed)
            created = 0
            for entry in entries:
                created += await self._sweep_entry(entry, window)
            return created

    async def _close_taken_offers(self, now: datetime) -> int:
        """Người được mời đặt thẳng đúng khung đang giữ (qua trợ lý, hay `POST /appointments`, vì
        khung giữ cho họ vẫn hiện là trống với họ) thay vì bấm Đặt ngay: lời mời thành ACCEPTED,
        lượt chờ FULFILLED gắn lịch đó. Lượt chờ đang bị request khác khóa thì để lượt sau. Lượt
        chờ đã hủy (request hủy bỏ qua lời mời vì job này đang khóa nó) thì lời mời thành DECLINED
        như khi hủy: không có lời mời ACCEPTED nào mà lượt chờ không gắn lịch."""
        closed = 0
        async with self._sessions() as session, session.begin():
            for offer, appointment_id in await repo.offers_taken_by_holder(session):
                entry = await repo.lock_entry(session, offer.waitlist_entry_id, skip_locked=True)
                if entry is None:
                    continue
                if entry.status is WaitlistStatus.ACTIVE:
                    _close_as_accepted(offer, entry, appointment_id, now)
                else:
                    offer.status = OfferStatus.DECLINED
                    offer.decided_at = now
                closed += 1
        if closed:
            log.info("waitlist.offers_taken_directly", count=closed)
        return closed

    async def _offer_for(self, freed: list[repo.Freed]) -> int:
        window = BookingWindow.starting(self._clock.now(), self._settings)
        not_before = self._not_before(window.now)
        by_doctor: dict[int, set[tuple[datetime, datetime]]] = defaultdict(set)
        for item in freed:
            if item.end_at > not_before and item.start_at <= window.end:
                by_doctor[item.doctor_id].add((max(item.start_at, not_before), item.end_at))
        created = 0
        for doctor_id in sorted(by_doctor):
            intervals = await self._still_open(doctor_id, by_doctor[doctor_id], window.now)
            if not intervals:
                continue  # đã có người lấy hết (thường gặp: mỗi lượt đọc lại 5 phút gần nhất)
            async with self._sessions() as session, session.begin():
                if not await repo.lock_doctor(session, doctor_id):
                    continue
                locked = _Locked()
                for start_at, end_at in intervals:
                    day = to_local(start_at).date()
                    for entry in await repo.matching_entries(session, doctor_id, day):
                        offered = await self._try_offer(
                            session, entry, doctor_id, day, window, locked, (start_at, end_at)
                        )
                        created += int(offered)
        return created

    async def _still_open(
        self, doctor_id: int, intervals: set[tuple[datetime, datetime]], now: datetime
    ) -> list[tuple[datetime, datetime]]:
        """Bỏ những khoảng lịch hẹn, lời mời đang giữ đã phủ kín, khỏi khóa dòng bác sĩ vô ích. Chỉ
        là bước lọc nhanh: phần còn lại vẫn được tính lại sau khi khóa."""
        open_intervals: list[tuple[datetime, datetime]] = []
        async with self._sessions() as session, session.begin():
            for start_at, end_at in sorted(intervals):
                taken = await repo.taken_intervals(session, doctor_id, start_at, end_at, now)
                if not _fully_taken(start_at, end_at, taken):
                    open_intervals.append((start_at, end_at))
        return open_intervals

    async def _sweep_entry(self, entry: WaitlistEntry, window: BookingWindow) -> int:
        """Khung trống sớm nhất khớp lượt chờ; khóa đúng bác sĩ đó rồi kiểm lại trước khi mời."""
        first = max(entry.date_from, window.today)
        last = min(entry.date_to, window.last_day)
        if first > last:
            return 0
        async with self._sessions() as session, session.begin():
            state = await repo.patient_state(session, entry.patient_id)
            if state is None or not state.usable:
                return 0
            if (
                await repo.upcoming_booked(session, entry.patient_id, window.now)
                >= self._settings.max_active_appointments
            ):
                return 0  # BR-09: đủ 3 lịch đang chờ thì chưa mời
            service = await get_bookable_service(session, entry.service_id)
            if service is None:
                return 0
            candidates = await self._slots(session, entry, service, first, last, window, None)
        for slot in candidates[:SWEEP_ATTEMPTS]:
            async with self._sessions() as session, session.begin():
                if not await repo.lock_doctor(session, slot.doctor_id):
                    continue
                if await repo.entry_status(session, entry.id) is not WaitlistStatus.ACTIVE:
                    return 0
                day = to_local(slot.start).date()
                if await self._try_offer(
                    session, entry, slot.doctor_id, day, window, _Locked(), (slot.start, slot.end)
                ):
                    return 1
        return 0

    async def _slots(
        self,
        session: AsyncSession,
        entry: WaitlistEntry,
        service: ServiceInfo,
        first: date,
        last: date,
        window: BookingWindow,
        doctor_id: int | None,
    ) -> list[Slot]:
        """Khung trống của dịch vụ trong buổi đã chọn, bắt đầu sau thời gian giữ; khung đang giữ cho
        bất kỳ ai là bận."""
        snapshot = await load_snapshot(
            session,
            [service.id],
            first,
            last,
            now=window.now,
            doctor_id=doctor_id if doctor_id is not None else entry.doctor_id,
        )
        span = DAY_PARTS[entry.part_of_day]
        return compute_slots(
            snapshot.doctors.shifts,
            snapshot.busy(),
            timedelta(minutes=service.duration_min),
            _days(first, last),
            self._not_before(window.now),
            window.end,
            *(span or (None, None)),
        )

    async def _try_offer(
        self,
        session: AsyncSession,
        entry: WaitlistEntry,
        doctor_id: int,
        day: date,
        window: BookingWindow,
        locked: _Locked,
        around: tuple[datetime, datetime],
    ) -> bool:
        """Mời một lượt chờ một khung của bác sĩ `doctor_id` chồng khoảng `around`. Chạy trong
        transaction của người gọi, sau khi đã khóa dòng bác sĩ."""
        if entry.service_id not in locked.services:
            locked.services[entry.service_id] = await get_bookable_service(
                session, entry.service_id
            )
        service = locked.services[entry.service_id]
        if service is None:
            return False
        key = (service.id, entry.part_of_day, day)
        if key not in locked.slots:
            locked.slots[key] = await self._slots(
                session, entry, service, day, day, window, doctor_id
            )
        slots = [
            s
            for s in locked.slots[key]
            if s.doctor_id == doctor_id and s.start < around[1] and s.end > around[0]
        ]
        if not slots or await repo.lock_active_entry(session, entry.id) is None:
            return False  # không còn khung, hoặc lượt chờ vừa hủy hay đang được đặt: để lượt sau
        for slot in slots:
            if await repo.offered_before(session, entry.id, doctor_id, slot.start, slot.end):
                continue
            state = await repo.patient_state(session, entry.patient_id)
            if state is None or not state.usable:
                return False
            overlap, upcoming = await repo.patient_busy(
                session, entry.patient_id, slot.start, slot.end, window.now
            )
            if overlap or upcoming >= self._settings.max_active_appointments:
                return False  # BR-09: bệnh nhân không đặt được thêm lúc này
            if not await self._insert_offer(session, entry, slot, state.email, window.now):
                return False
            locked.slots.clear()
            return True
        return False

    async def _insert_offer(
        self,
        session: AsyncSession,
        entry: WaitlistEntry,
        slot: Slot,
        email: str,
        now: datetime,
    ) -> bool:
        offer = SlotOffer(
            waitlist_entry_id=entry.id,
            patient_id=entry.patient_id,
            doctor_id=slot.doctor_id,
            start_at=slot.start,
            end_at=slot.end,
            status=OfferStatus.OFFERED,
            expires_at=now + timedelta(minutes=self._settings.waitlist_hold_min),
            created_at=now,
        )
        try:
            async with session.begin_nested():
                await repo.add(session, offer)
        except IntegrityError as exc:  # hai worker chạy chồng: constraint giữ đúng BR-12
            if violated_constraint(exc) in OFFER_CONSTRAINTS:
                return False
            raise
        await outbox.enqueue(
            session,
            slot_offer_id=offer.id,
            type=NotificationType.WAITLIST_OFFER,
            recipient_email=email,
            scheduled_at=now,
        )
        emit(
            session,
            Event(
                EventType.OFFER_CREATED,
                doctor_id=slot.doctor_id,
                day=to_local(slot.start).date().isoformat(),
                patient_id=entry.patient_id,
                offer_id=offer.id,
            ),
        )
        log.info("waitlist.offer_created", offer_id=offer.id, entry_id=entry.id)
        return True
