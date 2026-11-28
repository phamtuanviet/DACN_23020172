"""Sự kiện đổi trạng thái để giao diện tự cập nhật (TD-34, docs mục 4.5, 8.5).

- Service gọi `emit(session, event)` trong transaction. Sự kiện chỉ được PUBLISH lên kênh Valkey
  `clinic:events` sau khi transaction commit (hook `after_commit` của SQLAlchemy); rollback thì bỏ.
- Mỗi tiến trình backend có một `EventHub`: một kết nối SUBSCRIBE, chia sự kiện cho các luồng SSE
  của tiến trình. Pub/sub cần vì có 2 replica: sự kiện phát ở replica này phải tới client nối vào
  replica kia.
- Sự kiện chỉ là tín hiệu làm mới: loại và id, không có họ tên, liên lạc hay nội dung khám
  (`patient_id` chỉ để server chọn người nhận, không gửi cho client); client đọc lại dữ liệu qua
  API thường, nơi quyền xem vẫn được kiểm tra. Valkey lỗi thì giao diện vẫn tự tải lại định kỳ.
"""

import asyncio
import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

import structlog
from redis.asyncio import Redis
from sqlalchemy import event as sa_event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import get_settings

log = structlog.get_logger(__name__)

CHANNEL = "clinic:events"
_PENDING = "pending_events"
QUEUE_SIZE = 100  # luồng SSE đọc chậm thì bỏ sự kiện cũ nhất, client vẫn tải lại khi nối lại
_POLL_S = 5.0  # chu kỳ kiểm tra hub còn người nghe không
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # `\d` khớp cả chữ số Unicode


class EventType(StrEnum):
    APPOINTMENT_CHANGED = "appointment.changed"
    QUEUE_CHANGED = "queue.changed"
    OFFER_CREATED = "offer.created"


@dataclass(frozen=True, slots=True)
class Event:
    type: EventType
    doctor_id: int | None = None
    day: str | None = None  # ngày khám YYYY-MM-DD theo giờ Việt Nam
    appointment_id: int | None = None
    patient_id: int | None = None  # chỉ để server chọn người nhận, không gửi cho client
    offer_id: int | None = None

    def to_json(self) -> str:
        return json.dumps({k: v for k, v in asdict(self).items() if v is not None})

    @classmethod
    def from_json(cls, raw: str) -> "Event | None":
        """Sai dạng thì bỏ (id phải là số nguyên, ngày đúng YYYY-MM-DD): luồng công khai không
        chuyển tiếp nội dung lạ, kể cả khi có ai ghi được vào kênh Valkey."""
        try:
            data: Any = json.loads(raw)
            if not isinstance(data, dict):
                return None
            day = data.get("day")
            if day is not None and not (isinstance(day, str) and _DAY.fullmatch(day)):
                return None
            return cls(
                type=EventType(data["type"]),
                doctor_id=_optional_id(data.get("doctor_id")),
                day=day,
                appointment_id=_optional_id(data.get("appointment_id")),
                patient_id=_optional_id(data.get("patient_id")),
                offer_id=_optional_id(data.get("offer_id")),
            )
        except (ValueError, KeyError, TypeError, RecursionError):  # JSON lồng quá sâu
            return None


def _optional_id(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("id phải là số nguyên")
    return value


# ---------------------------------------------------------------------------- phát
def emit(session: AsyncSession, *events: Event) -> None:
    """Ghi nhận sự kiện; chỉ phát khi transaction ngoài cùng commit."""
    session.info.setdefault(_PENDING, []).extend(events)


@sa_event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    events: list[Event] | None = session.info.pop(_PENDING, None)
    if not events:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # không có event loop (script đồng bộ): không ai nghe, bỏ qua
        return
    task = loop.create_task(_publish(events))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@sa_event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)


_tasks: set[asyncio.Task[None]] = set()


def _client() -> Redis:
    return Redis.from_url(get_settings().valkey_url.get_secret_value(), decode_responses=True)


async def _publish(events: list[Event]) -> None:
    """Mỗi lần phát một kết nối ngắn: không giữ client gắn với một event loop cố định."""
    try:
        async with _client() as client:
            for event in events:
                await client.publish(CHANNEL, event.to_json())
    except Exception as exc:  # Valkey lỗi: giao diện vẫn tải lại định kỳ (docs mục 8.5)
        log.warning("events.publish_failed", error=type(exc).__name__)


# ---------------------------------------------------------------------------- nghe
class EventHub:
    """Một kết nối SUBSCRIBE cho mỗi tiến trình (và mỗi event loop), mở khi có người nghe đầu tiên,
    đóng khi không còn ai."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[Event]] = set()
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @asynccontextmanager
    async def listen(self) -> AsyncGenerator["asyncio.Queue[Event]"]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._queues.add(queue)
        self._ensure_running()
        try:
            yield queue
        finally:
            self._queues.discard(queue)

    def _ensure_running(self) -> None:
        loop = asyncio.get_running_loop()
        if self._task is None or self._task.done() or self._loop is not loop:
            self._loop = loop
            self._task = loop.create_task(self._run())

    def _dispatch(self, event: Event) -> None:
        for queue in list(self._queues):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)

    async def _run(self) -> None:
        delay = 1.0
        while self._queues:
            try:
                async with _client() as client, client.pubsub() as pubsub:
                    await pubsub.subscribe(CHANNEL)
                    delay = 1.0
                    while self._queues:
                        message = await pubsub.get_message(
                            ignore_subscribe_messages=True, timeout=_POLL_S
                        )
                        if message is None or not isinstance(message.get("data"), str):
                            continue
                        event = Event.from_json(message["data"])
                        if event is not None:
                            self._dispatch(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("events.subscribe_failed", error=type(exc).__name__)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)


hub = EventHub()
