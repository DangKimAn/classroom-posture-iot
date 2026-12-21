import sqlite3
from pathlib import Path

from vision_lab.storage import init_db, save_sample


def test_save_sample_persists_images_labels_and_comments(tmp_path: Path):
    db_path = tmp_path / "labels.sqlite3"
    data_root = tmp_path / "data"
    init_db(db_path)

    sample_id = save_sample(
        db_path, b"original", b"annotated", "pasted.png", [{
            "seat_id": "S01", "prediction_label": "upright", "ground_truth_label": "slouching",
            "angle": 18.2, "confidence": 0.88, "keypoints": {"nose": [1, 2]},
            "keypoint_confidences": {"nose": 0.91}, "comments": {"nose": "điểm hơi lệch"},
        }], data_root,
    )

    with sqlite3.connect(db_path) as db:
        sample = db.execute("SELECT source_filename FROM samples WHERE sample_id = ?", (sample_id,)).fetchone()
        person = db.execute("SELECT prediction_label, ground_truth_label, comments_json FROM persons WHERE sample_id = ?", (sample_id,)).fetchone()
    assert sample == ("pasted.png",)
    assert person == ("upright", "slouching", '{"nose": "điểm hơi lệch"}')
    assert (data_root / "images" / f"{sample_id}.jpg").read_bytes() == b"original"
    assert (data_root / "annotated" / f"{sample_id}.jpg").read_bytes() == b"annotated"
