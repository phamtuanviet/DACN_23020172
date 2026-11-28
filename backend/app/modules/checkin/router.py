"""HTTP của module checkin: tra mã check-in, thứ tự chờ, màn hình chờ, luồng SSE sự kiện.

Không chứa nghiệp vụ, không truy vấn database (docs mục 4.2). Màn hình chờ và luồng sự kiện của nó
là công khai nhưng chỉ có mã rút gọn (AC-24); luồng `/events` cần đăng nhập và được lọc theo vai
trò trước khi gửi (docs mục 8.5).
"""

import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterable, Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import Field
from slowapi.util import get_remote_address

from app.core.actor import Actor
from app.core.clock import Clock
from app.core.db import SessionDep
from app.core.errors import AppError
from app.core.events import Event, hub
from app.core.ratelimit import display_limit
from app.core.security import (
    ActorDep,
    AdminActorDep,
    ClockDep,
    CurrentUserDep,
    PatientActorDep,
    SettingsDep,
    load_active_user,
)
from app.core.timeutil import to_local
from app.core.validation import MAX_ID
from app.modules.checkin.schemas import (
    CheckinCodeOut,
    CheckinLookupOut,
    CheckinLookupRequest,
    DisplayOut,
    QueueOut,
)
from app.modules.checkin.service import CheckinService, display_event, visible_event

STREAM_MAX_AGE_S = 30 * 60  # luồng đăng nhập còn đóng sớm hơn, khi access token hết hạn
RECHECK_S = 60.0  # luồng đăng nhập đọc lại tài khoản mỗi phút: bị khóa thì đóng (docs mục 4.6)
DISPLAY_STREAMS_PER_IP = 5
_streams: Counter[str] = Counter()  # luồng đang mở trên tiến trình này, theo người dùng hoặc IP


def get_checkin_service(
    session: SessionDep, clock: ClockDep, settings: SettingsDep
) -> CheckinService:
    return CheckinService(session, clock, settings)


CheckinServiceDep = Annotated[CheckinService, Depends(get_checkin_service)]
IdPath = Annotated[int, Path(ge=1, le=MAX_ID)]

router = APIRouter(tags=["checkin"])


@router.get("/appointments/{appointment_id}/checkin-code")
async def checkin_code(
    appointment_id: IdPath, actor: PatientActorDep, service: CheckinServiceDep
) -> CheckinCodeOut:
    """Mã check-in có chữ ký của lịch Đã đặt, để giao diện vẽ QR (P3, FR-CHK-01). Mã chỉ hợp lệ
    trong ngày khám. Lỗi: FORBIDDEN (403), INVALID_TRANSITION khi lịch không còn Đã đặt (409)."""
    return await service.checkin_code(actor, appointment_id)


@router.get("/appointments/{appointment_id}/queue")
async def my_queue(
    appointment_id: IdPath, actor: PatientActorDep, service: CheckinServiceDep
) -> QueueOut:
    """Thứ tự chờ và giờ vào dự kiến của lịch hôm nay đã check-in (P3, FR-CHK-04)."""
    return await service.patient_queue(actor, appointment_id)


@router.post("/admin/check-in/lookup")
async def checkin_lookup(
    body: CheckinLookupRequest, actor: AdminActorDep, service: CheckinServiceDep
) -> CheckinLookupOut:
    """Lễ tân quét QR hoặc gõ mã lịch (P3, UC22, FR-CHK-02): trả tóm tắt để đối chiếu. Check-in thật
    gọi `PATCH /appointments/{id}/status` với ARRIVED. Lỗi: CHECKIN_CODE_INVALID (400) khi mã sai
    chữ ký hoặc không phải của hôm nay; NOT_FOUND khi không có lịch hôm nay với mã gõ tay."""
    return await service.lookup(actor, body.code)


@router.get("/queue/display")
@display_limit
async def queue_display(
    request: Request,
    service: CheckinServiceDep,
    doctor_id: Annotated[
        list[Annotated[int, Field(ge=1, le=MAX_ID)]] | None,
        Query(max_length=20, description="Chỉ các bác sĩ này; bỏ trống là mọi bác sĩ hôm nay"),
    ] = None,
) -> DisplayOut:
    """Màn hình chờ công khai ở sảnh (P3, FR-CHK-04): đang khám và tối đa 5 lịch kế tiếp của mỗi
    bác sĩ, chỉ bằng 4 ký tự cuối của mã lịch; không họ tên, số điện thoại, lý do khám (AC-24)."""
    return await service.display(doctor_id)


