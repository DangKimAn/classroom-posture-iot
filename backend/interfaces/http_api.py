"""HTTP API (thư viện chuẩn): định tuyến, đọc tham số, trả JSON và mã lỗi.

Thêm endpoint mới: viết một hàm route nhận `params` và trả dữ liệu JSON-able,
rồi đăng ký vào `ROUTES`. Hàm route chỉ gọi domain (kiểm tra tham số) và service.
"""

from datetime import datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qs, urlsplit

from backend.config import DEFAULT_API_DB_CONNECT_TIMEOUT
from backend.domain.query import parse_event_query
from backend.services import event_query_service
from backend.services.vision_control_service import VALID_ACTIONS, publish_vision_control

Params = Mapping[str, Sequence[str]]


def _json_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


def route_latest_events(
    _params: Params, connect_timeout: int = DEFAULT_API_DB_CONNECT_TIMEOUT
) -> Any:
    return event_query_service.get_latest_events(connect_timeout)


def route_events(
    params: Params, connect_timeout: int = DEFAULT_API_DB_CONNECT_TIMEOUT
) -> Any:
    return event_query_service.search_events(parse_event_query(params), connect_timeout)


def route_vision_status(
    _params: Params, connect_timeout: int = DEFAULT_API_DB_CONNECT_TIMEOUT
) -> Any:
    return event_query_service.get_vision_status(connect_timeout)


ROUTES: dict[str, Callable[[Params, int], Any]] = {
    "/api/events/latest": route_latest_events,
    "/api/events": route_events,
    "/api/status/vision": route_vision_status,
}
POST_ROUTES = {"/api/vision/control"}
MAX_CONTROL_REQUEST_BYTES = 1024
CONTROL_TOKEN_HEADER = "X-Vision-Control-Token"


def route_vision_control(payload: Any) -> dict[str, Any]:
    """Validate and publish one start/stop command without exposing broker details."""
    if not isinstance(payload, dict) or set(payload) != {"action"}:
        raise ValueError("control payload must contain only action")
    action = payload["action"]
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        raise ValueError("action must be 'start' or 'stop'")
    return {"accepted": True, "action": action, "command_id": publish_vision_control(action)}


class ApiHandler(BaseHTTPRequestHandler):
    def _send(
        self,
        status: int,
        data: object,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        body = json.dumps(data, ensure_ascii=False, default=_json_value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _handle_unsupported_method(self) -> None:
        path = urlsplit(self.path).path
        if path not in ROUTES and path not in POST_ROUTES:
            self._send(404, {"error": "Not found"})
            return
        allowed = "GET, POST" if path in ROUTES and path in POST_ROUTES else "POST" if path in POST_ROUTES else "GET"
        self._send(
            405,
            {"error": "Method not allowed"},
            {"Allow": allowed},
        )

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=False)
        try:
            route = ROUTES.get(parsed.path)
            if route is None:
                if parsed.path in POST_ROUTES:
                    self._send(405, {"error": "Method not allowed"}, {"Allow": "POST"})
                    return
                self._send(404, {"error": "Not found"})
                return
            connect_timeout = getattr(
                self.server, "db_connect_timeout", DEFAULT_API_DB_CONNECT_TIMEOUT
            )
            self._send(200, route(params, connect_timeout))
        except (ValueError, IndexError):
            self._send(400, {"error": "Invalid query parameters"})
        except Exception as exc:
            print(f"[api] request failed: {type(exc).__name__}")
            self._send(503, {"error": "Service temporarily unavailable"})

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path not in POST_ROUTES:
            self._send(404, {"error": "Not found"})
            return
        expected_token = os.getenv("VISION_CONTROL_TOKEN", "")
        provided_token = self.headers.get(CONTROL_TOKEN_HEADER, "")
        if len(expected_token) < 32 or expected_token.startswith("replace_"):
            self._send(503, {"error": "Vision control is not configured"})
            return
        if not provided_token or not hmac.compare_digest(provided_token, expected_token):
            self._send(401, {"error": "Unauthorized"})
            return
        if self.headers.get_content_type() != "application/json":
            self._send(415, {"error": "Content-Type must be application/json"})
            return
        try:
            content_length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            content_length = -1
        if not 1 <= content_length <= MAX_CONTROL_REQUEST_BYTES:
            self._send(413 if content_length > MAX_CONTROL_REQUEST_BYTES else 400, {"error": "Invalid request size"})
            return
        try:
            payload = json.loads(self.rfile.read(content_length))
            result = route_vision_control(payload)
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"error": "Invalid control request"})
            return
        except Exception as exc:
            print(f"[api] vision control failed: {type(exc).__name__}")
            self._send(503, {"error": "Vision control unavailable"})
            return
        self._send(202, result)

    def do_PUT(self) -> None:
        self._handle_unsupported_method()

    def do_PATCH(self) -> None:
        self._handle_unsupported_method()

    def do_DELETE(self) -> None:
        self._handle_unsupported_method()

    def do_OPTIONS(self) -> None:
        self._handle_unsupported_method()

    def log_message(self, fmt: str, *args: object) -> None:
        # Avoid logging query values that could contain identifying data.
        print(f"[api] {self.address_string()} {self.command} {urlsplit(self.path).path}")


def serve(
    host: str,
    port: int,
    db_connect_timeout: int = DEFAULT_API_DB_CONNECT_TIMEOUT,
) -> None:
    """Serve the API until interrupted."""
    server = ThreadingHTTPServer((host, port), ApiHandler)
    server.db_connect_timeout = db_connect_timeout
    print(f"[api] listening on {host}:{port}; database=PostgreSQL")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
