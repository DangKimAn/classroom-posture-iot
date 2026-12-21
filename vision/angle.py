"""Geometry helpers for posture estimation. All returned angles are degrees."""

from __future__ import annotations

import math
from math import acos, atan2, degrees, isfinite
from typing import Mapping, Sequence

Point = tuple[float, float]
DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX = 0.42
DEFAULT_MIN_SHOULDER_WIDTH_PX = 25.0
DEFAULT_HIP_OCCLUDED_FRONT_SHOULDER_TILT_MIN = 10.0  # Exploratory threshold; verify live before fixing as default.
DEFAULT_HIP_OCCLUDED_FRONT_CORROBORATED_SHOULDER_TILT_MIN = 7.0  # Exploratory threshold with same-sign ear tilt.
DEFAULT_HIP_OCCLUDED_FRONT_EAR_TILT_MIN = 8.0  # Exploratory threshold; verify live before fixing as default.
DEFAULT_HIP_OCCLUDED_FRONT_LEAN_NOSE_OFFSET_MAX = 0.35  # Exploratory threshold; verify live before fixing as default.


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


def _trunk_points(
    keypoints: Mapping[str, Sequence[float] | None],
) -> tuple[Point | None, Point | None]:
    """Select shoulder and hip points for the visible body side."""
    shoulder_left = _as_point(keypoints.get("left_shoulder"))
    shoulder_right = _as_point(keypoints.get("right_shoulder"))
    hip_left = _as_point(keypoints.get("left_hip"))
    hip_right = _as_point(keypoints.get("right_hip"))

    if hip_left is not None and hip_right is not None:
        return midpoint(shoulder_left, shoulder_right) or shoulder_right or shoulder_left, midpoint(hip_left, hip_right)
    if hip_left is not None and shoulder_left is not None:
        return shoulder_left, hip_left
    if hip_right is not None and shoulder_right is not None:
        return shoulder_right, hip_right
    shoulder = midpoint(shoulder_left, shoulder_right) or shoulder_right or shoulder_left
    return shoulder, hip_left or hip_right


def calculate_angle_vertical(top_point: Sequence[float] | None, bottom_point: Sequence[float] | None) -> float | None:
    """Return the unsigned angle between a segment and image vertical, in degrees."""
    top, bottom = _as_point(top_point), _as_point(bottom_point)
    if top is None or bottom is None:
        return None
    dx, dy = bottom[0] - top[0], bottom[1] - top[1]
    if dx == 0 and dy == 0:
        return None
    return degrees(atan2(abs(dx), abs(dy)))


def calculate_signed_side_trunk_angle(
    shoulder_point: Sequence[float] | None,
    hip_point: Sequence[float] | None,
    nose_point: Sequence[float] | None,
    ear_point: Sequence[float] | None,
) -> float | None:
    """Return signed side-view trunk angle in degrees (+ forward slouch, - backward tilt).

    Returns ``None`` when facing direction cannot be determined reliably from
    ``nose`` and ``ear``, so callers fall back to the unsigned trunk angle.
    """
    shoulder = _as_point(shoulder_point)
    hip = _as_point(hip_point)
    nose = _as_point(nose_point)
    ear = _as_point(ear_point)
    if shoulder is None or hip is None or nose is None or ear is None:
        return None
    dy = hip[1] - shoulder[1]
    if dy <= 1e-3:
        return None
    facing_dx = nose[0] - ear[0]
    if abs(facing_dx) < max(2.0, 0.05 * dy):
        return None
    facing = 1.0 if facing_dx > 0.0 else -1.0
    forward_dx = (shoulder[0] - hip[0]) * facing
    return degrees(atan2(forward_dx, dy))


def calculate_profile_head_forward_ratio(
    head_point: Sequence[float] | None,
    nose_point: Sequence[float] | None,
    shoulder_point: Sequence[float] | None,
    hip_point: Sequence[float] | None,
) -> float:
    """Return forward head displacement normalized by torso height in profile view."""
    head = _as_point(head_point)
    nose = _as_point(nose_point)
    shoulder = _as_point(shoulder_point)
    hip = _as_point(hip_point)
    if head is None or nose is None or shoulder is None or hip is None:
        return 0.0
    torso_height = abs(hip[1] - shoulder[1])
    if torso_height <= 1e-3:
        return 0.0
    facing_direction = 1.0 if nose[0] >= shoulder[0] else -1.0
    return ((head[0] - hip[0]) * facing_direction) / torso_height


