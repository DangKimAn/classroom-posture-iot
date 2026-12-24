import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vision import capture as capture_module
from vision.capture import VideoCaptureStream


class _SocketWithOneFrame:
    def __init__(self) -> None:
        self.calls = 0
        self.timeouts = []

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)

    def recv(self, _size: int) -> bytes:
        self.calls += 1
        if self.calls == 1:
            return b"multipart headers\r\n\r\n\xff\xd8frame\xff\xd9"
        raise socket.timeout()


class _TimeoutSocket:
    def __init__(self) -> None:
        self.closed = False
        self.shutdown_called = False
        self.timeouts = []

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)

    def recv(self, _size: int) -> bytes:
        raise socket.timeout()

    def shutdown(self, _how: int) -> None:
        self.shutdown_called = True

    def close(self) -> None:
        self.closed = True


class _ConnectSocket:
    def __init__(self) -> None:
        self.timeouts = []
        self.request = b""
        self.closed = False

    def setsockopt(self, *_args) -> None:
        pass

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)

    def sendall(self, request: bytes) -> None:
        self.request = request

    def shutdown(self, _how: int) -> None:
        pass

    def close(self) -> None:
        self.closed = True


def test_non_threaded_http_capture_reads_from_connected_socket(monkeypatch):
    frame = object()
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1, imdecode=lambda _data, _flag: frame)
    fake_numpy = SimpleNamespace(uint8=object(), frombuffer=lambda data, dtype: data)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)

    capture = VideoCaptureStream("http://camera.test/stream", threaded=False)
    stream_socket = _SocketWithOneFrame()
    capture._running = True
    capture._http_socket = stream_socket

    assert capture.read() is frame
    assert stream_socket.calls == 1


def test_non_threaded_timeout_closes_connection_and_reconnects_next_read(monkeypatch):
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1, imdecode=lambda _data, _flag: None)
    fake_numpy = SimpleNamespace(uint8=object(), frombuffer=lambda data, dtype: data)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setattr(capture_module.time, "sleep", lambda _seconds: None)

    capture = VideoCaptureStream("http://camera.test/stream", threaded=False)
    stream_socket = _TimeoutSocket()
    capture._running = True
    capture._http_socket = stream_socket
    capture._http_buffer.extend(b"partial-frame")

    assert capture.read() is None
    assert capture._running is False
    assert capture._http_socket is None
    assert capture._http_buffer == bytearray()
    assert stream_socket.shutdown_called and stream_socket.closed

    reconnect = Mock(return_value=False)
    monkeypatch.setattr(capture, "_connect_http", reconnect)
    assert capture.read() is None
    reconnect.assert_called_once_with()


def test_http_connect_uses_bounded_read_timeout(monkeypatch):
    stream_socket = _ConnectSocket()
    create_connection = Mock(return_value=stream_socket)
    monkeypatch.setattr(capture_module.socket, "create_connection", create_connection)

    capture = VideoCaptureStream("http://camera.test/stream", threaded=False)

    assert capture._connect_http()
    assert create_connection.call_args.kwargs["timeout"] == capture_module.HTTP_CONNECT_TIMEOUT_SECONDS
    assert stream_socket.timeouts == [capture_module.HTTP_READ_TIMEOUT_SECONDS]
    assert b"GET /stream HTTP/1.1" in stream_socket.request
    capture.close()


def test_http_incomplete_buffer_is_bounded(monkeypatch):
    monkeypatch.setattr(capture_module, "HTTP_BUFFER_MAX_BYTES", 16)
    buffer = bytearray()

    VideoCaptureStream._append_http_chunk(buffer, b"x" * 32)

    assert len(buffer) == 16


def test_non_threaded_deadline_is_not_extended_by_drip_feed(monkeypatch):
    """Each recv gets only the remaining time before the absolute deadline."""

    class Clock:
        now = 0.0

        def monotonic(self) -> float:
            return self.now

    class DripSocket:
        def __init__(self, clock: Clock) -> None:
            self.clock = clock
            self.timeouts = []
            self.calls = 0

        def settimeout(self, value: float) -> None:
            self.timeouts.append(value)

        def recv(self, _size: int) -> bytes:
            self.calls += 1
            self.clock.now += 0.75
            return b"x"

    clock = Clock()
    stream_socket = DripSocket(clock)
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1, imdecode=lambda _data, _flag: None)
    fake_numpy = SimpleNamespace(uint8=object(), frombuffer=lambda data, dtype: data)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setattr(capture_module.time, "monotonic", clock.monotonic)

    capture = VideoCaptureStream("http://camera.test/stream", threaded=False)
    capture._running = True
    capture._http_socket = stream_socket

    assert capture._read_http_frame(timeout_seconds=2.0) is None
    assert stream_socket.calls == 3
    assert [round(value, 2) for value in stream_socket.timeouts] == [2.0, 1.25, 0.5]
    assert capture._http_socket is stream_socket


