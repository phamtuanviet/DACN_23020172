"""DTO của module waitlist (FR-WL-01..04, docs mục 8.2)."""

from datetime import date, datetime

from pydantic import BaseModel, Field, model_validator

from app.core.validation import MAX_ID, ReasonableDate
from app.db.enums import Channel, DayPart, OfferStatus, WaitlistStatus
from app.modules.appointments.schemas import Reason, ServiceRef
from app.modules.catalog.schemas import DoctorRef


class WaitlistJoin(BaseModel):
    """Điều kiện chờ: dịch vụ, bác sĩ cụ thể hoặc bất kỳ, khoảng ngày (tối đa 14 ngày), buổi."""

    service_id: int = Field(ge=1, le=MAX_ID)
    doctor_id: int | None = Field(
        default=None, ge=1, le=MAX_ID, description="Bỏ trống: bác sĩ bất kỳ"
    )
    date_from: ReasonableDate = Field(description="Ngày đầu, giờ Việt Nam")
    date_to: ReasonableDate = Field(description="Ngày cuối, cách ngày đầu tối đa 13 ngày")
    part_of_day: DayPart = Field(default=DayPart.ANY, description="Buổi; ANY là cả ngày")

    @model_validator(mode="after")
    def _range(self) -> "WaitlistJoin":
        if self.date_to < self.date_from:
            raise ValueError("Ngày cuối phải bằng hoặc sau ngày đầu.")
        return self


class AcceptOfferRequest(BaseModel):
    reason: Reason = Field(default=None, description="Lý do khám, tùy chọn, tối đa 500 ký tự")


class OfferOut(BaseModel):
    """Lời mời giữ khung cho người chờ (BR-12)."""

    id: int
    status: OfferStatus
    doctor: DoctorRef
    start_at: datetime
    end_at: datetime
    expires_at: datetime = Field(description="Hết giờ giữ khung; sau mốc này khung mời người khác")


class WaitlistEntryOut(BaseModel):
    id: int
    status: WaitlistStatus
    service: ServiceRef
    doctor: DoctorRef | None = Field(description="Rỗng: bác sĩ bất kỳ")
    date_from: date
    date_to: date
    part_of_day: DayPart
    channel: Channel
    created_at: datetime
    offer: OfferOut | None = Field(description="Lời mời đang giữ khung cho lượt chờ này, nếu có")
    appointment_id: int | None = Field(description="Lịch đã đặt được nhờ lời mời")


class WaitlistMine(BaseModel):
    """Lượt chờ đang hiệu lực của bệnh nhân, kèm lời mời đang giữ (mục Đang chờ chỗ)."""

    items: list[WaitlistEntryOut]
    max_active: int = Field(description="Số lượt chờ tối đa cùng lúc (BR-12)")
