"""Map an anonymous body reference point to configured seat regions."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

try:  # Supports both ``python vision/main.py`` and ``python -m vision.main``.
    from .angle import midpoint
except ImportError:  # pragma: no cover - exercised by direct-script execution.
    from angle import midpoint


def reference_point(keypoints: Mapping[str, Sequence[float] | None]) -> tuple[float, float] | None:
    """Prefer hip midpoint, then shoulder midpoint, then visible hip, shoulder, or nose."""
    return (
        midpoint(keypoints.get("left_hip"), keypoints.get("right_hip"))
        or midpoint(keypoints.get("left_shoulder"), keypoints.get("right_shoulder"))
        or keypoints.get("left_hip")
        or keypoints.get("right_hip")
        or keypoints.get("left_shoulder")
        or keypoints.get("right_shoulder")
        or keypoints.get("nose")
    )


def assign_seat(point: tuple[float, float] | None, regions: Sequence[Mapping[str, object]]) -> str | None:
    """Return the configured seat ID containing ``point``; never invent an ID."""
    if point is None:
        return None
    x, y = point
    for region in regions:
        try:
            seat_id = str(region["seat_id"])
            left, top, right, bottom = (float(region[name]) for name in ("left", "top", "right", "bottom"))
        except (KeyError, TypeError, ValueError):
            continue
        if left <= x <= right and top <= y <= bottom:
            return seat_id
    return None


def assign_seats_dynamically(
    poses: Sequence[Any],
    mode: str = "auto",
    regions: Sequence[Mapping[str, object]] | None = None,
) -> list[tuple[Any, str | None]]:
    """
    Assign seat IDs to poses dynamically (S01..SN from left to right) or by fixed regions.

    In "auto" mode (default):
      Filters poses with valid reference points, sorts them left-to-right by X coordinate,
      and assigns consecutive seat IDs (S01, S02, ..., S0N).

    In "manual" mode:
      Uses the legacy region bounding box matching against `regions`.
    """
    if mode == "manual" and regions:
        return [(pose, assign_seat(reference_point(pose.keypoints), regions)) for pose in poses]

    # Auto mode: extract valid reference points and sort by X (left to right)
    valid_with_pts: list[tuple[Any, tuple[float, float]]] = []
    invalid_poses: list[Any] = []
    for pose in poses:
        pt = reference_point(pose.keypoints)
        if pt is not None:
            valid_with_pts.append((pose, pt))
        else:
            invalid_poses.append(pose)

    # Deduplicate overlapping poses belonging to the same person
    # (Two distinct seated students cannot have reference points within 60px of each other)
    deduped_with_pts: list[tuple[Any, tuple[float, float]]] = []
    for pose, pt in sorted(valid_with_pts, key=lambda item: getattr(item[0], "confidence", 0.0), reverse=True):
        if not any(abs(pt[0] - existing_pt[0]) < 60.0 for _, existing_pt in deduped_with_pts):
            deduped_with_pts.append((pose, pt))

    # Sort left to right by horizontal coordinate
    deduped_with_pts.sort(key=lambda item: item[1][0])

    assigned: list[tuple[Any, str | None]] = []
    for idx, (pose, _pt) in enumerate(deduped_with_pts, start=1):
        seat_id = f"S{idx:02d}"
        assigned.append((pose, seat_id))

    for pose in invalid_poses:
        assigned.append((pose, None))

    return assigned

