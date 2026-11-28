"""HTTP của module appointments: khai báo endpoint, nhận DTO, tạo Actor, gọi service.

Không chứa nghiệp vụ, không truy vấn database (docs mục 4.2). Lớp 1 chặn sai vai trò; quyền trên
từng lịch (chủ lịch, bác sĩ của lịch) kiểm ở service (docs mục 4.6).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.core.db import SessionDep
from app.core.ratelimit import appointment_write_limit, attendance_limit
from app.core.security import (
    ActorDep,
    AdminActorDep,
    ClockDep,
    DoctorActorDep,
    DoctorOrAdminActorDep,
    PatientActorDep,
    PatientOrAdminActorDep,
    SettingsDep,
)
from app.core.validation import MAX_ID, ReasonableDate, SafeText
from app.db.enums import AppointmentStatus, Channel
from app.modules.appointments.risk import RiskLevel
from app.modules.appointments.schemas import (
    AdminAppointmentOut,
    AdminAppointmentPage,
    AppointmentDetail,
    AppointmentOut,
    AppointmentPage,
    AttendanceRequest,
    AttendanceView,
    AttentionRequest,
    BookRequest,
    CancelRequest,
    DoctorScheduleOut,
    NoteRequest,
    RescheduleRequest,
    Scope,
    StatusChangeRequest,
)
from app.modules.appointments.service import MAX_PAGE_SIZE, AppointmentService


def get_appointment_service(
    session: SessionDep, clock: ClockDep, settings: SettingsDep
) -> AppointmentService:
    return AppointmentService(session, clock, settings)


AppointmentServiceDep = Annotated[AppointmentService, Depends(get_appointment_service)]
IdPath = Annotated[int, Path(ge=1, le=MAX_ID)]
IdQuery = Annotated[int | None, Query(ge=1, le=MAX_ID)]
PageQuery = Annotated[int, Query(ge=1, le=10_000)]
PageSizeQuery = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]

appointments_router = APIRouter(prefix="/appointments", tags=["appointments"])
doctor_router = APIRouter(prefix="/doctor", tags=["doctor"])
admin_router = APIRouter(prefix="/admin/appointments", tags=["admin-appointments"])
attendance_router = APIRouter(prefix="/attendance", tags=["attendance"])


@appointments_router.post("", status_code=status.HTTP_201_CREATED)
@appointment_write_limit
async def book_appointment(
    request: Request, body: BookRequest, actor: PatientActorDep, service: AppointmentServiceDep
) -> AppointmentOut:
    """Đặt lịch cho chính mình (UC05, FR-APT-01). `doctor_id` rỗng: bác sĩ bất kỳ.

    Lỗi: BOOKING_WINDOW, SLOT_NOT_OFFERED, DOCTOR_SERVICE_MISMATCH (400); SLOT_TAKEN kèm
    `details.alternatives`, PATIENT_OVERLAP, MAX_ACTIVE_APPOINTMENTS (409); RATE_LIMITED (429)
    khi đặt, đổi, hủy quá 10 lần/phút.
    """
    return await service.book(actor, body)


@appointments_router.get("/me")
async def my_appointments(
    actor: PatientActorDep,
    service: AppointmentServiceDep,
    scope: Annotated[Scope, Query(description="upcoming: sắp tới; history: lịch sử")] = (
        Scope.UPCOMING
    ),
    status: AppointmentStatus | None = None,
    page: PageQuery = 1,
    page_size: PageSizeQuery = 20,
) -> AppointmentPage:
    """Lịch sắp tới (gần nhất trước) và lịch sử (mới nhất trước), lọc theo trạng thái (UC08)."""
    return await service.list_mine(
        actor, scope=scope, status=status, page=page, page_size=page_size
    )


@appointments_router.get("/{appointment_id}")
async def get_appointment(
    appointment_id: IdPath, actor: ActorDep, service: AppointmentServiceDep
) -> AppointmentDetail:
    """Chi tiết, ghi chú bác sĩ, lịch sử thay đổi. Chủ lịch, bác sĩ của lịch, quản trị; người khác
    nhận 403 (AC-05)."""
    return await service.get(actor, appointment_id)


@appointments_router.patch("/{appointment_id}/reschedule")
@appointment_write_limit
async def reschedule_appointment(
    request: Request,
    appointment_id: IdPath,
    body: RescheduleRequest,
    actor: PatientOrAdminActorDep,
    service: AppointmentServiceDep,
) -> AppointmentOut:
    """Đổi lịch, giữ nguyên mã và dịch vụ (UC06, FR-APT-02, FR-ADM-03).

    Lỗi: như đặt lịch; thêm CHANGE_DEADLINE_PASSED kèm `details.clinic_phone` khi bệnh nhân còn
    dưới 2 giờ, INVALID_TRANSITION khi lịch không còn ở trạng thái Đã đặt (409). Thất bại thì lịch
    cũ giữ nguyên (AC-04).
    """
    return await service.reschedule(actor, appointment_id, body)


@appointments_router.post("/{appointment_id}/cancel")
@appointment_write_limit
async def cancel_appointment(
    request: Request,
    appointment_id: IdPath,
    body: CancelRequest,
    actor: PatientOrAdminActorDep,
    service: AppointmentServiceDep,
) -> AppointmentOut:
    """Hủy lịch kèm lý do tùy chọn (UC07, FR-APT-03). Lỗi: CHANGE_DEADLINE_PASSED,
    INVALID_TRANSITION (409)."""
    return await service.cancel(actor, appointment_id, body)


@appointments_router.patch("/{appointment_id}/status")
async def change_appointment_status(
    appointment_id: IdPath,
    body: StatusChangeRequest,
    actor: DoctorOrAdminActorDep,
    service: AppointmentServiceDep,
) -> AppointmentOut:
    """Đã đến, Đã khám, Vắng mặt theo sơ đồ trạng thái (FR-APT-06, FR-DOC-02). Bác sĩ chỉ cập
    nhật lịch của mình trong ngày; chuyển sai sơ đồ trả 409 INVALID_TRANSITION."""
    return await service.change_status(actor, appointment_id, body)


@appointments_router.patch("/{appointment_id}/note")
async def save_appointment_note(
    appointment_id: IdPath,
    body: NoteRequest,
    actor: DoctorActorDep,
    service: AppointmentServiceDep,
) -> AppointmentDetail:
    """Ghi chú sau khám, tối đa 1.000 ký tự; chỉ bác sĩ của lịch, khi bệnh nhân đã đến hoặc đã
    khám (FR-DOC-03). Lỗi: FORBIDDEN (403), INVALID_TRANSITION (409)."""
    return await service.save_note(actor, appointment_id, body)


@appointments_router.post("/{appointment_id}/attendance")
@appointment_write_limit
async def confirm_attendance(
    request: Request,
    appointment_id: IdPath,
    actor: PatientActorDep,
    service: AppointmentServiceDep,
) -> AppointmentOut:
    """Bệnh nhân xác nhận sẽ đến khi đã đăng nhập (P3, UC23, FR-ATT-02); bấm lại không ghi thêm.
    Lỗi: FORBIDDEN (403), INVALID_TRANSITION khi lịch không còn Đã đặt hoặc đã tới giờ khám (409).
    """
    return await service.confirm_attendance(actor, appointment_id)


# ---------------------------------------------------------------------------- liên kết trong email
@attendance_router.post("/view")
@attendance_limit
async def attendance_view(
    request: Request, body: AttendanceRequest, service: AppointmentServiceDep
) -> AttendanceView:
    """Trang mở từ nút trong email nhắc (P3, UC23): chỉ đọc, không ghi gì. Không cần đăng nhập;
    token có chữ ký, hết hạn lúc bắt đầu khám, hỏng khi lịch đổi giờ (BR-13). Token đi trong body
    để không nằm trong URL, log truy cập. Lỗi: LINK_INVALID (400), RATE_LIMITED (429)."""
    return await service.attendance_view(body.token)


@attendance_router.post("/confirm")
@attendance_limit
async def attendance_confirm(
    request: Request, body: AttendanceRequest, service: AppointmentServiceDep
) -> AttendanceView:
    """Nút "Tôi sẽ đến": ghi thời điểm xác nhận đúng một lần (AC-25)."""
    return await service.attendance_confirm(body.token)


@attendance_router.post("/decline")
@attendance_limit
async def attendance_decline(
    request: Request, body: AttendanceRequest, service: AppointmentServiceDep
) -> AttendanceView:
    """Nút "Không đến được": hủy lịch như UC07, vẫn theo mốc 2 giờ (CHANGE_DEADLINE_PASSED)."""
    return await service.attendance_decline(body.token)


# ---------------------------------------------------------------------------- bác sĩ
@doctor_router.get("/schedule")
async def doctor_schedule(
    actor: DoctorActorDep,
    service: AppointmentServiceDep,
    date_from: Annotated[ReasonableDate, Query(description="Ngày đầu, giờ Việt Nam")],
    date_to: Annotated[ReasonableDate, Query(description="Ngày cuối, tối đa 31 ngày")],
) -> DoctorScheduleOut:
    """Lịch khám của chính bác sĩ theo ngày hoặc tuần, kèm giờ làm và ngày nghỉ (FR-DOC-01)."""
    return await service.doctor_schedule(actor, date_from, date_to)


# ---------------------------------------------------------------------------- quản trị
@admin_router.get("")
async def admin_list_appointments(
    actor: AdminActorDep,
    service: AppointmentServiceDep,
    date_from: ReasonableDate | None = None,
    date_to: ReasonableDate | None = None,
    doctor_id: IdQuery = None,
    status: AppointmentStatus | None = None,
    channel: Channel | None = None,
    needs_attention: bool | None = None,
    q: Annotated[
        SafeText | None, Query(max_length=100, description="Mã lịch, họ tên, số điện thoại")
    ] = None,
    confirmed: Annotated[
        bool | None, Query(description="P3: đã (true) hoặc chưa (false) xác nhận tham dự")
    ] = None,
    risk: Annotated[
        RiskLevel | None,
        Query(description="P3: nhãn nguy cơ vắng mặt; chỉ xét lịch Đã đặt sắp tới"),
    ] = None,
    page: PageQuery = 1,
    page_size: PageSizeQuery = 20,
) -> AdminAppointmentPage:
    """Mọi lịch hẹn, có lọc, xếp theo giờ khám (FR-ADM-03). `needs_attention=true` là hàng chờ
    lịch cần xử lý (FR-ADM-04). Đổi, hủy, đổi trạng thái dùng endpoint `/appointments/{id}/…`.
    Lịch Đã đặt sắp tới kèm nhãn nguy cơ vắng mặt và lý do (P3, FR-ATT-03); `risk=HIGH` cùng
    `confirmed=false` là danh sách cần gọi điện (FR-ATT-04)."""
    return await service.list_for_admin(
        actor,
        date_from=date_from,
        date_to=date_to,
        doctor_id=doctor_id,
        status=status,
        channel=channel,
        needs_attention=needs_attention,
        q=q,
        confirmed=confirmed,
        risk=risk,
        page=page,
        page_size=page_size,
    )


@admin_router.patch("/{appointment_id}/attention")
async def set_appointment_attention(
    appointment_id: IdPath,
    body: AttentionRequest,
    actor: AdminActorDep,
    service: AppointmentServiceDep,
) -> AdminAppointmentOut:
    """Gỡ cờ "cần xử lý" (hoặc tự gắn cờ cho lịch Đã đặt) (FR-ADM-04)."""
    return await service.set_attention(actor, appointment_id, body)


router = APIRouter()
router.include_router(appointments_router)
router.include_router(doctor_router)
router.include_router(admin_router)
router.include_router(attendance_router)
