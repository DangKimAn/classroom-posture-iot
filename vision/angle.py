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
    nominal_trunk_ratio: float = 1.40,
    nominal_head_ratio: float = 0.44,
    is_nose: bool = False,
    ignore_head_pitch_slouch: bool = True,
    is_oblique: bool = False,
    nose_offset: float = 0.0,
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

    # 1. Trunk foreshortening (shoulders to hips) - detects genuine back hunching
    p_hip_l, p_hip_r = _as_point(hip_left), _as_point(hip_right)
    hip_y = None
    if p_hip_l is not None and p_hip_r is not None:
        hip_y = (p_hip_l[1] + p_hip_r[1]) / 2.0
    elif p_hip_l is not None:
        hip_y = p_hip_l[1]
    elif p_hip_r is not None:
        hip_y = p_hip_r[1]

    if hip_y is not None:
        h_trunk = hip_y - sh_y
        if h_trunk <= 0:
            forward_angles.append(90.0)
        else:
            ratio = h_trunk / w_shoulder
            # In oblique view (~30°-60° yaw), 2D shoulder width projects narrower (~cos(yaw)).
            # Scale multiplier dynamically with nose_offset (yaw indicator):
            # for direct front (offset <= 0.15): mult = 1.0 (nom = 1.40).
            # for oblique (offset 0.20 - 0.50): mult scales up to ~1.65 (nom up to ~2.31).
            if is_oblique:
                eff_mult = 1.0 + min(0.65, max(0.20, (nose_offset - 0.15) * 2.1))
            else:
                eff_mult = 1.0
            eff_nominal_trunk = nominal_trunk_ratio * eff_mult
            cos_phi = min(1.0, max(0.0, ratio / eff_nominal_trunk))
            forward_angles.append(degrees(acos(cos_phi)))

    # 2. Head drop / severe neck collapse (head to shoulder line)
    p_head = _as_point(head_point)
    if p_head is not None:
        h_head = sh_y - p_head[1]
        if h_head <= 0:
            forward_angles.append(60.0)
        else:
            head_ratio = h_head / w_shoulder
            base_nom_head = (nominal_head_ratio * 0.75) if is_nose else nominal_head_ratio
            eff_nominal_head = (base_nom_head * 1.50) if is_oblique else base_nom_head
            cos_phi_head = min(1.0, max(0.0, head_ratio / eff_nominal_head))
            forward_angles.append(degrees(acos(cos_phi_head)))

    return max(forward_angles) if forward_angles else 0.0


def detect_visibility_scenario(keypoints: Mapping[str, Sequence[float] | None]) -> str:
    """
    Classify keypoint visibility scenario:
    - 'desk_occluded': Hips are occluded (e.g. by desk/screen), upper body/head visible.
    - 'head_occluded': Head (nose, ears) is out-of-frame / occluded, shoulders & hips visible.
    - 'full_upper_body': Both head and hips are visible.
    - 'partial': Insufficient points to evaluate.
    """
    has_sh = _as_point(keypoints.get("left_shoulder")) is not None or _as_point(keypoints.get("right_shoulder")) is not None
    has_hip = _as_point(keypoints.get("left_hip")) is not None or _as_point(keypoints.get("right_hip")) is not None
    has_head = (
        _as_point(keypoints.get("nose")) is not None or
        _as_point(keypoints.get("left_ear")) is not None or
        _as_point(keypoints.get("right_ear")) is not None
    )

    if not has_sh:
        return "partial"
    if has_head and not has_hip:
        return "desk_occluded"
    if has_hip and not has_head:
        return "head_occluded"
    if has_head and has_hip:
        return "full_upper_body"
    return "partial"


def detect_body_view_angle(keypoints: Mapping[str, Sequence[float] | None]) -> str:
    """
    Classify 2D body viewing angle from keypoints (0° - 180°):
    - 'front': 0° - 20° direct front view.
    - 'oblique': 25° - 65° front three-quarters view.
    - 'side': 70° - 110° lateral profile view.
    - 'oblique_back': 115° - 155° rear three-quarters view.
    - 'back': 160° - 180° direct rear view.
    """
    p_sh_l = _as_point(keypoints.get("left_shoulder"))
    p_sh_r = _as_point(keypoints.get("right_shoulder"))
    nose = _as_point(keypoints.get("nose"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))

    if not p_sh_l or not p_sh_r:
        return "side"

    w_sh = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1])
    if w_sh < 25.0:
        return "side"

    dy_sh = abs(p_sh_r[1] - p_sh_l[1]) / w_sh

    # If nose is visible: Front half of circle (0° - 90°)
    if nose is not None:
        mid_sh_x = (p_sh_l[0] + p_sh_r[0]) / 2.0
        nose_offset = abs(nose[0] - mid_sh_x) / w_sh
        if nose_offset < 0.20 and dy_sh < 0.25:
            return "front"
        return "oblique"

    # If nose is not visible: Back half of circle (90° - 180°) or head occluded
    if ear_l is not None and ear_r is not None:
        if dy_sh < 0.25:
            return "back"
        return "oblique_back"

    if ear_l is not None or ear_r is not None:
        return "oblique_back"

    # When all head points are missing (head occluded scenario)
    return "oblique" if dy_sh > 0.15 else "front"


