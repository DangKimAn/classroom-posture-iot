import os
import re
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "vision"))

from angle import calculate_angle_vertical, trunk_angle_from_keypoints
from classifier import PostureClassifier
from mqtt_publisher import build_event
from seat_assignment import assign_seat, reference_point
from pose_estimator import Pose, prepare_keypoints_for_geometry


def test_angle_rejects_missing_and_duplicate_points():
    assert calculate_angle_vertical(None, (1, 2)) is None
    assert calculate_angle_vertical((1, 2), (1, 2)) is None
    assert trunk_angle_from_keypoints({"left_shoulder": (1, 1)}) is None


def test_profile_view_uses_trunk_not_face_direction_for_angle():
    keypoints = {
        "nose": (20.0, 20.0), "left_ear": (44.0, 35.0),
        "left_shoulder": (50.0, 50.0), "right_shoulder": (70.0, 50.0),
        "left_hip": (48.0, 110.0), "right_hip": None,
    }

    angle = trunk_angle_from_keypoints(keypoints)

    assert angle is not None
    assert angle < 15.0


def test_profile_forward_head_adds_slouch_signal_when_trunk_is_vertical():
    keypoints = {
        "nose": (100.0, 30.0), "left_ear": (90.0, 35.0),
        "left_shoulder": (65.0, 60.0), "right_shoulder": (75.0, 60.0),
        "left_hip": (60.0, 180.0), "right_hip": (62.0, 180.0),
    }

    angle = trunk_angle_from_keypoints(keypoints)

    assert angle is not None
    assert angle >= 20.0


def test_profile_upright_head_does_not_trigger_forward_slouch():
    keypoints = {
        "nose": (85.0, 30.0), "left_ear": (75.0, 35.0),
        "left_shoulder": (65.0, 60.0), "right_shoulder": (75.0, 60.0),
        "left_hip": (60.0, 180.0), "right_hip": (62.0, 180.0),
    }

    angle = trunk_angle_from_keypoints(keypoints)

    assert angle is not None
    assert angle < 20.0


def test_classifier_boundaries_and_smoothing():
    classifier = PostureClassifier(window_size=3)
    assert classifier.classify_raw(15.0) == "upright"
    assert classifier.classify_raw(19.9) == "unknown"
    assert classifier.classify_raw(20.0, is_lateral=False) == "unknown"
    assert classifier.classify_raw(24.9, is_lateral=False) == "unknown"
    assert classifier.classify_raw(20.0, is_lateral=True) == "leaning"
    assert classifier.classify_raw(25.0, is_lateral=True) == "leaning"
    assert classifier.classify_raw(25.0, is_lateral=False) == "slouching"
    assert classifier.classify(None)[0] == "unknown"
    assert classifier.classify(10.0)[0] == "upright"
    assert classifier.classify(10.0)[0] == "upright"


def test_anonymous_seat_assignment():
    regions = [{"seat_id": "S01", "left": 0, "top": 0, "right": 100, "bottom": 100}]
    keypoints = {"left_hip": (40, 60), "right_hip": (60, 60)}
    assert reference_point(keypoints) == (50.0, 60.0)
    assert assign_seat(reference_point(keypoints), regions) == "S01"
    assert assign_seat((101, 60), regions) is None


def test_contract_event_contains_only_required_fields():
    event = build_event("S01", "leaning", 20.0, 0.91, "yolov8n-pose.pt")
    assert set(event) == {"event_id", "ts", "seat_id", "label", "angles", "confidence", "model"}
    assert set(event["angles"]) == {"trunk"}
    assert re.fullmatch(r"[0-9a-f-]{36}", event["event_id"])
    assert event["ts"].endswith("Z")


def test_publisher_environment_defaults_are_not_credentials():
    os.environ.pop("MQTT_PASSWORD", None)
    from mqtt_publisher import MqttPublisher
    publisher = MqttPublisher(host="broker", port=1883)
    assert publisher.topic == "classroom/posture/events"


