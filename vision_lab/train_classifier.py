"""Train a local posture classifier from confirmed keypoint labels."""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn

KEYPOINT_NAMES = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_hip", "right_hip",
    "left_elbow", "right_elbow", "left_wrist", "right_wrist",
)
LABELS = ("upright", "slouching", "leaning", "unknown")
THREE_CLASS_LABELS = LABELS[:-1]
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "labels.sqlite3"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "models" / "posture_classifier.pt"


def keypoint_features(keypoints: dict[str, list[float] | tuple[float, float] | None], confidences: dict[str, float]) -> list[float]:
    """Normalize pose coordinates and append visibility/confidence per point."""
    points = {name: keypoints.get(name) for name in KEYPOINT_NAMES}
    hips = [points[name] for name in ("left_hip", "right_hip") if points[name] is not None]
    shoulders = [points[name] for name in ("left_shoulder", "right_shoulder") if points[name] is not None]
    anchor_points = hips or shoulders or [point for point in points.values() if point is not None]
    if not anchor_points:
        anchor = (0.0, 0.0)
    else:
        anchor = (float(np.mean([point[0] for point in anchor_points])), float(np.mean([point[1] for point in anchor_points])))
    shoulder_points = shoulders
    if len(shoulder_points) == 2:
        scale = float(np.hypot(shoulder_points[1][0] - shoulder_points[0][0], shoulder_points[1][1] - shoulder_points[0][1]))
    else:
        scale = 1.0
    if scale < 1.0:
        scale = 1.0
    values: list[float] = []
    for name in KEYPOINT_NAMES:
        point = points[name]
        if point is None:
            values.extend((0.0, 0.0, 0.0, 0.0))
        else:
            values.extend(((float(point[0]) - anchor[0]) / scale, (float(point[1]) - anchor[1]) / scale, 1.0, float(confidences.get(name, 0.0))))
    return values


class PostureMLP(nn.Module):
    def __init__(self, input_size: int, classes: int) -> None:
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(input_size, 64), nn.ReLU(), nn.Dropout(0.15),
            nn.Linear(64, 32), nn.ReLU(), nn.Linear(32, classes),
        )

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return self.network(features)


def load_rows(db_path: Path, labels: tuple[str, ...] = LABELS) -> list[tuple[list[float], int, str]]:
    with sqlite3.connect(db_path) as db:
        rows = db.execute("SELECT ground_truth_label, keypoints_json, keypoint_confidences_json FROM persons ORDER BY sample_id, person_index").fetchall()
    data: list[tuple[list[float], int, str]] = []
    for label, keypoints_json, confidences_json in rows:
        if label not in labels:
            continue
        features = keypoint_features(json.loads(keypoints_json), json.loads(confidences_json))
        data.append((features, labels.index(label), label))
    return data


def train(
    db_path: Path, output_path: Path, epochs: int = 300, seed: int = 42,
    *, labels: tuple[str, ...] = LABELS,
) -> dict[str, Any]:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    rows = load_rows(db_path, labels)
    if not rows:
        raise ValueError("No confirmed samples found")
    x = torch.tensor([row[0] for row in rows], dtype=torch.float32)
    y = torch.tensor([row[1] for row in rows], dtype=torch.long)
    counts = torch.bincount(y, minlength=len(labels)).float()
    missing = [label for index, label in enumerate(labels) if counts[index] == 0]
    if missing:
        raise ValueError(f"No confirmed samples for: {', '.join(missing)}")
    class_counts = {label: int(counts[index]) for index, label in enumerate(labels)}
    weights = counts.sum() / torch.clamp(counts, min=1.0)
    weights = weights / weights.mean()
    model = PostureMLP(x.shape[1], len(labels))
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.003, weight_decay=1e-4)
    loss_fn = nn.CrossEntropyLoss(weight=weights)
    model.train()
    for _ in range(epochs):
        optimizer.zero_grad()
        loss = loss_fn(model(x), y)
        loss.backward()
        optimizer.step()
    model.eval()
    with torch.no_grad():
        predictions = model(x).argmax(dim=1)
    train_accuracy = float((predictions == y).float().mean())
    output_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "state_dict": model.state_dict(),
        "input_size": x.shape[1],
        "labels": labels,
        "keypoint_names": KEYPOINT_NAMES,
        "feature_description": "normalized x/y, visibility, confidence for each COCO upper-body keypoint",
        "sample_count": len(rows),
        "class_counts": class_counts,
        "seed": seed,
    }, output_path)
    return {"samples": len(rows), "class_counts": class_counts, "train_accuracy": train_accuracy, "output": str(output_path)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the local confirmed-keypoint posture classifier")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--three-class", action="store_true", help="Train upright, slouching and leaning")
    parser.add_argument("--epochs", type=int, default=300)
    args = parser.parse_args()
    default_output = DEFAULT_OUTPUT.with_name("posture_classifier_3class.pt") if args.three_class else DEFAULT_OUTPUT
    labels = THREE_CLASS_LABELS if args.three_class else LABELS
    result = train(args.db, args.output or default_output, epochs=args.epochs, labels=labels)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
