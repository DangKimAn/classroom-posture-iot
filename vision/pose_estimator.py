"""Lazy YOLOv8 Pose adapter with optional temporary anonymous track IDs."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
from typing import Any

LOGGER = logging.getLogger(__name__)

try:
    from .angle import (
        DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
        detect_body_view_angle,
        is_side_view_geometry,
    )
except ImportError:
    from angle import (
        DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
        detect_body_view_angle,
        is_side_view_geometry,
    )


@dataclass(frozen=True)
class Pose:
    """One anonymous person's COCO keypoints and aggregate confidence."""

    keypoints: dict[str, tuple[float, float] | None]
    confidence: float
    keypoint_confidences: dict[str, float] | None = None
    tracking_id: int | None = None
    bbox: tuple[float, float, float, float] | None = None


COCO_POINTS = {
    0: "nose", 1: "left_eye", 2: "right_eye", 3: "left_ear", 4: "right_ear",
    5: "left_shoulder", 6: "right_shoulder", 11: "left_hip", 12: "right_hip",
}
ARM_POINTS = {
    7: "left_elbow", 8: "right_elbow", 9: "left_wrist", 10: "right_wrist",
}
UPPER_BODY_POINTS = COCO_POINTS | ARM_POINTS


class PoseEstimator:
    """Run persistent YOLOv8 pose tracking; the model loads on first inference."""

    def __init__(
        self,
        model_name: str = "yolov8n-pose.pt",
        keypoint_confidence: float = 0.5,
        imgsz: int = 320,
        person_confidence: float = 0.65,
    ) -> None:
        self.model_name = model_name
        self.keypoint_confidence = keypoint_confidence
        self.imgsz = imgsz
        self.person_confidence = person_confidence
        self._model: Any | None = None
        self._tracking_disabled = False

    def _load_model(self) -> Any:
        if self._model is None:
            try:
                from ultralytics import YOLO
            except ImportError as error:
                raise RuntimeError("ultralytics is required for pose inference") from error
            self._model = YOLO(self.model_name)
        return self._model

    def infer(self, frame: Any) -> list[Pose]:
        """Return anonymous poses with low-confidence points set to ``None``."""
        model = self._load_model()
        if not self._tracking_disabled and callable(getattr(type(model), "track", None)):
            try:
                results = model.track(frame, imgsz=self.imgsz, iou=0.5, persist=True, verbose=False)
            except ImportError as error:
                if getattr(error, "name", None) not in {"lap", "lapx"}:
                    raise
                LOGGER.warning(
                    "Pose tracking dependency unavailable (%s); disabling tracking IDs for this Vision session",
                    getattr(error, "name", "lap"),
                )
                self._tracking_disabled = True
                results = model(frame, imgsz=self.imgsz, iou=0.5, verbose=False)
        else:  # Lightweight adapters, older injected doubles, or disabled tracker fallback.
            results = model(frame, imgsz=self.imgsz, iou=0.5, verbose=False)
        poses: list[Pose] = []
        for result in results:
            keypoints = getattr(result, "keypoints", None)
            if keypoints is None or keypoints.xy is None:
                continue
            xy_rows = keypoints.xy.cpu().tolist()
            confidence_rows = keypoints.conf.cpu().tolist() if keypoints.conf is not None else []
            boxes = getattr(result, "boxes", None)
            raw_ids = getattr(boxes, "id", None) if boxes is not None else None
            if isinstance(raw_ids, (list, tuple)):
                tracking_ids = list(raw_ids)
            elif raw_ids is not None and type(raw_ids).__module__.startswith("torch"):
                tracking_ids = raw_ids.int().cpu().tolist()
            else:
                tracking_ids = []
            raw_xyxy = getattr(boxes, "xyxy", None) if boxes is not None else None
            if isinstance(raw_xyxy, (list, tuple)):
                bbox_rows = list(raw_xyxy)
            elif raw_xyxy is not None and type(raw_xyxy).__module__.startswith("torch"):
                bbox_rows = raw_xyxy.cpu().tolist()
            else:
                bbox_rows = []
            raw_box_conf = getattr(boxes, "conf", None) if boxes is not None else None
            if isinstance(raw_box_conf, (list, tuple)):
                box_confs = list(raw_box_conf)
            elif raw_box_conf is not None and type(raw_box_conf).__module__.startswith("torch"):
                box_confs = raw_box_conf.cpu().tolist()
            else:
                box_confs = []
            for index, row in enumerate(xy_rows):
                if index < len(box_confs) and float(box_confs[index]) < self.person_confidence:
                    continue
                confidences = confidence_rows[index] if index < len(confidence_rows) else []
                selected: dict[str, tuple[float, float] | None] = {}
                usable_confidences: list[float] = []
                for point_index, point_name in UPPER_BODY_POINTS.items():
                    confidence = float(confidences[point_index]) if point_index < len(confidences) else 0.0
                    if point_index < len(row) and confidence >= self.keypoint_confidence:
                        selected[point_name] = (float(row[point_index][0]), float(row[point_index][1]))
                        if point_index in COCO_POINTS:
                            usable_confidences.append(confidence)
                    else:
                        selected[point_name] = None
                has_both_shoulders = (
                    selected.get("left_shoulder") is not None
                    and selected.get("right_shoulder") is not None
                )
                has_any_shoulder = (
                    selected.get("left_shoulder") is not None
                    or selected.get("right_shoulder") is not None
                )
                has_head = any(
                    selected.get(name) is not None
                    for name in ("nose", "left_eye", "right_eye", "left_ear", "right_ear")
                )
                if index < len(box_confs):
                    # Reject hanging clothes / background objects that trigger a
                    # single-side torso hallucination without any head landmarks.
                    if not has_head and not has_both_shoulders:
                        continue
                    if not has_any_shoulder and len(usable_confidences) < 2:
                        continue
                bbox: tuple[float, float, float, float] | None = None
                if index < len(bbox_rows) and len(bbox_rows[index]) >= 4:
                    x1, y1, x2, y2 = bbox_rows[index][:4]
                    bbox = (float(x1), float(y1), float(x2), float(y2))
                poses.append(Pose(
                    selected,
                    sum(usable_confidences) / len(usable_confidences) if usable_confidences else 0.0,
                    {name: float(confidences[index]) if index < len(confidences) else 0.0
                     for index, name in UPPER_BODY_POINTS.items()},
                    int(tracking_ids[index]) if index < len(tracking_ids) else None,
                    bbox,
                ))
        return poses


