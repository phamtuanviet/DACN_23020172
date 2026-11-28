"""HTTP của module waitlist: khai báo endpoint, nhận DTO, tạo Actor, gọi service (docs mục 8.2).

Không chứa nghiệp vụ, không truy vấn database (docs mục 4.2). Lớp 1 chặn sai vai trò; quyền trên
từng lượt chờ, lời mời kiểm ở service (docs mục 4.6).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status

from app.core.db import SessionDep
from app.core.ratelimit import appointment_write_limit
from app.core.security import ClockDep, PatientActorDep, SettingsDep
from app.core.validation import MAX_ID
from app.modules.appointments.schemas import AppointmentOut
from app.modules.waitlist.schemas import (
    AcceptOfferRequest,
    WaitlistEntryOut,
    WaitlistJoin,
    WaitlistMine,
)
from app.modules.waitlist.service import WaitlistService


def get_waitlist_service(
    session: SessionDep, clock: ClockDep, settings: SettingsDep
) -> WaitlistService:
    return WaitlistService(session, clock, settings)


WaitlistServiceDep = Annotated[WaitlistService, Depends(get_waitlist_service)]
IdPath = Annotated[int, Path(ge=1, le=MAX_ID)]

router = APIRouter(prefix="/waitlist", tags=["waitlist"])


@router.post("", status_code=status.HTTP_201_CREATED)
@appointment_write_limit
async def join_waitlist(
    request: Request, body: WaitlistJoin, actor: PatientActorDep, service: WaitlistServiceDep
) -> WaitlistEntryOut:
    """Đăng ký chờ khi điều kiện đã kín (P3, UC21, FR-WL-01). Đăng ký lại đúng điều kiện cũ thì trả
    lượt cũ. Lỗi: WAITLIST_NOT_NEEDED kèm `details.slots` khi vẫn còn khung, WAITLIST_LIMIT khi đã
    có 3 lượt chờ (409); BOOKING_WINDOW, DOCTOR_SERVICE_MISMATCH (400)."""
    return await service.join(actor, body)


@router.get("/me")
async def my_waitlist(actor: PatientActorDep, service: WaitlistServiceDep) -> WaitlistMine:
    """Lượt chờ đang hiệu lực, kèm lời mời đang giữ khung (mục Đang chờ chỗ của Lịch của tôi)."""
    return await service.list_mine(actor)


@router.post("/{entry_id}/cancel")
@appointment_write_limit
async def cancel_waitlist_entry(
    request: Request, entry_id: IdPath, actor: PatientActorDep, service: WaitlistServiceDep
) -> WaitlistEntryOut:
    """Hủy lượt chờ; lời mời đang giữ của nó kết thúc, khung được mời cho người kế tiếp."""
    return await service.cancel(actor, entry_id)


@router.post("/offers/{offer_id}/accept")
@appointment_write_limit
async def accept_offer(
    request: Request,
    offer_id: IdPath,
    body: AcceptOfferRequest,
    actor: PatientActorDep,
    service: WaitlistServiceDep,
) -> AppointmentOut:
    """Đặt ngay từ lời mời (FR-WL-03): đặt như `POST /appointments`, bấm lại trả lịch đã đặt.
    Lỗi: OFFER_EXPIRED kèm `details.offer_status` (409); lỗi của đặt lịch (SLOT_TAKEN,
    PATIENT_OVERLAP, MAX_ACTIVE_APPOINTMENTS…) giữ nguyên mã, kèm `details.offer_status`."""
    return await service.accept_offer(actor, offer_id, body)


@router.post("/offers/{offer_id}/decline")
@appointment_write_limit
async def decline_offer(
    request: Request, offer_id: IdPath, actor: PatientActorDep, service: WaitlistServiceDep
) -> WaitlistEntryOut:
    """Bỏ qua lời mời: lượt chờ vẫn còn cho các khung khác, khung được mời người kế tiếp."""
    return await service.decline_offer(actor, offer_id)
