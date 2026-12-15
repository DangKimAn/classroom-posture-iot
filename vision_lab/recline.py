"""Estimate backward torso tilt for side views in Posture Lab."""

from math import atan2, degrees, hypot, isfinite

from vision.pose_estimator import Pose

RECLINE_MIN_DEGREES = 15.0


def backward_torso_angle(pose: Pose) -> float | None:
    """Return signed tilt (positive backward), or None if the view is ambiguous."""
    scores = pose.keypoint_confidences or {}

    def point(name: str, minimum: float = 0.5) -> tuple[float, float] | None:
        value = pose.keypoints.get(name)
        if value is None or not all(isfinite(v) for v in value):
            return None
        if scores and not minimum <= scores.get(name, 0.0) <= 1.0:
            return None
        return value

    nose = point("nose")
    shoulders = [point(f"{side}_shoulder") for side in ("left", "right")]
    ears = [ear for side in ("left", "right") if (ear := point(f"{side}_ear")) is not None]
    if nose is None or not ears or None in shoulders:
        return None

    segments = []
    for side, shoulder in zip(("left", "right"), shoulders):
        hip = point(f"{side}_hip", 0.6)
        if shoulder is not None and hip is not None and hip[1] > shoulder[1]:
            segments.append((hip[0] - shoulder[0], hip[1] - shoulder[1]))
    if not segments:
        return None

    left, right = shoulders
    assert left is not None and right is not None
    height = sum(dy for _, dy in segments) / len(segments)
    shoulder_span = hypot(right[0] - left[0], right[1] - left[1])
    facing = nose[0] - sum(ear[0] for ear in ears) / len(ears)
    # A sideways face alone may be a head turn. Also require a narrow shoulder projection.
    if shoulder_span > 0.42 * height or abs(facing) < max(2.0, 0.10 * height):
        return None

    signed_angles = [degrees(atan2(dx if facing > 0 else -dx, dy)) for dx, dy in segments]
    if max(signed_angles) - min(signed_angles) > 12.0:
        return None
    return sum(signed_angles) / len(signed_angles)
