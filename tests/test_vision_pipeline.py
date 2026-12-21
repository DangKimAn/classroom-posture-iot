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
    assert set(event) == {"event_id", "ts", "seat_id", "label", "angles", "confidence", "model", "occupant_id"}
    assert event["occupant_id"] is None
    assert set(event["angles"]) == {"trunk"}
    assert re.fullmatch(r"[0-9a-f-]{36}", event["event_id"])
    assert event["ts"].endswith("Z")


def test_publisher_environment_defaults_are_not_credentials():
    os.environ.pop("MQTT_PASSWORD", None)
    from mqtt_publisher import MqttPublisher
    publisher = MqttPublisher(host="broker", port=1883)
    assert publisher.topic == "classroom/posture/events"
    assert publisher.heartbeat_topic == "classroom/posture/heartbeat"
    assert re.fullmatch(r"trk-[a-f0-9]{12}-7", publisher.occupant_id(7))
    assert publisher.occupant_id(None) is None


def test_publisher_heartbeat_is_separate_and_throttled(monkeypatch):
    import json
    from mqtt_publisher import MqttPublisher
    from types import SimpleNamespace

    publisher = MqttPublisher(host="broker")
    publisher._connected = True
    calls = []
    publisher._client = SimpleNamespace(
        publish=lambda topic, payload, qos, retain: calls.append((topic, json.loads(payload), qos, retain)) or SimpleNamespace(rc=0)
    )
    clock = iter([5.0, 6.0, 7.1])
    monkeypatch.setattr("mqtt_publisher.time.monotonic", lambda: next(clock))

    assert publisher.publish_heartbeat(["S02", "S01"], interval_seconds=2.0, active_seat_ttl_seconds=1.0)
    assert not publisher.publish_heartbeat(["S01"], interval_seconds=2.0, active_seat_ttl_seconds=1.0)
    assert publisher.publish_heartbeat(["S01"], interval_seconds=2.0, active_seat_ttl_seconds=1.0)
    topic, heartbeat, qos, retain = calls[-1]
    assert topic == "classroom/posture/heartbeat"
    assert heartbeat["active_seat_ids"] == ["S01"]
    assert qos == 1 and retain is False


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


def test_config_validation_rejects_invalid_occupant_confirmation():
    from vision.main import validate_config

    config = {
        "model": {"name": "mock", "keypoint_confidence": 0.5},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {
            "interval_seconds": 1,
            "posture_change_confirmation_seconds": 1.5,
            "occupant_change_confirmation_seconds": float("nan"),
        },
    }
    with pytest.raises(ValueError, match="transition confirmation"):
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


def test_pose_estimator_carries_persistent_tracker_id():
    from pose_estimator import PoseEstimator

    keypoints = Mock()
    keypoints.xy.cpu.return_value.tolist.return_value = [[(i, i + 2) for i in range(17)]]
    keypoints.conf.cpu.return_value.tolist.return_value = [[0.9] * 17]

    class FakeTensor:
        __module__ = "torch"

        def int(self):
            return self

        def cpu(self):
            return self

        def tolist(self):
            return [12]

    class FakeModel:
        def track(self, *_args, **_kwargs):
            return [Mock(keypoints=keypoints, boxes=Mock(id=FakeTensor()))]

    estimator = PoseEstimator()
    estimator._model = FakeModel()
    pose, = estimator.infer(None)
    assert pose.tracking_id == 12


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


