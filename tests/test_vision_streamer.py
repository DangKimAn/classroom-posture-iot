import sys
from pathlib import Path
import urllib.request
import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "vision"))

from annotator import draw_annotations
from streamer import MjpegStreamer


def test_annotator_handles_empty_inputs_safely():
    frame = np.zeros((200, 200, 3), dtype=np.uint8)
    # Empty poses and None regions
    result = draw_annotations(frame, [], None)
    assert result is frame
    assert result.shape == (200, 200, 3)


def test_annotator_draws_pose_skeleton_and_badge():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    poses = [
        {
            "keypoints": {
                "nose": (320.0, 100.0),
                "left_eye": (310.0, 95.0),
                "right_eye": (330.0, 95.0),
                "left_ear": (300.0, 100.0),
                "right_ear": (340.0, 100.0),
                "left_shoulder": (280.0, 150.0),
                "right_shoulder": (360.0, 150.0),
                "left_hip": (290.0, 280.0),
                "right_hip": (350.0, 280.0),
            },
            "seat_id": "S01",
            "label": "upright",
            "angle": 12.5,
        }
    ]
    regions = [{"seat_id": "S01", "left": 250, "top": 50, "right": 400, "bottom": 350}]
    annotated = draw_annotations(frame, poses, regions)
    assert annotated is not None
    # Some pixels must be non-zero after drawing
    assert np.count_nonzero(annotated) > 0

    # Test upscaling with target_size: 320x240 upscaled to 640x480
    small_frame = np.zeros((240, 320, 3), dtype=np.uint8)
    upscaled = draw_annotations(small_frame, poses, regions, target_size=(640, 480))
    assert upscaled is not None
    assert upscaled.shape == (480, 640, 3)
    assert np.count_nonzero(upscaled) > 0


@pytest.mark.parametrize("stream_path", ["/video", "/video?t=123", "/stream?t=123", "/video?view=raw&t=123"])
def test_mjpeg_streamer_health_and_frame_broadcast(stream_path):
    # Use ephemeral port 0
    streamer = MjpegStreamer(host="127.0.0.1", port=0)
    try:
        streamer.start()
        port = streamer.port
        assert port > 0

        # Test /health endpoint
        health_url = f"http://127.0.0.1:{port}/health"
        with urllib.request.urlopen(health_url, timeout=3.0) as resp:
            assert resp.status == 200
            data = resp.read()
            assert b'"status":"ok"' in data
            assert b'"fps"' in data

        # Push a test frame
        dummy = np.zeros((120, 160, 3), dtype=np.uint8)
        dummy[20:60, 20:60] = (0, 255, 0)
        streamer.update_frame(dummy, raw="view=raw" in stream_path)

        # The dashboard appends a query parameter on reconnect.
        video_url = f"http://127.0.0.1:{port}{stream_path}"
        req = urllib.request.Request(video_url)
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            assert resp.status == 200
            content_type = resp.headers.get("Content-Type", "")
            assert "multipart/x-mixed-replace" in content_type
            first_chunk = resp.read(256)
            assert b"--frame" in first_chunk
    finally:
        streamer.close()


def test_mjpeg_streamer_clears_stale_raw_and_annotated_frames():
    streamer = MjpegStreamer(host="127.0.0.1", port=0)
    try:
        streamer.start()
        streamer.server.annotated.set_frame(b"old-annotated-frame")
        streamer.server.raw.set_frame(b"old-raw-frame")

        streamer.clear_frames()

        assert streamer.server.annotated._latest_jpeg is None
        assert streamer.server.raw._latest_jpeg is None
    finally:
        streamer.close()