def estimate_arm_slouch_angle(
    keypoints: Mapping[str, Sequence[float] | None],
    arm_trunk_ratio_min: float = 1.25,
) -> float:
    """
    Estimate forward slouch / flexion angle from arm geometry when head is occluded (Scenario B).

    Detects:
    1. Lap slump / Hands-on-knees: Wrists drop to or below hip level in a forward slumped posture.
    2. Foreshortening of torso relative to upper arm (humerus) length.
    """
    sh_l = _as_point(keypoints.get("left_shoulder"))
    sh_r = _as_point(keypoints.get("right_shoulder"))
    hip_l = _as_point(keypoints.get("left_hip"))
    hip_r = _as_point(keypoints.get("right_hip"))
    wri_l = _as_point(keypoints.get("left_wrist"))
    wri_r = _as_point(keypoints.get("right_wrist"))
    elb_l = _as_point(keypoints.get("left_elbow"))
    elb_r = _as_point(keypoints.get("right_elbow"))

    if not sh_l or not sh_r or not hip_l or not hip_r:
        return 0.0

    sh_y = (sh_l[1] + sh_r[1]) / 2.0
    hip_y = (hip_l[1] + hip_r[1]) / 2.0
    h_torso = hip_y - sh_y
    w_sh = math.hypot(sh_r[0] - sh_l[0], sh_r[1] - sh_l[1])
    if w_sh <= 1e-3 or h_torso <= 1e-3:
        return 0.0

    angles: list[float] = []

    # 1. Wrists dropping to or below hip level (lap slump / hands-on-knees)
    wrists = [w for w in (wri_l, wri_r) if w is not None]
    if wrists:
        lowest_wrist_y = max(w[1] for w in wrists)
        if lowest_wrist_y >= hip_y - 15.0:
            wrist_drop = (lowest_wrist_y - (hip_y - 15.0)) / w_sh
            angles.append(min(60.0, 25.0 + wrist_drop * 40.0))

    # 2. Upper arm length comparison (foreshortening of torso relative to humerus)
    arms: list[float] = []
    if elb_l:
        arms.append(math.hypot(elb_l[0] - sh_l[0], elb_l[1] - sh_l[1]))
    if elb_r:
        arms.append(math.hypot(elb_r[0] - sh_r[0], elb_r[1] - sh_r[1]))
    if arms:
        l_arm = max(arms)
        if l_arm > 1e-3:
            arm_ratio = h_torso / l_arm
            if arm_ratio < arm_trunk_ratio_min:
                cos_phi = min(1.0, max(0.0, arm_ratio / arm_trunk_ratio_min))
                angles.append(degrees(acos(cos_phi)))

    return max(angles) if angles else 0.0


