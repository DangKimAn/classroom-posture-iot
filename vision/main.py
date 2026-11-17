"""Run the privacy-preserving vision-to-MQTT pipeline."""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
import time
from pathlib import Path
from typing import Any

try:  # Package execution: python -m vision.main
    from .angle import is_lateral_lean, trunk_angle_from_keypoints
    from .annotator import draw_annotations
    from .capture import VideoCaptureStream
    from .classifier import PostureClassifier
    from .mqtt_publisher import MqttPublisher, build_event
    from .pose_estimator import PoseEstimator
    from .seat_assignment import assign_seat, assign_seats_dynamically, reference_point
    from .streamer import MjpegStreamer
except ImportError:  # Direct script execution: python vision/main.py
    from angle import is_lateral_lean, trunk_angle_from_keypoints
    from annotator import draw_annotations
    from capture import VideoCaptureStream
    from classifier import PostureClassifier
    from mqtt_publisher import MqttPublisher, build_event
    from pose_estimator import PoseEstimator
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
    if not 0 <= thresholds[0] <= thresholds[1] <= thresholds[2]:
        raise ValueError("Invalid vision config: thresholds must be ordered")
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
    return config


def _process_ai_frame(
    frame: Any,
    estimator: PoseEstimator,
    config: dict[str, Any],
    classifiers: dict[str, PostureClassifier],
    publisher: MqttPublisher,
    last_published: dict[str, tuple[str, float]],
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

    assigned_poses = assign_seats_dynamically(poses, mode=seat_mode, regions=seat_regions)

    geom_config = config.get("posture_geometry", {})
    nom_trunk = float(geom_config.get("nominal_trunk_ratio", 1.40))
    nom_head = float(geom_config.get("nominal_head_ratio", 0.44))
    arm_min = float(geom_config.get("arm_trunk_ratio_min", 1.25))
    enable_arm = bool(geom_config.get("enable_arm_slouch_detection", True))
    ignore_pitch = bool(geom_config.get("ignore_head_pitch_slouch", True))

    annotated_poses: list[dict[str, Any]] = []
    for pose, seat_id in assigned_poses:
        angle = trunk_angle_from_keypoints(
            pose.keypoints,
            nominal_trunk_ratio=nom_trunk,
            nominal_head_ratio=nom_head,
            arm_trunk_ratio_min=arm_min,
            enable_arm_slouch_detection=enable_arm,
            ignore_head_pitch_slouch=ignore_pitch,
        )
        is_lateral = is_lateral_lean(pose.keypoints)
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
        label, _raw_label = classifier.classify(angle, is_lateral=is_lateral)

        annotated_poses.append({
            "keypoints": pose.keypoints,
            "seat_id": seat_id,
            "label": label,
            "angle": angle,
        })

        if seat_id is None:
            LOGGER.warning("Pose is unassigned to a seat; skipping event")
            continue

        previous = last_published.get(seat_id)
        now = time.monotonic()
        changed = previous is None or previous[0] != label
        due = previous is None or now - previous[1] >= publisher_config["interval_seconds"]
        if due or (publisher_config["publish_on_change"] and changed):
            event = build_event(seat_id, label, angle, pose.confidence, model_config["name"])
            if publisher.publish(event):
                last_published[seat_id] = (label, now)

    return annotated_poses


def run(
    config: dict[str, Any],
    debug: bool = False,
    stream: bool = False,
    stream_host: str = "0.0.0.0",
    stream_port: int = 8081,
    source: str | None = None,
) -> None:
    """Process frames indefinitely with non-blocking async AI inference pipeline."""
    model_config = config["model"]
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
    ai_future: concurrent.futures.Future[list[dict[str, Any]]] | None = None
    latest_annotated_poses: list[dict[str, Any]] = []
    fps_counter = 0
    fps_start = time.monotonic()

    try:
        while True:
            frame = capture.read()
            if frame is None:
                time.sleep(0.01)
                continue

            # 1. Harvest finished background AI inference without blocking video flow
            if ai_future is not None and ai_future.done():
                try:
                    res = ai_future.result()
                    if res is not None:
                        latest_annotated_poses = res
                except Exception as err:  # pragma: no cover
                    LOGGER.error("Background AI error: %s", err)
                ai_future = None

            # 2. Dispatch the freshest frame to AI worker if currently idle
            if ai_future is None:
                ai_future = executor.submit(
                    _process_ai_frame,
                    frame.copy(),
                    estimator,
                    config,
                    classifiers,
                    publisher,
                    last_published,
                )

            # 3. Broadcast video immediately to Web Streamer (Zero AI blocking delay!)
            if streamer is not None:
                upscale_w = config.get("display", {}).get("upscale_width", 640)
                upscale_h = config.get("display", {}).get("upscale_height", 480)
                annotated_frame = draw_annotations(
                    frame.copy(),
                    latest_annotated_poses,
                    config.get("seat_regions", []),
                    target_size=(upscale_w, upscale_h),
                )
                streamer.update_frame(annotated_frame)

            fps_counter += 1
            if debug:
                now = time.monotonic()
                if now - fps_start >= 2.0:
                    stream_fps = fps_counter / (now - fps_start)
                    LOGGER.debug(
                        "Capture & Stream throughput: %.1f FPS (active poses: %d)",
                        stream_fps,
                        len(latest_annotated_poses),
                    )
                    fps_counter = 0
                    fps_start = now
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        capture.close()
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
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO)
    run(
        load_config(args.config),
        debug=args.debug,
        stream=args.stream,
        stream_host=args.stream_host,
        stream_port=args.stream_port,
        source=args.source,
    )


if __name__ == "__main__":
    main()