def test_process_ai_frame_publishes_only_occupant_or_posture_transitions(monkeypatch):
    import numpy as np
    from unittest.mock import MagicMock
    import main as vision_main

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 3},
        "publisher": {
            "interval_seconds": 1.0,
            "publish_on_change": True,
            "posture_change_confirmation_seconds": 1.5,
        },
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 500, "bottom": 500}],
    }
    upright_pose = Pose(
        keypoints={
            "left_shoulder": (160.0, 50.0), "right_shoulder": (190.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
        tracking_id=7,
    )
    spike_pose = Pose(
        keypoints={
            "left_shoulder": (250.0, 50.0), "right_shoulder": (280.0, 50.0),
            "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
        },
        confidence=0.92,
        tracking_id=7,
    )

    timestamps = iter([10.0, 10.2, 10.4, 11.1, 11.2, 12.8])
    monkeypatch.setattr(vision_main.time, "monotonic", lambda: next(timestamps))

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    mock_publisher.occupant_id.side_effect = lambda track_id: f"trk-session-{track_id}"
    classifiers = {}
    last_published = {}
    pending_transitions = {}
    frame = np.zeros((300, 300, 3), dtype=np.uint8)

    # First state is published.
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert mock_publisher.publish.call_count == 1

    # Same occupant and label do not create another event.
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert mock_publisher.publish.call_count == 1

    # Same smoothed label still does not create another event.
    mock_estimator.infer.return_value = [spike_pose]
    annotated_spike = vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert annotated_spike[0]["angle"] > 25.0
    assert annotated_spike[0]["label"] == "upright"
    assert mock_publisher.publish.call_count == 1

    # Same occupant and label remain suppressed regardless of interval.
    mock_estimator.infer.return_value = [upright_pose]
    vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert mock_publisher.publish.call_count == 1
    published_event = mock_publisher.publish.call_args.args[0]
    assert published_event["label"] == "upright"
    assert published_event["angles"]["trunk"] == pytest.approx(0.0, abs=0.1)
    assert published_event["occupant_id"] == "trk-session-7"

    # A brief occupant-ID change is suppressed; a stable change is published.
    new_occupant = Pose(
        keypoints=upright_pose.keypoints, confidence=0.92, tracking_id=8,
    )
    mock_estimator.infer.return_value = [new_occupant]
    vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert mock_publisher.publish.call_count == 1
    vision_main._process_ai_frame(
        frame, mock_estimator, config, classifiers, mock_publisher, last_published,
        pending_transitions=pending_transitions,
    )
    assert mock_publisher.publish.call_count == 2
    assert mock_publisher.publish.call_args.args[0]["occupant_id"] == "trk-session-8"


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


def test_pose_estimator_falls_back_when_track_fails():
    from types import SimpleNamespace
    from pose_estimator import PoseEstimator

    class FakeTensor:
        def __init__(self, rows):
            self._rows = rows

        def cpu(self):
            return self

        def tolist(self):
            return self._rows

    class FailingTrackerModel:
        def __init__(self):
            self.track_calls = 0
            self.detect_calls = 0

        def track(self, *_args, **_kwargs):
            self.track_calls += 1
            raise ModuleNotFoundError("No module named 'lap'", name="lap")

        def __call__(self, *_args, **_kwargs):
            self.detect_calls += 1
            xy = [[(0.0, 0.0)] * 17]
            xy[0][5] = (100.0, 100.0)
            xy[0][6] = (140.0, 100.0)
            conf = [[0.9] * 17]
            return [SimpleNamespace(keypoints=SimpleNamespace(xy=FakeTensor(xy), conf=FakeTensor(conf)), boxes=None)]

    estimator = PoseEstimator()
    fake_model = FailingTrackerModel()
    estimator._model = fake_model

    first_poses = estimator.infer("frame-1")
    second_poses = estimator.infer("frame-2")

    assert len(first_poses) == 1
    assert first_poses[0].tracking_id is None
    assert len(second_poses) == 1
    assert second_poses[0].tracking_id is None
    assert fake_model.track_calls == 1
    assert fake_model.detect_calls == 2


def test_pose_estimator_does_not_hide_non_dependency_tracker_errors():
    from pose_estimator import PoseEstimator

    class BrokenTrackerModel:
        def track(self, *_args, **_kwargs):
            raise RuntimeError("inference failed")

        def __call__(self, *_args, **_kwargs):
            raise AssertionError("detection fallback must not run")

    estimator = PoseEstimator()
    estimator._model = BrokenTrackerModel()

    with pytest.raises(RuntimeError, match="inference failed"):
        estimator.infer(None)


def test_publisher_heartbeat_sends_immediately_even_at_low_monotonic_time(monkeypatch):
    import mqtt_publisher as publisher_module
    from mqtt_publisher import MqttPublisher

    sent = []
    publisher = MqttPublisher()
    monkeypatch.setattr(publisher_module.time, "monotonic", lambda: 0.5)
    monkeypatch.setattr(publisher, "_publish_payload", lambda topic, payload: sent.append((topic, payload)) or True)

    assert publisher.publish_heartbeat(["S01"], interval_seconds=2.0) is True
    assert len(sent) == 1
    assert sent[0][1]["active_seat_ids"] == ["S01"]
    assert publisher.publish_heartbeat(["S01"], interval_seconds=2.0) is False


def test_publisher_liveness_reset_drops_previously_observed_seats():
    from mqtt_publisher import MqttPublisher

    publisher = MqttPublisher()
    publisher._active_seat_last_seen = {"S01": 123.0}
    publisher._last_heartbeat_at = 122.0

    publisher.reset_liveness()

    assert publisher._active_seat_last_seen == {}
    assert publisher._last_heartbeat_at is None


def test_vision_control_commands_are_strict_and_stop_gates_publications():
    import json
    from uuid import uuid4
    from vision.control import VisionRunControl, decode_control_message

    command_id = str(uuid4())
    raw = json.dumps({"command_id": command_id, "action": "stop"}).encode()
    assert decode_control_message(raw) == (command_id, "stop")
    with pytest.raises(ValueError):
        decode_control_message(json.dumps({"command_id": command_id.upper(), "action": "stop"}).encode())
    with pytest.raises(ValueError):
        decode_control_message(json.dumps({"command_id": command_id, "action": "stop", "seat_id": "S01"}).encode())

    control = VisionRunControl()
    calls = []
    first_generation = control.generation()
    control.apply("start")
    assert control.generation() == first_generation
    control.while_running(lambda: calls.append("published"), expected_generation=first_generation)
    control.apply("stop")
    stopped_generation = control.generation()
    assert control.is_running() is False
    control.apply("stop")
    assert control.generation() == stopped_generation
    assert control.while_running(lambda: calls.append("should-not-publish")) == (False, None)
    control.apply("start")
    assert control.is_running() is True
    # A frame inferred before the stop/start pair cannot publish afterward.
    assert control.while_running(
        lambda: calls.append("stale-frame"), expected_generation=first_generation,
    ) == (False, None)
    assert calls == ["published"]


def test_split_transition_confirmation_for_label_occupant_and_null_recovery(monkeypatch):
    import numpy as np
    from unittest.mock import MagicMock
    import main as vision_main

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 1},
        "publisher": {
            "interval_seconds": 1.0,
            "publish_on_change": True,
            "posture_change_confirmation_seconds": 1.5,
            "occupant_change_confirmation_seconds": 2.0,
        },
        "seat_regions": [{"seat_id": "S01", "left": 0, "top": 0, "right": 500, "bottom": 500}],
    }
    upright_kp = {
        "left_shoulder": (160.0, 50.0), "right_shoulder": (190.0, 50.0),
        "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
    }
    slouch_kp = {
        "left_shoulder": (250.0, 50.0), "right_shoulder": (280.0, 62.0),
        "left_hip": (160.0, 210.0), "right_hip": (190.0, 210.0),
    }

    clock = {"now": 10.0}
    monkeypatch.setattr(vision_main.time, "monotonic", lambda: clock["now"])

    mock_estimator = MagicMock()
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    mock_publisher.occupant_id.side_effect = lambda tid: f"trk-sess-{tid}" if tid is not None else None
    classifiers = {}
    last_published = {}
    pending = {}
    frame = np.zeros((300, 300, 3), dtype=np.uint8)

    # 1. Initial publish for occupant 7 upright
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=7)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 1

    # 2. Transient tracking loss (7 -> None for 1.6s -> 7) must NOT emit null or re-emit 7
    clock["now"] = 11.0
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=None)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    clock["now"] = 12.6
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 1

    clock["now"] = 12.8
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=7)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 1
    assert pending == {}

    # 3. Label-only change confirms at 1.5s (not delayed to 2.0s)
    clock["now"] = 15.0
    mock_estimator.infer.return_value = [Pose(slouch_kp, 0.92, tracking_id=7)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    clock["now"] = 16.5
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 2
    assert mock_publisher.publish.call_args.args[0]["label"] == "slouching"
    assert mock_publisher.publish.call_args.args[0]["occupant_id"] == "trk-sess-7"

    # 4. Sustained occupant + label change waits for max(1.5, 2.0) = 2.0s
    clock["now"] = 20.0
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=8)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    clock["now"] = 21.6
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 2  # Not yet confirmed at 1.6s

    clock["now"] = 22.0
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 3
    assert mock_publisher.publish.call_args.args[0]["occupant_id"] == "trk-sess-8"
    assert mock_publisher.publish.call_args.args[0]["label"] == "upright"

    # 5. Occupant-only change uses the 2.0s threshold too.
    clock["now"] = 25.0
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=9)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    clock["now"] = 26.9
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 3
    clock["now"] = 27.0
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 4
    assert mock_publisher.publish.call_args.args[0]["occupant_id"] == "trk-sess-9"

    # 6. A sustained null-ID transition also waits for occupant confirmation.
    clock["now"] = 30.0
    mock_estimator.infer.return_value = [Pose(upright_kp, 0.92, tracking_id=None)]
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    clock["now"] = 31.9
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 4
    clock["now"] = 32.0
    vision_main._process_ai_frame(frame, mock_estimator, config, classifiers, mock_publisher, last_published, pending_transitions=pending)
    assert mock_publisher.publish.call_count == 5
    assert mock_publisher.publish.call_args.args[0]["occupant_id"] is None


