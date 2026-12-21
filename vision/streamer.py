"""Lightweight embedded MJPEG HTTP stream server for live AI vision monitoring."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

LOGGER = logging.getLogger(__name__)


class _StreamHandler(BaseHTTPRequestHandler):
    """Serve MJPEG stream to web clients with CORS and graceful disconnect handling."""

    server: _StreamServer

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress routine per-frame HTTP access logs."""
        pass

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight requests."""
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_GET(self) -> None:
        # The dashboard adds a timestamp query parameter when it reconnects.
        url = urlsplit(self.path)
        path = url.path
        raw = parse_qs(url.query).get("view") == ["raw"]
        if raw and self.server.raw is None:
            self.send_error(404)
            return
        channel = self.server.raw if raw else self.server.annotated
        if path in ("/video", "/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.end_headers()

            with channel.condition:
                channel.active_clients += 1

            last_sent_id = -1
            try:
                while getattr(self.server, "is_running", True):
                    jpeg_bytes, frame_id = channel.get_latest_frame(last_sent_id)
                    if jpeg_bytes is None:
                        continue
                    last_sent_id = frame_id
                    part = (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(jpeg_bytes)).encode("ascii") + b"\r\n\r\n"
                        + jpeg_bytes + b"\r\n"
                    )
                    self.wfile.write(part)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                LOGGER.debug("Stream client disconnected: %s", self.client_address)
            except Exception as exc:  # pylint: disable=broad-except
                LOGGER.debug("Stream error for client %s: %s", self.client_address, exc)
            finally:
                with channel.condition:
                    channel.active_clients -= 1
            return

        if path in ("/", "/index.html"):
            body = (
                b"<!doctype html><html><head><title>AI Vision Stream</title></head>"
                b"<body style='background:#0b0f19;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;'>"
                b"<img src='/video' style='max-width:96%;max-height:96%;border-radius:12px;border:2px solid #243550;'>"
                b"</body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return

        if path in ("/health", "/status"):
            fps = channel.get_fps()
            stream_path = "/video?view=raw" if raw else "/video"
            body = (
                f'{{"status":"ok","stream":"{stream_path}","fps":{fps:.1f},"active_clients":{channel.active_clients}}}'
            ).encode("ascii")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


class _FrameChannel:
    """Latest JPEG and throughput for one view, held in memory."""

    def __init__(self) -> None:
        self.condition = threading.Condition()
        self._latest_jpeg: bytes | None = None
        self._frame_id: int = 0
        self.active_clients: int = 0
        self._frame_count: int = 0
        self._last_fps_time: float = time.time()
        self._current_fps: float = 0.0

    def set_frame(self, jpeg_bytes: bytes) -> None:
        with self.condition:
            self._latest_jpeg = jpeg_bytes
            self._frame_id += 1
            self._frame_count += 1
            now = time.time()
            elapsed = now - self._last_fps_time
            if elapsed >= 1.0:
                self._current_fps = round(self._frame_count / elapsed, 1)
                self._frame_count = 0
                self._last_fps_time = now
            self.condition.notify_all()

    def needs_frame(self) -> bool:
        with self.condition:
            return self.active_clients > 0 or self._latest_jpeg is None

    def get_fps(self) -> float:
        with self.condition:
            now = time.time()
            if now - self._last_fps_time > 2.0 and self._frame_count == 0:
                return 0.0
            return self._current_fps

    def get_latest_frame(self, last_sent_id: int, timeout: float = 1.0) -> tuple[bytes | None, int]:
        with self.condition:
            if not self.condition.wait_for(lambda: self._frame_id != last_sent_id and self._latest_jpeg is not None, timeout):
                return None, last_sent_id
            return self._latest_jpeg, self._frame_id

    def clear(self) -> None:
        """Drop the buffered image and wake readers so stale frames are not reused."""
        with self.condition:
            self._latest_jpeg = None
            self._frame_id += 1
            self.condition.notify_all()


class _StreamServer(ThreadingHTTPServer):
    """Serve annotated and local raw views on the same HTTP server."""

    def __init__(self, server_address: tuple[str, int]) -> None:
        super().__init__(server_address, _StreamHandler)
        self.annotated = _FrameChannel()
        self.raw = _FrameChannel() if self.server_address[0] == "127.0.0.1" else None
        self.is_running = True


class MjpegStreamer:
    """Embedded MJPEG HTTP streaming server for real-time annotated frame monitoring."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8081, jpeg_quality: int = 55) -> None:
        self.host = host
        self.port = port
        self.jpeg_quality = jpeg_quality
        self.server: _StreamServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the background HTTP stream server."""
        if self.server is not None:
            return
        self.server = _StreamServer((self.host, self.port))
        # Obtain assigned port if port was 0
        self.port = self.server.server_port
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        LOGGER.info("AI Vision MJPEG streamer started at http://%s:%d/video", self.host, self.port)

    def update_frame(self, frame: Any, *, raw: bool = False) -> None:
        """Encode and broadcast a new BGR video frame to connected MJPEG clients."""
        if self.server is None or frame is None or cv2 is None:
            return
        channel = self.server.raw if raw else self.server.annotated
        if channel is None or not channel.needs_frame():
            return
        success, buffer = cv2.imencode(
            ".jpg",
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality],
        )
        if success:
            channel.set_frame(buffer.tobytes())

    def clear_frames(self) -> None:
        """Discard buffered raw and annotated frames across a run-state change."""
        if self.server is None:
            return
        self.server.annotated.clear()
        if self.server.raw is not None:
            self.server.raw.clear()

    def close(self) -> None:
        """Stop server and release socket."""
        if self.server is not None:
            self.server.is_running = False
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        LOGGER.info("AI Vision MJPEG streamer closed")
