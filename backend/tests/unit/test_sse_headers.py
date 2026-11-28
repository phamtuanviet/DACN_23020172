"""Luồng SSE không bị proxy nén giữ lại (app/core/sse.py): đúng một header Cache-Control có
no-transform; response khác giữ nguyên header."""

from collections.abc import AsyncIterable

from fastapi import FastAPI
from fastapi.sse import EventSourceResponse, ServerSentEvent
from httpx import ASGITransport, AsyncClient

from app.core.sse import NoTransformSSEMiddleware


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(NoTransformSSEMiddleware)

    @app.get("/stream", response_class=EventSourceResponse)
    async def stream() -> AsyncIterable[ServerSentEvent]:
        yield ServerSentEvent(event="ready", data={"ok": True})

    @app.get("/plain")
    async def plain() -> dict[str, bool]:
        return {"ok": True}

    return app


async def test_event_stream_asks_proxies_not_to_compress() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        response = await client.get("/stream")
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers.get_list("cache-control") == ["no-cache, no-transform"]
    assert "event: ready" in response.text


async def test_other_responses_are_untouched() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        response = await client.get("/plain")
    assert "cache-control" not in response.headers
