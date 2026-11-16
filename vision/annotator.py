"""Draw privacy-preserving pose skeletons, angles, and posture labels on video frames."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

try:
    from .angle import midpoint
except ImportError:
    from angle import midpoint

# Skeleton connections between keypoints
SKELETON_PAIRS = (
    ("left_shoulder", "right_shoulder"),
    ("left_hip", "right_hip"),
    ("left_shoulder", "left_hip"),
    ("right_shoulder", "right_hip"),
    ("nose", "left_shoulder"),
    ("nose", "right_shoulder"),
    ("left_eye", "nose"),
    ("right_eye", "nose"),
    ("left_ear", "left_eye"),
    ("right_ear", "right_eye"),
)

# Colors in BGR format
COLOR_MAP = {
    "upright": (80, 210, 60),      # Bright Green
    "slouching": (60, 90, 240),    # Bright Red-Orange
    "leaning": (30, 180, 255),     # Amber / Orange
    "unknown": (160, 160, 160),    # Neutral Gray
}


def draw_annotations(
    frame: Any,
    pose_results: Sequence[dict[str, Any]],
    seat_regions: Sequence[Mapping[str, Any]] | None = None,
) -> Any:
    """
    Annotate frame with skeleton lines, trunk vectors, posture badges, and seat boxes.

    Each item in ``pose_results`` is a dict containing:
      - "keypoints": dict[str, tuple[float, float] | None]
      - "seat_id": str | None
      - "label": str ("upright", "slouching", "leaning", "unknown")
      - "angle": float | None
    """
    if cv2 is None or frame is None:
        return frame

    # 1. Draw seat regions if configured
    if seat_regions:
        for region in seat_regions:
            try:
                seat_id = str(region.get("seat_id", ""))
                left = int(region["left"])
                top = int(region["top"])
                right = int(region["right"])
                bottom = int(region["bottom"])
                cv2.rectangle(frame, (left, top), (right, bottom), (60, 60, 80), 1)
                cv2.putText(
                    frame,
                    f"Seat {seat_id}",
                    (left + 4, top + 14),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.4,
                    (140, 150, 170),
                    1,
                    cv2.LINE_AA,
                )
            except (KeyError, TypeError, ValueError):
                continue

    # 2. Draw each detected pose
    for item in pose_results:
        keypoints = item.get("keypoints", {})
        label = item.get("label", "unknown")
        angle = item.get("angle")
        seat_id = item.get("seat_id")
        color = COLOR_MAP.get(label, COLOR_MAP["unknown"])

        # Draw skeleton lines
        for pt1_name, pt2_name in SKELETON_PAIRS:
            pt1 = keypoints.get(pt1_name)
            pt2 = keypoints.get(pt2_name)
            if pt1 is not None and pt2 is not None:
                p1 = (int(pt1[0]), int(pt1[1]))
                p2 = (int(pt2[0]), int(pt2[1]))
                cv2.line(frame, p1, p2, color, 2, cv2.LINE_AA)

        # Draw keypoint dots
        for pt in keypoints.values():
            if pt is not None:
                cv2.circle(frame, (int(pt[0]), int(pt[1])), 4, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(frame, (int(pt[0]), int(pt[1])), 2, color, -1, cv2.LINE_AA)

        # Draw trunk vector (Mid-Shoulder or visible shoulder to Mid-Hip or visible hip)
        sh_pt = midpoint(keypoints.get("left_shoulder"), keypoints.get("right_shoulder")) or keypoints.get("right_shoulder") or keypoints.get("left_shoulder")
        hip_pt = midpoint(keypoints.get("left_hip"), keypoints.get("right_hip")) or keypoints.get("right_hip") or keypoints.get("left_hip")
        if sh_pt is not None and hip_pt is not None:
            p_sh = (int(sh_pt[0]), int(sh_pt[1]))
            p_hp = (int(hip_pt[0]), int(hip_pt[1]))
            cv2.line(frame, p_sh, p_hp, (255, 220, 50), 3, cv2.LINE_AA)
            cv2.circle(frame, p_sh, 5, (255, 220, 50), -1, cv2.LINE_AA)
            cv2.circle(frame, p_hp, 5, (255, 220, 50), -1, cv2.LINE_AA)

        # Position for posture badge text (prefer nose, then shoulder, then hip)
        anchor = keypoints.get("nose") or sh_pt or hip_pt
        if anchor is not None:
            tx = int(anchor[0]) - 40
            ty = max(20, int(anchor[1]) - 16)
            angle_str = f"{angle:.1f}°" if angle is not None else "—"
            seat_str = f"[{seat_id}] " if seat_id else ""
            badge_text = f"{seat_str}{label.upper()} {angle_str}"

            # Draw background box for text readability
            (tw, th), baseline = cv2.getTextSize(badge_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            cv2.rectangle(
                frame,
                (tx - 3, ty - th - 4),
                (tx + tw + 3, ty + baseline + 1),
                (20, 20, 25),
                -1,
            )
            cv2.rectangle(
                frame,
                (tx - 3, ty - th - 4),
                (tx + tw + 3, ty + baseline + 1),
                color,
                1,
            )
            cv2.putText(
                frame,
                badge_text,
                (tx, ty),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                color,
                1,
                cv2.LINE_AA,
            )

    return frame