def test_package_import_and_config_validation():
    from vision.main import validate_config

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 5},
        "publisher": {"interval_seconds": 1, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 10, "bottom": 10}],
    }
    assert validate_config(config) is config
    config["publisher"]["interval_seconds"] = 0
    with pytest.raises(ValueError, match="interval"):
        validate_config(config)


def test_pose_estimator_is_lazy_without_ultralytics_import():
    from pose_estimator import PoseEstimator

    estimator = PoseEstimator()
    assert estimator._model is None


def test_pose_estimator_keeps_arm_points_above_the_confidence_threshold():
    from pose_estimator import PoseEstimator

    keypoints = Mock()
    keypoints.xy.cpu.return_value.tolist.return_value = [[(i, i + 2) for i in range(17)]]
    confidence = [0.0] * 17
    confidence[5:11] = [0.8, 0.8, 0.9, 0.6, 0.5, 0.4]
    keypoints.conf.cpu.return_value.tolist.return_value = [confidence]
    estimator = PoseEstimator()
    estimator._model = Mock(return_value=[Mock(keypoints=keypoints)])

    pose, = estimator.infer(None)

    assert pose.keypoints["left_elbow"] == (7.0, 9.0)
    assert pose.keypoints["right_elbow"] == (8.0, 10.0)
    assert pose.keypoints["left_wrist"] == (9.0, 11.0)
    assert pose.keypoints["right_wrist"] is None
    assert pose.confidence == pytest.approx(0.8)