def prepare_keypoints_for_geometry(
    pose: Pose,
    hip_min_confidence: float = 0.60,
    profile_nose_offset: float = 0.55,
    near_profile_nose_offset: float | None = 0.35,
    single_side_min_confidence: float = 0.70,
    single_side_max_trunk_angle: float = 55.0,
    single_side_min_trunk_length: float = 20.0,
    side_shoulder_torso_ratio_max: float = DEFAULT_SIDE_SHOULDER_TORSO_RATIO_MAX,
) -> Pose:
    """Reject unreliable hip pairs before geometry uses their midpoint.

    In a profile view the far hip is often hallucinated on the thigh or chair.
    Keep the hip on the side indicated by the nose direction so the angle code
    falls back to its ipsilateral shoulder-hip measurement.
    """
    keypoints = dict(pose.keypoints)
    has_per_point_conf = bool(pose.keypoint_confidences)
    confidences = pose.keypoint_confidences or {}
    default_conf = 0.0 if has_per_point_conf else pose.confidence
    for name in ("left_hip", "right_hip"):
        if keypoints.get(name) is not None and confidences.get(name, pose.confidence) < hip_min_confidence:
            keypoints[name] = None

    left_shoulder, right_shoulder = keypoints.get("left_shoulder"), keypoints.get("right_shoulder")
    nose = keypoints.get("nose")
    side_like = is_side_view_geometry(
        keypoints,
        side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
    )
    if side_like:
        profile_like = True
    elif left_shoulder is not None and right_shoulder is not None and nose is not None:
        shoulder_width = math.hypot(right_shoulder[0] - left_shoulder[0], right_shoulder[1] - left_shoulder[1])
        if shoulder_width > 1e-3:
            shoulder_mid_x = (left_shoulder[0] + right_shoulder[0]) / 2.0
            nose_offset = abs(nose[0] - shoulder_mid_x) / shoulder_width
            nose_threshold = near_profile_nose_offset if near_profile_nose_offset is not None else profile_nose_offset
            profile_like = nose_offset >= nose_threshold
        else:
            profile_like = True
    else:
        profile_like = False

    # In a side/near-profile view, keep one high-confidence shoulder-hip pair.
    # This prevents a hallucinated far-side hip/shoulder on a chair or arm from
    # creating a diagonal trunk vector.
    if profile_like and (left_shoulder is not None or right_shoulder is not None):
        side_data = {
            "left": (keypoints.get("left_shoulder"), keypoints.get("left_hip")),
            "right": (keypoints.get("right_shoulder"), keypoints.get("right_hip")),
        }
        valid_sides: dict[str, tuple[float, float]] = {}
        for side, (shoulder, hip) in side_data.items():
            shoulder_conf = confidences.get(f"{side}_shoulder", default_conf)
            hip_conf = confidences.get(f"{side}_hip", default_conf)
            if shoulder is None or hip is None:
                continue
            if min(shoulder_conf, hip_conf) < single_side_min_confidence:
                continue
            dx = float(hip[0]) - float(shoulder[0])
            dy = float(hip[1]) - float(shoulder[1])
            length = math.hypot(dx, dy)
            if length < single_side_min_trunk_length:
                continue
            angle = math.degrees(math.atan2(abs(dx), abs(dy)))
            if angle <= single_side_max_trunk_angle:
                valid_sides[side] = (min(shoulder_conf, hip_conf), angle)

        selected_side: str | None = None
        if valid_sides:
            shoulder_mid_x = None
            if left_shoulder is not None and right_shoulder is not None:
                shoulder_mid_x = (left_shoulder[0] + right_shoulder[0]) / 2.0
            if nose is not None and shoulder_mid_x is not None:
                preferred = "left" if nose[0] < shoulder_mid_x else "right"
                if preferred in valid_sides:
                    selected_side = preferred
                # Do not silently use the far side when the side indicated by
                # the face is low-confidence or geometrically invalid.
            else:
                selected_side = max(valid_sides, key=lambda side: valid_sides[side][0])

        if selected_side is not None:
            other_side = "right" if selected_side == "left" else "left"
            keypoints[f"{other_side}_shoulder"] = None
            keypoints[f"{other_side}_hip"] = None
        else:
            keypoints["left_hip"] = None
            keypoints["right_hip"] = None

    else:
        # In a confirmed front view, a single surviving hip is usually flickering at
        # the desk edge. Drop it so the frame is handled consistently as hip-occluded
        # instead of jumping between 1-hip and 2-hip geometry (D-02).
        has_left_hip = keypoints.get("left_hip") is not None
        has_right_hip = keypoints.get("right_hip") is not None
        if (has_left_hip ^ has_right_hip) and detect_body_view_angle(
            keypoints,
            side_shoulder_torso_ratio_max=side_shoulder_torso_ratio_max,
        ) == "front":
            keypoints["left_hip"] = None
            keypoints["right_hip"] = None

    return Pose(keypoints, pose.confidence, confidences, pose.tracking_id, pose.bbox)

