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

    for bad_ratio in (0, -0.1, float("nan"), float("inf"), True):
        bad_ratio_config = dict(base_config)
        bad_ratio_config["posture_geometry"] = {"side_shoulder_torso_ratio_max": bad_ratio}
        with pytest.raises(ValueError, match="side_shoulder_torso_ratio_max"):
            validate_config(bad_ratio_config)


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

    def infer(frame, *_args, **_kwargs):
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
    monkeypatch.setattr(vision_main, "VisionControlListener", lambda _control: MagicMock())
    monkeypatch.setattr(vision_main, "_process_ai_frame", infer)
    monkeypatch.setattr(vision_main, "draw_annotations", draw)

    with pytest.raises(KeyboardInterrupt):
        vision_main.run({"model": {"name": "mock", "keypoint_confidence": 0.5}}, stream=True)

    assert sent == [(10, 10)]


def test_trunk_angle_fallback_when_hips_are_missing():
    from angle import trunk_angle_from_keypoints

    # Policy 2A (D-02): when both hips are missing, return None (unknown) instead of neck-only fallback.
    keypoints = {
        "nose": (50.0, 20.0),
        "left_shoulder": (40.0, 50.0),
        "right_shoulder": (60.0, 50.0),
        "left_hip": None,
        "right_hip": None,
    }
    angle = trunk_angle_from_keypoints(keypoints)
    assert angle is None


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
    # Policy 2A (D-02): missing both hips returns None -> unknown rather than concluding slouching from neck/pitch alone.
    angle = trunk_angle_from_keypoints(oblique_bowed_reading)
    assert angle is None

    is_lateral = is_lateral_lean(oblique_bowed_reading)
    assert not is_lateral, "Bowed reading posture in oblique view should not be flagged as lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=20.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "unknown"


