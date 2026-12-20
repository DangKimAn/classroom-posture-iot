"""Run the privacy-preserving vision-to-MQTT pipeline."""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
from math import isfinite
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:  # Package execution: python -m vision.main
    from .angle import (
        detect_hip_occluded_front_leaning,
        is_lateral_lean,
        posture_signal_components,
    )
    from .annotator import draw_annotations
    from .capture import VideoCaptureStream
    from .classifier import PostureClassifier
    from .mqtt_publisher import MqttPublisher, build_event
    from .pose_estimator import Pose, PoseEstimator, prepare_keypoints_for_geometry
    from .seat_assignment import assign_seat, assign_seats_dynamically, reference_point
    from .streamer import MjpegStreamer
except ImportError:  # Direct script execution: python vision/main.py
    from angle import (
        detect_hip_occluded_front_leaning,
        is_lateral_lean,
        posture_signal_components,
    )
    from annotator import draw_annotations
    from capture import VideoCaptureStream
    from classifier import PostureClassifier
    from mqtt_publisher import MqttPublisher, build_event
    from pose_estimator import Pose, PoseEstimator, prepare_keypoints_for_geometry
    from seat_assignment import assign_seat, assign_seats_dynamically, reference_point
    from streamer import MjpegStreamer

LOGGER = logging.getLogger(__name__)


