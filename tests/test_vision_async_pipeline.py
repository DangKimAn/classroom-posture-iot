import sys
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock
import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "vision"))

from main import _process_ai_frame, validate_config
from pose_estimator import Pose, PoseEstimator


def test_validate_config_with_imgsz():
    base_config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 5},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_regions": [],
    }
    validated = validate_config(base_config)
    assert validated["model"]["imgsz"] == 320

    # Invalid imgsz
    bad_config = dict(base_config)
    bad_config["model"] = {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 16}
    with pytest.raises(ValueError, match="imgsz"):
        validate_config(bad_config)

    equal_posture_thresholds = dict(base_config)
    equal_posture_thresholds["classifier"] = {
        "upright_max": 15,
        "leaning_min": 20,
        "slouching_min": 20,
        "smoothing_window": 5,
    }
    with pytest.raises(ValueError, match="thresholds"):
        validate_config(equal_posture_thresholds)


def test_pose_estimator_imgsz_parameter():
    estimator = PoseEstimator(imgsz=256)
    assert estimator.imgsz == 256


@pytest.mark.parametrize("learned_label", [None, "slouching"])
def test_process_ai_frame_asynchronously(learned_label):
    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 5},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 200, "bottom": 200}],
    }
    mock_estimator = MagicMock()
    mock_estimator.infer.return_value = [
        Pose(
            keypoints={
                "left_shoulder": (40.0, 50.0),
                "right_shoulder": (60.0, 50.0),
                "left_hip": (45.0, 100.0),
                "right_hip": (55.0, 100.0),
            },
            confidence=0.92,
        )
    ]
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True

    classifiers = {}
    last_published = {}
    frame = np.zeros((200, 200, 3), dtype=np.uint8)

    annotated = _process_ai_frame(
        frame=frame,
        estimator=mock_estimator,
        config=config,
        classifiers=classifiers,
        publisher=mock_publisher,
        last_published=last_published,
        learned_classifier=MagicMock(return_value=learned_label) if learned_label else None,
        classifier_name="trained.pt" if learned_label else None,
    )

    assert len(annotated) == 1
    assert annotated[0]["seat_id"] == "S01"
    assert annotated[0]["label"] == (learned_label or "upright")
    assert annotated[0]["angle"] is not None
    event = mock_publisher.publish.call_args.args[0]
    assert event["label"] == annotated[0]["label"]
    assert event["model"] == ("trained.pt" if learned_label else "yolov8n-pose.pt")
    assert "S01" in last_published


def test_stream_draws_keypoints_on_the_frame_used_for_inference(monkeypatch):
    import main as vision_main

    first_frame = np.full((8, 8, 3), 10, dtype=np.uint8)
    next_frame = np.full((8, 8, 3), 20, dtype=np.uint8)
    later_frame_read = Event()
    frame_sent = Event()
    sent = []
    capture = MagicMock()
    streamer = MagicMock()

    def frames():
        yield first_frame
        yield next_frame
        later_frame_read.set()
        assert frame_sent.wait(timeout=2)
        raise KeyboardInterrupt

    incoming = frames()
    capture.read.side_effect = lambda: next(incoming)

    def infer(frame, *_args):
        assert later_frame_read.wait(timeout=2)
        return [{"pixel": int(frame[0, 0, 0])}]

    def draw(frame, poses, *_args, **_kwargs):
        sent.append((int(frame[0, 0, 0]), poses[0]["pixel"]))
        return frame

    def send(_frame, *, raw=False):
        if not raw:
            frame_sent.set()

    streamer.update_frame.side_effect = send
    monkeypatch.setattr(vision_main, "VideoCaptureStream", lambda **_kwargs: capture)
    monkeypatch.setattr(vision_main, "MjpegStreamer", lambda **_kwargs: streamer)
    monkeypatch.setattr(vision_main, "_process_ai_frame", infer)
    monkeypatch.setattr(vision_main, "draw_annotations", draw)

    with pytest.raises(KeyboardInterrupt):
        vision_main.run({"model": {"name": "mock", "keypoint_confidence": 0.5}}, stream=True)

    assert sent == [(10, 10)]


def test_trunk_angle_fallback_when_hips_are_missing():
    from angle import trunk_angle_from_keypoints

    # Only head and shoulders visible (common when seated at desk)
    keypoints = {
        "nose": (50.0, 20.0),
        "left_shoulder": (40.0, 50.0),
        "right_shoulder": (60.0, 50.0),
        "left_hip": None,
        "right_hip": None,
    }
    angle = trunk_angle_from_keypoints(keypoints)
    assert angle is not None
    # Straight vertical head-to-shoulder vector has 0 degree angle
    assert round(angle, 1) == 0.0