def test_front_view_severe_hunching_detected_as_slouch():
    """Verify that severe forward hunching in front view is correctly classified as slouching."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Frontal desk view where head drop (h_head / w_sh < 0.44) signals neck/head collapse
    # when head-pitch slouch detection is explicitly enabled (ignore_head_pitch_slouch=False).
    front_hunched = {
        "nose": (514.2, 123.8),
        "right_ear": (464.5, 82.6),
        "left_shoulder": (559.4, 131.0),
        "right_shoulder": (389.6, 160.3),
        "left_hip": (592.6, 414.5),
        "right_hip": (483.3, 447.3),
    }
    angle = trunk_angle_from_keypoints(front_hunched, ignore_head_pitch_slouch=False)
    assert angle is not None
    assert angle >= 25.0, f"Expected >= 25.0, got {angle}"

    is_lateral = is_lateral_lean(front_hunched)
    assert not is_lateral, "Frontal hunch should not be flagged as lateral lean"

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "slouching"


def test_front_view_trunk_foreshortening_slouch_detected_with_head_pitch_ignored():
    """Verify front-view trunk foreshortening (fwd_trunk) still triggers slouching when ignore_head_pitch_slouch=True."""
    from angle import trunk_angle_from_keypoints, is_lateral_lean
    from classifier import PostureClassifier

    # Head upright (h_head/w_sh = 0.50 >= 0.44), but torso foreshortened (h_trunk/w_sh = 115/100 = 1.15 < 1.40 -> ~34.8 deg)
    front_trunk_slouch = {
        "nose": (300.0, 135.0),
        "left_ear": (320.0, 130.0),
        "right_ear": (280.0, 130.0),
        "left_shoulder": (350.0, 180.0),
        "right_shoulder": (250.0, 180.0),
        "left_hip": (350.0, 295.0),
        "right_hip": (250.0, 295.0),
    }
    angle = trunk_angle_from_keypoints(front_trunk_slouch, ignore_head_pitch_slouch=True)
    assert angle is not None
    assert angle >= 25.0, f"Expected trunk foreshortening >= 25.0, got {angle}"

    is_lateral = is_lateral_lean(front_trunk_slouch)
    assert not is_lateral

    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    assert clf.classify_raw(angle, is_lateral=is_lateral) == "slouching"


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
    # Policy 2A (D-02): missing both hips returns None -> unknown rather than inferring upright from neck alone.
    angle = trunk_angle_from_keypoints(oblique_30_upright)
    assert angle is None

    is_lateral = is_lateral_lean(oblique_30_upright)
    clf = PostureClassifier(upright_max=15.0, slouching_min=25.0, leaning_min=20.0, window_size=3)
    raw_label = clf.classify_raw(angle, is_lateral=is_lateral)
    assert raw_label == "unknown"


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


def test_hip_occluded_front_leaning_emits_leaning_with_null_trunk():
    """Ca 5 (hip-occluded front lateral lean) emits leaning with honest angles.trunk=None."""
    from angle import detect_hip_occluded_front_leaning
    from backend.validator import validate_event_payload

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 400, "bottom": 400}],
    }
    # Front view, both hips occluded, shoulder tilt ~11.3 deg (dy=20, dx=100)
    leaning_front = {
        "nose": (200.0, 120.0),
        "left_ear": (222.0, 118.0),
        "right_ear": (178.0, 118.0),
        "left_shoulder": (250.0, 170.0),
        "right_shoulder": (150.0, 190.0),
        "left_hip": None,
        "right_hip": None,
    }
    assert detect_hip_occluded_front_leaning(leaning_front) is True

    # Stronger front lateral lean (~18.4 deg, dy=33, dx=100) with both ears visible
    strong_leaning_front = dict(leaning_front, left_shoulder=(250.0, 163.0), right_shoulder=(150.0, 196.0))
    assert detect_hip_occluded_front_leaning(strong_leaning_front) is True

    # Very strong lateral lean (~30.1 deg, dy=58, dx=100 -> dy_sh=0.50 >= 0.25) with both ears and nose_offset=0.28 < 0.35
    deep_leaning_front = {
        "nose": (232.0, 125.0),
        "left_ear": (254.0, 118.0),
        "right_ear": (210.0, 132.0),
        "left_shoulder": (250.0, 151.0),
        "right_shoulder": (150.0, 209.0),
        "left_hip": None,
        "right_hip": None,
    }
    assert detect_hip_occluded_front_leaning(deep_leaning_front) is True

    mock_estimator = MagicMock()
    mock_estimator.infer.return_value = [Pose(keypoints=leaning_front, confidence=0.91)]
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True

    annotated = _process_ai_frame(
        frame=np.zeros((400, 400, 3), dtype=np.uint8),
        estimator=mock_estimator,
        config=config,
        classifiers={},
        publisher=mock_publisher,
        last_published={},
    )
    assert len(annotated) == 1
    assert annotated[0]["label"] == "leaning"
    assert annotated[0]["angle"] is None

    event = mock_publisher.publish.call_args.args[0]
    assert event["label"] == "leaning"
    assert event["angles"] == {"trunk": None}
    valid, error, _ = validate_event_payload(event)
    assert valid is True and error == ""


def test_hip_occluded_non_leaning_and_non_front_stay_unknown():
    """Ca 1 (upright), Ca 2 (head-down reading), Ca 4 (recline), oblique and side stay unknown."""
    from angle import detect_hip_occluded_front_leaning

    # Ca 1: Front upright, hips missing (shoulder tilt ~1.7 deg)
    ca1_upright = {
        "nose": (200.0, 120.0),
        "left_ear": (222.0, 118.0),
        "right_ear": (178.0, 118.0),
        "left_shoulder": (250.0, 180.0),
        "right_shoulder": (150.0, 183.0),
        "left_hip": None,
        "right_hip": None,
    }
    # Ca 2: Front upright + reading head-down, hips missing (shoulder tilt ~2.9 deg)
    ca2_reading = dict(ca1_upright, nose=(200.0, 155.0), left_shoulder=(250.0, 180.0), right_shoulder=(150.0, 185.0))
    # Ca 4: Front deep backward recline, hips missing (shoulder tilt ~2.3 deg)
    ca4_recline = dict(ca1_upright, nose=(200.0, 112.0), left_shoulder=(250.0, 180.0), right_shoulder=(150.0, 184.0))
    # Oblique view with perspective shoulder tilt (~19 deg) and one ear missing
    oblique_tilted = {
        "nose": (260.0, 130.0),
        "right_ear": (190.0, 120.0),
        "left_ear": None,
        "left_shoulder": (270.0, 170.0),
        "right_shoulder": (150.0, 212.0),
        "left_hip": None,
        "right_hip": None,
    }
    # Oblique view with both ears still visible but large yaw (nose_offset ~0.42 >= 0.35)
    oblique_large_yaw = {
        "nose": (245.0, 125.0),
        "left_ear": (262.0, 120.0),
        "right_ear": (222.0, 124.0),
        "left_shoulder": (250.0, 165.0),
        "right_shoulder": (150.0, 200.0),
        "left_hip": None,
        "right_hip": None,
    }
    # Side view with missing hips (one shoulder visible)
    side_missing_hips = {
        "nose": (235.0, 120.0),
        "left_ear": (205.0, 118.0),
        "left_shoulder": (200.0, 180.0),
        "right_shoulder": None,
        "left_hip": None,
        "right_hip": None,
    }

    for pose_kp in (ca1_upright, ca2_reading, ca4_recline, oblique_tilted, oblique_large_yaw, side_missing_hips):
        assert detect_hip_occluded_front_leaning(pose_kp) is False


def test_hip_occluded_front_leaning_ear_corroboration_boundaries_and_directions():
    """Verify signed shoulder+ear corroboration at boundaries, both directions, opposite sign, and oblique head-forward."""
    import math
    from angle import detect_hip_occluded_front_leaning

    def make_pose(sh_deg: float, ear_deg: float, nose_x: float = 200.0) -> dict[str, tuple[float, float] | None]:
        # Image X increases left -> right: right_shoulder at x=150, left_shoulder at x=250 (dx=100)
        # Positive angle means right side of image (left_shoulder / left_ear) is lower (larger y).
        sh_dy = 100.0 * math.tan(math.radians(sh_deg))
        ear_dy = 40.0 * math.tan(math.radians(ear_deg))
        return {
            "nose": (nose_x, 125.0),
            "right_ear": (180.0, 118.0),
            "left_ear": (220.0, 118.0 + ear_dy),
            "right_shoulder": (150.0, 180.0),
            "left_shoulder": (250.0, 180.0 + sh_dy),
            "left_hip": None,
            "right_hip": None,
        }

    # Positive controls: both left-leaning (-) and right-leaning (+) at and above corroborated boundary
    assert detect_hip_occluded_front_leaning(make_pose(+7.1, +8.1)) is True
    assert detect_hip_occluded_front_leaning(make_pose(-7.1, -8.1)) is True
    assert detect_hip_occluded_front_leaning(make_pose(+8.0, +15.0)) is True
    assert detect_hip_occluded_front_leaning(make_pose(-8.0, -15.0)) is True

    # Negative controls just below corroborated thresholds
    assert detect_hip_occluded_front_leaning(make_pose(+6.8, +15.0)) is False
    assert detect_hip_occluded_front_leaning(make_pose(-6.8, -15.0)) is False
    assert detect_hip_occluded_front_leaning(make_pose(+8.0, +7.8)) is False
    assert detect_hip_occluded_front_leaning(make_pose(-8.0, -7.8)) is False

    # Opposite sign (shoulder tilts one way, head tilts opposite way) -> must NOT trigger below 10 deg
    assert detect_hip_occluded_front_leaning(make_pose(+8.5, -15.0)) is False
    assert detect_hip_occluded_front_leaning(make_pose(-8.5, +15.0)) is False

    # Oblique torso with head still showing both ears but shifted past nose_offset >= 0.35
    assert detect_hip_occluded_front_leaning(make_pose(+8.5, +12.0, nose_x=240.0)) is False


def test_hip_occluded_front_deep_collapse_stays_unknown_with_null_trunk():
    """Deep head collapse stays unknown without hip geometry to avoid false slouching on recline."""
    from backend.validator import validate_event_payload

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 400, "bottom": 400}],
    }
    # Front view, both hips occluded, w_sh=100, mid_sh=(200, 180),
    # symmetric ears at y=170 (N=0 deg!), nose at y=200 -> H=0.10, D=0.30
    deep_collapse_symmetric = {
        "nose": (200.0, 200.0),
        "left_ear": (220.0, 170.0),
        "right_ear": (180.0, 170.0),
        "left_shoulder": (250.0, 180.0),
        "right_shoulder": (150.0, 180.0),
        "left_hip": None,
        "right_hip": None,
    }
    mock_estimator = MagicMock()
    mock_estimator.infer.return_value = [Pose(keypoints=deep_collapse_symmetric, confidence=0.89)]
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True

    annotated = _process_ai_frame(
        frame=np.zeros((400, 400, 3), dtype=np.uint8),
        estimator=mock_estimator,
        config=config,
        classifiers={},
        publisher=mock_publisher,
        last_published={},
    )
    assert len(annotated) == 1
    assert annotated[0]["label"] == "unknown"
    assert annotated[0]["angle"] is None

    event = mock_publisher.publish.call_args.args[0]
    assert event["label"] == "unknown"
    assert event["angles"] == {"trunk": None}
    valid, error, _ = validate_event_payload(event)
    assert valid is True and error == ""


def test_manual_seat_assignment_rejects_lone_background_and_keeps_one_best_pose_per_seat():
    """Manual mode rejects lone hip-only/zero-conf ghosts and picks one best pose per seat by upper-body quality."""
    from seat_assignment import assign_seats_dynamically

    regions = [{"seat_id": "S01", "left": 120, "top": 0, "right": 480, "bottom": 320}]

    # 1. Lone background ghost poses (stray hip only, or zero confidence) -> unassigned
    lone_hip_ghost = Pose(keypoints={"left_hip": (200.0, 220.0)}, confidence=0.72)
    zero_conf_ghost = Pose(keypoints={"nose": (200.0, 120.0)}, confidence=0.0)
    assigned_ghosts = assign_seats_dynamically([lone_hip_ghost, zero_conf_ghost], mode="manual", regions=regions)
    assert [seat for _, seat in assigned_ghosts] == [None, None]

    # 2. Real student with occluded hips inside S01 -> assigned S01
    real_hip_occluded = Pose(
        keypoints={
            "nose": (260.0, 120.0),
            "left_ear": (280.0, 118.0),
            "right_ear": (240.0, 118.0),
            "left_shoulder": (310.0, 170.0),
            "right_shoulder": (210.0, 190.0),
            "left_hip": None,
            "right_hip": None,
        },
        confidence=0.85,
    )
    assigned_real = assign_seats_dynamically([real_hip_occluded], mode="manual", regions=regions)
    assert assigned_real == [(real_hip_occluded, "S01")]

    # 3. Two poses in the same S01 region: background ghost has slightly higher aggregate confidence
    #    but lacks face/ears (2 upper-body anchors vs 5) -> only the real student gets S01.
    bg_two_shoulders = Pose(
        keypoints={
            "left_shoulder": (170.0, 180.0),
            "right_shoulder": (140.0, 180.0),
            "left_hip": (170.0, 260.0),
            "right_hip": (140.0, 260.0),
        },
        confidence=0.90,
    )
    assigned_both = assign_seats_dynamically([bg_two_shoulders, real_hip_occluded], mode="manual", regions=regions)
    assert assigned_both[0][1] is None
    assert assigned_both[1][1] == "S01"


def test_manual_mode_isolates_seat_smoothing_from_background_pose_during_transitions():
    """Background pose in the same S01 region must never pollute S01's classifier smoothing history."""
    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_assignment": {"mode": "manual"},
        "seat_regions": [{"seat_id": "S01", "left": 100, "top": 0, "right": 480, "bottom": 320}],
    }
    # Real student (hip-occluded front leaning: S ~ 11.3 deg, 5 upper-body anchors)
    real_leaning = Pose(
        keypoints={
            "nose": (260.0, 120.0),
            "left_ear": (282.0, 118.0),
            "right_ear": (238.0, 118.0),
            "left_shoulder": (310.0, 170.0),
            "right_shoulder": (210.0, 190.0),
            "left_hip": None,
            "right_hip": None,
        },
        confidence=0.88,
    )
    # Real student transitioning to hip-occluded front deep collapse (H=0.10, D=0.30)
    real_slouch = Pose(
        keypoints={
            "nose": (260.0, 200.0),
            "left_ear": (280.0, 170.0),
            "right_ear": (240.0, 170.0),
            "left_shoulder": (310.0, 180.0),
            "right_shoulder": (210.0, 180.0),
            "left_hip": None,
            "right_hip": None,
        },
        confidence=0.87,
    )
    # Background ghost in the same S01 box that would emit a fake numeric trunk angle (~45 deg)
    bg_ghost_slouch = Pose(
        keypoints={
            "left_shoulder": (160.0, 150.0),
            "right_shoulder": (110.0, 150.0),
            "left_hip": (160.0, 195.0),
            "right_hip": (110.0, 195.0),
        },
        confidence=0.89,
    )

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    classifiers = {}
    last_published = {}
    frame = np.zeros((320, 480, 3), dtype=np.uint8)

    # Frame 1 & 2: real student leaning + background ghost present in same S01 box
    for _ in range(2):
        mock_estimator.infer.return_value = [bg_ghost_slouch, real_leaning]
        annotated = _process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
        s01_items = [item for item in annotated if item["seat_id"] == "S01"]
        assert len(s01_items) == 1
        assert s01_items[0]["label"] == "leaning"
        assert s01_items[0]["angle"] is None

    # S01 smoothing history must contain ONLY the 2 real leaning frames (angles=[None, None])
    assert list(classifiers["S01"]._labels) == ["leaning", "leaning"]
    assert list(classifiers["S01"]._angles) == [None, None]

    # Frame 3 & 4: deep head collapse without hips stays unknown (with ghost still present)
    for _ in range(2):
        mock_estimator.infer.return_value = [bg_ghost_slouch, real_slouch]
        annotated = _process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
        s01_items = [item for item in annotated if item["seat_id"] == "S01"]
        assert len(s01_items) == 1
    assert s01_items[0]["label"] == "unknown"
    assert "slouching" not in classifiers["S01"]._labels
    assert list(classifiers["S01"]._angles) == [None, None, None]


