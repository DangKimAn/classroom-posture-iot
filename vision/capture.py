"""Latest-frame capture with reconnect and threaded bufferless support.

Supports both direct HTTP MJPEG streams (via robust urllib JPEG boundary parsing)
and local video files / webcams (via OpenCV VideoCapture).
"""

from __future__ import annotations

import logging
import os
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
        self._http_response: Any | None = None
        self._latest_frame: Any | None = None
        self._last_frame_time: float = 0.0
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None

    def _connect_http(self) -> bool:
        """Open an HTTP/HTTPS MJPEG stream via urllib."""
        self.close()
        try:
            req = urllib.request.Request(
                str(self.source),
                headers={"User-Agent": "PostureMonitor/1.0", "Accept": "*/*"},
            )
            resp = urllib.request.urlopen(req, timeout=5.0)
            self._http_response = resp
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
        """Background thread reading JPEG frames from HTTP MJPEG stream without FFmpeg."""
        try:
            import cv2
            import numpy as np
        except ImportError:
            LOGGER.error("cv2 and numpy required for decoding HTTP MJPEG stream")
            return

        stream_bytes = b""
        resp = self._http_response
        while self._running and resp is not None:
            try:
                chunk = resp.read(4096)
                if not chunk:
                    time.sleep(0.01)
                    continue
                stream_bytes += chunk
                while True:
                    a = stream_bytes.find(b"\xff\xd8")
                    b = stream_bytes.find(b"\xff\xd9")
                    if a != -1 and b != -1 and b > a:
                        jpg_bytes = stream_bytes[a : b + 2]
                        stream_bytes = stream_bytes[b + 2 :]
                        frame = cv2.imdecode(
                            np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR
                        )
                        if frame is not None:
                            now = time.time()
                            with self._lock:
                                self._latest_frame = frame
                                self._last_frame_time = now
                    else:
                        if len(stream_bytes) > 200000:
                            # Discard accumulated stale buffer if boundary wasn't found
                            stream_bytes = stream_bytes[-32768:]
                        break
            except Exception as exc:
                LOGGER.debug("HTTP stream read error: %s", exc)
                time.sleep(0.05)
                break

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
                # Wait briefly on initial warm-up for background worker to populate first frame
                if self._latest_frame is None:
                    start_wait = time.time()
                    while time.time() - start_wait < 1.0:
                        with self._lock:
                            if self._latest_frame is not None:
                                return self._latest_frame
                        time.sleep(0.02)

                with self._lock:
                    frame = self._latest_frame
                    last_time = self._last_frame_time

                # If worker hasn't received a frame for > 3.0s, reconnect
                now = time.time()
                if last_time > 0 and (now - last_time > 3.0):
                    LOGGER.warning("Video stream stale for >3s; reconnecting")
                    self.close()
                    if self._connect_http():
                        time.sleep(0.05)
                    return None

                return frame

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
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None
        if self._http_response is not None:
            try:
                self._http_response.close()
            except Exception:
                pass
            self._http_response = None
        if self._capture is not None:
            self._capture.release()
            self._capture = None
        with self._lock:
            self._latest_frame = None
            self._last_frame_time = 0.0