def test_debug_cadence_logs_once_per_inference_frame_with_dt_ms(monkeypatch, caplog):
    import logging
    import numpy as np
    from unittest.mock import MagicMock
    import main as vision_main

    config = {
        "model": {"name": "yolov8n-pose.pt", "keypoint_confidence": 0.5, "imgsz": 320},
        "classifier": {"upright_max": 15, "leaning_min": 20, "slouching_min": 25, "smoothing_window": 1},
        "publisher": {"interval_seconds": 1.0, "publish_on_change": True},
        "seat_assignment": {"mode": "auto"},
        "seat_regions": [],
    }
    pose_a = Pose(
        {"left_shoulder": (100.0, 50.0), "right_shoulder": (130.0, 50.0),
         "left_hip": (100.0, 210.0), "right_hip": (130.0, 210.0)},
        0.90, tracking_id=1,
    )
    pose_b = Pose(
        {"left_shoulder": (300.0, 50.0), "right_shoulder": (330.0, 50.0),
         "left_hip": (300.0, 210.0), "right_hip": (330.0, 210.0)},
        0.85, tracking_id=None,
    )
    clock = {"now": 100.0}
    monkeypatch.setattr(vision_main.time, "monotonic", lambda: clock["now"])

    mock_estimator = MagicMock()
    mock_estimator.infer.return_value = [pose_a, pose_b]
    mock_publisher = MagicMock()
    mock_publisher.publish.return_value = True
    mock_publisher.occupant_id.side_effect = lambda tid: f"trk-s-{tid}" if tid is not None else None
    cadence_state = {"last_infer_started_at": None}
    frame = np.zeros((300, 500, 3), dtype=np.uint8)

    with caplog.at_level(logging.DEBUG, logger=vision_main.LOGGER.name):
        vision_main._process_ai_frame(frame, mock_estimator, config, {}, mock_publisher, {}, cadence_state=cadence_state)
        clock["now"] = 100.285
        vision_main._process_ai_frame(frame, mock_estimator, config, {}, mock_publisher, {}, cadence_state=cadence_state)

    cadence_logs = [rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("Inference cadence ")]
    assert len(cadence_logs) == 2
    assert "dt_ms=--" in cadence_logs[0]
    assert "poses=2 null_tracks=1" in cadence_logs[0]
    assert "dt_ms=285.0" in cadence_logs[1]
    assert "S01:trk-s-1(0.90)" in cadence_logs[1]
    assert "S02:null(0.85)" in cadence_logs[1]


