"""Hàng đợi tại phòng khám và giờ vào dự kiến (FR-CHK-04, docs mục 5.9): hàm thuần."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.modules.scheduling.queue import (
    Finished,
    QueuePlace,
    Waiting,
    current_delay,
    estimate_queue,
)

VN = ZoneInfo("Asia/Ho_Chi_Minh")


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, 17, hour, minute, tzinfo=VN)


def waiting(appointment_id: int, hour: int, minute: int = 0, minutes: int = 20) -> Waiting:
    start = at(hour, minute)
    return Waiting(appointment_id, start, start + timedelta(minutes=minutes))


def test_empty_queue() -> None:
    assert estimate_queue([], [], at(9)) == []


def test_head_is_in_the_room_and_others_follow_in_appointment_order() -> None:
    # Người đến sau (8:40) vẫn xếp theo giờ hẹn, không theo giờ check-in
    queue = [waiting(3, 8, 40), waiting(1, 8, 0), waiting(2, 8, 20)]
    places = estimate_queue(queue, [], at(8, 5))
    assert [p.appointment_id for p in places] == [1, 2, 3]
    assert places[0] == QueuePlace(1, 0, None)
    assert places[1] == QueuePlace(2, 1, at(8, 20))
    assert places[2] == QueuePlace(3, 2, at(8, 40))


def test_running_late_pushes_everyone_back_by_the_median_delay() -> None:
    finished = [
        Finished(end_at=at(8, 20), finished_at=at(8, 30)),  # trễ 10 phút
        Finished(end_at=at(8, 40), finished_at=at(8, 55)),  # trễ 15 phút
        Finished(end_at=at(9, 0), finished_at=at(9, 10)),  # trễ 10 phút
    ]
    assert current_delay(finished) == timedelta(minutes=10)
    places = estimate_queue([waiting(5, 9, 0), waiting(6, 9, 20)], finished, at(9, 5))
    # đầu hàng đang khám, xong lúc 9:00 + 10 + 20 = 9:30; người kế tiếp vào 9:30
    assert places[1].estimated_start_at == at(9, 30)


def test_running_early_does_not_promise_an_earlier_time_than_booked() -> None:
    finished = [Finished(end_at=at(8, 20), finished_at=at(8, 10))]
    assert current_delay(finished) == timedelta(0)
    places = estimate_queue([waiting(1, 8, 20), waiting(2, 9, 0)], finished, at(8, 12))
    assert places[1].estimated_start_at == at(9, 0)


def test_estimates_never_lie_in_the_past() -> None:
    """Người đầu hàng quá giờ dự kiến vẫn chưa xong: người kế tiếp vào sớm nhất là bây giờ."""
    places = estimate_queue([waiting(1, 8, 0), waiting(2, 8, 20)], [], at(9, 0))
    assert places[1].estimated_start_at == at(9, 0)
