"""Bound in-flight report requests and log aggregate request outcomes."""

import logging
from time import monotonic
from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("uvicorn.error")


class ReportRequestMiddleware:
    """Keep the limit active until a streamed response has finished."""

    def __init__(self, app: ASGIApp, limit: int, hsts: bool = False) -> None:
        self.app = app
        self.limit = limit
        self.active = 0
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        started = monotonic()
        scope.setdefault("state", {})["request_started"] = started
        scope["state"]["request_id"] = request_id
        status = 500
        response_started = False

        async def track(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode("ascii")),
                    (b"x-oikko-concurrency-limit", str(self.limit).encode("ascii")),
                    (
                        b"x-oikko-concurrency-remaining",
                        str(max(0, self.limit - self.active)).encode("ascii"),
                    ),
                ]
            await send(message)

        if self.active >= self.limit:
            headers = {"Retry-After": "2", "Cache-Control": "no-store"}
            if self.hsts and scope["scheme"] == "https":
                headers["Strict-Transport-Security"] = "max-age=31536000"
            response = JSONResponse(
                {"detail": "Report service busy", "request_id": request_id},
                status_code=503,
                headers=headers,
            )
            await response(scope, receive, track)
            logger.warning("report_overloaded request_id=%s limit=%d", request_id, self.limit)
            return

        self.active += 1
        try:
            await self.app(scope, receive, track)
        except Exception as error:
            logger.error(
                "api_request_failed request_id=%s error_type=%s response_started=%s",
                request_id,
                type(error).__name__,
                response_started,
            )
            if response_started:
                # A response that is already streaming cannot be replaced with JSON.
                raise RuntimeError(f"API response interrupted, request {request_id}") from None
            response = JSONResponse(
                {"detail": "The service could not complete the request", "request_id": request_id},
                status_code=500,
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, track)
        finally:
            self.active -= 1
            logger.info(
                "report_request request_id=%s status=%d elapsed_ms=%d",
                request_id,
                status,
                int((monotonic() - started) * 1000),
            )