def test_load_vision_dotenv_loads_only_vision_keys_without_overwriting(tmp_path, monkeypatch):
    import os
    import main as vision_main

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n"
        "CAM_STREAM_URL=http://192.168.0.190/stream\n"
        "MQTT_USERNAME=vision_user\n"
        "MQTT_PASSWORD=\"secret_mqtt_pass\"\n"
        "DB_PASSWORD=should_not_load\n"
        "VISION_CONTROL_TOKEN=should_not_load_either\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CAM_STREAM_URL", "http://already-set/stream")
    monkeypatch.setenv("MQTT_HOST", "")
    monkeypatch.delenv("MQTT_USERNAME", raising=False)
    monkeypatch.delenv("MQTT_PASSWORD", raising=False)
    monkeypatch.delenv("DB_PASSWORD", raising=False)
    monkeypatch.delenv("VISION_CONTROL_TOKEN", raising=False)

    env_file.write_text(
        "# comment\n"
        "CAM_STREAM_URL=http://192.168.0.190/stream\n"
        "MQTT_HOST=from_dotenv\n"
        "MQTT_USERNAME=vision_user\n"
        "MQTT_PASSWORD=\"secret_mqtt_pass\"\n"
        "DB_PASSWORD=should_not_load\n"
        "VISION_CONTROL_TOKEN=should_not_load_either\n",
        encoding="utf-8",
    )

    vision_main.load_vision_dotenv(env_file)

    assert os.environ["CAM_STREAM_URL"] == "http://already-set/stream"
    assert os.environ["MQTT_HOST"] == ""
    assert os.environ["MQTT_USERNAME"] == "vision_user"
    assert os.environ["MQTT_PASSWORD"] == "secret_mqtt_pass"
    assert "DB_PASSWORD" not in os.environ
    assert "VISION_CONTROL_TOKEN" not in os.environ
