"""Header cho luồng SSE đi qua proxy có nén (TD-34, docs mục 8.5).

Caddy (`encode zstd gzip`) và proxy của `next dev` nén gzip mọi response dạng text: sự kiện nhỏ nằm
trong bộ đệm của bộ nén tới khi luồng đóng, nên tín hiệu làm mới tới trễ cả chục phút. Cả hai bỏ
qua response có `Cache-Control: no-transform`. FastAPI đã đặt sẵn `Cache-Control: no-cache` cho
SSE và Caddy chỉ đọc header Cache-Control đầu tiên, nên middleware thay hẳn header đó thay vì thêm
một header nữa.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

SSE_CACHE_CONTROL = b"no-cache, no-transform"


class NoTransformSSEMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_untransformed(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                if any(
                    name.lower() == b"content-type" and value.startswith(b"text/event-stream")
                    for name, value in headers
                ):
                    message["headers"] = [
                        (name, value) for name, value in headers if name.lower() != b"cache-control"
                    ] + [(b"cache-control", SSE_CACHE_CONTROL)]
            await send(message)

        await self.app(scope, receive, send_untransformed)
