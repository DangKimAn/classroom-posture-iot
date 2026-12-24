from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MeterParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meters = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("role") == "meter":
            self.meters.append(attributes)


def test_empty_dashboard_meters_have_valid_nonzero_range():
    parser = MeterParser()
    parser.feed((ROOT / "web/index.html").read_text(encoding="utf-8"))
    assert parser.meters
    assert all(int(meter["aria-valuemax"]) >= 1 for meter in parser.meters)


def test_dynamic_lists_are_not_live_regions_but_status_is():
    markup = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert 'id="seat-map" class="seat-map" aria-live' not in markup
    assert 'id="history" class="event-list" aria-live' not in markup
    assert 'id="freshness-status" class="freshness-status" role="status" aria-live="polite"' in markup
    assert 'id="page-caption" aria-live="polite"' in markup


def test_dashboard_keeps_esp32_stream_controls_without_laptop_webcam():
    markup = (ROOT / "web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "web/app.js").read_text(encoding="utf-8")
    styles = (ROOT / "web/style.css").read_text(encoding="utf-8")

    assert 'id="camera-url"' in markup
    assert 'id="camera-start"' in markup
    assert 'id="camera-stop"' in markup
    assert 'id="camera-preview"' in markup
    assert "camera-laptop" not in markup + script
    assert "getUserMedia" not in script
    assert "camera-webcam" not in markup + script + styles
    assert ".camera-frame video" not in styles


def test_dashboard_cannot_export_camera_frames():
    markup = (ROOT / "web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "web/app.js").read_text(encoding="utf-8")
    exported_frame_apis = ("camera-snapshot", "ClipboardItem", "canvas.toBlob", ".download =")

    assert all(api not in markup + script for api in exported_frame_apis)


def test_dashboard_server_serves_no_camera_frame_export_controls():
    """Exercise the static dashboard through its local HTTP server."""
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen

    from web.app_web import DashboardHandler

    server = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        markup = urlopen(f"{base_url}/", timeout=2).read().decode("utf-8")
        script = urlopen(f"{base_url}/app.js", timeout=2).read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert "camera-snapshot" not in markup + script
    assert "ClipboardItem" not in markup + script
    assert "canvas.toBlob" not in markup + script


def test_camera_buttons_send_pipeline_control_through_same_origin_proxy():
    script = (ROOT / "web/app.js").read_text(encoding="utf-8")
    proxy = (ROOT / "web/app_web.py").read_text(encoding="utf-8")
    assert "fetch('/api/vision/control'" in script
    assert "sendVisionControl('start')" in script
    assert "sendVisionControl('stop')" in script
    assert 'X-Vision-Control-Token' in proxy
    assert 'X-Vision-Control-Token' not in script
    assert "ESP32-CAM có thể vẫn bật nguồn" in script


def test_dashboard_server_loads_only_the_control_token_from_project_env(monkeypatch):
    from web import app_web

    fake_root = Path("control-token-test")
    monkeypatch.setattr(app_web, "WEB_ROOT", fake_root / "web")
    monkeypatch.delenv("VISION_CONTROL_TOKEN", raising=False)
    monkeypatch.delenv("MQTT_PASSWORD", raising=False)
    def read_test_env(path, **_kwargs):
        if path == fake_root / ".env":
            return "MQTT_PASSWORD=not-read-by-dashboard\nVISION_CONTROL_TOKEN='" + "x" * 64 + "'\n"
        raise OSError("missing")

    monkeypatch.setattr(Path, "read_text", read_test_env)

    app_web.load_vision_control_token()

    import os
    assert os.environ["VISION_CONTROL_TOKEN"] == "x" * 64
    assert "MQTT_PASSWORD" not in os.environ


def test_history_page_size_and_heartbeat_freshness_contract():
    script = (ROOT / "web/app.js").read_text(encoding="utf-8")
    utils = (ROOT / "web/dashboard_utils.js").read_text(encoding="utf-8")
    assert "const PAGE_SIZE = 10;" in script
    assert "getJson('/api/status/vision')" in script
    assert "heartbeatFreshness" in utils


def test_history_list_has_one_bounded_scroll_region_and_supports_posture_filter():
    import re

    markup = (ROOT / "web/index.html").read_text(encoding="utf-8")
    styles = (ROOT / "web/style.css").read_text(encoding="utf-8")
    script = (ROOT / "web/app.js").read_text(encoding="utf-8")
    utils = (ROOT / "web/dashboard_utils.js").read_text(encoding="utf-8")

    assert '<select name="label"' in markup
    for label in ("upright", "slouching", "leaning", "unknown"):
        assert f'value="{label}"' in markup
    assert "filterEventsByLabel" in utils
    assert "filteredHistoryItems" in script
    event_list_blocks = re.findall(r"\.event-list\s*\{[^}]*\}", styles)
    assert event_list_blocks
    for block in event_list_blocks:
        assert "max-height" in block
    assert any("overflow-y: auto" in block for block in event_list_blocks)
    assert "Bộ lọc tư thế áp dụng trên tối đa 100 sự kiện gần nhất đã tải" in markup
    assert "grid-column: 1 / -1" in styles
