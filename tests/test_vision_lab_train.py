import json
from pathlib import Path

import pytest

pytest.importorskip("torch", reason="Vision Lab training tests require the optional torch dependency")

from vision_lab.train_classifier import LABELS, keypoint_features, train
from vision_lab.storage import init_db, save_sample


def test_keypoint_features_have_fixed_shape_and_visibility():
    values = keypoint_features({'left_shoulder': [10, 10]}, {'left_shoulder': 0.8})
    assert len(values) == 13 * 4
    assert values[5 * 4 + 2:5 * 4 + 4] == [1.0, 0.8]


def test_train_saves_all_confirmed_labels(tmp_path: Path):
    db = tmp_path / 'labels.sqlite3'
    root = tmp_path / 'data'
    init_db(db)
    keypoints = {'left_shoulder': [10, 10], 'right_shoulder': [20, 10], 'left_hip': [10, 30], 'right_hip': [20, 30]}
    for index, label in enumerate(LABELS):
        save_sample(db, b'a', b'b', f'{index}.jpg', [{
            'prediction_label': label, 'ground_truth_label': label, 'confidence': .8,
            'keypoints': keypoints, 'keypoint_confidences': {}, 'comments': {},
        }], root)
    output = tmp_path / 'model.pt'
    result = train(db, output, epochs=2)
    assert result['samples'] == 4
    assert output.is_file()
