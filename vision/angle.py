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
    nominal_trunk_ratio: float = 1.38,
    nominal_head_ratio: float = 0.48,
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


def trunk_angle_from_keypoints(
    keypoints: Mapping[str, Sequence[float] | None],
    nominal_trunk_ratio: float = 1.38,
    nominal_head_ratio: float = 0.48,
) -> float | None:
    """
    Compute trunk angle from shoulder and hip keypoints across all camera angles.

    Supports:
    1. Front View: Uses both shoulders and hips, combining upper neck flexion and torso foreshortening.
    2. Oblique / 3/4 View: True 2D spine vector from mid-shoulder to mid-hip; avoids perspective distortion.
    3. Side View: When seated sideways and one shoulder/hip is occluded, measures spine/neck inclination.
    4. Desk Occlusion Fallback (D-02): If hips are blocked by desk, uses cervical/neck vector as fallback.
    """
    sh_l = keypoints.get("left_shoulder")
    sh_r = keypoints.get("right_shoulder")
    hip_l = keypoints.get("left_hip")
    hip_r = keypoints.get("right_hip")
    ear_mid = midpoint(keypoints.get("left_ear"), keypoints.get("right_ear"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))
    ear_any = ear_mid or ear_l or ear_r
    nose = _as_point(keypoints.get("nose"))
    head = ear_mid or nose

    p_sh_l, p_sh_r = _as_point(sh_l), _as_point(sh_r)
    p_hip_l, p_hip_r = _as_point(hip_l), _as_point(hip_r)

    shoulders = midpoint(sh_l, sh_r) or p_sh_r or p_sh_l
    hips = midpoint(hip_l, hip_r) or p_hip_r or p_hip_l

    if shoulders is None:
        return None

    # Base 2D spine vector angle
    a_trunk = calculate_angle_vertical(shoulders, hips) if hips is not None else None

    # Cervical / Neck vector:
    # 1. If both ears are visible, use ear midpoint to shoulder midpoint
    # 2. If only one ear is visible (oblique or side view), use that ear to the ipsilateral shoulder
    #    This eliminates camera mounting angle perspective error across all oblique angles (15° - 75°)
    # 3. Fallback to head (nose/mid-ear) to shoulder midpoint if near shoulder or ears are occluded
    if ear_mid is not None:
        a_neck = calculate_angle_vertical(ear_mid, shoulders)
    elif ear_r is not None and p_sh_r is not None:
        a_neck = calculate_angle_vertical(ear_r, p_sh_r)
    elif ear_l is not None and p_sh_l is not None:
        a_neck = calculate_angle_vertical(ear_l, p_sh_l)
    elif head is not None:
        a_neck = calculate_angle_vertical(head, shoulders)
    else:
        a_neck = None

    # Determine view type:
    # 1. Side view: only one shoulder visible, or shoulder width in 2D is minimal
    w_sh = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1]) if (p_sh_l and p_sh_r) else 0.0
    dy_sh = (abs(p_sh_r[1] - p_sh_l[1]) / w_sh) if (p_sh_l and p_sh_r and w_sh > 1e-3) else 0.0
    is_side_view = (p_sh_l is None or p_sh_r is None or w_sh < 25.0)

    # 2. Front view: both shoulders visible, shoulder line relatively level, head centered
    is_front_view = False
    if not is_side_view and p_sh_l is not None and p_sh_r is not None:
        mid_sh_x = (p_sh_l[0] + p_sh_r[0]) / 2.0
        p_nose = nose or head
        if p_nose is not None:
            nose_offset = abs(p_nose[0] - mid_sh_x) / w_sh
            if nose_offset < 0.35 and dy_sh < 0.35:
                is_front_view = True

    # Compute base angle depending on view:
    if is_side_view:
        # In side view, both trunk and neck flexion project directly to image plane
        cands = [a for a in (a_trunk, a_neck) if a is not None]
        base_angle = max(cands) if cands else None
    elif is_front_view:
        # In front view, lateral tilt is detected by shoulders-to-hips or head-to-shoulders
        base_angle = a_trunk if a_trunk is not None else a_neck
    else:
        # Oblique / 3/4 view:
        # Primary is spine (shoulders to hips) if hips are visible.
        # Fallback to neck only if hips are missing (Decision D-02).
        if a_trunk is not None:
            base_angle = a_trunk
        else:
            base_angle = a_neck

    if base_angle is None:
        return None

    # Forward slouch via foreshortening & head drop in front view or when torso is fully visible
    forward_angle = 0.0
    has_full_torso = (
        p_sh_l is not None and p_sh_r is not None and
        p_hip_l is not None and p_hip_r is not None and
        dy_sh < 0.35 and w_sh > 1e-3
    )
    if (is_front_view or has_full_torso) and p_sh_l is not None and p_sh_r is not None and w_sh > 1e-3:
        forward_angle = estimate_forward_slouch_angle(
            sh_left=p_sh_l,
            sh_right=p_sh_r,
            hip_left=hip_l,
            hip_right=hip_r,
            head_point=head or nose,
            nominal_trunk_ratio=nominal_trunk_ratio,
            nominal_head_ratio=nominal_head_ratio,
        )

    # Head pitch detection across all camera angles
    pitch_angle = 0.0
    if nose is not None and ear_any is not None and w_sh > 1e-3:
        dy_nose = nose[1] - ear_any[1]
        pitch_ratio = dy_nose / w_sh
        if pitch_ratio > 0.10:
            pitch_angle = min(50.0, (pitch_ratio - 0.10) * 150.0)

    return max(base_angle, forward_angle, pitch_angle)


def is_lateral_lean(keypoints: Mapping[str, Sequence[float] | None], lateral_threshold: float = 12.0) -> bool:
    """Detect whether posture tilt is predominantly lateral (sideways) rather than forward."""
    sh_l = _as_point(keypoints.get("left_shoulder"))
    sh_r = _as_point(keypoints.get("right_shoulder"))
    nose = _as_point(keypoints.get("nose"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))
    ear_any = ear_l or ear_r

    # If the head is pitched down forward (sagittal slouch/flexion), this is forward slouching,
    # not lateral lean, even if perspective makes the 2D shoulder line appear tilted in oblique view.
    if nose is not None and ear_any is not None:
        dy_nose = nose[1] - ear_any[1]
        facing_dx = nose[0] - ear_any[0]
        is_oblique_or_side = (ear_l is None or ear_r is None or abs(facing_dx) > 20.0)
        # When bowing head down to read/write in oblique view, nose drops significantly below ear (>15px)
        if is_oblique_or_side and dy_nose > 15.0:
            return False

    if sh_l is not None and sh_r is not None:
        dx = abs(sh_r[0] - sh_l[0])
        dy = abs(sh_r[1] - sh_l[1])
        if dx > 1e-3:
            shoulder_tilt = degrees(atan2(dy, dx))
            if shoulder_tilt >= lateral_threshold:
                return True

    # Check lateral coronal offset between shoulders and hips
    hip_l = _as_point(keypoints.get("left_hip"))
    hip_r = _as_point(keypoints.get("right_hip"))
    sh = midpoint(sh_l, sh_r) or sh_r or sh_l
    hip = midpoint(hip_l, hip_r) or hip_r or hip_l
    if sh is not None and hip is not None:
        dx = abs(sh[0] - hip[0])
        dy = abs(sh[1] - hip[1])
        if dy > 1e-3 and degrees(atan2(dx, dy)) >= lateral_threshold:
            return True

    return False
