"""Job nền của module waitlist (chạy trong worker, docs mục 5.8, 10.5). Cả hai idempotent và giữ
khóa advisory, chạy nhiều replica worker vẫn an toàn."""

from app.core.clock import get_clock
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.modules.waitlist.service import Matcher


async def match_waitlist() -> None:
    """Mỗi 30 giây: hết hạn lời mời quá 15 phút, mời người chờ cho khung vừa trống (FR-WL-02)."""
    await Matcher(get_sessionmaker(), get_clock(), get_settings()).match_freed()


async def sweep_waitlist() -> None:
    """Mỗi 10 phút: kết thúc lượt chờ đã qua ngày cuối, dò khung cho lượt chờ chưa có lời mời."""
    await Matcher(get_sessionmaker(), get_clock(), get_settings()).sweep()
