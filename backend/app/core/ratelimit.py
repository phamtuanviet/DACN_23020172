"""Giới hạn tốc độ bằng slowapi, bộ đếm lưu ở Valkey (TD-09, NFR-07).

- Đăng nhập: 10 lần/phút/IP; đăng ký 5 lần/phút/IP (tạo tài khoản rác, tốn CPU băm mật khẩu);
  refresh 60 lần/phút/IP; đổi mật khẩu 5 lần/phút/IP (chặn đoán mật khẩu cũ bằng token bị lộ).
- IP thật lấy từ `request.client`: ở staging/production Uvicorn chạy `--proxy-headers` sau Caddy;
  Caddy chỉ tin IP của Cloudflare và ghi đè `X-Forwarded-For` bằng IP thật, nên client không giả
  được IP để lách giới hạn (docs mục 11.3).
- Valkey lỗi thì không chặn người dùng (swallow_errors) mà tạm đếm trong bộ nhớ tiến trình.
- Đặt, đổi, hủy lịch (cả xác nhận đề xuất của Agent), gửi đánh giá và các thao tác ghi của danh
  sách chờ (đăng ký, hủy chờ, đặt hoặc bỏ qua lời mời): chung một bộ đếm 10 lần/phút/người dùng
  (mỗi lần sinh email; chặn spam email và dò id).
- Trang xác nhận tham dự mở từ email (P3, không cần đăng nhập): chung một bộ đếm 20 lần/phút/IP,
  làm chậm việc dò token.
- Vượt giới hạn: slowapi ném RateLimitExceeded (HTTP 429), handler chung đổi thành `RATE_LIMITED`.

Còn lại: giới hạn API chung 300 lần/phút/người dùng cho mọi endpoint cần đăng nhập.
"""

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import get_settings

LOGIN_LIMIT = "10/minute"
REGISTER_LIMIT = "5/minute"
REFRESH_LIMIT = "60/minute"
PASSWORD_CHANGE_LIMIT = "5/minute"
APPOINTMENT_WRITE_LIMIT = "10/minute"
ATTENDANCE_LIMIT = "20/minute"  # P3: trang xác nhận tham dự mở từ email, không cần đăng nhập
DISPLAY_LIMIT = "60/minute"  # P3: màn hình chờ công khai (tải lại 10 giây một lần khi mất SSE)


def user_or_ip(request: Request) -> str:
    """Khóa đếm theo người dùng đã xác thực (`get_current_user` ghi vào request.state), không có
    thì theo IP. slowapi kiểm giới hạn sau khi FastAPI đã chạy xong dependency xác thực."""
    user_id = getattr(request.state, "user_id", None)
    return f"user:{user_id}" if user_id is not None else get_remote_address(request)


limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=get_settings().valkey_url.get_secret_value(),
    strategy="moving-window",  # "10 lần trong 60 giây gần nhất", không reset đột ngột ở đầu phút
    key_prefix="ratelimit",
    swallow_errors=True,
    in_memory_fallback_enabled=True,
)

# slowapi mặc định đếm theo URL, nên route có id (…/{id}/cancel) sẽ có bộ đếm riêng cho từng lịch
# và người dùng đổi id là lách được. `scope` cố định gom mọi thao tác ghi lịch về một bộ đếm.
appointment_write_limit = limiter.shared_limit(
    APPOINTMENT_WRITE_LIMIT, scope="appointment-write", key_func=user_or_ip
)

attendance_limit = limiter.shared_limit(ATTENDANCE_LIMIT, scope="attendance")
display_limit = limiter.limit(DISPLAY_LIMIT)