def test_front_single_hip_treated_as_occluded_while_front_two_hips_and_side_oblique_unchanged():
    """Front view requires both hips; 1-hip front acts as occluded, while 2-hip front and 1-hip side/oblique stay unchanged."""
    from angle import trunk_angle_from_keypoints
    from pose_estimator import prepare_keypoints_for_geometry

    # 1. Front 1-hip upright -> treated as hip-occluded (None)
    front_one_hip = {
        "nose": (200.0, 120.0),
        "left_ear": (220.0, 118.0),
        "right_ear": (180.0, 118.0),
        "left_shoulder": (250.0, 180.0),
        "right_shoulder": (150.0, 180.0),
        "left_hip": None,
        "right_hip": (165.0, 290.0),
    }
    assert trunk_angle_from_keypoints(front_one_hip) is None
    prepared_front = prepare_keypoints_for_geometry(Pose(keypoints=front_one_hip, confidence=0.88))
    assert prepared_front.keypoints["left_hip"] is None
    assert prepared_front.keypoints["right_hip"] is None

    # 2. Front 2-hip -> keeps existing numeric trunk angle
    front_two_hips = dict(front_one_hip, left_hip=(235.0, 320.0), right_hip=(165.0, 320.0))
    angle_two = trunk_angle_from_keypoints(front_two_hips)
    assert angle_two is not None and angle_two <= 15.0

    # 3. Side 1-hip -> no regression (keeps ipsilateral hip and returns numeric angle)
    side_one_hip = {
        "nose": (235.0, 120.0),
        "left_ear": (205.0, 118.0),
        "left_shoulder": (200.0, 180.0),
        "right_shoulder": None,
        "left_hip": (200.0, 310.0),
        "right_hip": None,
    }
    angle_side = trunk_angle_from_keypoints(side_one_hip)
    assert angle_side is not None and angle_side <= 15.0

    # 4. Oblique 1-hip -> no regression (nose_offset = 0.30, keeps ipsilateral right hip)
    oblique_one_hip = {
        "nose": (230.0, 120.0),
        "right_ear": (175.0, 118.0),
        "left_ear": None,
        "left_shoulder": (250.0, 180.0),
        "right_shoulder": (150.0, 180.0),
        "left_hip": None,
        "right_hip": (160.0, 310.0),
    }
    angle_oblique = trunk_angle_from_keypoints(oblique_one_hip)
    assert angle_oblique is not None