def _distance(first: Point | None, second: Point | None) -> float | None:
    """Return Euclidean distance between two points, or ``None`` if missing."""
    if first is None or second is None:
        return None
    return math.hypot(second[0] - first[0], second[1] - first[1])


def view_specific_features(
    keypoints: Mapping[str, Sequence[float] | None],
    *,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> dict[str, float | int | str | None]:
    """Extract normalized features that remain useful across camera views."""
    shoulder_left = _as_point(keypoints.get("left_shoulder"))
    shoulder_right = _as_point(keypoints.get("right_shoulder"))
    hip_left = _as_point(keypoints.get("left_hip"))
    hip_right = _as_point(keypoints.get("right_hip"))
    nose = _as_point(keypoints.get("nose"))
    ear_left = _as_point(keypoints.get("left_ear"))
    ear_right = _as_point(keypoints.get("right_ear"))
    head = midpoint(ear_left, ear_right) or ear_left or ear_right or nose
    shoulder, hip = _trunk_points(keypoints)

    shoulder_width = _distance(shoulder_left, shoulder_right)
    torso_height = _distance(shoulder, hip)
    shoulder_tilt = None
    if shoulder_left is not None and shoulder_right is not None:
        shoulder_tilt = degrees(atan2(
            abs(shoulder_right[1] - shoulder_left[1]),
            abs(shoulder_right[0] - shoulder_left[0]),
        ))

    head_drop_ratio = None
    if nose is not None and head is not None and shoulder_width and shoulder_width > 1e-3:
        head_drop_ratio = (nose[1] - head[1]) / shoulder_width

    head_height_ratio = None
    if head is not None and shoulder is not None and shoulder_width and shoulder_width > 1e-3:
        head_height_ratio = (shoulder[1] - head[1]) / shoulder_width

    torso_ratio = None
    if torso_height is not None and shoulder_width and shoulder_width > 1e-3:
        torso_ratio = torso_height / shoulder_width

    forward_ratio = calculate_profile_head_forward_ratio(head, nose, shoulder, hip)

    wrists = [_as_point(keypoints.get(name)) for name in ("left_wrist", "right_wrist")]
    wrists = [point for point in wrists if point is not None]
    wrist_drop_ratio = None
    if wrists and hip is not None and torso_height and torso_height > 1e-3:
        wrist_drop_ratio = max(point[1] - hip[1] for point in wrists) / torso_height

    upper_arms = []
    for side in ("left", "right"):
        shoulder_point = _as_point(keypoints.get(f"{side}_shoulder"))
        elbow_point = _as_point(keypoints.get(f"{side}_elbow"))
        length = _distance(shoulder_point, elbow_point)
        if length is not None and length > 1e-3:
            upper_arms.append(length)
    arm_torso_ratio = None
    if torso_height is not None and upper_arms:
        arm_torso_ratio = torso_height / max(upper_arms)

    return {
        "view": detect_body_view_angle(
            keypoints,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        ),
        "shoulder_tilt_angle": shoulder_tilt,
        "torso_ratio": torso_ratio,
        "head_drop_ratio": head_drop_ratio,
        "head_height_ratio": head_height_ratio,
        "head_forward_ratio": forward_ratio,
        "wrist_drop_ratio": wrist_drop_ratio,
        "arm_torso_ratio": arm_torso_ratio,
        "visible_shoulders": int(shoulder_left is not None) + int(shoulder_right is not None),
        "visible_hips": int(hip_left is not None) + int(hip_right is not None),
    }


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

    # A single hip supports a same-side angle, but cannot locate the hip midpoint.
    p_hip_l, p_hip_r = _as_point(hip_left), _as_point(hip_right)
    if p_hip_l is not None and p_hip_r is not None:
        hip_y = (p_hip_l[1] + p_hip_r[1]) / 2.0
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
                # At oblique yaw, a very narrow shoulder span can inflate the
                # ratio without indicating a hunch. Only a bounded, moderate
                # ratio increase is treated as torso foreshortening evidence.
                ratio_min = nominal_trunk_ratio * 1.10
                ratio_max = nominal_trunk_ratio * 1.35
                if ratio < nominal_trunk_ratio * 0.85:
                    cos_phi = min(1.0, max(0.0, ratio / nominal_trunk_ratio))
                    forward_angles.append(degrees(acos(cos_phi)))
                elif ratio_min <= ratio <= ratio_max:
                    normalized = (ratio - ratio_min) / (ratio_max - ratio_min)
                    forward_angles.append(min(45.0, 20.0 + normalized * 25.0))
                continue_angle = False
            else:
                continue_angle = True
                eff_mult = 1.0
            if continue_angle:
                eff_nominal_trunk = nominal_trunk_ratio * eff_mult
                cos_phi = min(1.0, max(0.0, ratio / eff_nominal_trunk))
                forward_angles.append(degrees(acos(cos_phi)))

    # 2. Head drop / severe neck collapse (head to shoulder line)
    # When ignore_head_pitch_slouch is enabled and both hips are visible, rely on
    # trunk foreshortening instead of letting normal head drop override the trunk.
    p_head = _as_point(head_point)
    has_both_hips = p_hip_l is not None and p_hip_r is not None
    if p_head is not None and not (ignore_head_pitch_slouch and has_both_hips):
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


def is_side_view_geometry(
    keypoints: Mapping[str, Sequence[float] | None],
    *,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
    min_shoulder_width_px: float = DEFAULT_MIN_SHOULDER_WIDTH_PX,
) -> bool:
    """Return True when keypoint geometry indicates a ~90-degree lateral profile view.

    Uses the scale-invariant ``shoulder_width / torso_height`` ratio whenever torso
    height is available, falling back to the pixel threshold only when hips are missing.
    """
    p_sh_l = _as_point(keypoints.get("left_shoulder"))
    p_sh_r = _as_point(keypoints.get("right_shoulder"))
    if not p_sh_l or not p_sh_r:
        return True

    w_sh = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1])
    if w_sh <= 1e-3:
        return True

    shoulder, hip = _trunk_points(keypoints)
    h_torso = _distance(shoulder, hip)
    if h_torso is not None and h_torso > 1e-3:
        return (w_sh / h_torso) <= side_shoulder_torso_ratio_max

    return w_sh < min_shoulder_width_px


