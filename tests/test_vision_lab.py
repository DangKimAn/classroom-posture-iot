import base64
import sys
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from vision.main import load_config
from vision.pose_estimator import Pose
from vision_lab.local_web import encode_result, evaluate_frame, _multipart_image


def test_multipart_image_extracts_first_file_without_writing(tmp_path):
    boundary = '----posture-lab'
    payload = (
        f'--{boundary}\r\n'
        'Content-Disposition: form-data; name="image"; filename="sample.jpg"\r\n'
        'Content-Type: image/jpeg\r\n\r\n'
    ).encode() + b'jpeg-bytes\r\n' + f'--{boundary}--\r\n'.encode()
    assert _multipart_image(payload, f'multipart/form-data; boundary={boundary}') == b'jpeg-bytes'
    assert list(tmp_path.iterdir()) == []


def test_evaluate_frame_uses_single_frame_classification_without_publisher():
    config = load_config(PROJECT_ROOT / 'vision' / 'config.yaml')
    keypoints = {
        'nose': (50.0, 20.0),
        'left_shoulder': (40.0, 50.0), 'right_shoulder': (60.0, 50.0),
        'left_hip': (42.0, 110.0), 'right_hip': (58.0, 110.0),
        'left_elbow': None, 'right_elbow': None, 'left_wrist': None, 'right_wrist': None,
        'left_eye': None, 'right_eye': None, 'left_ear': None, 'right_ear': None,
    }
    estimator = Mock()
    estimator.infer.return_value = [Pose(keypoints, 0.9)]
    frame = np.zeros((480, 640, 3), dtype=np.uint8)

    learned = Mock(return_value="slouching")
    annotated, results = evaluate_frame(frame, estimator, config, learned)

    assert annotated.shape == frame.shape
    assert len(results) == 1
    assert results[0]['label'] == 'upright'
    assert results[0]['learned_label'] == 'slouching'
    assert results[0]['backward_angle'] is None
    assert results[0]['backward_recline'] is False
    estimator.infer.assert_called_once_with(frame)
    learned.assert_called_once()


@pytest.mark.parametrize("facing,hip_shift,expected_warning", [
    (1, 32, True),
    (-1, 32, True),
    (1, 0, False),
    (1, -32, False),
])
def test_recline_warning_uses_signed_torso_angle(facing, hip_shift, expected_warning):
    def point(x, y):
        return (130 + facing * x, y)

    # The face points forward in all cases, including when the torso is vertical.
    keypoints = {
        "nose": point(27, 15), "left_ear": point(0, 24),
        "left_shoulder": point(0, 48), "right_shoulder": point(12, 50),
        "left_hip": point(hip_shift, 138), "right_hip": point(12 + hip_shift, 140),
    }
    estimator = Mock()
    estimator.infer.return_value = [Pose(keypoints, 0.9)]
    config = load_config(PROJECT_ROOT / "vision" / "config.yaml")

    _, (result,) = evaluate_frame(np.zeros((180, 260, 3), dtype=np.uint8), estimator, config)

    assert result["backward_angle"] == pytest.approx(19.57 * (hip_shift / 32), abs=0.01)
    assert result["backward_recline"] is expected_warning


def test_head_turn_with_frontal_shoulders_does_not_trigger_recline():
    keypoints = {
        "nose": (77, 20), "left_ear": (48, 25),
        "left_shoulder": (30, 50), "right_shoulder": (90, 50),
        "left_hip": (61, 120), "right_hip": (121, 120),
    }
    estimator = Mock()
    estimator.infer.return_value = [Pose(keypoints, 0.9)]
    config = load_config(PROJECT_ROOT / "vision" / "config.yaml")

    _, (result,) = evaluate_frame(np.zeros((180, 260, 3), dtype=np.uint8), estimator, config)

    assert result["backward_angle"] is None
    assert result["backward_recline"] is False


def test_encode_result_is_json_safe_and_keeps_only_public_detection_fields():
    frame = np.zeros((12, 16, 3), dtype=np.uint8)
    result = encode_result(frame, [{'seat_id': 'S01', 'label': 'upright', 'angle': 2.0, 'confidence': 0.8, 'keypoints': {'nose': (1, 2)}}])
    assert result['count'] == 1
    assert result['image'].startswith('data:image/jpeg;base64,')
    base64.b64decode(result['image'].split(',', 1)[1])
    assert result['detections'][0]['seat_id'] == 'S01'
    assert result['detections'][0]['keypoints'] == {'nose': (1, 2)}
