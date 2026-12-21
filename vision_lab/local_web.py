"""Local browser tool for evaluating one image with the existing Vision pipeline."""

from __future__ import annotations

import argparse
import base64
import json
import logging
import re
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    import cv2
    import numpy as np
except ImportError as error:  # pragma: no cover - exercised when dependencies are absent
    raise RuntimeError("opencv-python and numpy are required for local image evaluation") from error

from vision.angle import is_lateral_lean, trunk_angle_from_keypoints
from vision.annotator import draw_annotations
from vision.classifier import PostureClassifier
from vision.main import load_config
from vision.pose_estimator import Pose, PoseEstimator, prepare_keypoints_for_geometry
from vision.seat_assignment import assign_seats_dynamically
from vision_lab.recline import RECLINE_MIN_DEGREES, backward_torso_angle
from vision_lab.storage import init_db, save_sample

LOGGER = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_CONFIG = PROJECT_ROOT / "vision" / "config.yaml"
DEFAULT_MODEL = PROJECT_ROOT / "yolov8n-pose.pt"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
DATA_ROOT = Path(__file__).resolve().parent / "data"
DB_PATH = DATA_ROOT / "labels.sqlite3"


def evaluate_frame(
    frame: Any,
    estimator: PoseEstimator,
    config: dict[str, Any],
    learned_classifier: Callable[[Pose], str] | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    """Run one image through pose, geometry, classification, and annotation."""
    raw_poses = estimator.infer(frame)
    geometry = config.get("posture_geometry", {})
    poses = [
        prepare_keypoints_for_geometry(
            pose,
            hip_min_confidence=float(geometry.get("hip_min_confidence", 0.60)),
            profile_nose_offset=float(geometry.get("profile_nose_offset", 0.55)),
        )
        for pose in raw_poses
    ]
    backward_angles = {
        id(prepared): backward_torso_angle(raw)
        for prepared, raw in zip(poses, raw_poses)
    }
    seat_cfg = config.get("seat_assignment", {})
    assigned = assign_seats_dynamically(
        poses,
        mode=seat_cfg.get("mode", "auto"),
        regions=config.get("seat_regions", []),
    )
    classifier_cfg = config["classifier"]
    results: list[dict[str, Any]] = []
    for pose, seat_id in assigned:
        angle = trunk_angle_from_keypoints(
            pose.keypoints,
            nominal_trunk_ratio=float(geometry.get("nominal_trunk_ratio", 1.40)),
            nominal_head_ratio=float(geometry.get("nominal_head_ratio", 0.44)),
            arm_trunk_ratio_min=float(geometry.get("arm_trunk_ratio_min", 1.25)),
            enable_arm_slouch_detection=bool(geometry.get("enable_arm_slouch_detection", True)),
            ignore_head_pitch_slouch=bool(geometry.get("ignore_head_pitch_slouch", True)),
            profile_head_forward_ratio=float(geometry.get("profile_head_forward_ratio", 0.18)),
        )
        label = PostureClassifier(
            classifier_cfg["upright_max"],
            classifier_cfg["slouching_min"],
            classifier_cfg["leaning_min"],
            1,
        ).classify_raw(angle, is_lateral=is_lateral_lean(pose.keypoints))
        backward_angle = backward_angles[id(pose)]
        learned_label = None
        if learned_classifier is not None:
            learned_label = learned_classifier(pose) if angle is not None else "unknown"
        results.append({
            "seat_id": seat_id,
            "label": label,
            "angle": round(float(angle), 2) if angle is not None else None,
            "confidence": round(float(pose.confidence), 4),
            "keypoints": pose.keypoints,
            "keypoint_confidences": pose.keypoint_confidences or {},
            "backward_angle": round(backward_angle, 2) if backward_angle is not None else None,
            "backward_recline": backward_angle is not None and backward_angle >= RECLINE_MIN_DEGREES,
            "learned_label": learned_label,
        })

    annotated = draw_annotations(frame, results, config.get("seat_regions", []))
    return annotated, results


def encode_result(frame: Any, results: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a JSON-safe result containing a displayable JPEG data URL."""
    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        raise ValueError("Could not encode annotated image")
    image_data = base64.b64encode(encoded.tobytes()).decode("ascii")
    return {
        "image": f"data:image/jpeg;base64,{image_data}",
        "detections": results,
        "count": len(results),
    }


def _multipart_image(body: bytes, content_type: str) -> bytes:
    """Extract the first multipart file without writing it to disk."""
    marker = "boundary="
    if marker not in content_type:
        raise ValueError("Expected multipart/form-data")
    boundary = content_type.split(marker, 1)[1].strip().strip('"')
    delimiter = ("--" + boundary).encode("utf-8")
    for part in body.split(delimiter)[1:]:
        header_end = part.find(b"\r\n\r\n")
        if header_end < 0:
            continue
        headers = part[:header_end].lower()
        payload = part[header_end + 4 :]
        if b"content-disposition:" in headers and b"filename=" in headers:
            return payload.rstrip(b"\r\n-")
    raise ValueError("No image file was provided")


def _data_url_bytes(value: str, allowed_mimes: tuple[str, ...]) -> bytes:
    mime_pattern = "|".join(re.escape(mime) for mime in allowed_mimes)
    match = re.fullmatch(rf"data:(?:{mime_pattern});base64,([A-Za-z0-9+/=\s]+)", value or "")
    if not match:
        raise ValueError("Expected an image data URL")
    try:
        return base64.b64decode(match.group(1), validate=True)
    except ValueError as error:
        raise ValueError("Invalid base64 image data") from error


class LocalEvaluationHandler(BaseHTTPRequestHandler):
    """Serve the local UI and one-shot image evaluation endpoint."""

    server_version = "PostureLab/1.0"

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send_json({"status": "ok", "model": self.server.model_name})
            return
        if self.path in ("/", "/index.html"):
            data = (STATIC_DIR / "index.html").read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/app.js":
            self._send_static("app.js", "text/javascript; charset=utf-8")
            return
        if self.path == "/style.css":
            self._send_static("style.css", "text/css; charset=utf-8")
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def _send_static(self, name: str, content_type: str) -> None:
        data = (STATIC_DIR / name).read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ("/api/evaluate", "/api/samples"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 25 * 1024 * 1024:
                raise ValueError("Image must be between 1 byte and 10 MB")
            if self.path == "/api/samples":
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                original = _data_url_bytes(payload.get("original_image"), ("image/jpeg", "image/png", "image/webp"))
                annotated = _data_url_bytes(payload.get("annotated_image"), ("image/jpeg",))
                persons = payload.get("persons")
                if not isinstance(persons, list) or not persons:
                    raise ValueError("At least one reviewed person is required")
                sample_id = save_sample(DB_PATH, original, annotated,
                                        str(payload.get("filename", "pasted-image.jpg")), persons, DATA_ROOT)
                self._send_json({"sample_id": sample_id, "status": "saved"})
                return
            body = self.rfile.read(length)
            image_bytes = _multipart_image(body, self.headers.get("Content-Type", ""))
            if len(image_bytes) > MAX_IMAGE_BYTES:
                raise ValueError("Image must be at most 10 MB")
            image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("The uploaded file is not a readable image")
            annotated, results = evaluate_frame(
                image, self.server.estimator, self.server.config, self.server.learned_classifier,
            )
            self._send_json(encode_result(annotated, results))
        except (ValueError, RuntimeError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except Exception:
            LOGGER.exception("Local image evaluation failed")
            self._send_json({"error": "Image evaluation failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def log_message(self, fmt: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), fmt % args)


class LocalEvaluationServer(ThreadingHTTPServer):
    """HTTP server carrying the already-loaded local evaluation dependencies."""

    daemon_threads = True

    def __init__(
        self, address: tuple[str, int], config: dict[str, Any], model_path: Path,
        learned_classifier: Callable[[Pose], str] | None = None,
    ):
        super().__init__(address, LocalEvaluationHandler)
        model_config = config["model"]
        self.config = config
        self.model_name = str(model_path)
        self.learned_classifier = learned_classifier
        self.estimator = PoseEstimator(
            model_name=self.model_name,
            keypoint_confidence=float(model_config["keypoint_confidence"]),
            imgsz=int(model_config.get("imgsz", 320)),
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local posture image evaluation page")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address; keep loopback for private testing")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--classifier-checkpoint", type=Path, help="Compare a local three-class classifier")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.model.is_file():
        raise SystemExit(f"Model file not found: {args.model}")
    config = load_config(args.config)
    learned_classifier = None
    if args.classifier_checkpoint is not None:
        from vision.learned_classifier import LearnedPostureClassifier

        learned_classifier = LearnedPostureClassifier(args.classifier_checkpoint)
        LOGGER.info("Loaded posture classifier: %s", args.classifier_checkpoint.name)
    init_db(DB_PATH)
    server = LocalEvaluationServer((args.host, args.port), config, args.model, learned_classifier)
    LOGGER.info("Local posture evaluation at http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Stopping local posture evaluation")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
