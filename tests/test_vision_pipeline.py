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
    assert classifier.classify_raw(20.0) == "leaning"
    assert classifier.classify_raw(25.0) == "slouching"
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
