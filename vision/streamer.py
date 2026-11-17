"""Lightweight embedded MJPEG HTTP stream server for live AI vision monitoring."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import threading
import time
from typing import Any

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
        if self.path in ("/video", "/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.end_headers()

            with self.server._condition:
                self.server.active_clients += 1

            last_sent_id = -1
            try:
                while getattr(self.server, "is_running", True):
                    jpeg_bytes, frame_id = self.server.get_latest_frame(last_sent_id, timeout=1.0)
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
                with self.server._condition:
                    self.server.active_clients = max(0, self.server.active_clients - 1)
            return

        if self.path in ("/", "/index.html"):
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

        if self.path in ("/health", "/status"):
            fps = self.server.get_fps()
            body = (
                f'{{"status":"ok","stream":"/video","fps":{fps:.1f},"active_clients":{self.server.active_clients}}}'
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


class _StreamServer(ThreadingHTTPServer):
    """Thread-safe HTTP server maintaining latest JPEG frame in memory."""

    def __init__(self, server_address: tuple[str, int]) -> None:
        super().__init__(server_address, _StreamHandler)
        self._condition = threading.Condition()
        self._latest_jpeg: bytes | None = None
        self._frame_id: int = 0
        self.is_running: bool = True
        self.active_clients: int = 0
        self._frame_count: int = 0
        self._last_fps_time: float = time.time()
        self._current_fps: float = 0.0

    def set_frame(self, jpeg_bytes: bytes) -> None:
        with self._condition:
            self._latest_jpeg = jpeg_bytes
            self._frame_id += 1
            self._frame_count += 1
            now = time.time()
            elapsed = now - self._last_fps_time
            if elapsed >= 1.0:
                self._current_fps = round(self._frame_count / elapsed, 1)
                self._frame_count = 0
                self._last_fps_time = now
            self._condition.notify_all()

    def get_fps(self) -> float:
        with self._condition:
            now = time.time()
            if now - self._last_fps_time > 2.0 and self._frame_count == 0:
                return 0.0
            return self._current_fps

    def get_latest_frame(self, last_sent_id: int, timeout: float = 1.0) -> tuple[bytes | None, int]:
        with self._condition:
            if self._frame_id == last_sent_id:
                self._condition.wait(timeout=timeout)
            return self._latest_jpeg, self._frame_id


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

    def update_frame(self, frame: Any) -> None:
        """Encode and broadcast a new BGR video frame to connected MJPEG clients."""
        if self.server is None or frame is None or cv2 is None:
            return
        if self.server.active_clients <= 0 and self.server._latest_jpeg is not None:
            return
        success, buffer = cv2.imencode(
            ".jpg",
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality],
        )
        if success:
            self.server.set_frame(buffer.tobytes())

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