# ---------------------------------------------------------------------------- SSE
def _today(clock: Clock) -> str:
    """Ngày theo giờ Việt Nam tại lúc có sự kiện: luồng mở qua nửa đêm vẫn lọc đúng ngày."""
    return to_local(clock.now()).date().isoformat()


def too_many_streams() -> AppError:
    return AppError("RATE_LIMITED", "Bạn đang mở quá nhiều cửa sổ theo dõi cùng lúc.", status=429)


async def _stream(
    pick: Callable[[Event], dict[str, object] | None],
    max_age_s: float = STREAM_MAX_AGE_S,
    still_allowed: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterable[ServerSentEvent]:
    """Nghe hub của tiến trình, gửi phần sự kiện được phép. Đóng sau `max_age_s` để client nối lại,
    hoặc khi `still_allowed` trả False: hàm này chạy lại sau mỗi `RECHECK_S`, trước sự kiện kế
    tiếp, nên tài khoản vừa bị khóa không nhận thêm sự kiện nào quá khoảng đó."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_age_s
    recheck_at = loop.time() + RECHECK_S
    async with hub.listen() as queue:
        yield ServerSentEvent(event="ready", data={"max_age_s": int(max_age_s)})
        while (remaining := deadline - loop.time()) > 0:
            wait = min(remaining, 25.0)
            if still_allowed is not None:  # luồng im lặng cũng đọc lại đúng hẹn
                wait = min(wait, max(recheck_at - loop.time(), 0.1))
            event: Event | None
            try:
                event = await asyncio.wait_for(queue.get(), timeout=wait)
            except TimeoutError:
                event = None
            if still_allowed is not None and loop.time() >= recheck_at:
                if not await still_allowed():
                    return
                recheck_at = loop.time() + RECHECK_S
            if event is not None and (data := pick(event)) is not None:
                yield ServerSentEvent(event=event.type.value, data=data)


@contextmanager
def _slot(key: str, limit: int) -> Iterator[str]:
    """Giữ chỗ một luồng ngay lúc kiểm trần, trả chỗ khi khối `with` kết thúc.

    Kiểm và đếm nằm liền nhau, không có `await` xen giữa, và dependency là `async` nên chạy trên
    event loop chứ không trong threadpool: các request đồng thời không cùng lọt qua lúc bộ đếm còn
    thấp. Quá trần thì 429 trước khi mở luồng.
    """
    if _streams[key] >= limit:
        raise too_many_streams()
    _streams[key] += 1
    try:
        yield key
    finally:
        _streams[key] -= 1
        if _streams[key] <= 0:
            del _streams[key]


# Dependency `yield` mặc định có phạm vi request: phần sau `yield` chạy sau khi luồng SSE đóng,
# kể cả khi client ngắt kết nối.
async def _user_stream(actor: ActorDep, settings: SettingsDep) -> AsyncGenerator[str]:
    with _slot(f"user:{actor.user_id}", settings.events_max_streams) as key:
        yield key


async def _display_stream(request: Request) -> AsyncGenerator[str]:
    with _slot(f"ip:{get_remote_address(request)}", DISPLAY_STREAMS_PER_IP) as key:
        yield key


@router.get("/events", response_class=EventSourceResponse)
async def events(
    user: CurrentUserDep,
    actor: ActorDep,
    key: Annotated[str, Depends(_user_stream)],
    clock: ClockDep,
) -> AsyncIterable[ServerSentEvent]:
    """Luồng tín hiệu làm mới cho người đã đăng nhập (P3, FR-CHK-03, docs mục 8.5):
    appointment.changed, queue.changed, offer.created, lọc theo vai trò. Sự kiện chỉ có loại và id;
    client đọc lại dữ liệu qua API. Server đóng luồng khi access token hết hạn (tối đa 30 phút),
    hay chậm nhất khoảng một phút sau khi tài khoản bị khóa. Quá 3 luồng mỗi người: 429."""
    viewer: Actor = actor
    max_age_s = min(STREAM_MAX_AGE_S, (user.expires_at - clock.now()).total_seconds())

    def pick(event: Event) -> dict[str, object] | None:
        return visible_event(event, viewer, _today(clock))

    async def still_active() -> bool:
        return await load_active_user(user.id) is not None

    async for item in _stream(pick, max_age_s, still_active):
        yield item


@router.get("/queue/display/events", response_class=EventSourceResponse)
async def display_events(
    key: Annotated[str, Depends(_display_stream)], clock: ClockDep
) -> AsyncIterable[ServerSentEvent]:
    """Luồng công khai cho màn hình chờ: chỉ `queue.changed` theo bác sĩ trong hôm nay."""

    def pick(event: Event) -> dict[str, object] | None:
        return display_event(event, _today(clock))

    async for item in _stream(pick):
        yield item
