"""SQLite storage for local posture labeling samples."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS samples (
            sample_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            source_filename TEXT NOT NULL,
            original_path TEXT NOT NULL,
            annotated_path TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS persons (
            sample_id TEXT NOT NULL REFERENCES samples(sample_id) ON DELETE CASCADE,
            person_index INTEGER NOT NULL,
            seat_id TEXT,
            prediction_label TEXT NOT NULL,
            ground_truth_label TEXT NOT NULL,
            angle REAL,
            confidence REAL NOT NULL,
            keypoints_json TEXT NOT NULL,
            keypoint_confidences_json TEXT NOT NULL,
            comments_json TEXT NOT NULL,
            PRIMARY KEY (sample_id, person_index)
        );
        """)


def save_sample(db_path: Path, original_bytes: bytes, annotated_bytes: bytes,
                source_filename: str, persons: list[dict[str, Any]], data_root: Path) -> str:
    """Persist one reviewed image and its per-person labels locally."""
    sample_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    image_dir, annotated_dir = data_root / "images", data_root / "annotated"
    image_dir.mkdir(parents=True, exist_ok=True)
    annotated_dir.mkdir(parents=True, exist_ok=True)
    original_path = image_dir / f"{sample_id}.jpg"
    annotated_path = annotated_dir / f"{sample_id}.jpg"
    original_path.write_bytes(original_bytes)
    annotated_path.write_bytes(annotated_bytes)
    created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        with sqlite3.connect(db_path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("INSERT INTO samples VALUES (?, ?, ?, ?, ?)",
                       (sample_id, created_at, source_filename[:255] or "pasted-image",
                        str(original_path), str(annotated_path)))
            for index, person in enumerate(persons, start=1):
                db.execute("INSERT INTO persons VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                    sample_id, index, person.get("seat_id"), person.get("prediction_label", "unknown"),
                    person.get("ground_truth_label", "unknown"), person.get("angle"),
                    float(person.get("confidence", 0.0)), json.dumps(person.get("keypoints", {}), ensure_ascii=False),
                    json.dumps(person.get("keypoint_confidences", {}), ensure_ascii=False),
                    json.dumps(person.get("comments", {}), ensure_ascii=False)))
    except Exception:
        original_path.unlink(missing_ok=True)
        annotated_path.unlink(missing_ok=True)
        raise
    return sample_id
