"""Latest-frame capture with reconnect and threaded bufferless support.

Supports both direct HTTP MJPEG streams (via robust urllib JPEG boundary parsing)
and local video files / webcams (via OpenCV VideoCapture).
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from typing import Any
import urllib.request

LOGGER = logging.getLogger(__name__)


class VideoCaptureStream:
    """Read a stream or file with zero-latency bufferless background capture."""

    def __init__(
        self,
        source: str | None = None,
        reconnect_delay_seconds: float = 0.5,
        threaded: bool | None = None,
    ) -> None:
        self.source = source or os.getenv("VIDEO_FILE") or os.getenv("CAM_STREAM_URL")
        if not self.source:
            raise ValueError("Set CAM_STREAM_URL or VIDEO_FILE")
        self.reconnect_delay_seconds = reconnect_delay_seconds
        self._is_http = isinstance(self.source, str) and (
            self.source.startswith("http://") or self.source.startswith("https://")
        )
        self.threaded = self._is_http if threaded is None else threaded
        self._capture: Any | None = None
        self._http_socket: socket.socket | None = None
        self._latest_frame: Any | None = None
        self._last_frame_time: float = 0.0
        self._condition = threading.Condition()
        self._lock = self._condition
        self._frame_id: int = 0
        self._last_read_id: int = -1
        self._running = False
        self._thread: threading.Thread | None = None

    def _connect_http(self) -> bool:
        """Open an HTTP/HTTPS MJPEG stream via direct TCP socket."""
        self.close()
        try:
            import urllib.parse
            url = str(self.source)
            parsed = urllib.parse.urlsplit(url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            path = parsed.path or "/"
            if not path:
                path = "/"
            if parsed.query:
                path += "?" + parsed.query

            sock = socket.create_connection((host, port), timeout=5.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if parsed.scheme == "https":
                import ssl
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=host)

            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                f"User-Agent: PostureAI-Vision/1.0\r\n"
                f"Accept: multipart/x-mixed-replace, image/jpeg, */*\r\n\r\n"
            )
            sock.sendall(req.encode("ascii"))
            sock.settimeout(6.0)
            self._http_socket = sock
            # Bound the initial wait too, in case the camera accepts TCP without sending frames.
            self._last_frame_time = time.time()
            LOGGER.info("Connected to HTTP video stream: %s", self.source)
            self._running = True
            if self.threaded:
                self._thread = threading.Thread(target=self._worker_http, daemon=True)
                self._thread.start()
            return True
        except Exception as exc:
            LOGGER.warning("Unable to connect to HTTP video stream (%s): %s", self.source, exc)
            self.close()
            return False

    def _worker_http(self) -> None:
        """Background thread reading JPEG frames from HTTP stream via direct socket."""
        try:
            import cv2
            import numpy as np
        except ImportError:
            LOGGER.error("cv2 and numpy required for decoding HTTP MJPEG stream")
            return

        sock = self._http_socket
        buf = bytearray()
        while self._running and sock is not None:
            try:
                chunk = sock.recv(8192)
                if not chunk:
                    LOGGER.debug("HTTP stream socket closed by peer")
                    break
                buf += chunk
                while True:
                    a = buf.find(b"\xff\xd8")
                    if a == -1:
                        buf = buf[-1:]
                        break
                    if a > 0:
                        buf = buf[a:]
                    b = buf.find(b"\xff\xd9")
                    if b == -1:
                        break
                    jpg_bytes = buf[: b + 2]
                    buf = buf[b + 2 :]
                    frame = cv2.imdecode(
                        np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR
                    )
                    if frame is not None:
                        now = time.time()
                        with self._condition:
                            self._latest_frame = frame
                            self._frame_id += 1
                            self._last_frame_time = now
                            self._condition.notify_all()
            except (socket.timeout, TimeoutError):
                now = time.time()
                with self._condition:
                    last_time = self._last_frame_time
                if last_time > 0 and (now - last_time > 15.0):
                    LOGGER.debug("HTTP stream socket timed out (>15s without frame)")
                    break
                continue
            except OSError as exc:
                if not self._running or getattr(exc, "errno", None) == 9:
                    break
                LOGGER.debug("HTTP stream socket error: %s", exc)
                break
            except Exception as exc:
                if not self._running:
                    break
                LOGGER.debug("HTTP stream socket error: %s", exc)
                break

        with self._condition:
            self._condition.notify_all()

    def _connect_cv(self) -> bool:
        """Open a video capture device or local file via OpenCV."""
        try:
            import cv2
        except ImportError as error:
            raise RuntimeError("opencv-python is required for capture") from error
        self.close()
        source = int(self.source) if str(self.source).isdigit() else self.source
        self._capture = cv2.VideoCapture(source)
        if self._capture.isOpened():
            if hasattr(self._capture, "set"):
                try:
                    self._capture.set(getattr(cv2, "CAP_PROP_BUFFERSIZE", 38), 1)
                except Exception:
                    pass
            LOGGER.info("Connected to video source")
            self._running = True
            return True
        LOGGER.warning("Unable to connect to video source; retrying")
        self.close()
        return False

    def _connect(self) -> bool:
        if self._is_http:
            return self._connect_http()
        return self._connect_cv()

    def read(self) -> Any | None:
        """Return a new frame, reconnecting after a failed read."""
        if self._is_http:
            if not self._running and not self._connect_http():
                time.sleep(self.reconnect_delay_seconds)
                return None

            if self.threaded:
                with self._condition:
                    # If worker thread died or disconnected, reconnect immediately
                    if self._thread is None or not self._thread.is_alive():
                        LOGGER.warning("Video stream worker disconnected; reconnecting")
                        self.close()
                        if self._connect_http():
                            time.sleep(0.05)
                        return None

                    # If background worker hasn't produced a fresh frame yet, wait up to 1.5s
                    if self._latest_frame is None or self._frame_id == self._last_read_id:
                        self._condition.wait(timeout=1.5)

                    now = time.time()
                    last_time = self._last_frame_time
                    # If worker hasn't received any frame for > 15.0s, reconnect
                    if last_time > 0 and (now - last_time > 15.0):
                        LOGGER.warning("Video stream stale for >15s; reconnecting")
                        self.close()
                        if self._connect_http():
                            time.sleep(0.05)
                        return None

                    if self._latest_frame is not None and self._frame_id != self._last_read_id:
                        self._last_read_id = self._frame_id
                        return self._latest_frame

                return None

            # Non-threaded HTTP fallback
            if self._http_response is None:
                return None
            try:
                import cv2
                import numpy as np
                stream_bytes = b""
                start_read = time.time()
                while time.time() - start_read < 2.0:
                    chunk = self._http_response.read(4096)
                    if chunk:
                        stream_bytes += chunk
                        a = stream_bytes.find(b"\xff\xd8")
                        b = stream_bytes.find(b"\xff\xd9")
                        if a != -1 and b != -1 and b > a:
                            jpg_bytes = stream_bytes[a : b + 2]
                            return cv2.imdecode(np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            except Exception:
                pass
            return None

        # Non-HTTP (local files, webcams, mock devices) via OpenCV:
        if self._capture is None and not self._connect_cv():
            time.sleep(self.reconnect_delay_seconds)
            return None

        success, frame = self._capture.read()
        if success:
            return frame

        LOGGER.warning("Video read failed; reconnecting")
        if self._connect_cv():
            success, frame = self._capture.read()
            if success:
                return frame
        time.sleep(self.reconnect_delay_seconds)
        return None

    def close(self) -> None:
        self._running = False
        with self._condition:
            self._condition.notify_all()
        if self._http_socket is not None:
            try:
                self._http_socket.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                self._http_socket.close()
            except Exception:
                pass
            self._http_socket = None
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None
        if self._capture is not None:
            self._capture.release()
            self._capture = None
        with self._condition:
            self._latest_frame = None
            self._last_frame_time = 0.0
            self._frame_id = 0
            self._last_read_id = -1