def test_trunk_angle_side_view_single_shoulder():
    from angle import trunk_angle_from_keypoints

    # Seated in side view: left side is occluded behind body
    keypoints = {
        "nose": None,
        "left_shoulder": None,
        "right_shoulder": (330.0, 260.0),
        "left_hip": None,
        "right_hip": (330.0, 410.0), # Straight vertical side profile
    }
    angle = trunk_angle_from_keypoints(keypoints)
    assert angle is not None
    assert round(angle, 1) == 0.0

    # Side view: leaning forward 45 degrees
    keypoints["right_shoulder"] = (480.0, 260.0)
    angle_tilted = trunk_angle_from_keypoints(keypoints)
    assert angle_tilted is not None
    assert round(angle_tilted, 1) == 45.0


def test_trunk_angle_front_view_slouch_foreshortening():
    from angle import trunk_angle_from_keypoints

    # Front view: shoulder width = 100, upright torso height = 140 (ratio 1.4 >= 1.30)
    upright = {
        "nose": (400.0, 220.0),
        "left_shoulder": (450.0, 270.0),
        "right_shoulder": (350.0, 270.0),
        "left_hip": (450.0, 410.0),
        "right_hip": (350.0, 410.0),
    }
    angle_upright = trunk_angle_from_keypoints(upright)
    assert angle_upright is not None
    assert angle_upright < 15.0

    # Front view: torso compressed due to forward hunching (ratio = 105 / 100 = 1.05)
    slouch = {
        "nose": (400.0, 240.0),
        "left_shoulder": (450.0, 270.0),
        "right_shoulder": (350.0, 270.0),
        "left_hip": (450.0, 375.0),
        "right_hip": (350.0, 375.0),
    }
    angle_slouch = trunk_angle_from_keypoints(slouch)
    assert angle_slouch is not None
    assert angle_slouch >= 25.0


def test_multi_angle_slouch_with_neck_flexion():
    from angle import trunk_angle_from_keypoints

    # Seated with hips and shoulders vertical (back against chair), but neck craned forward 30 degrees
    pose_neck_slouch = {
        "nose": (450.0, 200.0),            # Craned forward over desk
        "left_shoulder": (400.0, 260.0),
        "right_shoulder": (400.0, 260.0),
        "left_hip": (400.0, 410.0),        # Hips vertical below shoulders
        "right_hip": (400.0, 410.0),
    }
    angle = trunk_angle_from_keypoints(pose_neck_slouch)
    assert angle is not None
    assert angle >= 25.0


def test_is_lateral_lean_detection():
    from angle import is_lateral_lean

    # Upright: level shoulders
    upright = {
        "left_shoulder": (350.0, 200.0),
        "right_shoulder": (250.0, 200.0),
    }
    assert not is_lateral_lean(upright)

    # Lateral lean: right shoulder dropped 30px (e.g. resting head on right hand)
    lateral_lean = {
        "left_shoulder": (350.0, 190.0),
        "right_shoulder": (250.0, 220.0),
    }
    assert is_lateral_lean(lateral_lean)