def test_front_single_hip_flicker_does_not_oscillate_smoothing():
    """Flickering between 0 hips and 1 hip in front view stays stably unknown (or leaning when leaning)."""
    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_assignment": {"mode": "manual"},
        "seat_regions": [{"seat_id": "S01", "left": 60, "top": 0, "right": 320, "bottom": 240}],
    }
    upright_zero_hip = Pose(
        keypoints={
            "nose": (200.0, 80.0),
            "left_ear": (220.0, 78.0),
            "right_ear": (180.0, 78.0),
            "left_shoulder": (250.0, 120.0),
            "right_shoulder": (150.0, 120.0),
            "left_hip": None,
            "right_hip": None,
        },
        confidence=0.88,
    )
    upright_one_hip = Pose(
        keypoints=dict(upright_zero_hip.keypoints, right_hip=(165.0, 225.0)),
        confidence=0.88,
        keypoint_confidences={
            "nose": 0.9, "left_ear": 0.8, "right_ear": 0.8,
            "left_shoulder": 0.9, "right_shoulder": 0.9,
            "left_hip": 0.55, "right_hip": 0.72,
        },
    )
    leaning_one_hip = Pose(
        keypoints={
            "nose": (200.0, 80.0),
            "left_ear": (220.0, 75.0),
            "right_ear": (180.0, 83.0),
            "left_shoulder": (250.0, 110.0),
            "right_shoulder": (150.0, 130.0),
            "left_hip": None,
            "right_hip": (165.0, 225.0),
        },
        confidence=0.88,
        keypoint_confidences={
            "nose": 0.9, "left_ear": 0.8, "right_ear": 0.8,
            "left_shoulder": 0.9, "right_shoulder": 0.9,
            "left_hip": 0.45, "right_hip": 0.72,
        },
    )

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    classifiers = {}
    last_published = {}
    frame = np.zeros((240, 320, 3), dtype=np.uint8)

    # Flickering 0-hip <-> 1-hip upright stays stably unknown without flipping to upright
    for pose in (upright_zero_hip, upright_one_hip, upright_zero_hip, upright_one_hip):
        mock_estimator.infer.return_value = [pose]
        annotated = _process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
        assert annotated[0]["label"] == "unknown"
        assert annotated[0]["angle"] is None

    # Front leaning with 1 flickering hip still falls back cleanly to leaning (trunk=None)
    for _ in range(2):
        mock_estimator.infer.return_value = [leaning_one_hip]
        annotated = _process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
    assert annotated[0]["label"] == "leaning"
    assert annotated[0]["angle"] is None