def test_profile_pose_discards_far_hip_before_midpoint_geometry():
    pose = Pose(
        keypoints={
            "nose": (20.0, 20.0),
            "left_shoulder": (50.0, 50.0), "right_shoulder": (70.0, 50.0),
            "left_hip": (48.0, 110.0), "right_hip": (54.0, 110.0),
        },
        confidence=0.8,
        keypoint_confidences={
            "left_shoulder": 0.91, "right_shoulder": 0.88,
            "left_hip": 0.82, "right_hip": 0.78,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose)

    assert prepared.keypoints["left_hip"] == (48.0, 110.0)
    assert prepared.keypoints["right_hip"] is None


def test_profile_gate_does_not_depend_on_projected_hip_span():
    pose = Pose(
        keypoints={
            "nose": (20.0, 20.0),
            "left_shoulder": (50.0, 50.0), "right_shoulder": (70.0, 50.0),
            "left_hip": (45.0, 110.0), "right_hip": (85.0, 112.0),
        },
        confidence=0.8,
        keypoint_confidences={
            "left_shoulder": 0.91, "right_shoulder": 0.88,
            "left_hip": 0.82, "right_hip": 0.78,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose)

    assert prepared.keypoints["left_hip"] == (45.0, 110.0)
    assert prepared.keypoints["right_hip"] is None


def test_low_confidence_hip_is_not_used_for_geometry():
    pose = Pose(
        keypoints={"left_hip": (40.0, 100.0), "right_hip": (60.0, 100.0)},
        confidence=0.8,
        keypoint_confidences={"left_hip": 0.59, "right_hip": 0.81},
    )

    prepared = prepare_keypoints_for_geometry(pose)

    assert prepared.keypoints["left_hip"] is None
    assert prepared.keypoints["right_hip"] == (60.0, 100.0)


def test_near_profile_keeps_one_high_confidence_same_side_pair():
    pose = Pose(
        keypoints={
            "nose": (22.0, 25.0),
            "left_shoulder": (50.0, 50.0), "right_shoulder": (72.0, 50.0),
            "left_hip": (48.0, 112.0), "right_hip": (92.0, 72.0),
        },
        confidence=0.86,
        keypoint_confidences={
            "left_shoulder": 0.93, "right_shoulder": 0.74,
            "left_hip": 0.91, "right_hip": 0.73,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose, near_profile_nose_offset=0.35)

    assert prepared.keypoints["left_shoulder"] == (50.0, 50.0)
    assert prepared.keypoints["left_hip"] == (48.0, 112.0)
    assert prepared.keypoints["right_shoulder"] is None
    assert prepared.keypoints["right_hip"] is None


def test_near_profile_rejects_low_confidence_side_even_if_geometry_is_valid():
    pose = Pose(
        keypoints={
            "nose": (90.0, 25.0),
            "left_shoulder": (50.0, 50.0), "right_shoulder": (72.0, 50.0),
            "left_hip": (48.0, 112.0), "right_hip": (70.0, 112.0),
        },
        confidence=0.86,
        keypoint_confidences={
            "left_shoulder": 0.92, "right_shoulder": 0.58,
            "left_hip": 0.91, "right_hip": 0.55,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose, near_profile_nose_offset=0.35)

    assert prepared.keypoints["left_hip"] is None
    assert prepared.keypoints["right_hip"] is None


def test_near_profile_rejects_side_with_invalid_trunk_vector():
    pose = Pose(
        keypoints={
            "nose": (20.0, 25.0),
            "left_shoulder": (50.0, 50.0), "right_shoulder": (72.0, 50.0),
            "left_hip": (145.0, 80.0), "right_hip": (90.0, 72.0),
        },
        confidence=0.86,
        keypoint_confidences={
            "left_shoulder": 0.92, "right_shoulder": 0.91,
            "left_hip": 0.90, "right_hip": 0.91,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose, near_profile_nose_offset=0.35)

    assert prepared.keypoints["left_hip"] is None
    assert prepared.keypoints["right_hip"] is None


def test_side_view_without_head_filters_far_side_by_ratio():
    pose = Pose(
        keypoints={
            "nose": None,
            "left_shoulder": (160.0, 20.0), "right_shoulder": (195.0, 25.0),
            "left_hip": (155.0, 180.0), "right_hip": (185.0, 182.0),
        },
        confidence=0.85,
        keypoint_confidences={
            "left_shoulder": 0.92, "right_shoulder": 0.78,
            "left_hip": 0.89, "right_hip": 0.74,
        },
    )

    prepared = prepare_keypoints_for_geometry(pose)

    assert prepared.keypoints["left_shoulder"] == (160.0, 20.0)
    assert prepared.keypoints["left_hip"] == (155.0, 180.0)
    assert prepared.keypoints["right_shoulder"] is None
    assert prepared.keypoints["right_hip"] is None


def test_side_view_empty_confidence_map_falls_back_to_pose_confidence():
    pose = Pose(
        keypoints={
            "nose": None,
            "left_shoulder": (160.0, 20.0), "right_shoulder": (195.0, 25.0),
            "left_hip": (155.0, 180.0), "right_hip": (185.0, 182.0),
        },
        confidence=0.85,
        keypoint_confidences={},
    )

    prepared = prepare_keypoints_for_geometry(pose)

    assert (prepared.keypoints["left_hip"] is not None) ^ (prepared.keypoints["right_hip"] is not None)


def test_classifier_smooth_angle_median_and_invalid_majority():
    clf = PostureClassifier(window_size=3)
    # Startup warmup: 1 valid, then 1 invalid (tie is not strict majority), then 2 invalid (strict majority)
    assert clf.smooth_angle(10.0) == pytest.approx(10.0)
    assert clf.smooth_angle(None) == pytest.approx(10.0)
    assert clf.smooth_angle(float("nan")) is None

    # Rejects bool, inf, negative as invalid
    clf_invalid = PostureClassifier(window_size=3)
    assert clf_invalid.smooth_angle(True) is None
    assert clf_invalid.smooth_angle(float("inf")) is None
    assert clf_invalid.smooth_angle(-5.0) is None

    # Single-frame outlier spike is rejected by window median
    clf_spike = PostureClassifier(window_size=3)
    assert clf_spike.smooth_angle(5.0) == pytest.approx(5.0)
    assert clf_spike.smooth_angle(6.0) == pytest.approx(5.5)
    assert clf_spike.smooth_angle(26.44) == pytest.approx(6.0)

    # Window size 1 passes through exact angle or None
    clf_one = PostureClassifier(window_size=1)
    assert clf_one.smooth_angle(14.5) == pytest.approx(14.5)
    assert clf_one.smooth_angle(None) is None


def test_process_ai_frame_publishes_median_angle_and_keeps_raw_overlay():
    import numpy as np
    from unittest.mock import MagicMock
    from main import _process_ai_frame

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 0.0001, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 500, "bottom": 500}],
    }
    upright_pose = Pose(
        keypoints={
            "left_shoulder": (160.0, 50.0), "right_shoulder": (190.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
    )
    spike_pose = Pose(
        keypoints={
            "left_shoulder": (250.0, 50.0), "right_shoulder": (280.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
    )

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    classifiers = {}
    last_published = {}
    frame = np.zeros((300, 300, 3), dtype=np.uint8)

    for pose in (upright_pose, upright_pose, spike_pose):
        mock_estimator.infer.return_value = [pose]
        last_published.clear()
        annotated = _process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)

    # Frame 3 has raw spike ~29.4° on overlay, but published label is upright and published angle is window median (0.0°)
    assert mock_publisher.publish.call_count == 3
    assert annotated[0]["angle"] > 25.0
    assert annotated[0]["label"] == "upright"
    last_event = mock_publisher.publish.call_args.args[0]
    assert last_event["label"] == "upright"
    assert last_event["angles"]["trunk"] == pytest.approx(0.0, abs=0.1)


def test_process_ai_frame_respects_publish_on_change_and_interval_with_median_angle(monkeypatch):
    import numpy as np
    from unittest.mock import MagicMock
    import main as vision_main

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 500, "bottom": 500}],
    }
    upright_pose = Pose(
        keypoints={
            "left_shoulder": (160.0, 50.0), "right_shoulder": (190.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
    )
    spike_pose = Pose(
        keypoints={
            "left_shoulder": (250.0, 50.0), "right_shoulder": (280.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
    )

    timestamps = iter([10.0, 10.2, 10.4, 11.1])
    monkeypatch.setattr(vision_main.time, "monotonic", lambda: next(timestamps))

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    classifiers = {}
    last_published = {}
    frame = np.zeros((300, 300, 3), dtype=np.uint8)

    # Frame 1 (t=10.0): initial publish
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
    assert mock_publisher.publish.call_count == 1

    # Frame 2 (t=10.2): same label within interval -> suppressed
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
    assert mock_publisher.publish.call_count == 1

    # Frame 3 (t=10.4): raw spike > 25°, smoothed label stays upright -> suppressed by publish_on_change
    mock_estimator.infer.return_value = [spike_pose]
    annotated_spike = vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
    )
    assert annotated_spike[0]["angle"] > 25.0
    assert annotated_spike[0]["label"] == "upright"
    assert mock_publisher.publish.call_count == 1

    # Frame 4 (t=11.1): interval elapsed -> publishes upright with window median angle (0.0°), not the spike
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published)
    assert mock_publisher.publish.call_count == 2
    published_event = mock_publisher.publish.call_args.args[0]
    assert published_event["label"] == "upright"
    assert published_event["angles"]["trunk"] == pytest.approx(0.0, abs=0.1)


def test_capture_reconnects_after_read_failure(monkeypatch):
    from capture import VideoCaptureStream

    class FakeCapture:
        connections = 0

        def __init__(self, _source):
            self.connection_number = FakeCapture.connections
            FakeCapture.connections += 1

        def isOpened(self):
            return True

        def read(self):
            return (self.connection_number > 0, "frame")

        def release(self):
            return None

    class FakeCv2:
        VideoCapture = FakeCapture

    monkeypatch.setitem(sys.modules, "cv2", FakeCv2)
    stream = VideoCaptureStream(source="mock://camera", reconnect_delay_seconds=0)
    assert stream.read() == "frame"


def test_publisher_failure_uses_retry_backoff(monkeypatch):
    from mqtt_publisher import MqttPublisher

    publisher = MqttPublisher(retry_delay_seconds=60)

    def fail_connect():
        raise OSError("broker unavailable")

    monkeypatch.setattr(publisher, "connect", fail_connect)
    assert publisher.publish(build_event("S01", "unknown", None, 0.0, "test")) is False
    assert publisher.publish(build_event("S01", "unknown", None, 0.0, "test")) is False
