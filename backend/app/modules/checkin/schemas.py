"""DTO của module checkin (FR-CHK-01..04, docs mục 8.2)."""

from datetime import date, datetime

from pydantic import BaseModel, Field

from app.db.enums import AppointmentStatus
from app.modules.appointments.schemas import ServiceRef
from app.modules.catalog.schemas import DoctorRef


class CheckinCodeOut(BaseModel):
    """Mã check-in có chữ ký để giao diện vẽ QR (FR-CHK-01)."""

    code: str
    valid_on: date = Field(description="Chỉ dùng được trong ngày này (ngày khám)")


class CheckinLookupRequest(BaseModel):
    code: str = Field(
        min_length=4,
        max_length=80,
        pattern=r"^[A-Za-z0-9.\-]+$",
        description="Nội dung mã QR, hoặc mã lịch gõ tay (LH-YYMMDD-XXXX)",
    )


class CheckinLookupOut(BaseModel):
    """Tóm tắt để lễ tân đối chiếu trước khi bấm Xác nhận đã đến (UC22 bước 2)."""

    appointment_id: int
    code: str
    status: AppointmentStatus
    service: ServiceRef
    doctor: DoctorRef
    start_at: datetime
    end_at: datetime
    patient_name: str
    attendance_confirmed_at: datetime | None
    checked_in_at: datetime | None = Field(description="Lúc chuyển Đã đến, nếu đã check-in")


class QueueOut(BaseModel):
    """Thứ tự chờ của bệnh nhân (FR-CHK-04): chỉ có khi lịch hôm nay đã check-in."""

    appointment_id: int
    status: AppointmentStatus
    doctor: DoctorRef
    position: int | None = Field(description="0: đang khám; k ≥ 1: người thứ k đang chờ")
    estimated_start_at: datetime | None = Field(description="Giờ vào dự kiến; rỗng khi đang khám")
    waiting: int = Field(description="Số người đang ở hàng đợi của bác sĩ (kể cả người đang khám)")


class DisplayDoctor(BaseModel):
    """Một cột của màn hình chờ: chỉ mã rút gọn, không họ tên, số điện thoại, lý do khám (AC-24)."""

    id: int
    name: str
    in_room: str | None = Field(description="4 ký tự cuối mã lịch đang khám")
    next: list[str] = Field(description="Tối đa 5 mã rút gọn kế tiếp")
    waiting: int


class DisplayOut(BaseModel):
    generated_at: datetime
    doctors: list[DisplayDoctor]