def test_oblique_view_upright_avoids_false_slouch():
    """Verify that an upright student viewed from an oblique/3/4 angle is not falsely flagged as slouching."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Keypoints extracted from real oblique classroom setup
    oblique_upright = {
        "nose": (499.7, 262.7),
        "left_eye": (503.5, 255.0),
        "right_eye": (490.9, 255.1),
        "right_ear": (470.9, 257.8),
        "left_shoulder": (510.6, 303.0),
        "right_shoulder": (453.5, 303.9),
        "left_hip": (508.9, 417.9),
        "right_hip": (470.8, 420.0),
    }
    angle = trunk_angle_from_keypoints(oblique_upright)
    assert angle is not None
    assert angle <= 15.0, f"Expected <= 15.0, got {angle}"

    is_lateral = is_lateral_lean(oblique_upright)
    assert not is_lateral

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "upright"


def test_front_view_slouch_with_straight_face():
    """Verify that forward slouching in front view with straight face is reliably detected."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Front view where face looks straight at camera (nose/ears level) but torso & neck are hunched
    front_slouch = {
        "nose": (100.0, 75.0),
        "left_ear": (120.0, 73.0),
        "right_ear": (80.0, 73.0),
        "left_shoulder": (150.0, 110.0),
        "right_shoulder": (50.0, 110.0),
        "left_hip": (145.0, 205.0),
        "right_hip": (55.0, 205.0),
    }
    angle = trunk_angle_from_keypoints(front_slouch)
    assert angle is not None
    assert angle >= 25.0, f"Expected >= 25.0, got {angle}"

    is_lateral = is_lateral_lean(front_slouch)
    assert not is_lateral

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_oblique_slouch_reading_not_flagged_as_lateral_lean():
    """Verify that a student bowed forward reading/writing in oblique view is correctly classified as slouching."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Oblique desk view where student bows head down to read/write:
    # 2D shoulder line is tilted due to camera perspective, but head is pitched down forward
    oblique_bowed_reading = {
        "nose": (526.0, 318.0),
        "right_eye": (533.7, 278.0),
        "right_ear": (364.5, 287.5),
        "left_ear": None,
        "left_eye": None,
        "left_shoulder": (567.0, 360.0),
        "right_shoulder": (304.0, 452.0),
        "left_hip": None,
        "right_hip": None,
    }
    angle = trunk_angle_from_keypoints(oblique_bowed_reading)
    assert angle is not None
    assert angle >= 20.0, f"Expected >= 20.0, got {angle}"

    is_lateral = is_lateral_lean(oblique_bowed_reading)
    assert not is_lateral, "Bowed reading posture in oblique view should not be flagged as lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_front_view_severe_hunching_detected_as_slouch():
    """Verify that severe forward hunching in front view is correctly classified as slouching."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Frontal desk view where student hunches severely forward with rounded shoulders
    # 2D vertical spine angle looks small (6-12°), but foreshortening detects the hunch (>25°)
    front_hunched = {
        "nose": (514.2, 123.8),
        "right_ear": (464.5, 82.6),
        "left_shoulder": (559.4, 131.0),
        "right_shoulder": (389.6, 160.3),
        "left_hip": (592.6, 414.5),
        "right_hip": (483.3, 447.3),
    }
    angle = trunk_angle_from_keypoints(front_hunched)
    assert angle is not None
    assert angle >= 25.0, f"Expected >= 25.0, got {angle}"

    is_lateral = is_lateral_lean(front_hunched)
    assert not is_lateral, "Frontal hunch should not be flagged as lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_foreshortening_evaluated_whenever_full_torso_visible_even_with_turned_head():
    """Verify that whenever both shoulders and hips are visible with level shoulders (dy_sh < 0.35),
    torso foreshortening (H_torso / W_shoulder) is always evaluated regardless of head turn."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Full torso visible, head turned far to the side (nose_offset > 0.50), but torso compressed (hunching)
    hunched_turned_head = {
        "nose": (200.0, 100.0),            # Head turned away
        "left_shoulder": (450.0, 150.0),
        "right_shoulder": (350.0, 150.0),   # W_shoulder = 100
        "left_hip": (450.0, 220.0),        # H_torso = 70 (ratio = 0.70 << 1.05)
        "right_hip": (350.0, 220.0),
    }
    angle = trunk_angle_from_keypoints(hunched_turned_head)
    assert angle is not None
    assert angle >= 25.0, f"Expected >= 25.0 from foreshortening, got {angle}"

    is_lateral = is_lateral_lean(hunched_turned_head)
    assert not is_lateral

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_oblique_seated_facing_forward_is_upright():
    """Verify that a student sitting upright facing forward viewed from a 30° oblique camera is UPRIGHT."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Oblique 30° setup where student sits straight facing desk, hips occluded by desk
    # Ear aligns vertically with ipsilateral shoulder (angle <= 15°)
    oblique_30_upright = {
        "nose": (479.9, 207.1),
        "left_eye": (510.0, 152.8),
        "right_eye": (416.7, 170.9),
        "left_ear": None,
        "right_ear": (322.4, 208.7),
        "left_shoulder": (622.1, 336.7),
        "right_shoulder": (270.3, 415.9),
        "left_hip": None,
        "right_hip": None,
    }
    angle = trunk_angle_from_keypoints(oblique_30_upright)
    assert angle is not None
    assert angle <= 15.0, f"Expected <= 15.0 (upright), got {angle}"

    is_lateral = is_lateral_lean(oblique_30_upright)
    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "upright"


def test_duplicate_poses_on_same_person_are_deduplicated():
    """Verify that two overlapping duplicate poses on the same person (<60px apart) are deduplicated to 1 seat."""
    from seat_assignment import assign_seats_dynamically
    from pose_estimator import Pose

    # Same person with 2 duplicate YOLO bounding boxes (X=310 and X=315)
    pose_primary = Pose(
        keypoints={"left_shoulder": (360.0, 150.0), "right_shoulder": (260.0, 150.0)},
        confidence=0.88,
    )
    pose_duplicate = Pose(
        keypoints={"left_shoulder": (365.0, 152.0), "right_shoulder": (265.0, 152.0)},
        confidence=0.65,
    )

    assigned = assign_seats_dynamically([pose_duplicate, pose_primary], mode="auto")
    assert len(assigned) == 1, f"Expected exactly 1 seat assigned, got {len(assigned)}"
    assert assigned[0][0] == pose_primary
    assert assigned[0][1] == "S01"