def load_config(path: Path) -> dict[str, Any]:
    """Load YAML configuration, retaining all runtime parameters outside code."""
    try:
        import yaml
    except ImportError as error:
        raise RuntimeError("PyYAML is required to load config") from error
    with path.open("r", encoding="utf-8") as config_file:
        return validate_config(yaml.safe_load(config_file) or {})


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    """Validate the minimum Vision configuration before opening hardware I/O."""
    try:
        model = config["model"]
        classifier = config["classifier"]
        publisher = config["publisher"]
        thresholds = (float(classifier["upright_max"]), float(classifier["leaning_min"]), float(classifier["slouching_min"]))
        window_size = int(classifier["smoothing_window"])
        interval = float(publisher["interval_seconds"])
        keypoint_confidence = float(model["keypoint_confidence"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid vision config: missing or invalid required value") from error
    if not 0 <= thresholds[0] <= thresholds[1] < thresholds[2]:
        raise ValueError("Invalid vision config: thresholds must be ordered and distinct")
    if window_size < 1 or interval <= 0 or not 0 <= keypoint_confidence <= 1:
        raise ValueError("Invalid vision config: window, interval, or keypoint confidence")
    imgsz = int(model.get("imgsz", 320))
    if imgsz < 32:
        raise ValueError("Invalid vision config: imgsz must be at least 32")
    regions = config.get("seat_regions", [])
    if not isinstance(regions, list):
        raise ValueError("Invalid vision config: seat_regions must be a list")
    for region in regions:
        try:
            seat_id = str(region["seat_id"])
            left, top, right, bottom = (float(region[key]) for key in ("left", "top", "right", "bottom"))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Invalid vision config: malformed seat region") from error
        if not seat_id or left >= right or top >= bottom:
            raise ValueError("Invalid vision config: invalid seat region bounds")
    seat_cfg = config.get("seat_assignment", {})
    if not isinstance(seat_cfg, dict):
        raise ValueError("Invalid vision config: seat_assignment must be a dict")
    mode = seat_cfg.get("mode", "auto")
    if mode not in ("auto", "manual"):
        raise ValueError("Invalid vision config: seat_assignment.mode must be 'auto' or 'manual'")
    geometry = config.get("posture_geometry", {})
    if not isinstance(geometry, dict):
        raise ValueError("Invalid vision config: posture_geometry must be a dict")
    if "side_shoulder_torso_ratio_max" in geometry:
        raw_side_ratio = geometry["side_shoulder_torso_ratio_max"]
        if isinstance(raw_side_ratio, bool):
            raise ValueError("Invalid vision config: side_shoulder_torso_ratio_max must be a positive finite number")
        try:
            side_ratio = float(raw_side_ratio)
        except (TypeError, ValueError) as error:
            raise ValueError("Invalid vision config: side_shoulder_torso_ratio_max must be a positive finite number") from error
        if not isfinite(side_ratio) or side_ratio <= 0:
            raise ValueError("Invalid vision config: side_shoulder_torso_ratio_max must be a positive finite number")
    return config


def _process_ai_frame(
    frame: Any,
    estimator: PoseEstimator,
    config: dict[str, Any],
    classifiers: dict[str, PostureClassifier],
    publisher: MqttPublisher,
    last_published: dict[str, tuple[str, float]],
    learned_classifier: Callable[[Pose], str] | None = None,
    classifier_name: str | None = None,
) -> list[dict[str, Any]]:
    """Infer body poses and publish posture events asynchronously."""
    model_config = config["model"]
    classifier_config = config["classifier"]
    publisher_config = config["publisher"]
    seat_cfg = config.get("seat_assignment", {})
    seat_mode = seat_cfg.get("mode", "auto")
    seat_regions = config.get("seat_regions", [])

    try:
        poses = estimator.infer(frame)
    except Exception as error:  # pragma: no cover
        LOGGER.error("Pose inference error: %s", error)
        return []

    geometry_config = config.get("posture_geometry", {})
    side_ratio_max = float(geometry_config.get("side_shoulder_torso_ratio_max", 0.42))
    near_profile_offset = geometry_config.get("near_profile_nose_offset", 0.35)
    raw_poses = poses
    poses = [
        prepare_keypoints_for_geometry(
            pose,
            hip_min_confidence=float(geometry_config.get("hip_min_confidence", 0.60)),
            profile_nose_offset=float(geometry_config.get("profile_nose_offset", 0.55)),
            near_profile_nose_offset=float(near_profile_offset) if near_profile_offset is not None else None,
            single_side_min_confidence=float(geometry_config.get("single_side_min_confidence", 0.70)),
            single_side_max_trunk_angle=float(geometry_config.get("single_side_max_trunk_angle", 55.0)),
            single_side_min_trunk_length=float(geometry_config.get("single_side_min_trunk_length", 20.0)),
            side_shoulder_torso_ratio_max=side_ratio_max,
        )
        for pose in raw_poses
    ]
    dropped_by_pose = {
        id(prepared): sorted(
            name for name, point in raw.keypoints.items()
            if point is not None and prepared.keypoints.get(name) is None
        )
        for raw, prepared in zip(raw_poses, poses)
    }
    assigned_poses = assign_seats_dynamically(poses, mode=seat_mode, regions=seat_regions)

    geom_config = geometry_config
    nom_trunk = float(geom_config.get("nominal_trunk_ratio", 1.40))
    nom_head = float(geom_config.get("nominal_head_ratio", 0.44))
    arm_min = float(geom_config.get("arm_trunk_ratio_min", 1.25))
    enable_arm = bool(geom_config.get("enable_arm_slouch_detection", True))
    ignore_pitch = bool(geom_config.get("ignore_head_pitch_slouch", True))

    annotated_poses: list[dict[str, Any]] = []
    debug_enabled = LOGGER.isEnabledFor(logging.DEBUG)
    for pose, seat_id in assigned_poses:
        signals = posture_signal_components(
            pose.keypoints,
            nominal_trunk_ratio=nom_trunk,
            nominal_head_ratio=nom_head,
            arm_trunk_ratio_min=arm_min,
            enable_arm_slouch_detection=enable_arm,
            ignore_head_pitch_slouch=ignore_pitch,
            profile_head_forward_ratio=float(geom_config.get("profile_head_forward_ratio", 0.18)),
            side_shoulder_torso_ratio_max=side_ratio_max,
        )
        angle = signals["composite_angle"]
        classifier_key = seat_id or "unassigned"
        classifier = classifiers.setdefault(
            classifier_key,
            PostureClassifier(
                classifier_config["upright_max"],
                classifier_config["slouching_min"],
                classifier_config["leaning_min"],
                classifier_config["smoothing_window"],
            ),
        )
        if learned_classifier is None:
            if angle is None and detect_hip_occluded_front_leaning(
                pose.keypoints,
                side_shoulder_torso_ratio_max=side_ratio_max,
            ):
                raw_label = "leaning"
                label = classifier.smooth_label(raw_label)
            else:
                label, raw_label = classifier.classify(
                    angle,
                    is_lateral=is_lateral_lean(
                        pose.keypoints,
                        side_shoulder_torso_ratio_max=side_ratio_max,
                    ),
                )
        else:
            raw_label = learned_classifier(pose) if angle is not None else "unknown"
            label = classifier.smooth_label(raw_label)
            if angle is None:
                label = "unknown"
        published_angle = classifier.smooth_angle(angle)

        annotated_poses.append({
            "keypoints": pose.keypoints,
            "seat_id": seat_id,
            "label": label,
            "angle": angle,
            "published_angle": published_angle,
            "signals": signals,
        })

        mqtt_decision = "skip_unassigned"
        if seat_id is not None:
            previous = last_published.get(seat_id)
            now = time.monotonic()
            changed = previous is None or previous[0] != label
            due = previous is None or now - previous[1] >= publisher_config["interval_seconds"]
            if due or (publisher_config["publish_on_change"] and changed):
                event = build_event(seat_id, label, published_angle, pose.confidence, classifier_name or model_config["name"])
                if publisher.publish(event):
                    last_published[seat_id] = (label, now)
                    mqtt_decision = "PUB"
                else:
                    mqtt_decision = "pub_fail"
            else:
                mqtt_decision = "skip"

        if debug_enabled:
            def _f(val: Any, digits: int = 1) -> str:
                return f"{float(val):.{digits}f}" if isinstance(val, (int, float)) else "--"

            sh_l = pose.keypoints.get("left_shoulder")
            sh_r = pose.keypoints.get("right_shoulder")
            nose_pt = pose.keypoints.get("nose")
            nose_off_val: float | None = None
            if sh_l is not None and sh_r is not None and nose_pt is not None:
                w_sh = ((sh_r[0] - sh_l[0]) ** 2 + (sh_r[1] - sh_l[1]) ** 2) ** 0.5
                if w_sh > 1e-3:
                    nose_off_val = abs(nose_pt[0] - (sh_l[0] + sh_r[0]) / 2.0) / w_sh
            nose_off_str = f"{nose_off_val:.2f}" if nose_off_val is not None else "--"

            kp_confs = pose.keypoint_confidences or {}

            def _ear_str(name: str) -> str:
                if pose.keypoints.get(name) is None:
                    return "--"
                conf_val = kp_confs.get(name)
                return f"{float(conf_val):.2f}" if isinstance(conf_val, (int, float)) else "ok"

            ears_str = f"{_ear_str('left_ear')}/{_ear_str('right_ear')}"

            def _raw_conf_str(name: str) -> str:
                conf_val = kp_confs.get(name)
                return f"{float(conf_val):.2f}" if isinstance(conf_val, (int, float)) else "--"

            hips_str = f"{_raw_conf_str('left_hip')}/{_raw_conf_str('right_hip')}"

            LOGGER.debug(
                "Telemetry seat=%s view=%s conf=%.2f dropped=%s nose_off=%s ears=%s hips=%s "
                "T=%s N=%s F=%s A=%s S=%s R=%s D=%s H=%s | "
                "base=%s fwd=%s pitch=%s phead=%s armU=%s -> comp=%s | "
                "raw=%s smooth=%s pub_ang=%s mqtt=%s",
                seat_id or "--",
                signals.get("view", "--"),
                pose.confidence,
                dropped_by_pose.get(id(pose), []),
                nose_off_str,
                ears_str,
                hips_str,
                _f(signals.get("trunk_angle")),
                _f(signals.get("head_shoulder_angle")),
                _f(signals.get("head_forward_ratio")),
                _f(signals.get("arm_support_angle")),
                _f(signals.get("shoulder_tilt_angle")),
                _f(signals.get("torso_ratio"), 2),
                _f(signals.get("head_drop_ratio")),
                _f(signals.get("head_height_ratio")),
                _f(signals.get("base_angle")),
                _f(signals.get("forward_angle")),
                _f(signals.get("pitch_angle")),
                _f(signals.get("profile_head_angle")),
                _f(signals.get("arm_used_angle")),
                _f(angle),
                raw_label,
                label,
                _f(published_angle),
                mqtt_decision,
            )

    return annotated_poses


def run(
    config: dict[str, Any],
    debug: bool = False,
    stream: bool = False,
    stream_host: str = "0.0.0.0",
    stream_port: int = 8081,
    source: str | None = None,
    classifier_checkpoint: Path | None = None,
) -> None:
    """Process frames indefinitely with non-blocking async AI inference pipeline."""
    model_config = config["model"]
    classifier_options: dict[str, Any] = {}
    if classifier_checkpoint is not None:
        from vision.learned_classifier import LearnedPostureClassifier

        classifier_options = {
            "learned_classifier": LearnedPostureClassifier(classifier_checkpoint),
            "classifier_name": classifier_checkpoint.name,
        }
        LOGGER.info("Loaded three-class posture classifier: %s", classifier_checkpoint.name)
    capture = VideoCaptureStream(source=source)
    estimator = PoseEstimator(
        model_name=model_config["name"],
        keypoint_confidence=model_config["keypoint_confidence"],
        imgsz=int(model_config.get("imgsz", 320)),
    )
    publisher = MqttPublisher()
    last_published: dict[str, tuple[str, float]] = {}
    classifiers: dict[str, PostureClassifier] = {}

    streamer: MjpegStreamer | None = None
    if stream or debug:
        try:
            streamer = MjpegStreamer(host=stream_host, port=stream_port)
            streamer.start()
        except Exception as error:  # pragma: no cover
            LOGGER.warning("Could not start MJPEG streamer: %s", error)

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    ai_future: concurrent.futures.Future[int] | None = None
    active_poses = 0
    fps_counter = 0
    fps_start = time.monotonic()
    display = config.get("display", {})
    target_size = (display.get("upscale_width", 640), display.get("upscale_height", 480))

    def process_frame(frame: Any) -> int:
        poses = _process_ai_frame(frame, estimator, config, classifiers, publisher, last_published, **classifier_options)
        if streamer is not None:
            annotated_frame = draw_annotations(
                frame, poses, config.get("seat_regions", []), target_size=target_size,
            )
            streamer.update_frame(annotated_frame)
        return len(poses)

    try:
        while True:
            frame = capture.read()

            if ai_future is not None and ai_future.done():
                try:
                    active_poses = ai_future.result()
                except Exception as err:  # pragma: no cover
                    LOGGER.error("Background AI error: %s", err)
                ai_future = None

            if frame is None:
                time.sleep(0.01)
                continue

            if streamer is not None:
                streamer.update_frame(frame, raw=True)

            # Skip frames while the worker is busy rather than queueing old images.
            if ai_future is None:
                ai_future = executor.submit(process_frame, frame.copy())

            fps_counter += 1
            if debug:
                now = time.monotonic()
                if now - fps_start >= 2.0:
                    stream_fps = fps_counter / (now - fps_start)
                    LOGGER.debug(
                        "Capture throughput: %.1f FPS (active poses: %d)",
                        stream_fps,
                        active_poses,
                    )
                    fps_counter = 0
                    fps_start = now
    finally:
        capture.close()
        executor.shutdown(wait=True, cancel_futures=True)
        publisher.close()
        if streamer is not None:
            streamer.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.yaml"))
    parser.add_argument("--source", type=str, default=None, help="Video source (e.g. 0 for webcam, file path, or stream URL)")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging and stream server")
    parser.add_argument("--stream", action="store_true", help="Enable embedded MJPEG streaming server")
    parser.add_argument("--stream-host", type=str, default="0.0.0.0", help="MJPEG stream host (default: 0.0.0.0)")
    parser.add_argument("--stream-port", type=int, default=8081, help="MJPEG stream port (default: 8081)")
    parser.add_argument("--classifier-checkpoint", type=Path, help="Local three-class checkpoint (use python -m vision.main)")
    parser.add_argument("--no-smoothing", action="store_true", help="Classify each frame independently, like Posture Lab")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s:%(name)s:%(message)s",
        datefmt="%H:%M:%S",
    )
    config = load_config(args.config)
    if args.no_smoothing:
        config["classifier"]["smoothing_window"] = 1
    if args.classifier_checkpoint is None:
        LOGGER.info("Using geometry classifier with %d-frame voting", config["classifier"]["smoothing_window"])
    run(
        config,
        debug=args.debug,
        stream=args.stream,
        stream_host=args.stream_host,
        stream_port=args.stream_port,
        source=args.source,
        classifier_checkpoint=args.classifier_checkpoint,
    )


if __name__ == "__main__":
    main()

