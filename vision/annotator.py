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
    ("left_shoulder", "left_elbow"),
    ("left_elbow", "left_wrist"),
    ("right_shoulder", "right_elbow"),
    ("right_elbow", "right_wrist"),
    ("nose", "left_shoulder"),
    ("nose", "right_shoulder"),
    ("left_eye", "nose"),
    ("right_eye", "nose"),
    ("left_ear", "left_eye"),
    ("right_ear", "right_eye"),
)

# Colors in BGR format - synchronized with dashboard top summary bars
COLOR_MAP = {
    "upright": (161, 217, 40),     # Green (--green #28d9a1) - Thẳng là Xanh lá!
    "slouching": (255, 124, 189),  # Violet (--violet #bd7cff) - Cúi là Tím!
    "leaning": (255, 162, 88),     # Blue (--blue #58a2ff) - Nghiêng là Xanh dương!
    "unknown": (57, 189, 255),     # Amber (--amber #ffbd39) - Chưa xác định là Vàng cam!
}


def draw_annotations(
    frame: Any,
    pose_results: Sequence[dict[str, Any]],
    seat_regions: Sequence[Mapping[str, Any]] | None = None,
    target_size: tuple[int, int] | None = None,
) -> Any:
    """
    Annotate frame with skeleton lines, trunk vectors, posture badges, and seat boxes.

    Optionally resizes frame to ``target_size`` (width, height) before annotating,
    allowing low-resolution capture (e.g. 320x240) to be smoothly upscaled to HD (e.g. 640x480)
    with crisp high-resolution text and lines.

    Each item in ``pose_results`` is a dict containing:
      - "keypoints": dict[str, tuple[float, float] | None]
      - "seat_id": str | None
      - "label": str ("upright", "slouching", "leaning", "unknown")
      - "angle": float | None
      - "signals": optional explainable geometry values
    """
    if cv2 is None or frame is None:
        return frame

    orig_h, orig_w = frame.shape[:2]
    if (
        target_size is not None
        and len(target_size) == 2
        and target_size[0] > 0
        and target_size[1] > 0
        and (target_size[0] != orig_w or target_size[1] != orig_h)
    ):
        tw, th = int(target_size[0]), int(target_size[1])
        frame = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_LINEAR)
        sx = tw / orig_w
        sy = th / orig_h
    else:
        sx = 1.0
        sy = 1.0

    scale = (sx + sy) / 2.0
    line_thick = max(1, int(round(2 * scale)))
    trunk_thick = max(2, int(round(3 * scale)))
    dot_outer = max(3, int(round(4 * scale)))
    dot_inner = max(1, int(round(2 * scale)))
    font_scale = max(0.4, 0.45 * scale)

    # 1. Draw each detected pose with a green bounding box around the person
    # (Fixed seat_regions grid lines are intentionally omitted so the overlay
    # highlights only detected subjects rather than background objects/clothes.)
    box_color = (80, 220, 80)  # Green BGR bounding box around detected person
    height, width = frame.shape[:2]
    for item in pose_results:
        raw_keypoints = item.get("keypoints", {})
        keypoints = {
            k: (v[0] * sx, v[1] * sy) if v is not None else None
            for k, v in raw_keypoints.items()
        }
        label = item.get("label", "unknown")
        angle = item.get("published_angle") if "published_angle" in item else item.get("angle")
        raw_angle = item.get("angle") if "published_angle" in item else None
        seat_id = item.get("seat_id")
        signals = item.get("signals", {})
        color = COLOR_MAP.get(label, COLOR_MAP["unknown"])

        # Draw green bounding box around the detected person (YOLO bbox or keypoint bounds fallback)
        raw_bbox = item.get("bbox")
        if raw_bbox is not None and len(raw_bbox) >= 4:
            bx1 = max(0, min(width - 1, int(round(float(raw_bbox[0]) * sx))))
            by1 = max(0, min(height - 1, int(round(float(raw_bbox[1]) * sy))))
            bx2 = max(0, min(width - 1, int(round(float(raw_bbox[2]) * sx))))
            by2 = max(0, min(height - 1, int(round(float(raw_bbox[3]) * sy))))
        else:
            valid_pts = [pt for pt in keypoints.values() if pt is not None]
            if valid_pts:
                pad = int(round(18 * scale))
                bx1 = max(0, int(min(pt[0] for pt in valid_pts)) - pad)
                by1 = max(0, int(min(pt[1] for pt in valid_pts)) - pad)
                bx2 = min(width - 1, int(max(pt[0] for pt in valid_pts)) + pad)
                by2 = min(height - 1, int(max(pt[1] for pt in valid_pts)) + pad)
            else:
                bx1 = by1 = bx2 = by2 = 0

        if bx2 > bx1 and by2 > by1:
            cv2.rectangle(frame, (bx1, by1), (bx2, by2), box_color, line_thick, cv2.LINE_AA)
            if seat_id:
                tag_text = f"Seat {seat_id}"
                (tag_w, tag_h), tag_base = cv2.getTextSize(tag_text, cv2.FONT_HERSHEY_SIMPLEX, font_scale * 0.9, 1)
                tag_x = max(2, min(bx1, width - tag_w - 8))
                tag_y = by1 - 6 if by1 >= tag_h + 10 else min(by1 + tag_h + 6, height - tag_base - 2)
                cv2.rectangle(
                    frame,
                    (tag_x - 2, tag_y - tag_h - 4),
                    (tag_x + tag_w + 4, tag_y + tag_base + 2),
                    (20, 40, 20),
                    -1,
                )
                cv2.putText(
                    frame,
                    tag_text,
                    (tag_x + 1, tag_y),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    font_scale * 0.9,
                    box_color,
                    1,
                    cv2.LINE_AA,
                )

        # Draw skeleton lines
        for pt1_name, pt2_name in SKELETON_PAIRS:
            pt1 = keypoints.get(pt1_name)
            pt2 = keypoints.get(pt2_name)
            if pt1 is not None and pt2 is not None:
                p1 = (int(pt1[0]), int(pt1[1]))
                p2 = (int(pt2[0]), int(pt2[1]))
                cv2.line(frame, p1, p2, color, line_thick, cv2.LINE_AA)

        # Draw keypoint dots
        for pt in keypoints.values():
            if pt is not None:
                cv2.circle(frame, (int(pt[0]), int(pt[1])), dot_outer, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(frame, (int(pt[0]), int(pt[1])), dot_inner, color, -1, cv2.LINE_AA)

        # Draw trunk vector (Mid-Shoulder to Mid-Hip if both visible, or ipsilateral side if one hip visible)
        kp_sh_l, kp_sh_r = keypoints.get("left_shoulder"), keypoints.get("right_shoulder")
        kp_hip_l, kp_hip_r = keypoints.get("left_hip"), keypoints.get("right_hip")
        if kp_hip_l is not None and kp_hip_r is not None:
            sh_pt = midpoint(kp_sh_l, kp_sh_r) or kp_sh_r or kp_sh_l
            hip_pt = midpoint(kp_hip_l, kp_hip_r)
        elif kp_hip_l is not None and kp_sh_l is not None:
            sh_pt = kp_sh_l
            hip_pt = kp_hip_l
        elif kp_hip_r is not None and kp_sh_r is not None:
            sh_pt = kp_sh_r
            hip_pt = kp_hip_r
        else:
            sh_pt = midpoint(kp_sh_l, kp_sh_r) or kp_sh_r or kp_sh_l
            hip_pt = kp_hip_l or kp_hip_r

        if sh_pt is not None and hip_pt is not None:
            p_sh = (int(sh_pt[0]), int(sh_pt[1]))
            p_hp = (int(hip_pt[0]), int(hip_pt[1]))
            cv2.line(frame, p_sh, p_hp, (255, 220, 50), trunk_thick, cv2.LINE_AA)
            cv2.circle(frame, p_sh, max(3, int(round(5 * scale))), (255, 220, 50), -1, cv2.LINE_AA)
            cv2.circle(frame, p_hp, max(3, int(round(5 * scale))), (255, 220, 50), -1, cv2.LINE_AA)

        # Place the badge below the shoulder line to keep face landmarks visible.
        anchor = sh_pt or hip_pt or keypoints.get("nose")
        if anchor is not None:
            angle_str = f"{angle:.1f} deg" if angle is not None else "--"
            if (
                raw_angle is not None
                and (angle is None or abs(float(raw_angle) - float(angle)) >= 0.5)
            ):
                angle_str = f"{angle_str} (raw {raw_angle:.1f})"
            seat_str = f"[{seat_id}] " if seat_id else ""
            badge_text = f"{seat_str}{label.upper()} {angle_str}"

            # Draw background box for text readability
            (tw, th), baseline = cv2.getTextSize(badge_text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
            height, width = frame.shape[:2]
            tx = max(4, min(int(anchor[0]) - tw // 2, width - tw - 5))
            ty = max(th + 5, min(int(anchor[1]) + th + 10, height - baseline - 3))
            cv2.rectangle(
                frame,
                (tx - 4, ty - th - 5),
                (tx + tw + 4, ty + baseline + 2),
                (20, 20, 25),
                -1,
            )
            cv2.rectangle(
                frame,
                (tx - 4, ty - th - 5),
                (tx + tw + 4, ty + baseline + 2),
                color,
                1,
            )
            cv2.putText(
                frame,
                badge_text,
                (tx, ty),
                cv2.FONT_HERSHEY_SIMPLEX,
                font_scale,
                color,
                1,
                cv2.LINE_AA,
            )

            if signals:
                trunk = signals.get("trunk_angle")
                neck = signals.get("head_shoulder_angle")
                forward = signals.get("head_forward_ratio")
                arm = signals.get("arm_support_angle")
                view = signals.get("view", "--")
                shoulder_tilt = signals.get("shoulder_tilt_angle")
                torso_ratio = signals.get("torso_ratio")
                head_drop = signals.get("head_drop_ratio")
                wrist_drop = signals.get("wrist_drop_ratio")
                def fmt(value: object, suffix: str = "") -> str:
                    return f"{float(value):.1f}{suffix}" if isinstance(value, (int, float)) else "--"

                detail_text = (
                    f"{view} T:{fmt(trunk, '°')} N:{fmt(neck, '°')} "
                    f"F:{fmt(forward)} A:{fmt(arm, '°')}"
                )
                detail_y = min(ty + int(18 * sy), height - baseline - 3)
                cv2.putText(
                    frame,
                    detail_text,
                    (tx, detail_y),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    max(0.3, font_scale * 0.75),
                    (210, 210, 210),
                    1,
                    cv2.LINE_AA,
                )
                detail_text_2 = (
                    f"S:{fmt(shoulder_tilt, '°')} R:{fmt(torso_ratio)} "
                    f"D:{fmt(head_drop)} W:{fmt(wrist_drop)}"
                )
                detail_y_2 = min(detail_y + int(15 * sy), height - 3)
                cv2.putText(
                    frame,
                    detail_text_2,
                    (tx, detail_y_2),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    max(0.3, font_scale * 0.70),
                    (180, 180, 180),
                    1,
                    cv2.LINE_AA,
                )

    return frame
