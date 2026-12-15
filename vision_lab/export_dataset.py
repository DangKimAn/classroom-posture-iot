"""Export reviewed local samples for a later posture-classifier training run."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "labels.sqlite3"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "export" / "keypoint_labels.jsonl"


def export_dataset(db_path: Path, output_path: Path) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        rows = db.execute("""
            SELECT p.sample_id, p.person_index, s.original_path, s.annotated_path,
                   p.prediction_label, p.ground_truth_label, p.angle, p.confidence,
                   p.keypoints_json, p.keypoint_confidences_json, p.comments_json
            FROM persons p JOIN samples s ON s.sample_id = p.sample_id
            WHERE p.ground_truth_label IS NOT NULL AND p.ground_truth_label != ''
            ORDER BY s.created_at, p.person_index
        """).fetchall()
    with output_path.open("w", encoding="utf-8") as output:
        for row in rows:
            (sample_id, person_index, original_path, annotated_path, prediction,
             ground_truth, angle, confidence, keypoints, keypoint_confidences, comments) = row
            output.write(json.dumps({
                "sample_id": sample_id,
                "person_index": person_index,
                "image": original_path,
                "annotated_image": annotated_path,
                "prediction_label": prediction,
                "ground_truth_label": ground_truth,
                "angle": angle,
                "confidence": confidence,
                "keypoints": json.loads(keypoints),
                "keypoint_confidences": json.loads(keypoint_confidences),
                "comments": json.loads(comments),
            }, ensure_ascii=False) + "\n")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export confirmed local posture labels")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    count = export_dataset(args.db, args.output)
    print(f"Exported {count} reviewed persons to {args.output}")


if __name__ == "__main__":
    main()