def trunk_angle_from_keypoints(
    keypoints: Mapping[str, Sequence[float] | None],
    nominal_trunk_ratio: float = 1.40,
    nominal_head_ratio: float = 0.44,
    arm_trunk_ratio_min: float = 1.25,
    enable_arm_slouch_detection: bool = True,
    ignore_head_pitch_slouch: bool = True,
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
    head = ear_mid or ear_any or nose

    p_sh_l, p_sh_r = _as_point(sh_l), _as_point(sh_r)
    p_hip_l, p_hip_r = _as_point(hip_l), _as_point(hip_r)

    # Base 2D spine vector angle:
    # 1. If both hips are visible, use mid-shoulder to mid-hip
    # 2. If only one hip is visible (oblique/side view where far hip is occluded),
    #    use ipsilateral shoulder to ipsilateral hip to avoid artificial diagonal skew!
    if p_hip_l is not None and p_hip_r is not None:
        shoulders = midpoint(sh_l, sh_r) or p_sh_r or p_sh_l
        hips = midpoint(hip_l, hip_r)
        a_trunk = calculate_angle_vertical(shoulders, hips)
    elif p_hip_l is not None and p_sh_l is not None:
        a_trunk = calculate_angle_vertical(p_sh_l, p_hip_l)
        shoulders = p_sh_l
        hips = p_hip_l
    elif p_hip_r is not None and p_sh_r is not None:
        a_trunk = calculate_angle_vertical(p_sh_r, p_hip_r)
        shoulders = p_sh_r
        hips = p_hip_r
    else:
        shoulders = midpoint(sh_l, sh_r) or p_sh_r or p_sh_l
        hips = p_hip_r or p_hip_l
        a_trunk = calculate_angle_vertical(shoulders, hips) if hips is not None else None

    if shoulders is None:
        return None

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
    nose_offset = 0.0
    if not is_side_view and p_sh_l is not None and p_sh_r is not None:
        mid_sh_x = (p_sh_l[0] + p_sh_r[0]) / 2.0
        p_nose = nose or head
        if p_nose is not None:
            nose_offset = abs(p_nose[0] - mid_sh_x) / w_sh
            if nose_offset < 0.25 and dy_sh < 0.25:
                is_front_view = True
        elif dy_sh < 0.15:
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
    is_oblique = (not is_front_view and not is_side_view)
    if (is_front_view or has_full_torso) and p_sh_l is not None and p_sh_r is not None and w_sh > 1e-3:
        is_nose_point = (ear_any is None and nose is not None)
        forward_angle = estimate_forward_slouch_angle(
            sh_left=p_sh_l,
            sh_right=p_sh_r,
            hip_left=hip_l,
            hip_right=hip_r,
            head_point=head or nose,
            nominal_trunk_ratio=nominal_trunk_ratio,
            nominal_head_ratio=nominal_head_ratio,
            is_nose=is_nose_point,
            ignore_head_pitch_slouch=ignore_head_pitch_slouch,
            is_oblique=is_oblique,
            nose_offset=nose_offset,
        )

    # Head pitch detection across all camera angles:
    # In classroom, writing tilts nose slightly down (pitch_ratio <= 0.15), which is normal.
    # When head drops severely toward desk (pitch_ratio > 0.18, e.g. sleeping), detect as slouching.
    pitch_angle = 0.0
    if nose is not None and ear_any is not None and w_sh > 1e-3:
        dy_nose = nose[1] - ear_any[1]
        pitch_ratio = dy_nose / w_sh
        pitch_thresh = 0.18 if ignore_head_pitch_slouch else 0.10
        if pitch_ratio > pitch_thresh:
            pitch_angle = min(50.0, (pitch_ratio - pitch_thresh) * 200.0)

    # Arm-based forward slouch detection when head is occluded (Scenario B)
    arm_slouch_angle = 0.0
    if enable_arm_slouch_detection and head is None:
        arm_slouch_angle = estimate_arm_slouch_angle(keypoints, arm_trunk_ratio_min=arm_trunk_ratio_min)

    return max(base_angle, forward_angle, pitch_angle, arm_slouch_angle)


def is_lateral_lean(keypoints: Mapping[str, Sequence[float] | None], lateral_threshold: float = 12.0) -> bool:
    """Detect whether posture tilt is predominantly lateral (sideways) rather than forward."""
    sh_l = _as_point(keypoints.get("left_shoulder"))
    sh_r = _as_point(keypoints.get("right_shoulder"))
    nose = _as_point(keypoints.get("nose"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))
    ear_any = ear_l or ear_r

    # In front view, 2D shoulder line tilt directly indicates lateral lean (asymmetry).
    # In oblique or side view, 2D shoulder line is naturally tilted due to 3D depth perspective (depth foreshortening),
    # so lateral lean must be determined by the spinal vector relative to the hips.
    is_oblique_or_side = False
    if nose is not None and ear_any is not None:
        dy_nose = nose[1] - ear_any[1]
        facing_dx = nose[0] - ear_any[0]
        is_oblique_or_side = (ear_l is None or ear_r is None or abs(facing_dx) > 20.0)
        # When bowing head down to read/write in oblique view, nose drops significantly below ear (>15px)
        if is_oblique_or_side and dy_nose > 15.0:
            return False
    elif (ear_l is not None) ^ (ear_r is not None):
        # Exactly one ear is visible -> oblique or side profile view
        is_oblique_or_side = True
    elif sh_l is None or sh_r is None:
        # Only one shoulder visible -> profile side view
        is_oblique_or_side = True

    # When head is occluded and arm-based forward slouch is detected (lap slump), it is forward slouching
    if nose is None and ear_any is None:
        if estimate_arm_slouch_angle(keypoints) >= 25.0:
            return False

    if not is_oblique_or_side and sh_l is not None and sh_r is not None:
        dx = abs(sh_r[0] - sh_l[0])
        dy = abs(sh_r[1] - sh_l[1])
        if dx > 1e-3:
            shoulder_tilt = degrees(atan2(dy, dx))
            if shoulder_tilt >= lateral_threshold:
                return True

    # Check lateral coronal offset between shoulders and hips:
    # 1. If both hips are visible, compare mid-shoulder with mid-hip
    # 2. If only one hip is visible (oblique view), compare with its ipsilateral shoulder
    hip_l = _as_point(keypoints.get("left_hip"))
    hip_r = _as_point(keypoints.get("right_hip"))
    if hip_l is not None and hip_r is not None:
        sh = midpoint(sh_l, sh_r) or sh_r or sh_l
        hip = midpoint(hip_l, hip_r)
        if sh is not None and hip is not None:
            dx = abs(sh[0] - hip[0])
            dy = abs(sh[1] - hip[1])
            if dy > 1e-3 and degrees(atan2(dx, dy)) >= lateral_threshold:
                return True
    elif hip_l is not None and sh_l is not None:
        dx = abs(sh_l[0] - hip_l[0])
        dy = abs(sh_l[1] - hip_l[1])
        if dy > 1e-3 and degrees(atan2(dx, dy)) >= lateral_threshold:
            return True
    elif hip_r is not None and sh_r is not None:
        dx = abs(sh_r[0] - hip_r[0])
        dy = abs(sh_r[1] - hip_r[1])
        if dy > 1e-3 and degrees(atan2(dx, dy)) >= lateral_threshold:
            return True

    return False