def test_configurable_nominal_ratios_boost_slouch_sensitivity():
    """Verify that raising nominal_trunk_ratio to 1.38 increases sensitivity so subtle hunches (ratio=1.20) trigger slouching."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Torso ratio H/W = 120 / 100 = 1.20 (subtly hunched, W/H = 0.833)
    mild_slouch = {
        "left_shoulder": (450.0, 150.0),
        "right_shoulder": (350.0, 150.0),   # W_shoulder = 100
        "left_hip": (450.0, 270.0),        # H_torso = 120 (ratio = 1.20)
        "right_hip": (350.0, 270.0),
    }
    # With nominal_trunk_ratio=1.38, cos(phi) = 1.20 / 1.38 = 0.8696 -> phi = 29.59° >= 25°
    angle = trunk_angle_from_keypoints(mild_slouch)
    assert angle is not None
    assert angle >= 25.0, f"Expected >= 25.0 from tightened ratio, got {angle}"

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=False)
    assert raw_label == "slouching"


def test_dynamic_seat_assignment_multiple_people():
    from seat_assignment import assign_seats_dynamically
    from pose_estimator import Pose

    # 2 people: person A on left (X=150), person B on right (X=450)
    pose_left = Pose(
        keypoints={"left_shoulder": (160.0, 100.0), "right_shoulder": (140.0, 100.0)},
        confidence=0.9,
    )
    pose_right = Pose(
        keypoints={"left_shoulder": (460.0, 100.0), "right_shoulder": (440.0, 100.0)},
        confidence=0.9,
    )

    # Regardless of order passed into function, left-to-right sorting assigns S01 to left, S02 to right
    assigned = assign_seats_dynamically([pose_right, pose_left], mode="auto")
    assert len(assigned) == 2
    assert assigned[0][0] == pose_left
    assert assigned[0][1] == "S01"
    assert assigned[1][0] == pose_right
    assert assigned[1][1] == "S02"


def test_dynamic_seat_assignment_three_people_sorting():
    from seat_assignment import assign_seats_dynamically
    from pose_estimator import Pose

    p1 = Pose(keypoints={"nose": (500.0, 100.0)}, confidence=0.8)
    p2 = Pose(keypoints={"nose": (100.0, 100.0)}, confidence=0.8)
    p3 = Pose(keypoints={"nose": (300.0, 100.0)}, confidence=0.8)

    assigned = assign_seats_dynamically([p1, p2, p3], mode="auto")
    assert [seat_id for _pose, seat_id in assigned] == ["S01", "S02", "S03"]
    assert assigned[0][0] == p2  # X = 100 -> S01
    assert assigned[1][0] == p3  # X = 300 -> S02
    assert assigned[2][0] == p1  # X = 500 -> S03


def test_seat_assignment_manual_mode_fallback():
    from seat_assignment import assign_seats_dynamically
    from pose_estimator import Pose

    p_in_box = Pose(keypoints={"nose": (100.0, 100.0)}, confidence=0.8)
    p_outside = Pose(keypoints={"nose": (800.0, 800.0)}, confidence=0.8)
    regions = [{"seat_id": "S_CUSTOM", "left": 0, "top": 0, "right": 200, "bottom": 200}]

    assigned = assign_seats_dynamically([p_in_box, p_outside], mode="manual", regions=regions)
    assert assigned[0][1] == "S_CUSTOM"
    assert assigned[1][1] is None


def test_video_capture_stream_direct_http():
    import sys
    import threading
    import time
    from pathlib import Path

    mocks_dir = str(Path(__file__).parent / "mocks")
    if mocks_dir not in sys.path:
        sys.path.insert(0, mocks_dir)

    from camera_mock import ThreadedHTTPServer, MockCameraHTTPHandler, MockCameraFrameGenerator
    from capture import VideoCaptureStream

    server = ThreadedHTTPServer(("127.0.0.1", 0), MockCameraHTTPHandler)
    server.generator = MockCameraFrameGenerator()
    server.target_fps = 25
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    cap = VideoCaptureStream(f"http://127.0.0.1:{port}/stream")
    try:
        time.sleep(0.3)
        frame = cap.read()
        assert frame is not None
        assert len(frame.shape) == 3
    finally:
        cap.close()
        server.shutdown()
        server.server_close()
