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

HTTP_CONNECT_TIMEOUT_SECONDS = 5.0
HTTP_READ_TIMEOUT_SECONDS = 2.0
# Large enough for a high-quality camera frame, while preventing a malformed
# multipart response from consuming memory without bound.
HTTP_BUFFER_MAX_BYTES = 16 * 1024 * 1024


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
        self._http_buffer = bytearray()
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
        sock: socket.socket | None = None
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

            sock = socket.create_connection((host, port), timeout=HTTP_CONNECT_TIMEOUT_SECONDS)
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
            # Keep the socket timeout no longer than one synchronous read.  A
            # non-threaded caller must not wait longer than its read deadline.
            sock.settimeout(HTTP_READ_TIMEOUT_SECONDS)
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
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._mark_http_disconnected()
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
                self._append_http_chunk(buf, chunk)
                while True:
                    jpg_bytes = self._pop_jpeg(buf)
                    if jpg_bytes is None:
                        break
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

        # A worker can outlive a timed close while it unwinds from recv().  Only
        # release state when this is still the active connection, so it cannot
        # close or mark a newer reconnect as failed.
        was_current = self._close_http_socket(expected=sock)
        if was_current:
            with self._condition:
                self._running = False
                self._condition.notify_all()
        else:
            with self._condition:
                self._condition.notify_all()

    @staticmethod
    def _pop_jpeg(buffer: bytearray) -> bytes | None:
        """Remove and return one complete JPEG from an MJPEG byte buffer."""
        start = buffer.find(b"\xff\xd8")
        if start == -1:
            if len(buffer) > 1:
                del buffer[:-1]
            return None
        if start:
            del buffer[:start]
        end = buffer.find(b"\xff\xd9", 2)
        if end == -1:
            return None
        jpeg = bytes(buffer[: end + 2])
        del buffer[: end + 2]
        return jpeg

    @staticmethod
    def _append_http_chunk(buffer: bytearray, chunk: bytes) -> None:
        """Append stream data while bounding incomplete MJPEG data in memory."""
        buffer.extend(chunk)
        if len(buffer) > HTTP_BUFFER_MAX_BYTES:
            LOGGER.warning(
                "Discarding oversized incomplete HTTP MJPEG buffer (%d bytes)", len(buffer)
            )
            del buffer[:-HTTP_BUFFER_MAX_BYTES]

    def _close_http_socket(self, expected: socket.socket | None = None) -> bool:
        """Close the HTTP socket without joining a possible worker thread."""
        with self._condition:
            if expected is not None and self._http_socket is not expected:
                return False
            sock = self._http_socket
            self._http_socket = None
        if sock is None:
            return False
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass
        return True

    def _mark_http_disconnected(self) -> None:
        """Release a failed synchronous HTTP connection so the next read reconnects."""
        self._running = False
        self._close_http_socket()
        self._http_buffer.clear()

    def _read_http_frame(self, timeout_seconds: float = HTTP_READ_TIMEOUT_SECONDS) -> Any | None:
        """Read one frame synchronously from the already connected HTTP socket."""
        try:
            import cv2
            import numpy as np
        except ImportError:
            LOGGER.error("cv2 and numpy required for decoding HTTP MJPEG stream")
            return None

        sock = self._http_socket
        if sock is None:
            return None
        deadline = time.monotonic() + timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            jpg_bytes = self._pop_jpeg(self._http_buffer)
            if jpg_bytes is not None:
                frame = cv2.imdecode(np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
                if frame is not None:
                    self._last_frame_time = time.time()
                    return frame
                continue
            try:
                # A peer sending a byte just before its previous timeout must
                # not extend this call indefinitely.  Recalculate the socket
                # timeout from the absolute deadline before every recv().
                sock.settimeout(remaining)
                chunk = sock.recv(8192)
            except (socket.timeout, TimeoutError):
                LOGGER.debug("HTTP stream read timed out")
                self._mark_http_disconnected()
                return None
            except OSError as exc:
                if self._running:
                    LOGGER.debug("HTTP stream socket error: %s", exc)
                self._mark_http_disconnected()
                return None
            if not chunk:
                LOGGER.debug("HTTP stream socket closed by peer")
                self._mark_http_disconnected()
                return None
            self._append_http_chunk(self._http_buffer, chunk)
        return None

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
                    worker_disconnected = self._thread is None or not self._thread.is_alive()

                # Do not join a worker while holding its condition lock: an
                # in-flight worker may need that lock to publish its final frame.
                if worker_disconnected:
                    LOGGER.warning("Video stream worker disconnected; reconnecting")
                    self.close()
                    if self._connect_http():
                        time.sleep(0.05)
                    return None

                with self._condition:
                    # If background worker hasn't produced a fresh frame yet, wait up to 1.5s
                    if self._latest_frame is None or self._frame_id == self._last_read_id:
                        self._condition.wait(timeout=1.5)

                    now = time.time()
                    last_time = self._last_frame_time
                    stream_stale = last_time > 0 and (now - last_time > 15.0)
                    if not stream_stale and self._latest_frame is not None and self._frame_id != self._last_read_id:
                        self._last_read_id = self._frame_id
                        return self._latest_frame

                if stream_stale:
                    LOGGER.warning("Video stream stale for >15s; reconnecting")
                    self.close()
                    if self._connect_http():
                        time.sleep(0.05)
                    return None

                return None

            return self._read_http_frame()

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
        self._close_http_socket()
        self._http_buffer.clear()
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
