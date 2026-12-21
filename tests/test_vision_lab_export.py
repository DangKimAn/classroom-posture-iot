import json
import sqlite3
from pathlib import Path

from vision_lab.export_dataset import export_dataset
from vision_lab.storage import init_db, save_sample


def test_export_contains_only_confirmed_person_rows(tmp_path: Path):
    db_path = tmp_path / "labels.sqlite3"
    root = tmp_path / "data"
    init_db(db_path)
    save_sample(db_path, b"a", b"b", "a.jpg", [{
        "prediction_label": "unknown", "ground_truth_label": "slouching",
        "confidence": 0.7, "keypoints": {"nose": [1, 2]},
        "keypoint_confidences": {}, "comments": {},
    }], root)
    output = tmp_path / "export" / "dataset.jsonl"

    assert export_dataset(db_path, output) == 1
    row = json.loads(output.read_text(encoding="utf-8"))
    assert row["ground_truth_label"] == "slouching"
    assert row["prediction_label"] == "unknown"
