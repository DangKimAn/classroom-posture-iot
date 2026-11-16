"""Geometry helpers for posture estimation. All returned angles are degrees."""

from __future__ import annotations

import math
from math import acos, atan2, degrees, isfinite
from typing import Mapping, Sequence

Point = tuple[float, float]


def _as_point(value: Sequence[float] | None) -> Point | None:
    if value is None or len(value) < 2:
        return None
    try:
        point = (float(value[0]), float(value[1]))
    except (TypeError, ValueError):
        return None
    return point if all(isfinite(component) for component in point) else None


def midpoint(first: Sequence[float] | None, second: Sequence[float] | None) -> Point | None:
    """Return the midpoint of two 2D points, or ``None`` for invalid input."""
    first_point, second_point = _as_point(first), _as_point(second)
    if first_point is None or second_point is None:
        return None
    return ((first_point[0] + second_point[0]) / 2, (first_point[1] + second_point[1]) / 2)


def calculate_angle_vertical(top_point: Sequence[float] | None, bottom_point: Sequence[float] | None) -> float | None:
    """Return the unsigned angle between a segment and image vertical, in degrees."""
    top, bottom = _as_point(top_point), _as_point(bottom_point)
    if top is None or bottom is None:
        return None
    dx, dy = bottom[0] - top[0], bottom[1] - top[1]
    if dx == 0 and dy == 0:
        return None
    return degrees(atan2(abs(dx), abs(dy)))


def estimate_forward_slouch_angle(
    sh_left: Sequence[float] | None,
    sh_right: Sequence[float] | None,
    hip_left: Sequence[float] | None = None,
    hip_right: Sequence[float] | None = None,
    head_point: Sequence[float] | None = None,
    nominal_trunk_ratio: float = 1.30,
    nominal_head_ratio: float = 0.45,
) -> float:
    """
    Estimate forward slouch / flexion angle in degrees from 2D foreshortening in front view.

    When viewed from the front, hunching or slouching forward foreshortens the vertical
    projection of the torso (shoulders to hips) or causes the head to drop towards the
    shoulder line.
    """
    p_sh_l, p_sh_r = _as_point(sh_left), _as_point(sh_right)
    if not p_sh_l or not p_sh_r:
        return 0.0

    w_shoulder = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1])
    if w_shoulder <= 1e-3:
        return 0.0

    sh_y = (p_sh_l[1] + p_sh_r[1]) / 2.0
    forward_angles: list[float] = []

    # 1. Trunk foreshortening (shoulders to hips)
    p_hip_l, p_hip_r = _as_point(hip_left), _as_point(hip_right)
    if p_hip_l is not None and p_hip_r is not None:
        hip_y = (p_hip_l[1] + p_hip_r[1]) / 2.0
        h_trunk = hip_y - sh_y
        if h_trunk <= 0:
            forward_angles.append(90.0)
        else:
            ratio = h_trunk / w_shoulder
            cos_phi = min(1.0, max(0.0, ratio / nominal_trunk_ratio))
            forward_angles.append(degrees(acos(cos_phi)))

    # 2. Head drop / neck flexion (head to shoulder line)
    p_head = _as_point(head_point)
    if p_head is not None:
        h_head = sh_y - p_head[1]
        if h_head <= 0:
            forward_angles.append(60.0)
        else:
            head_ratio = h_head / w_shoulder
            cos_phi_head = min(1.0, max(0.0, head_ratio / nominal_head_ratio))
            forward_angles.append(degrees(acos(cos_phi_head)))

    return max(forward_angles) if forward_angles else 0.0


def trunk_angle_from_keypoints(keypoints: Mapping[str, Sequence[float] | None]) -> float | None:
    """
    Compute trunk angle from shoulder and hip keypoints.

    Supports:
    1. Front View: Uses both shoulders and hips, combining lateral tilt and forward slouching.
    2. Side View: When seated sideways and one shoulder/hip is occluded, uses the single
       visible shoulder and hip to directly measure spine inclination.
    3. Fallback (D-02): If hips are blocked by desk, computes angle from head to shoulders.
    """
    sh_l = keypoints.get("left_shoulder")
    sh_r = keypoints.get("right_shoulder")
    hip_l = keypoints.get("left_hip")
    hip_r = keypoints.get("right_hip")
    head = midpoint(keypoints.get("left_ear"), keypoints.get("right_ear")) or _as_point(keypoints.get("nose"))

    # In front view: both points exist -> midpoint.
    # In side view: one point is occluded -> use the visible point.
    shoulders = midpoint(sh_l, sh_r) or _as_point(sh_r) or _as_point(sh_l)
    hips = midpoint(hip_l, hip_r) or _as_point(hip_r) or _as_point(hip_l)

    lateral_angle: float | None = None
    if shoulders is not None and hips is not None:
        lateral_angle = calculate_angle_vertical(shoulders, hips)
    elif head is not None and shoulders is not None:
        lateral_angle = calculate_angle_vertical(head, shoulders)

    if lateral_angle is None:
        return None

    # Forward slouch estimation is active in front view when both shoulders are visible
    forward_angle = 0.0
    if sh_l is not None and sh_r is not None:
        forward_angle = estimate_forward_slouch_angle(
            sh_left=sh_l,
            sh_right=sh_r,
            hip_left=hip_l,
            hip_right=hip_r,
            head_point=head,
        )

    return max(lateral_angle, forward_angle)