def detect_body_view_angle(
    keypoints: Mapping[str, Sequence[float] | None],
    *,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> str:
    """
    Classify 2D body viewing angle from keypoints (0° - 180°):
    - 'front': 0° - 20° direct front view.
    - 'oblique': 25° - 65° front three-quarters view.
    - 'side': 70° - 110° lateral profile view.
    - 'oblique_back': 115° - 155° rear three-quarters view.
    - 'back': 160° - 180° direct rear view.
    """
    if is_side_view_geometry(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    ):
        return "side"

    p_sh_l = _as_point(keypoints.get("left_shoulder"))
    p_sh_r = _as_point(keypoints.get("right_shoulder"))
    nose = _as_point(keypoints.get("nose"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))

    assert p_sh_l is not None and p_sh_r is not None
    w_sh = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1])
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
    *,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> float:
    """
    Estimate forward slouch / flexion angle from arm geometry when head is occluded (Scenario B).

    Detects:
    1. Lap slump / hands-on-knees: A wrist drops clearly below hip level.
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

    if sh_l and sh_r and hip_l and hip_r:
        sh_y = (sh_l[1] + sh_r[1]) / 2.0
        hip_y = (hip_l[1] + hip_r[1]) / 2.0
        h_torso = hip_y - sh_y
        if is_side_view_geometry(
            keypoints,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        ):
            scale = h_torso
        else:
            scale = math.hypot(sh_r[0] - sh_l[0], sh_r[1] - sh_l[1])
        side_pairs = ((sh_l, hip_l, elb_l, wri_l), (sh_r, hip_r, elb_r, wri_r))
    else:
        side_pairs = tuple(
            pair for pair in (
                (sh_l, hip_l, elb_l, wri_l),
                (sh_r, hip_r, elb_r, wri_r),
            )
            if pair[0] is not None and pair[1] is not None
        )
        if not side_pairs:
            return 0.0
        sh, hip, _, _ = side_pairs[0]
        assert sh is not None and hip is not None
        sh_y, hip_y = sh[1], hip[1]
        h_torso = hip_y - sh_y
        scale = math.hypot(hip[0] - sh[0], hip[1] - sh[1])

    if scale <= 1e-3 or h_torso <= 1e-3:
        return 0.0

    angles: list[float] = []

    # A wrist near hip level is also common when sitting upright. Use a
    # shoulder-width margin so the distinction scales with camera distance.
    wrists = [w for w in (wri_l, wri_r) if w is not None]
    if wrists:
        lowest_wrist_y = max(w[1] for w in wrists)
        wrist_drop = (lowest_wrist_y - hip_y) / scale
        if wrist_drop >= 0.10:
            angles.append(min(60.0, 25.0 + wrist_drop * 40.0))

    # 2. Upper arm length comparison (foreshortening of torso relative to humerus)
    arms: list[float] = []
    for shoulder_point, _, elbow_point, _ in side_pairs:
        if shoulder_point is not None and elbow_point is not None:
            arms.append(math.hypot(
                elbow_point[0] - shoulder_point[0],
                elbow_point[1] - shoulder_point[1],
            ))
    if arms:
        l_arm = max(arms)
        if l_arm > 1e-3:
            arm_ratio = h_torso / l_arm
            if arm_ratio < arm_trunk_ratio_min:
                cos_phi = min(1.0, max(0.0, arm_ratio / arm_trunk_ratio_min))
                angles.append(degrees(acos(cos_phi)))

    return max(angles) if angles else 0.0


def estimate_profile_head_forward_angle(
    head_point: Sequence[float] | None,
    nose_point: Sequence[float] | None,
    shoulders: Sequence[float] | None,
    hips: Sequence[float] | None,
    min_forward_ratio: float = 0.18,
) -> float:
    """Estimate profile slouch from head displacement relative to the hip.

    In a side view, a curved back may keep the shoulder-hip segment nearly
    vertical. The head's forward displacement, normalized by torso height,
    provides a complementary signal. This is a heuristic and must be
    calibrated with labeled side-view examples.
    """
    head = _as_point(head_point)
    nose = _as_point(nose_point)
    shoulder = _as_point(shoulders)
    hip = _as_point(hips)
    if head is None or nose is None or shoulder is None or hip is None:
        return 0.0
    forward_ratio = calculate_profile_head_forward_ratio(head, nose, shoulder, hip)
    if forward_ratio < min_forward_ratio:
        return 0.0
    return min(45.0, 20.0 + (forward_ratio - min_forward_ratio) * 80.0)


def posture_signal_components(
    keypoints: Mapping[str, Sequence[float] | None],
    *,
    nominal_trunk_ratio: float = 1.40,
    nominal_head_ratio: float = 0.44,
    arm_trunk_ratio_min: float = 1.25,
    enable_arm_slouch_detection: bool = True,
    ignore_head_pitch_slouch: bool = True,
    profile_head_forward_ratio: float = 0.18,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> dict[str, float | int | str | None]:
    """Return the four explainable posture signals and their composite angle."""
    shoulder, hip = _trunk_points(keypoints)
    head = (
        midpoint(keypoints.get("left_ear"), keypoints.get("right_ear"))
        or _as_point(keypoints.get("left_ear"))
        or _as_point(keypoints.get("right_ear"))
        or _as_point(keypoints.get("nose"))
    )
    nose = _as_point(keypoints.get("nose"))
    head_shoulder = calculate_angle_vertical(head, shoulder)
    head_forward = calculate_profile_head_forward_ratio(head, nose, shoulder, hip)
    view = detect_body_view_angle(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )
    arm_support = (
        estimate_arm_slouch_angle(
            keypoints,
            arm_trunk_ratio_min=arm_trunk_ratio_min,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        )
        if enable_arm_slouch_detection and (head is None or view == "side") else 0.0
    )
    evaluated = _evaluate_trunk_components(
        keypoints,
        nominal_trunk_ratio=nominal_trunk_ratio,
        nominal_head_ratio=nominal_head_ratio,
        arm_trunk_ratio_min=arm_trunk_ratio_min,
        enable_arm_slouch_detection=enable_arm_slouch_detection,
        ignore_head_pitch_slouch=ignore_head_pitch_slouch,
        profile_head_forward_ratio=profile_head_forward_ratio,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )
    signals: dict[str, float | int | str | None] = {
        "trunk_angle": calculate_angle_vertical(shoulder, hip),
        "head_shoulder_angle": head_shoulder,
        "head_forward_ratio": head_forward,
        "arm_support_angle": arm_support,
        "composite_angle": evaluated["composite_angle"],
        "base_angle": evaluated["base_angle"],
        "forward_angle": evaluated["forward_angle"],
        "pitch_angle": evaluated["pitch_angle"],
        "profile_head_angle": evaluated["profile_head_angle"],
        "arm_used_angle": evaluated["arm_used_angle"],
    }
    signals.update(
        view_specific_features(
            keypoints,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        )
    )
    return signals


def trunk_angle_from_keypoints(
    keypoints: Mapping[str, Sequence[float] | None],
    nominal_trunk_ratio: float = 1.40,
    nominal_head_ratio: float = 0.44,
    arm_trunk_ratio_min: float = 1.25,
    enable_arm_slouch_detection: bool = True,
    ignore_head_pitch_slouch: bool = True,
    profile_head_forward_ratio: float = 0.18,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> float | None:
    """
    Compute trunk angle from shoulder and hip keypoints across all camera angles.

    Supports:
    1. Front View: Uses both shoulders and hips, combining upper neck flexion and torso foreshortening.
    2. Oblique / 3/4 View: True 2D spine vector from mid-shoulder to mid-hip; avoids perspective distortion.
    3. Side View: When seated sideways and one shoulder/hip is occluded, measures spine/neck inclination.
    4. Desk Occlusion Fallback (D-02): If hips are blocked by desk, returns None (unknown) under Policy 2A.
    """
    return _evaluate_trunk_components(
        keypoints,
        nominal_trunk_ratio=nominal_trunk_ratio,
        nominal_head_ratio=nominal_head_ratio,
        arm_trunk_ratio_min=arm_trunk_ratio_min,
        enable_arm_slouch_detection=enable_arm_slouch_detection,
        ignore_head_pitch_slouch=ignore_head_pitch_slouch,
        profile_head_forward_ratio=profile_head_forward_ratio,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )["composite_angle"]


def _evaluate_trunk_components(
    keypoints: Mapping[str, Sequence[float] | None],
    nominal_trunk_ratio: float = 1.40,
    nominal_head_ratio: float = 0.44,
    arm_trunk_ratio_min: float = 1.25,
    enable_arm_slouch_detection: bool = True,
    ignore_head_pitch_slouch: bool = True,
    profile_head_forward_ratio: float = 0.18,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> dict[str, float | None]:
    """Compute composite trunk angle together with its exact internal component angles."""
    empty: dict[str, float | None] = {
        "composite_angle": None,
        "base_angle": None,
        "forward_angle": 0.0,
        "pitch_angle": 0.0,
        "profile_head_angle": 0.0,
        "arm_used_angle": 0.0,
    }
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

    # Policy 2A (D-02): do not infer upright/slouching from head/neck alone when both hips are missing.
    if shoulders is None or hips is None:
        return empty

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
    # 1. Side/profile view: a shoulder is missing, shoulder width is minimal,
    #    or the nose is far from the shoulder midpoint. The last condition is
    #    important when the detector returns both shoulders for a profile pose.
    w_sh = math.hypot(p_sh_r[0] - p_sh_l[0], p_sh_r[1] - p_sh_l[1]) if (p_sh_l and p_sh_r) else 0.0
    dy_sh = (abs(p_sh_r[1] - p_sh_l[1]) / w_sh) if (p_sh_l and p_sh_r and w_sh > 1e-3) else 0.0
    nose_offset = 0.0
    if p_sh_l is not None and p_sh_r is not None and w_sh > 1e-3:
        p_nose = nose or head
        if p_nose is not None:
            mid_sh_x = (p_sh_l[0] + p_sh_r[0]) / 2.0
            nose_offset = abs(p_nose[0] - mid_sh_x) / w_sh
    # Treat a view as true profile only when the detector sees one shoulder or
    # a very narrow shoulder span. A wide two-shoulder view with a displaced
    # nose is oblique, not profile; this prevents normal arm/head geometry at
    # roughly 45 degrees from being over-weighted.
    side_geometry = is_side_view_geometry(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )
    is_profile_view = side_geometry and nose is not None
    is_side_view = side_geometry

    # 2. Front view: both shoulders visible, shoulder line relatively level, head centered
    is_front_view = False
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
        # In a detected profile view, the neck/face vector is affected by head
        # direction. Prefer the trunk vector; when facing direction is reliable
        # from nose+ear, use the signed forward trunk angle so mild backward
        # hip-forward offset is not conflated with forward slouching.
        if is_profile_view:
            signed_trunk = calculate_signed_side_trunk_angle(shoulders, hips, nose, ear_any)
            if signed_trunk is not None:
                if signed_trunk >= 0.0:
                    base_angle = signed_trunk
                elif signed_trunk <= -20.0:
                    base_angle = abs(signed_trunk)
                else:
                    base_angle = 0.0
            else:
                base_angle = a_trunk if a_trunk is not None else a_neck
            # A severe neck angle is useful when the profile head-forward
            # ratio is unavailable or below threshold. Keep small head turns
            # from overriding an otherwise upright torso.
            if a_neck is not None and a_neck >= 25.0:
                base_angle = max(base_angle or 0.0, a_neck)
        else:
            cands = [a for a in (a_trunk, a_neck) if a is not None]
            base_angle = max(cands) if cands else None
    elif is_front_view:
        # In a confirmed front view, require both hips to avoid single-hip flickering
        # between desk-occluded fallback and full-torso foreshortening (D-02).
        if p_hip_l is None or p_hip_r is None:
            return empty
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
        return empty

    # Forward slouch via foreshortening & head drop in front view or when torso is fully visible
    forward_angle = 0.0
    has_full_torso = (
        p_sh_l is not None and p_sh_r is not None and
        p_hip_l is not None and p_hip_r is not None and
        dy_sh < 0.35 and w_sh > 1e-3
    )
    is_oblique = (not is_front_view and not is_side_view)
    if not is_side_view and (is_front_view or has_full_torso) and p_sh_l is not None and p_sh_r is not None and w_sh > 1e-3:
        is_nose_point = (ear_any is None and nose is not None)
        forward_angle = estimate_forward_slouch_angle(
            sh_left=p_sh_l,
            sh_right=p_sh_r,
            hip_left=hip_l,
            hip_right=hip_r,
            # In oblique views the nose/ear x-offset is dominated by yaw;
            # use torso foreshortening only and reserve head-drop evidence for
            # front/profile views where it has a stable 2D interpretation.
            head_point=(head or nose) if (not is_oblique or nose_offset <= 0.55) else None,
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
    if not is_profile_view and nose is not None and ear_any is not None and w_sh > 1e-3:
        dy_nose = nose[1] - ear_any[1]
        pitch_ratio = dy_nose / w_sh
        pitch_thresh = 0.18 if ignore_head_pitch_slouch else 0.10
        if pitch_ratio > pitch_thresh:
            pitch_angle = min(50.0, (pitch_ratio - pitch_thresh) * 200.0)

    profile_head_angle = 0.0
    if is_profile_view:
        profile_head_angle = estimate_profile_head_forward_angle(
            head,
            nose,
            shoulders,
            hips,
            min_forward_ratio=profile_head_forward_ratio,
        )

    # Arm-based forward slouch detection supports head-occluded poses directly,
    # and in visible-head side views acts only as supporting evidence when
    # forward head displacement (profile_head_angle > 0) corroborates slouching.
    arm_slouch_angle = 0.0
    view = detect_body_view_angle(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )
    if enable_arm_slouch_detection and (head is None or (view == "side" and profile_head_angle > 0.0)):
        arm_slouch_angle = estimate_arm_slouch_angle(
            keypoints,
            arm_trunk_ratio_min=arm_trunk_ratio_min,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        )

    composite = max(base_angle, forward_angle, pitch_angle, arm_slouch_angle, profile_head_angle)
    return {
        "composite_angle": composite,
        "base_angle": base_angle,
        "forward_angle": forward_angle,
        "pitch_angle": pitch_angle,
        "profile_head_angle": profile_head_angle,
        "arm_used_angle": arm_slouch_angle,
    }


def is_lateral_lean(
    keypoints: Mapping[str, Sequence[float] | None],
    lateral_threshold: float = 12.0,
    *,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> bool:
    """Detect whether posture tilt is predominantly lateral (sideways) rather than forward."""
    if is_side_view_geometry(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    ):
        # In a ~90-degree lateral profile view, forward trunk offset is sagittal
        # slouching (False), while deep backward recline (<= -20 deg) maps to 'leaning'.
        shoulders, hips = _trunk_points(keypoints)
        ear_l = _as_point(keypoints.get("left_ear"))
        ear_r = _as_point(keypoints.get("right_ear"))
        ear_any = midpoint(ear_l, ear_r) or ear_l or ear_r
        signed_trunk = calculate_signed_side_trunk_angle(
            shoulders, hips, keypoints.get("nose"), ear_any,
        )
        return signed_trunk is not None and signed_trunk <= -20.0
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


def _signed_horizontal_tilt(first: Point, second: Point) -> float | None:
    """Return signed tilt angle from horizontal in (-90, +90) deg, ordered left-to-right in image X."""
    left_pt, right_pt = (first, second) if first[0] <= second[0] else (second, first)
    dx = right_pt[0] - left_pt[0]
    if dx <= 1e-3:
        return None
    return degrees(atan2(right_pt[1] - left_pt[1], dx))


def detect_hip_occluded_front_leaning(
    keypoints: Mapping[str, Sequence[float] | None],
    *,
    shoulder_tilt_min: float = DEFAULT_HIP_OCCLUDED_FRONT_SHOULDER_TILT_MIN,
    corroborated_shoulder_tilt_min: float = DEFAULT_HIP_OCCLUDED_FRONT_CORROBORATED_SHOULDER_TILT_MIN,
    ear_tilt_min: float = DEFAULT_HIP_OCCLUDED_FRONT_EAR_TILT_MIN,
    max_nose_offset: float = DEFAULT_HIP_OCCLUDED_FRONT_LEAN_NOSE_OFFSET_MAX,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> bool:
    """Detect lateral leaning from shoulder/ear tilt in hip-occluded front views.

    Applies strictly when both hips are missing and both shoulders are visible in
    a front-facing pose, so ``angles.trunk`` can remain ``None`` honestly while
    the classifier emits ``leaning``. Uses both ears (passing keypoint confidence)
    plus a bounded ``nose_offset`` rather than ``detect_body_view_angle() == "front"``
    so strong lateral leans (>= 14.5 deg, where ``dy_sh >= 0.25``) are not
    misclassified as oblique, while true oblique/side views remain ``False``.

    Returns ``True`` when either:
      - ``abs(shoulder_tilt) >= shoulder_tilt_min`` (10.0 deg), or
      - ``abs(shoulder_tilt) >= corroborated_shoulder_tilt_min`` (7.0 deg) AND
        ``abs(ear_tilt) >= ear_tilt_min`` (8.0 deg) with the same sign
        (both lines sloping the same direction left-to-right in image X).

    All thresholds are exploratory pending independent live validation on a leveled camera.
    """
    if _as_point(keypoints.get("left_hip")) is not None or _as_point(keypoints.get("right_hip")) is not None:
        return False

    sh_l = _as_point(keypoints.get("left_shoulder"))
    sh_r = _as_point(keypoints.get("right_shoulder"))
    if sh_l is None or sh_r is None:
        return False

    if is_side_view_geometry(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    ):
        return False

    w_sh = math.hypot(sh_r[0] - sh_l[0], sh_r[1] - sh_l[1])
    if w_sh <= 1e-3:
        return False

    nose = _as_point(keypoints.get("nose"))
    ear_l = _as_point(keypoints.get("left_ear"))
    ear_r = _as_point(keypoints.get("right_ear"))
    if nose is None or ear_l is None or ear_r is None:
        return False

    mid_sh_x = (sh_l[0] + sh_r[0]) / 2.0
    nose_offset = abs(nose[0] - mid_sh_x) / w_sh
    if nose_offset >= max_nose_offset:
        return False

    shoulder_tilt = _signed_horizontal_tilt(sh_l, sh_r)
    if shoulder_tilt is None:
        return False
    if abs(shoulder_tilt) >= shoulder_tilt_min:
        return True

    ear_tilt = _signed_horizontal_tilt(ear_l, ear_r)
    if ear_tilt is None:
        return False
    return (
        abs(shoulder_tilt) >= corroborated_shoulder_tilt_min
        and abs(ear_tilt) >= ear_tilt_min
        and (shoulder_tilt * ear_tilt) > 0.0
    )