def test_http_connect_closes_socket_when_request_send_fails(monkeypatch):
    class SendFailureSocket(_ConnectSocket):
        def sendall(self, _request: bytes) -> None:
            raise OSError("simulated send failure")

    stream_socket = SendFailureSocket()
    monkeypatch.setattr(capture_module.socket, "create_connection", Mock(return_value=stream_socket))

    capture = VideoCaptureStream("http://camera.test/stream", threaded=False)

    assert capture._connect_http() is False
    assert stream_socket.closed
    assert capture._http_socket is None


def test_https_connect_closes_raw_socket_when_tls_handshake_fails(monkeypatch):
    class TlsFailureContext:
        def wrap_socket(self, _sock, **_kwargs):
            raise OSError("simulated TLS handshake failure")

    stream_socket = _ConnectSocket()
    monkeypatch.setattr(capture_module.socket, "create_connection", Mock(return_value=stream_socket))
    monkeypatch.setitem(
        sys.modules,
        "ssl",
        SimpleNamespace(create_default_context=lambda: TlsFailureContext()),
    )

    capture = VideoCaptureStream("https://camera.test/stream", threaded=False)

    assert capture._connect_http() is False
    assert stream_socket.closed
    assert capture._http_socket is None


def test_threaded_worker_releases_its_socket_after_eof(monkeypatch):
    frame = object()
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1, imdecode=lambda _data, _flag: frame)
    fake_numpy = SimpleNamespace(uint8=object(), frombuffer=lambda data, dtype: data)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)

    class EofSocket(_TimeoutSocket):
        def __init__(self) -> None:
            super().__init__()
            self.chunks = [b"headers\r\n\r\n\xff\xd8frame\xff\xd9", b""]

        def recv(self, _size: int) -> bytes:
            return self.chunks.pop(0)

    capture = VideoCaptureStream("http://camera.test/stream", threaded=True)
    stream_socket = EofSocket()
    capture._running = True
    capture._http_socket = stream_socket
    capture._thread = threading.Thread(target=capture._worker_http)
    capture._thread.start()
    capture._thread.join(timeout=1)

    assert not capture._thread.is_alive()
    assert capture._latest_frame is frame
    assert capture._running is False
    assert capture._http_socket is None
    assert stream_socket.shutdown_called and stream_socket.closed


def test_threaded_close_unblocks_worker_and_joins(monkeypatch):
    fake_cv2 = SimpleNamespace(IMREAD_COLOR=1, imdecode=lambda _data, _flag: None)
    fake_numpy = SimpleNamespace(uint8=object(), frombuffer=lambda data, dtype: data)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)

    class BlockingSocket(_TimeoutSocket):
        def __init__(self) -> None:
            super().__init__()
            self.entered_recv = threading.Event()
            self.unblocked = threading.Event()

        def recv(self, _size: int) -> bytes:
            self.entered_recv.set()
            self.unblocked.wait(timeout=1)
            return b""

        def shutdown(self, _how: int) -> None:
            super().shutdown(_how)
            self.unblocked.set()

    capture = VideoCaptureStream("http://camera.test/stream", threaded=True)
    stream_socket = BlockingSocket()
    capture._running = True
    capture._http_socket = stream_socket
    capture._thread = threading.Thread(target=capture._worker_http)
    capture._thread.start()
    assert stream_socket.entered_recv.wait(timeout=1)

    capture.close()

    assert capture._thread is None
    assert stream_socket.shutdown_called and stream_socket.closed


@pytest.mark.parametrize("threaded", [False, True])
def test_http_capture_decodes_split_jpeg_from_local_mjpeg_server(threaded):
    import cv2
    import numpy as np

    source = np.zeros((8, 12, 3), dtype=np.uint8)
    source[:, :] = (10, 200, 30)
    encoded, jpeg = cv2.imencode(".jpg", source)
    assert encoded

    class SplitMjpegHandler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args) -> None:
            pass

        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=test")
            self.end_headers()
            payload = b"--test\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg.tobytes() + b"\r\n"
            for index in range(0, len(payload), 7):
                self.wfile.write(payload[index:index + 7])
                self.wfile.flush()
                time.sleep(0.002)
            # Keep the response open long enough for the threaded reader to
            # publish the frame and block in recv, as a real MJPEG camera does.
            if threaded:
                time.sleep(0.2)

    server = ThreadingHTTPServer(("127.0.0.1", 0), SplitMjpegHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    capture = VideoCaptureStream(
        f"http://127.0.0.1:{server.server_port}/stream", threaded=threaded
    )
    try:
        frame = capture.read()
    finally:
        capture.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)

    assert frame is not None
    assert frame.shape == source.shape
