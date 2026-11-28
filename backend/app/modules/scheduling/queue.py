"""Hàng đợi tại phòng khám và giờ vào dự kiến (FR-CHK-04, docs mục 5.9): hàm thuần, không I/O,
không đọc đồng hồ hệ thống, nên unit test được mọi trường hợp như Scheduling Engine.

Hàng đợi của một bác sĩ trong ngày là các lịch Đã đến, xếp theo giờ hẹn. Lịch đầu hàng đang khám
(không có trạng thái "đang khám" riêng: bác sĩ bấm Đã khám thì người kế tiếp lên đầu hàng).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median


@dataclass(frozen=True, slots=True)
class Waiting:
    """Một lịch Đã đến trong hàng đợi."""

    appointment_id: int
    start_at: datetime  # giờ hẹn
    end_at: datetime


@dataclass(frozen=True, slots=True)
class Finished:
    """Một lịch đã khám xong hôm nay: giờ kết thúc theo hẹn và lúc bác sĩ bấm Đã khám."""

    end_at: datetime
    finished_at: datetime


@dataclass(frozen=True, slots=True)
class QueuePlace:
    appointment_id: int
    position: int  # 0: đang khám; k ≥ 1: người thứ k đang chờ
    estimated_start_at: datetime | None  # rỗng khi đang khám


def current_delay(finished: list[Finished]) -> timedelta:
    """Độ trễ hiện tại của bác sĩ: trung vị của (lúc khám xong − giờ kết thúc theo hẹn) trên các
    lịch đã khám hôm nay, không âm (bác sĩ chạy sớm thì vẫn tính theo giờ hẹn)."""
    if not finished:
        return timedelta(0)
    late = median((item.finished_at - item.end_at).total_seconds() for item in finished)
    return timedelta(seconds=max(0.0, late))


def estimate_queue(
    waiting: list[Waiting], finished: list[Finished], now: datetime
) -> list[QueuePlace]:
    """Thứ tự và giờ vào dự kiến của từng người trong hàng.

    Giờ vào dự kiến = max(giờ hẹn + độ trễ, giờ dự kiến xong của người đứng trước, now). Người đầu
    hàng đang khám: dự kiến xong lúc max(giờ hẹn + độ trễ + thời lượng, now).
    """
    delay = current_delay(finished)
    ordered = sorted(waiting, key=lambda item: (item.start_at, item.appointment_id))
    places: list[QueuePlace] = []
    previous_end = now
    for index, item in enumerate(ordered):
        duration = item.end_at - item.start_at
        if index == 0:
            previous_end = max(item.start_at + delay + duration, now)
            places.append(QueuePlace(item.appointment_id, 0, None))
            continue
        start = max(item.start_at + delay, previous_end, now)
        previous_end = start + duration
        places.append(QueuePlace(item.appointment_id, index, start))
    return places