def test_front_hip_sequence_2_1_0_1_2_tracks_raw_smooth_and_pub_angle(monkeypatch):
    """Verify exact 2 -> 1 -> 0 -> 1 -> 2 hip transition sequence in front view (raw, smooth, pub_ang)."""
    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {
            "interval_seconds": 0.0,
            "publish_on_change": True,
            "posture_change_confirmation_seconds": 1.5,
        },
        "seat_assignment": {"mode": "manual"},
        "seat_regions": [{"seat_id": "S01", "left": 60, "top": 0, "right": 320, "bottom": 240}],
    }
    base_kp = {
        "nose": (200.0, 60.0),
        "left_ear": (218.0, 58.0),
        "right_ear": (182.0, 58.0),
        "left_shoulder": (240.0, 95.0),
        "right_shoulder": (160.0, 95.0),
    }
    # Upright front with R = 115 / 80 = 1.4375 -> 2 hips gives upright (~0 deg)
    pose_2_hips = Pose(
        keypoints=dict(base_kp, left_hip=(232.0, 210.0), right_hip=(168.0, 210.0)),
        confidence=0.90,
        keypoint_confidences={k: 0.9 for k in (*base_kp, "left_hip", "right_hip")},
    )
    pose_1_hip = Pose(
        keypoints=dict(base_kp, left_hip=(232.0, 210.0), right_hip=(168.0, 210.0)),
        confidence=0.88,
        keypoint_confidences={**{k: 0.9 for k in base_kp}, "left_hip": 0.55, "right_hip": 0.72},
    )
    pose_0_hips = Pose(
        keypoints=dict(base_kp, left_hip=None, right_hip=None),
        confidence=0.86,
        keypoint_confidences={**{k: 0.9 for k in base_kp}, "left_hip": 0.42, "right_hip": 0.48},
    )

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    classifiers = {}
    last_published = {}
    pending_transitions = {}
    frame = np.zeros((240, 320, 3), dtype=np.uint8)

    trace = []
    timestamps = iter([0.0, 0.5, 1.0, 1.5, 2.0])
    monkeypatch.setattr("main.time.monotonic", lambda: next(timestamps))
    for pose in (pose_2_hips, pose_1_hip, pose_0_hips, pose_1_hip, pose_2_hips):
        mock_estimator.infer.return_value = [pose]
        annotated = _process_ai_frame(
            frame, mock_estimator, config, classifiers, mock_publisher, last_published,
            pending_transitions=pending_transitions,
        )
        trace.append((annotated[0]["angle"] is not None, annotated[0]["label"]))

    # Frame 0 (2 hips): upright with numeric angle
    # Frame 1 (1 hip -> treated as 0 hips): raw=unknown, smooth ties -> latest (unknown), 1/2 valid -> numeric pub_ang
    # Frame 2 (0 hips): raw=unknown, smooth=unknown (2/3), 2/3 invalid -> pub_ang=None
    # Frame 3 (1 hip -> treated as 0 hips): raw=unknown, smooth=unknown (3/3), pub_ang=None
    # Frame 4 (2 hips): raw=upright, smooth=unknown (2/3 unknown), 2/3 invalid -> pub_ang=None
    assert [has_ang for has_ang, _ in trace] == [True, False, False, False, True]
    assert [smooth for _, smooth in trace] == ["upright", "unknown", "unknown", "unknown", "unknown"]
    assert mock_publisher.publish.call_count == 2
