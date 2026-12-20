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


UPPER_BODY_ANCHOR_POINTS = ("left_shoulder", "right_shoulder", "nose", "left_ear", "right_ear")
CORE_BODY_POINTS = (*UPPER_BODY_ANCHOR_POINTS, "left_hip", "right_hip")


def _pose_seat_quality(pose: Any) -> tuple[int, int, float]:
    """Rank candidate poses in a seat by upper-body keypoint completeness, then confidence."""
    keypoints = getattr(pose, "keypoints", None) or {}
    upper_count = sum(1 for name in UPPER_BODY_ANCHOR_POINTS if keypoints.get(name) is not None)
    core_count = sum(1 for name in CORE_BODY_POINTS if keypoints.get(name) is not None)
    confidence = float(getattr(pose, "confidence", 0.0) or 0.0)
    return (upper_count, core_count, confidence)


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
      Maps poses to configured `regions` and keeps at most one best candidate pose per
      `seat_id` (ranked by upper-body keypoint completeness, total core keypoints, then
      confidence) so background ghost poses cannot contaminate a seat's temporal smoother.
    """
    if mode == "manual" and regions:
        raw_seats: list[str | None] = []
        best_index_by_seat: dict[str, tuple[int, tuple[int, int, float]]] = {}
        for idx, pose in enumerate(poses):
            quality = _pose_seat_quality(pose)
            # Reject poses with zero confidence or no upper-body anchor (e.g. lone stray hip).
            if quality[0] < 1 or quality[2] <= 0.0:
                raw_seats.append(None)
                continue
            seat_id = assign_seat(reference_point(pose.keypoints), regions)
            raw_seats.append(seat_id)
            if seat_id is not None:
                current_best = best_index_by_seat.get(seat_id)
                if current_best is None or quality > current_best[1]:
                    best_index_by_seat[seat_id] = (idx, quality)

        winners = {best_idx for best_idx, _ in best_index_by_seat.values()}
        return [
            (pose, seat_id if idx in winners else None)
            for idx, (pose, seat_id) in enumerate(zip(poses, raw_seats))
        ]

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

