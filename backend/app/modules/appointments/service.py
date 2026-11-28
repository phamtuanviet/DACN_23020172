"""Nghiệp vụ của module appointments: quy tắc, phân quyền theo bản ghi, ranh giới transaction.

Không biết về HTTP; nhận `Actor` thay vì request để web và Agent dùng chung. Transaction đặt, đổi,
hủy theo docs mục 5.4: READ COMMITTED, vài khóa dòng có chủ đích, exclusion constraint làm chốt
chặn cuối cùng chống trùng lịch (BR-01, BR-03, BR-04).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import links
from app.core.actor import Actor
from app.core.clock import Clock
from app.core.config import Settings
from app.core.db import transaction
from app.core.errors import AppError, field_error, forbidden, not_found, violated_constraint
from app.core.events import Event, EventType, emit
from app.core.timeutil import local_datetime, to_local
from app.db.enums import AppointmentStatus, Channel, HistoryAction, NotificationType, UserRole
from app.db.models.appointments import Appointment, AppointmentHistory, Review
from app.modules.appointments import policy
from app.modules.appointments import repository as repo
from app.modules.appointments.codes import new_appointment_code
from app.modules.appointments.risk import RiskInputs, RiskLevel, inputs_for, no_show_risk
from app.modules.appointments.schemas import (
    AdminAppointmentOut,
    AdminAppointmentPage,
    AppointmentDetail,
    AppointmentOut,
    AppointmentPage,
    AttendanceView,
    AttentionRequest,
    AttentionSource,
    BookRequest,
    CancelRequest,
    DoctorScheduleOut,
    HistoryEntry,
    HistoryState,
    NoShowRisk,
    NoteRequest,
    PastVisit,
    PatientBrief,
    PatientContact,
    RescheduleRequest,
    ReviewOut,
    ScheduleAppointment,
    Scope,
    ServiceRef,
    StatusChangeRequest,
    TimeBlock,
    TimeOffBlock,
)
from app.modules.catalog.schemas import DoctorRef
from app.modules.catalog.service import (
    ServiceInfo,
    active_doctor_ids,
    get_bookable_service,
    service_exists,
)
from app.modules.notifications import outbox
from app.modules.scheduling.repository import TimeOffRow
from app.modules.scheduling.service import (
    BookingWindow,
    Candidate,
    doctor_calendar,
    doctor_service_mismatch,
    ensure_slot_bookable,
    service_not_found,
    slot_taken,
)

log = structlog.get_logger(__name__)

CODE_ATTEMPTS = 3  # mã trùng (rất hiếm) thì sinh lại, tối đa 3 lần (docs mục 5.6)
CODE_UNIQUE = "uq_appointments_code"
DOCTOR_OVERLAP = "excl_doctor_overlap"
PATIENT_OVERLAP = "excl_patient_overlap"
MAX_PAGE_SIZE = 100  # docs mục 8.1
MAX_SCHEDULE_DAYS = 31  # lịch khám của bác sĩ: tối đa một tháng mỗi lần xem
PREVIOUS_VISITS = 5
DECLINE_REASON = "Hủy từ email nhắc lịch"  # "Không đến được" trong email nhắc (UC23)


# ---------------------------------------------------------------------------- lỗi
def booking_window_error(days: int) -> AppError:
    return AppError(
        "BOOKING_WINDOW",
        f"Chỉ đặt được lịch cho thời điểm sắp tới, trong vòng {days} ngày.",
        status=400,
    )


def patient_overlap() -> AppError:
    return AppError("PATIENT_OVERLAP", "Bạn đã có một lịch hẹn khác trùng giờ này.", status=409)


def max_active_appointments(limit: int) -> AppError:
    return AppError(
        "MAX_ACTIVE_APPOINTMENTS",
        f"Bạn đang có {limit} lịch hẹn chờ khám. Hãy hủy hoặc khám xong một lịch rồi đặt thêm.",
        status=409,
        details={"limit": limit},
    )


def appointment_not_found() -> AppError:
    return not_found("Không tìm thấy lịch hẹn.")


def link_invalid() -> AppError:
    """Liên kết trong email sai chữ ký, hết hạn, thuộc lịch đã đổi giờ (BR-13); không nói lý do
    cụ thể cho người cầm liên kết."""
    return AppError(
        "LINK_INVALID",
        "Liên kết không còn hiệu lực. Bạn đăng nhập để xem lịch hẹn hiện tại.",
        status=400,
    )


# ---------------------------------------------------------------------------- dùng chung
def history_value(appointment: Appointment) -> dict[str, Any]:
    """Giá trị lưu vào appointment_history: trạng thái và thời điểm, không có lý do khám."""
    return {
        "status": appointment.status.value,
        "doctor_id": appointment.doctor_id,
        "service_id": appointment.service_id,
        "start_at": to_local(appointment.start_at).isoformat(),
        "end_at": to_local(appointment.end_at).isoformat(),
    }


@dataclass(frozen=True, slots=True)
class AffectedAppointment:
    """Lịch bị ảnh hưởng khi quản trị thêm ngày nghỉ hoặc sửa ca (BR-10); chỉ quản trị xem."""

    id: int
    code: str
    start_at: datetime
    end_at: datetime
    service_name: str
    patient_name: str
    needs_attention: bool


def _affected(row: repo.AppointmentRow) -> AffectedAppointment:
    a = row.appointment
    return AffectedAppointment(
        a.id, a.code, a.start_at, a.end_at, row.service_name, row.patient_name, a.needs_attention
    )


async def booked_for_doctor(
    session: AsyncSession,
    actor: Actor,
    doctor_id: int,
    *,
    start: datetime,
    end: datetime | None = None,
) -> list[AffectedAppointment]:
    """Lịch BOOKED của bác sĩ chồng khoảng [start, end); module schedule dùng (docs mục 5.7)."""
    policy.ensure_can_manage_schedule(actor)
    rows = await repo.booked_for_doctor(session, doctor_id, start=start, end=end)
    return [_affected(row) for row in rows]


async def flag_for_attention(
    session: AsyncSession,
    actor: Actor,
    doctor_id: int,
    appointments: Sequence[AffectedAppointment],
    *,
    source: dict[str, Any],
    now: datetime,
) -> list[int]:
    """Gắn cờ "cần xử lý" và ghi history FLAG (BR-10). Không bao giờ tự hủy lịch.

    Chạy trong transaction của người gọi. Danh sách được liệt kê trước khi khóa, nên dưới khóa
    kiểm lại và bỏ qua lịch không còn BOOKED, đã có cờ, hoặc vừa được dời sang bác sĩ, giờ khác.
    """
    policy.ensure_can_manage_schedule(actor)
    listed = {a.id: (a.start_at, a.end_at) for a in appointments}
    flagged: list[int] = []
    for appointment in await repo.lock_appointments(session, list(listed)):
        moved = appointment.doctor_id != doctor_id or (
            (appointment.start_at, appointment.end_at) != listed[appointment.id]
        )
        if appointment.status is not AppointmentStatus.BOOKED or appointment.needs_attention:
            continue
        if moved:  # bệnh nhân vừa đổi lịch trong lúc quản trị sửa lịch làm việc
            continue
        appointment.needs_attention = True
        session.add(
            AppointmentHistory(
                appointment_id=appointment.id,
                actor_id=actor.user_id,
                channel=actor.channel,
                action=HistoryAction.FLAG,
                old_value={"needs_attention": False},
                new_value={"needs_attention": True, **source},
                created_at=now,
            )
        )
        flagged.append(appointment.id)
    return flagged


async def reviewable_appointment(
    session: AsyncSession, actor: Actor, appointment_id: int
) -> Appointment:
    """Lịch hẹn `actor` được đánh giá; module reports dùng (FR-RPT-02). Chạy trong transaction
    của người gọi. Lỗi: NOT_FOUND, FORBIDDEN khi không phải chủ lịch, INVALID_TRANSITION khi lịch
    chưa Đã khám. Đã khám là trạng thái cuối nên không cần khóa dòng."""
    appointment = await repo.get_appointment(session, appointment_id)
    if appointment is None:
        raise appointment_not_found()
    policy.ensure_can_review(appointment, actor)
    return appointment


async def no_show_risks(
    session: AsyncSession,
    actor: Actor,
    appointments: Sequence[Appointment],
    now: datetime,
    settings: Settings,
) -> dict[int, NoShowRisk]:
    """Nhãn nguy cơ vắng mặt của các lịch Đã đặt sắp tới (FR-ATT-03, BR-14), theo id lịch. Chạy
    trong transaction của người gọi; chỉ danh sách của quản trị và dashboard dùng. Tự kiểm vai trò
    vì nhãn chỉ quản trị được thấy, kể cả khi sau này module khác gọi tới."""
    policy.ensure_admin(actor)
    upcoming = [
        a for a in appointments if a.status is AppointmentStatus.BOOKED and a.start_at > now
    ]
    history = await repo.attendance_history(session, sorted({a.patient_id for a in upcoming}), now)
    result: dict[int, NoShowRisk] = {}
    for appointment in upcoming:
        no_show, attended = history.get(appointment.patient_id, (0, 0))
        risk = no_show_risk(
            inputs_for(
                prior_no_show=no_show,
                prior_attended=attended,
                created_at=appointment.created_at,
                start_at=appointment.start_at,
                confirmed=appointment.attendance_confirmed_at is not None,
            ),
            settings.no_show_weights,
            settings.no_show_thresholds,
        )
        result[appointment.id] = NoShowRisk(
            level=risk.level, probability=risk.probability, reasons=risk.reasons
        )
    return result


async def no_show_training_samples(session: AsyncSession) -> list[tuple[RiskInputs, bool]]:
    """Mẫu để ước trọng số nguy cơ vắng mặt (`cli fit-no-show`, docs mục 5.10): mỗi lịch đã biết
    kết quả, với số lần vắng, đã đến của bệnh nhân TRƯỚC lịch đó (như lúc quản trị nhìn thấy)."""
    samples: list[tuple[RiskInputs, bool]] = []
    prior: dict[int, tuple[int, int]] = {}
    async with session.begin():
        rows = await repo.outcomes(session)
    for patient_id, start_at, created_at, confirmed, no_show in rows:
        no_shows, attended = prior.get(patient_id, (0, 0))
        inputs = inputs_for(
            prior_no_show=no_shows,
            prior_attended=attended,
            created_at=created_at,
            start_at=start_at,
            confirmed=confirmed,
        )
        samples.append((inputs, no_show))
        prior[patient_id] = (no_shows + int(no_show), attended + int(not no_show))
    return samples


def changed_events(appointment: Appointment, *, queue: bool = False) -> list[Event]:
    """Tín hiệu làm mới cho lịch bác sĩ, danh sách quản trị, trang của bệnh nhân (docs mục 8.5);
    `queue`: hàng đợi tại phòng khám của bác sĩ trong ngày cũng đổi."""
    day = to_local(appointment.start_at).date().isoformat()
    events = [
        Event(
            EventType.APPOINTMENT_CHANGED,
            doctor_id=appointment.doctor_id,
            day=day,
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
        )
    ]
    if queue:
        events.append(Event(EventType.QUEUE_CHANGED, doctor_id=appointment.doctor_id, day=day))
    return events


def review_out(review: Review) -> ReviewOut:
    return ReviewOut(
        rating=review.rating, comment=review.comment, created_at=to_local(review.created_at)
    )


@dataclass(frozen=True, slots=True)
class Preview:
    """Kết quả kiểm tra trước một thao tác ghi, chưa ghi gì: Agent dựng thẻ đề xuất từ đây."""

    service_id: int
    service_name: str
    doctor_id: int
    doctor_name: str
    start_at: datetime
    end_at: datetime
    appointment_id: int | None = None  # đổi, hủy: lịch đang có
    code: str | None = None
    old_start_at: datetime | None = None  # đổi lịch: giờ cũ
    old_end_at: datetime | None = None
    old_doctor_name: str | None = None


def _local_or_none(moment: datetime | None) -> datetime | None:
    return to_local(moment) if moment is not None else None


def _age(birthday: date | None, today: date) -> int | None:
    if birthday is None:
        return None
    return today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))


def _time_off_block(item: TimeOffRow) -> TimeOffBlock:
    return TimeOffBlock(
        start_at=to_local(item.start_at), end_at=to_local(item.end_at), reason=item.reason
    )


def _attention_source(value: str | None) -> AttentionSource | None:
    try:
        return AttentionSource(value) if value else None
    except ValueError:
        return None


def _check_page(page: int, page_size: int) -> None:
    if page < 1:
        raise field_error("page", "Trang bắt đầu từ 1.", location="query")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise field_error("page_size", "Mỗi trang 1–100 lịch.", location="query")


def _history_state(value: dict[str, Any] | None, doctors: dict[int, str]) -> HistoryState | None:
    if value is None:
        return None
    doctor_id = value.get("doctor_id")
    return HistoryState(
        status=value.get("status"),
        doctor=DoctorRef(id=doctor_id, name=doctors.get(doctor_id, "")) if doctor_id else None,
        start_at=value.get("start_at"),
        end_at=value.get("end_at"),
        needs_attention=value.get("needs_attention"),
        attendance_confirmed=value.get("attendance_confirmed"),
    )


# ---------------------------------------------------------------------------- service
class AppointmentService:
    def __init__(self, session: AsyncSession, clock: Clock, settings: Settings) -> None:
        self._session = session
        self._clock = clock
        self._settings = settings

    # ------------------------------------------------------------ đặt lịch
    async def book(self, actor: Actor, data: BookRequest) -> AppointmentOut:
        """Đặt lịch (UC05 bước 8, FR-APT-01); cũng là đường thực thi đề xuất BOOK của Agent.

        `doctor_id` rỗng: chọn bác sĩ còn trống ít lịch nhất trong ngày; bác sĩ đó vừa bị người
        khác đặt mất thì thử bác sĩ kế tiếp trước khi báo SLOT_TAKEN (docs mục 5.1).
        """
        patient_id = policy.ensure_can_book(actor)
        window = BookingWindow.starting(self._clock.now(), self._settings)
        if not window.contains(data.start_at):
            raise booking_window_error(self._settings.booking_window_days)
        async with transaction(self._session):
            patient = await repo.lock_patient(self._session, patient_id)
            if patient is None or not patient.is_active or patient.anonymized_at is not None:
                raise forbidden()
            service = await self._bookable_service(data.service_id)
            doctor_ids = (
                [data.doctor_id]
                if data.doctor_id is not None
                else await active_doctor_ids(self._session, service.id)
            )
            await repo.lock_doctors_shared(self._session, doctor_ids)
            candidates = await ensure_slot_bookable(
                self._session,
                service,
                data.start_at,
                window,
                doctor_id=data.doctor_id,
                holder_id=patient_id,
            )
            limit = self._settings.max_active_appointments
            if await repo.count_upcoming_booked(self._session, patient_id, window.now) >= limit:
                raise max_active_appointments(limit)
            inserted = await self._insert(actor, patient_id, service, data, candidates, window)
            if inserted is None:
                raise await slot_taken(
                    self._session,
                    service,
                    data.start_at,
                    window,
                    doctor_id=data.doctor_id,
                    holder_id=patient_id,
                )
            appointment, doctor = inserted
            self._record(appointment, actor, HistoryAction.CREATE, None, window.now)
            await outbox.enqueue(
                self._session,
                appointment_id=appointment.id,
                type=NotificationType.BOOKED,
                recipient_email=patient.email,
                scheduled_at=window.now,
            )
            emit(self._session, *changed_events(appointment))
        log.info(
            "appointment.booked",
            appointment_id=appointment.id,
            doctor_id=appointment.doctor_id,
            channel=actor.channel.value,
        )
        return self._out(appointment, service.name, doctor.name, actor, window.now)

    # ------------------------------------------------------------ xem
    async def list_mine(
        self,
        actor: Actor,
        *,
        scope: Scope,
        status: AppointmentStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> AppointmentPage:
        """Lịch sắp tới và lịch sử của chính bệnh nhân, lọc theo trạng thái (UC08, FR-APT-04)."""
        patient_id = policy.ensure_can_list_own(actor)
        _check_page(page, page_size)
        now = self._clock.now()
        async with self._session.begin():
            rows, total = await repo.list_for_patient(
                self._session,
                patient_id,
                scope=scope,
                status=status,
                now=now,
                offset=(page - 1) * page_size,
                limit=page_size,
            )
        items = [
            self._out(row.appointment, row.service_name, row.doctor_name, actor, now)
            for row in rows
        ]
        return AppointmentPage(items=items, total=total, page=page, page_size=page_size)

    async def get(self, actor: Actor, appointment_id: int) -> AppointmentDetail:
        """Chi tiết, ghi chú bác sĩ, lịch sử thay đổi (FR-APT-05, FR-DOC-03).

        Chủ lịch, bác sĩ của lịch, quản trị (AC-05). Cờ "cần xử lý" là việc nội bộ của quản trị
        nên dòng FLAG chỉ quản trị thấy.
        """
        now = self._clock.now()
        async with self._session.begin():
            row = await repo.detail(self._session, appointment_id)
            if row is None:
                raise appointment_not_found()
            policy.ensure_can_view(row.appointment, actor)
            entries = await repo.history_of(self._session, appointment_id)
            if actor.role is not UserRole.ADMIN:
                entries = [e for e in entries if e.action is not HistoryAction.FLAG]
            doctor_ids = {
                value["doctor_id"]
                for e in entries
                for value in (e.old_value, e.new_value)
                if value and value.get("doctor_id")
            }
            doctors = await repo.doctor_names(self._session, sorted(doctor_ids))
            roles = await repo.roles_of(
                self._session, sorted({e.actor_id for e in entries if e.actor_id is not None})
            )
            visits: list[tuple[Appointment, str]] = []
            if actor.role is UserRole.DOCTOR:  # ensure_can_view: chính là bác sĩ của lịch
                visits = await repo.previous_visits(
                    self._session,
                    patient_id=row.appointment.patient_id,
                    doctor_id=row.appointment.doctor_id,
                    before=row.appointment.start_at,
                    limit=PREVIOUS_VISITS,
                )
            review: Review | None = None
            # bác sĩ chỉ thấy điểm trung bình trên hồ sơ, không đọc đánh giá của từng bệnh nhân
            completed = row.appointment.status is AppointmentStatus.COMPLETED
            if completed and actor.role is not UserRole.DOCTOR:
                review = await repo.review_of(self._session, appointment_id)
        appointment = row.appointment
        base = self._out(appointment, row.service_name, row.doctor_name, actor, now)
        return AppointmentDetail(
            **base.model_dump(),
            reason=appointment.reason,
            # bác sĩ chỉ thấy họ tên, tuổi, dịch vụ, giờ, lý do khám (docs mục 4.6)
            cancel_reason=None if actor.role is UserRole.DOCTOR else appointment.cancel_reason,
            doctor_note=appointment.doctor_note,
            needs_attention=appointment.needs_attention,
            patient=PatientBrief(
                id=appointment.patient_id,
                name=row.patient_name,
                age=_age(row.patient_birthday, to_local(now).date()),
            ),
            created_at=to_local(appointment.created_at),
            history=[
                HistoryEntry(
                    action=e.action,
                    channel=e.channel,
                    actor_role=roles.get(e.actor_id) if e.actor_id is not None else None,
                    by_me=e.actor_id is not None and e.actor_id == actor.user_id,
                    created_at=to_local(e.created_at),
                    old=_history_state(e.old_value, doctors),
                    new=_history_state(e.new_value, doctors),
                )
                for e in entries
            ],
            previous_visits=[
                PastVisit(
                    id=visit.id,
                    start_at=to_local(visit.start_at),
                    service=ServiceRef(id=visit.service_id, name=service_name),
                    status=visit.status,
                    doctor_note=visit.doctor_note,
                )
                for visit, service_name in visits
            ],
            review=review_out(review) if review else None,
            can_review=policy.can_review(appointment, actor, reviewed=review is not None),
        )

    # ------------------------------------------------------------ bác sĩ (UC12, UC18)
    async def doctor_schedule(
        self, actor: Actor, date_from: date, date_to: date
    ) -> DoctorScheduleOut:
        """Lịch khám của chính bác sĩ theo ngày hoặc tuần (FR-DOC-01, AC-09): họ tên, tuổi, dịch
        vụ, giờ, lý do khám; không có email, số điện thoại (docs mục 4.6)."""
        doctor_id = policy.ensure_is_doctor(actor)
        if date_to < date_from:
            raise field_error(
                "date_to", "Ngày kết thúc không được trước ngày bắt đầu.", location="query"
            )
        if (date_to - date_from).days >= MAX_SCHEDULE_DAYS:
            raise field_error(
                "date_to", f"Xem tối đa {MAX_SCHEDULE_DAYS} ngày mỗi lần.", location="query"
            )
        now = self._clock.now()
        today = to_local(now).date()
        start = local_datetime(date_from, time(0))
        end = local_datetime(date_to + timedelta(days=1), time(0))
        async with self._session.begin():
            rows = await repo.list_for_doctor(self._session, doctor_id, start, end)
            calendar = await doctor_calendar(
                self._session, actor, doctor_id, date_from, date_to, now
            )
        return DoctorScheduleOut(
            date_from=date_from,
            date_to=date_to,
            appointments=[
                ScheduleAppointment(
                    id=row.appointment.id,
                    code=row.appointment.code,
                    status=row.appointment.status,
                    channel=row.appointment.channel,
                    service=ServiceRef(id=row.appointment.service_id, name=row.service_name),
                    start_at=to_local(row.appointment.start_at),
                    end_at=to_local(row.appointment.end_at),
                    patient=PatientBrief(
                        id=row.appointment.patient_id,
                        name=row.patient_name,
                        age=_age(row.patient_birthday, today),
                    ),
                    reason=row.appointment.reason,
                    has_note=row.appointment.doctor_note is not None,
                    attendance_confirmed_at=_local_or_none(row.appointment.attendance_confirmed_at),
                )
                for row in rows
            ],
            work=[
                TimeBlock(start_at=to_local(item.start), end_at=to_local(item.end))
                for item in calendar.work
            ],
            time_offs=[_time_off_block(item) for item in calendar.time_offs],
            upcoming_time_offs=[_time_off_block(item) for item in calendar.upcoming_time_offs],
        )

    async def save_note(
        self, actor: Actor, appointment_id: int, data: NoteRequest
    ) -> AppointmentDetail:
        """Ghi chú sau khám, tối đa 1.000 ký tự (UC18, FR-DOC-03); bệnh nhân xem được.

        Ghi chú là dữ liệu sức khỏe: không vào log; lịch sử chỉ ghi "đã cập nhật ghi chú".
        """
        now = self._clock.now()
        changed = False
        async with self._session.begin():
            current = await repo.get_appointment(self._session, appointment_id)
            if current is None:
                raise appointment_not_found()
            policy.ensure_can_write_note(current, actor)
            appointment = await repo.lock_appointment(self._session, appointment_id)
            if appointment is None:
                raise appointment_not_found()
            policy.ensure_can_write_note(appointment, actor)
            if appointment.doctor_note != data.note:
                old = history_value(appointment)
                appointment.doctor_note = data.note
                await self._session.flush()
                self._record(appointment, actor, HistoryAction.NOTE_UPDATE, old, now)
                changed = True
        if changed:
            log.info("appointment.note_saved", appointment_id=appointment_id)
        return await self.get(actor, appointment_id)

    # ------------------------------------------------------------ quản trị (UC16)
    async def list_for_admin(
        self,
        actor: Actor,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        doctor_id: int | None = None,
        status: AppointmentStatus | None = None,
        channel: Channel | None = None,
        needs_attention: bool | None = None,
        q: str | None = None,
        confirmed: bool | None = None,
        risk: RiskLevel | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> AdminAppointmentPage:
        """Mọi lịch hẹn, lọc theo ngày, bác sĩ, trạng thái, kênh, cờ cần xử lý (FR-ADM-03, 04);
        tìm theo mã lịch, họ tên hoặc số điện thoại bệnh nhân.

        P3 (FR-ATT-03, 04): lọc theo đã xác nhận tham dự và theo nhãn nguy cơ vắng mặt; lịch Đã đặt
        sắp tới kèm nhãn và lý do. Nhãn tính khi đọc, nên lọc theo nhãn đọc hết lịch Đã đặt sắp tới
        khớp bộ lọc (không quá cửa sổ đặt trước 30 ngày, BR-07) rồi mới phân trang."""
        policy.ensure_admin(actor)
        _check_page(page, page_size)
        if date_from is not None and date_to is not None and date_to < date_from:
            raise field_error(
                "date_to", "Ngày kết thúc không được trước ngày bắt đầu.", location="query"
            )
        now = self._clock.now()
        query = repo.AdminFilter(
            start=local_datetime(date_from, time(0)) if date_from else None,
            end=local_datetime(date_to + timedelta(days=1), time(0)) if date_to else None,
            doctor_id=doctor_id,
            status=status,
            channel=channel,
            needs_attention=needs_attention,
            q=q.strip() if q and q.strip() else None,
            confirmed=confirmed,
            booked_after=now if risk is not None else None,
        )
        offset = (page - 1) * page_size
        async with self._session.begin():
            if risk is None:
                rows, total = await repo.list_for_admin(
                    self._session, query, offset=offset, limit=page_size
                )
                risks = await no_show_risks(
                    self._session, actor, [r.appointment for r in rows], now, self._settings
                )
            else:
                rows, _ = await repo.list_for_admin(self._session, query, offset=0, limit=None)
                risks = await no_show_risks(
                    self._session, actor, [r.appointment for r in rows], now, self._settings
                )
                rows = [r for r in rows if risks[r.appointment.id].level is risk]
                total = len(rows)
                rows = rows[offset : offset + page_size]
        return AdminAppointmentPage(
            items=[self._admin_out(row, actor, now, risks.get(row.appointment.id)) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def set_attention(
        self, actor: Actor, appointment_id: int, data: AttentionRequest
    ) -> AdminAppointmentOut:
        """Gỡ cờ "cần xử lý" sau khi đã liên hệ bệnh nhân, hoặc tự gắn cờ (FR-ADM-04). Mỗi lần
        đổi ghi một dòng history FLAG, chỉ quản trị thấy (docs mục 5.7)."""
        policy.ensure_admin(actor)
        now = self._clock.now()
        async with self._session.begin():
            appointment = await repo.lock_appointment(self._session, appointment_id)
            if appointment is None:
                raise appointment_not_found()
            wanted = data.needs_attention
            if wanted and appointment.status is not AppointmentStatus.BOOKED:
                raise policy.invalid_transition(
                    "Chỉ gắn cờ cần xử lý cho lịch hẹn Đã đặt.", appointment.status
                )
            if appointment.needs_attention != wanted:
                appointment.needs_attention = wanted
                await self._session.flush()
                self._session.add(
                    AppointmentHistory(
                        appointment_id=appointment.id,
                        actor_id=actor.user_id,
                        channel=actor.channel,
                        action=HistoryAction.FLAG,
                        old_value={"needs_attention": not wanted},
                        new_value={"needs_attention": wanted}
                        | ({"source": AttentionSource.MANUAL.value} if wanted else {}),
                        created_at=now,
                    )
                )
            rows, _ = await repo.list_for_admin(
                self._session,
                repo.AdminFilter(appointment_id=appointment_id),
                offset=0,
                limit=1,
            )
            risks = await no_show_risks(
                self._session, actor, [rows[0].appointment], now, self._settings
            )
        log.info("appointment.attention_set", appointment_id=appointment_id, value=wanted)
        return self._admin_out(rows[0], actor, now, risks.get(appointment_id))

    # ------------------------------------------------------------ đổi, hủy
    async def reschedule(
        self, actor: Actor, appointment_id: int, data: RescheduleRequest
    ) -> AppointmentOut:
        """Đổi lịch bằng một câu UPDATE trên chính dòng đó: giữ mã, giữ dịch vụ (UC06, BR-04).

        Khóa bác sĩ của khung mới `FOR SHARE` trước rồi mới khóa lịch hẹn `FOR UPDATE`, cùng thứ
        tự với quản trị thêm ngày nghỉ (khóa bác sĩ rồi gắn cờ lịch) để không deadlock. Khung mới
        bị chiếm thì cả transaction rollback, lịch cũ còn nguyên (AC-04).
        """
        window = BookingWindow.starting(self._clock.now(), self._settings)
        doctor_id = data.doctor_id
        async with transaction(self._session):
            await self._find_for_change(actor, appointment_id, window.now)
            await repo.lock_doctors_shared(self._session, [doctor_id])
            appointment = await self._lock_for_change(actor, appointment_id, window.now)
            if not window.contains(data.start_at):
                raise booking_window_error(self._settings.booking_window_days)
            if appointment.doctor_id == doctor_id and appointment.start_at == data.start_at:
                raise field_error("start_at", "Hãy chọn khung giờ khác với lịch hiện tại.")
            service = await self._bookable_service(appointment.service_id)
            candidates = await ensure_slot_bookable(
                self._session,
                service,
                data.start_at,
                window,
                doctor_id=doctor_id,
                exclude_appointment_id=appointment.id,
                holder_id=appointment.patient_id,
            )
            old = history_value(appointment)
            before = changed_events(appointment)
            await self._move(appointment, doctor_id, data.start_at, service, window)
            self._record(appointment, actor, HistoryAction.RESCHEDULE, old, window.now)
            await outbox.enqueue(
                self._session,
                appointment_id=appointment.id,
                type=NotificationType.RESCHEDULED,
                recipient_email=await repo.user_email(self._session, appointment.patient_id),
                scheduled_at=window.now,
            )
            emit(self._session, *before, *changed_events(appointment))
        log.info(
            "appointment.rescheduled",
            appointment_id=appointment.id,
            doctor_id=doctor_id,
            channel=actor.channel.value,
        )
        return self._out(appointment, service.name, candidates[0].name, actor, window.now)

    async def cancel(
        self, actor: Actor, appointment_id: int, data: CancelRequest
    ) -> AppointmentOut:
        """Hủy lịch (UC07, FR-APT-03): khung giờ được trả lại ngay vì constraint chỉ áp cho lịch
        BOOKED/ARRIVED. Lý do hủy là dữ liệu cá nhân: không ghi vào log, history."""
        now = self._clock.now()
        async with transaction(self._session):
            await self._find_for_change(actor, appointment_id, now)
            appointment = await self._lock_for_change(actor, appointment_id, now)
            old = history_value(appointment)
            appointment.status = AppointmentStatus.CANCELLED
            appointment.cancel_reason = data.reason
            appointment.needs_attention = False
            await self._session.flush()
            self._record(appointment, actor, HistoryAction.CANCEL, old, now)
            await outbox.enqueue(
                self._session,
                appointment_id=appointment.id,
                type=NotificationType.CANCELLED,
                recipient_email=await repo.user_email(self._session, appointment.patient_id),
                scheduled_at=now,
            )
            service_name, doctor_name = await repo.labels(self._session, appointment)
            emit(self._session, *changed_events(appointment))
        log.info(
            "appointment.cancelled", appointment_id=appointment.id, channel=actor.channel.value
        )
        return self._out(appointment, service_name, doctor_name, actor, now)

    async def change_status(
        self, actor: Actor, appointment_id: int, data: StatusChangeRequest
    ) -> AppointmentOut:
        """Đã đến, Đã khám, Vắng mặt theo sơ đồ trạng thái (FR-APT-06, FR-DOC-02)."""
        now = self._clock.now()
        target = AppointmentStatus(data.status)
        async with self._session.begin():
            current = await repo.get_appointment(self._session, appointment_id)
            if current is None:
                raise appointment_not_found()
            policy.ensure_can_set_status_owner(current, actor)
            appointment = await repo.lock_appointment(self._session, appointment_id)
            if appointment is None:
                raise appointment_not_found()
            policy.ensure_can_set_status_owner(appointment, actor)
            policy.ensure_valid_status_change(appointment, actor, target, now)
            old = history_value(appointment)
            appointment.status = target
            appointment.needs_attention = False  # lịch rời BOOKED thì không còn cần xử lý
            await self._session.flush()
            self._record(appointment, actor, HistoryAction.STATUS_CHANGE, old, now)
            service_name, doctor_name = await repo.labels(self._session, appointment)
            emit(self._session, *changed_events(appointment, queue=True))
        log.info(
            "appointment.status_changed",
            appointment_id=appointment.id,
            status=target.value,
            channel=actor.channel.value,
        )
        return self._out(appointment, service_name, doctor_name, actor, now)

    # ------------------------------------------------------------ xác nhận tham dự (P3, UC23)
    async def confirm_attendance(self, actor: Actor, appointment_id: int) -> AppointmentOut:
        """Bệnh nhân xác nhận sẽ đến (FR-ATT-02): ghi thời điểm đúng một lần, kèm history
        CONFIRM_ATTENDANCE; gọi lại thì trả kết quả cũ, không ghi thêm (AC-25)."""
        now = self._clock.now()
        confirmed = False
        async with transaction(self._session):
            current = await repo.get_appointment(self._session, appointment_id)
            if current is None:
                raise appointment_not_found()
            policy.ensure_can_confirm_attendance(current, actor, now)
            appointment = await repo.lock_appointment(self._session, appointment_id)
            if appointment is None:
                raise appointment_not_found()
            policy.ensure_can_confirm_attendance(appointment, actor, now)
            if appointment.attendance_confirmed_at is None:
                appointment.attendance_confirmed_at = now
                await self._session.flush()
                self._session.add(
                    AppointmentHistory(
                        appointment_id=appointment.id,
                        actor_id=actor.user_id,
                        channel=actor.channel,
                        action=HistoryAction.CONFIRM_ATTENDANCE,
                        old_value={"attendance_confirmed": False},
                        new_value={"attendance_confirmed": True},
                        created_at=now,
                    )
                )
                emit(self._session, *changed_events(appointment))
                confirmed = True
            service_name, doctor_name = await repo.labels(self._session, appointment)
        if confirmed:
            log.info("appointment.attendance_confirmed", appointment_id=appointment_id)
        return self._out(appointment, service_name, doctor_name, actor, now)

    async def attendance_view(self, token: str) -> AttendanceView:
        """Trang mở từ email nhắc (UC23 bước 2): chỉ đọc, không ghi gì (BR-13)."""
        appointment, _ = await self._attendance_target(token)
        return await self._attendance_view(appointment.id)

    async def attendance_confirm(self, token: str) -> AttendanceView:
        """Nút "Tôi sẽ đến" trên trang mở từ email: như bệnh nhân tự xác nhận khi đăng nhập."""
        appointment, owner = await self._attendance_target(token)
        await self.confirm_attendance(owner, appointment.id)
        # Lịch sử ghi như bệnh nhân tự làm (kênh WEB); log giữ dấu thao tác đến từ liên kết email
        log.info(
            "appointment.attendance_link_used", appointment_id=appointment.id, action="confirm"
        )
        return await self._attendance_view(appointment.id)

    async def attendance_decline(self, token: str) -> AttendanceView:
        """Nút "Không đến được": hủy như UC07 với Actor của chủ lịch, nên vẫn đúng mốc 2 giờ
        (CHANGE_DEADLINE_PASSED), vẫn có email xác nhận hủy, khung được mời cho người chờ."""
        appointment, owner = await self._attendance_target(token)
        await self.cancel(owner, appointment.id, CancelRequest(reason=DECLINE_REASON))
        log.info(
            "appointment.attendance_link_used", appointment_id=appointment.id, action="decline"
        )
        return await self._attendance_view(appointment.id)

    async def _attendance_target(self, token: str) -> tuple[Appointment, Actor]:
        """Lớp 1 của liên kết trong email: chữ ký, hạn (giờ khám), giờ khám chưa đổi; tài khoản
        còn hoạt động. Trả lịch và Actor của chủ lịch để service kiểm lớp 2 như thường (docs
        mục 4.6). Mọi trường hợp sai đều là LINK_INVALID, không nói lý do."""
        claim = links.read_attendance_token(links.signing_key(self._settings), token)
        if claim is None:
            raise link_invalid()
        now = self._clock.now()
        async with self._session.begin():
            appointment = await repo.get_appointment(self._session, claim.appointment_id)
            if appointment is None:
                raise link_invalid()
            patient = await repo.get_patient(self._session, appointment.patient_id)
        same_time = int(appointment.start_at.timestamp()) == int(claim.start_at.timestamp())
        if not same_time or now >= claim.start_at:
            raise link_invalid()
        if patient is None or not patient.is_active or patient.anonymized_at is not None:
            raise link_invalid()
        owner = Actor(user_id=appointment.patient_id, role=UserRole.PATIENT, channel=Channel.WEB)
        return appointment, owner

    async def _attendance_view(self, appointment_id: int) -> AttendanceView:
        now = self._clock.now()
        async with self._session.begin():
            appointment = await repo.get_appointment(self._session, appointment_id)
            if appointment is None:
                raise link_invalid()
            await self._session.refresh(appointment)
            service_name, doctor_name = await repo.labels(self._session, appointment)
        deadline = timedelta(hours=self._settings.change_deadline_hours)
        booked = appointment.status is AppointmentStatus.BOOKED
        day = to_local(appointment.start_at).date()
        return AttendanceView(
            code=appointment.code,
            status=appointment.status,
            service=ServiceRef(id=appointment.service_id, name=service_name),
            doctor=DoctorRef(id=appointment.doctor_id, name=doctor_name),
            start_at=to_local(appointment.start_at),
            end_at=to_local(appointment.end_at),
            attendance_confirmed_at=_local_or_none(appointment.attendance_confirmed_at),
            can_cancel=booked and appointment.start_at - now >= deadline,
            change_until=to_local(appointment.start_at - deadline) if booked else None,
            checkin_code=(
                links.checkin_code(links.signing_key(self._settings), appointment.id, day)
                if booked
                else None
            ),
            clinic_phone=self._settings.clinic_phone or None,
        )

    # ------------------------------------------------------------ kiểm tra trước (Agent)
    async def preview_book(self, actor: Actor, data: BookRequest) -> Preview:
        """Kiểm tra như `book` mà không khóa, không ghi: đề xuất BOOK của Agent (docs mục 6.3).

        Chỉ để không hiện thẻ chắc chắn thất bại; lúc bệnh nhân xác nhận, `book` kiểm lại từ đầu.
        """
        patient_id = policy.ensure_can_book(actor)
        if data.doctor_id is None:
            raise field_error("doctor_id", "Đề xuất phải chọn rõ một bác sĩ.")
        window = BookingWindow.starting(self._clock.now(), self._settings)
        if not window.contains(data.start_at):
            raise booking_window_error(self._settings.booking_window_days)
        async with self._session.begin():
            patient = await repo.get_patient(self._session, patient_id)
            if patient is None or not patient.is_active or patient.anonymized_at is not None:
                raise forbidden()
            service = await self._bookable_service(data.service_id)
            candidates = await ensure_slot_bookable(
                self._session,
                service,
                data.start_at,
                window,
                doctor_id=data.doctor_id,
                holder_id=patient_id,
            )
            limit = self._settings.max_active_appointments
            if await repo.count_upcoming_booked(self._session, patient_id, window.now) >= limit:
                raise max_active_appointments(limit)
            end_at = data.start_at + timedelta(minutes=service.duration_min)
            if await repo.patient_has_overlap(self._session, patient_id, data.start_at, end_at):
                raise patient_overlap()
        doctor = candidates[0]
        return Preview(
            service.id, service.name, doctor.doctor_id, doctor.name, data.start_at, end_at
        )

    async def preview_reschedule(
        self, actor: Actor, appointment_id: int, data: RescheduleRequest
    ) -> Preview:
        """Kiểm tra như `reschedule` (quyền, BR-07, BR-08, khung còn trống) mà không ghi."""
        window = BookingWindow.starting(self._clock.now(), self._settings)
        async with self._session.begin():
            appointment = await self._find_for_change(actor, appointment_id, window.now)
            if not window.contains(data.start_at):
                raise booking_window_error(self._settings.booking_window_days)
            if appointment.doctor_id == data.doctor_id and appointment.start_at == data.start_at:
                raise field_error("start_at", "Hãy chọn khung giờ khác với lịch hiện tại.")
            service = await self._bookable_service(appointment.service_id)
            candidates = await ensure_slot_bookable(
                self._session,
                service,
                data.start_at,
                window,
                doctor_id=data.doctor_id,
                exclude_appointment_id=appointment.id,
                holder_id=appointment.patient_id,
            )
            end_at = data.start_at + timedelta(minutes=service.duration_min)
            overlap = await repo.patient_has_overlap(
                self._session,
                appointment.patient_id,
                data.start_at,
                end_at,
                exclude_id=appointment.id,
            )
            if overlap:
                raise patient_overlap()
            _, old_doctor_name = await repo.labels(self._session, appointment)
        doctor = candidates[0]
        return Preview(
            service.id,
            service.name,
            doctor.doctor_id,
            doctor.name,
            data.start_at,
            end_at,
            appointment_id=appointment.id,
            code=appointment.code,
            old_start_at=appointment.start_at,
            old_end_at=appointment.end_at,
            old_doctor_name=old_doctor_name,
        )

    async def preview_cancel(self, actor: Actor, appointment_id: int) -> Preview:
        """Kiểm tra như `cancel` (quyền, trạng thái, BR-08) mà không ghi."""
        now = self._clock.now()
        async with self._session.begin():
            appointment = await self._find_for_change(actor, appointment_id, now)
            service_name, doctor_name = await repo.labels(self._session, appointment)
        return Preview(
            appointment.service_id,
            service_name,
            appointment.doctor_id,
            doctor_name,
            appointment.start_at,
            appointment.end_at,
            appointment_id=appointment.id,
            code=appointment.code,
        )

    # ------------------------------------------------------------ nội bộ
    async def _find_for_change(
        self, actor: Actor, appointment_id: int, now: datetime
    ) -> Appointment:
        """Đọc không khóa và kiểm tra quyền trước: người không có quyền không giữ được khóa dòng
        của lịch người khác, và đổi lịch biết trước bác sĩ cần khóa."""
        appointment = await repo.get_appointment(self._session, appointment_id)
        if appointment is None:
            raise appointment_not_found()
        self._ensure_can_change(appointment, actor, now)
        return appointment

    async def _lock_for_change(
        self, actor: Actor, appointment_id: int, now: datetime
    ) -> Appointment:
        """Khóa `FOR UPDATE` rồi kiểm tra lại trên dữ liệu mới nhất: request khác có thể vừa hủy
        hoặc dời lịch này."""
        appointment = await repo.lock_appointment(self._session, appointment_id)
        if appointment is None:
            raise appointment_not_found()
        self._ensure_can_change(appointment, actor, now)
        return appointment

    def _ensure_can_change(self, appointment: Appointment, actor: Actor, now: datetime) -> None:
        policy.ensure_can_change(
            appointment,
            actor,
            now,
            deadline_hours=self._settings.change_deadline_hours,
            clinic_phone=self._settings.clinic_phone,
        )

    async def _bookable_service(self, service_id: int) -> ServiceInfo:
        service = await get_bookable_service(self._session, service_id)
        if service is not None:
            return service
        if await service_exists(self._session, service_id):
            raise doctor_service_mismatch()  # dịch vụ hoặc chuyên khoa đã bị ẩn
        raise service_not_found()

    async def _insert(
        self,
        actor: Actor,
        patient_id: int,
        service: ServiceInfo,
        data: BookRequest,
        candidates: list[Candidate],
        window: BookingWindow,
    ) -> tuple[Appointment, Candidate] | None:
        """INSERT trong SAVEPOINT để lỗi constraint không làm hỏng cả transaction.

        - `excl_doctor_overlap`: người khác vừa đặt khung này của bác sĩ → thử bác sĩ kế tiếp.
        - `excl_patient_overlap`: bệnh nhân đã có lịch trùng giờ (BR-09).
        - `uq_appointments_code`: mã trùng → sinh mã khác.
        Trả None khi mọi bác sĩ ứng viên đều vừa bị đặt mất.
        """
        end_at = data.start_at + timedelta(minutes=service.duration_min)
        for candidate in candidates:
            for attempt in range(1, CODE_ATTEMPTS + 1):
                appointment = Appointment(
                    code=new_appointment_code(window.today),
                    patient_id=patient_id,
                    doctor_id=candidate.doctor_id,
                    service_id=service.id,
                    start_at=data.start_at,
                    end_at=end_at,
                    status=AppointmentStatus.BOOKED,
                    channel=actor.channel,
                    reason=data.reason,
                    needs_attention=False,
                    created_at=window.now,
                )
                try:
                    async with self._session.begin_nested():
                        self._session.add(appointment)
                        await self._session.flush()
                except IntegrityError as exc:
                    constraint = violated_constraint(exc)
                    if constraint == CODE_UNIQUE and attempt < CODE_ATTEMPTS:
                        continue
                    if constraint == DOCTOR_OVERLAP:
                        log.info("appointment.slot_taken", doctor_id=candidate.doctor_id)
                        break
                    if constraint == PATIENT_OVERLAP:
                        raise patient_overlap() from exc
                    raise
                return appointment, candidate
        return None

    async def _move(
        self,
        appointment: Appointment,
        doctor_id: int,
        start_at: datetime,
        service: ServiceInfo,
        window: BookingWindow,
    ) -> None:
        """UPDATE trong SAVEPOINT: lỗi constraint không làm hỏng transaction, nên vẫn tìm được
        khung thay thế trước khi rollback toàn bộ (docs mục 5.4)."""
        patient_id = appointment.patient_id  # SAVEPOINT rollback làm hết hạn thuộc tính của dòng
        try:
            async with self._session.begin_nested():
                appointment.doctor_id = doctor_id
                appointment.start_at = start_at
                appointment.end_at = start_at + timedelta(minutes=service.duration_min)
                appointment.needs_attention = False
                appointment.attendance_confirmed_at = None  # xác nhận cũ là cho giờ cũ (P3)
                await self._session.flush()
        except IntegrityError as exc:
            constraint = violated_constraint(exc)
            if constraint == DOCTOR_OVERLAP:
                log.info("appointment.slot_taken", doctor_id=doctor_id)
                raise await slot_taken(
                    self._session,
                    service,
                    start_at,
                    window,
                    doctor_id=doctor_id,
                    holder_id=patient_id,
                ) from exc
            if constraint == PATIENT_OVERLAP:
                raise patient_overlap() from exc
            raise

    def _record(
        self,
        appointment: Appointment,
        actor: Actor,
        action: HistoryAction,
        old_value: dict[str, Any] | None,
        now: datetime,
    ) -> None:
        """Một dòng appointment_history cho mỗi thay đổi (FR-APT-05)."""
        self._session.add(
            AppointmentHistory(
                appointment_id=appointment.id,
                actor_id=actor.user_id,
                channel=actor.channel,
                action=action,
                old_value=old_value,
                new_value=history_value(appointment),
                created_at=now,
            )
        )

    def _admin_out(
        self, row: repo.AdminRow, actor: Actor, now: datetime, risk: NoShowRisk | None
    ) -> AdminAppointmentOut:
        appointment = row.appointment
        base = self._out(appointment, row.service_name, row.doctor_name, actor, now)
        return AdminAppointmentOut(
            **base.model_dump(),
            patient=PatientContact(
                id=appointment.patient_id,
                name=row.patient_name,
                phone=row.patient_phone,
                email=row.patient_email,
            ),
            needs_attention=appointment.needs_attention,
            attention_source=_attention_source(row.attention_source),
            no_show_risk=risk,
        )

    def _out(
        self,
        appointment: Appointment,
        service_name: str,
        doctor_name: str,
        actor: Actor,
        now: datetime,
    ) -> AppointmentOut:
        deadline = timedelta(hours=self._settings.change_deadline_hours)
        booked = appointment.status is AppointmentStatus.BOOKED
        return AppointmentOut(
            id=appointment.id,
            code=appointment.code,
            status=appointment.status,
            channel=appointment.channel,
            service=ServiceRef(id=appointment.service_id, name=service_name),
            doctor=DoctorRef(id=appointment.doctor_id, name=doctor_name),
            start_at=to_local(appointment.start_at),
            end_at=to_local(appointment.end_at),
            can_change=policy.can_change(appointment, actor, now, deadline),
            change_until=to_local(appointment.start_at - deadline) if booked else None,
            attendance_confirmed_at=_local_or_none(appointment.attendance_confirmed_at),
        )
