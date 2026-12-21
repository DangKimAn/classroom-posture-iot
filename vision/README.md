# Vision module

Vision uses persistent, process-local YOLO track IDs (`with_reid: False`) when available. Posture events include a temporary session-scoped pseudonymous `occupant_id` (not a student identity, with no face recognition or biometric Re-ID). After the initial seat state, label-only changes must remain stable for `publisher.posture_change_confirmation_seconds` (1.5 seconds by default), while occupant changes (including tracking loss to `null` or simultaneous occupant+label changes) must remain stable for `publisher.occupant_change_confirmation_seconds` (2.0 seconds by default) before logging. Null-ID repeats of the same state are rate-limited to one per 35 seconds. A separate heartbeat is published every 2 seconds with seats observed in the previous 10 seconds; it does not create posture history.

The tracker dependency is pinned to `lapx==0.9.3`, which supplies the `lap` module requested by [Ultralytics 8.3.0](https://raw.githubusercontent.com/ultralytics/ultralytics/v8.3.0/ultralytics/trackers/utils/matching.py). PyPI publishes Windows wheels for CPython 3.11, 3.12, and 3.14 in this release ([lapx 0.9.3 files](https://pypi.org/project/lapx/0.9.3/)); the repository does not define a Python runtime matrix, so installation must still be verified on the chosen deployment version. Vision falls back only when the missing module is `lap`/`lapx`; other tracking/model failures propagate instead of being hidden.

`vision/` reads an MJPEG/HTTP camera stream or a local approved test video,
estimates anonymous body pose with YOLOv8 Pose, derives a 2D trunk angle, and
publishes posture events to MQTT. It never persists or publishes frames.

## Install and run

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r vision/requirements.txt
# Either configure .env (loaded automatically for Vision/MQTT keys on startup)
# or export variables explicitly in the current shell:
$env:CAM_STREAM_URL = "http://camera-host/stream"
$env:MQTT_HOST = "localhost"
$env:MQTT_USERNAME = "posture_app"
$env:MQTT_PASSWORD = "<your-broker-password>"
python -m vision.main --config vision/config.yaml --debug
pytest -q
```

For a local approved test source, set `VIDEO_FILE` instead of
`CAM_STREAM_URL`. Do not add the video to Git.

Use `--stream` to view the annotated MJPEG feed at `/video`. Overlays are drawn on
the same frame that was used for inference. If inference is slower than capture,
the annotated feed may run at a lower frame rate than the camera.

Khi chạy với `--stream-host 127.0.0.1`, mở `/video?view=raw` để xem ảnh
camera trước khi vẽ keypoint. Hai chế độ xem dùng chung kết nối camera và
chỉ giữ khung hình trong bộ nhớ. Dashboard có nút chọn từng chế độ.

Để thử classifier ba nhãn đã huấn luyện, chạy `python -m vision.main` từ
thư mục gốc repo và thêm
`--classifier-checkpoint vision_lab/data/models/posture_classifier_3class.pt`
vào lệnh chạy Vision. Góc trên video vẫn là góc hình học. Vision giữ nhãn
`unknown` ở khung hình thiếu dữ liệu để tính góc. Bỏ cờ này để quay lại
phân loại theo luật hình học.

Để gán nhãn từng khung hình như Posture Lab, chạy Vision với
`--no-smoothing` và bỏ `--classifier-checkpoint`.

Required environment variables are `CAM_STREAM_URL` (or `VIDEO_FILE`),
`MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD`, and `MQTT_TOPIC`.
Vision also subscribes to `MQTT_CONTROL_TOPIC` (default
`classroom/posture/control`) using the same broker credentials. Dashboard start
and stop commands control Vision's configured source, inference, and MQTT
publishing. Stop closes the stream source but does not power down ESP32-CAM;
commands sent while Vision is offline are not replayed.
Credentials are read only from the environment and are never logged.

## Configuration

All thresholds, keypoint confidence, smoothing, publishing cadence, and seat
regions are in `config.yaml`. Each seat region uses anonymous `seat_id` and
pixel bounds: `seat_id`, `left`, `top`, `right`, `bottom`. A pose outside every
configured region is not published.

The trunk angle is the angle in degrees between the image vertical and the
segment from the shoulder midpoint to the hip midpoint. `left/right_shoulder`
are COCO points 5/6 and `left/right_hip` are points 11/12. Missing or
low-confidence points produce `unknown`. Vision uses temporary session-scoped
motion/box track IDs (`with_reid: False`) for continuity only; it performs no
face recognition, biometric Re-ID, or student identity mapping.

Before geometry, the pipeline applies a hip quality gate. A hip below
`posture_geometry.hip_min_confidence` is removed. In profile-like views, detected
either by the scale-invariant shoulder-to-torso ratio
(`posture_geometry.side_shoulder_torso_ratio_max`, default `0.42`, falling back
to `< 25 px` when hips are unavailable) or from the nose offset
(`near_profile_nose_offset` when set, otherwise `profile_nose_offset`), the far
shoulder/hip is removed so the ipsilateral shoulder-hip line is used instead of
a misleading hip midpoint. For profile views, forward head displacement relative
to the hip is also used as a complementary slouch signal, and horizontal
shoulder-hip offset is not treated as lateral lean (`is_lateral_lean` returns
`False`). These gates are defensive heuristics and still require labeled
evaluation.

For a 90-degree side camera, Vision exposes four explainable signals on the
debug overlay as `T/N/F/A`: trunk angle from the visible shoulder-hip pair,
head-to-shoulder angle, forward head displacement normalized by torso height,
and arm/wrist support evidence. Missing or low-confidence points disable only
the affected signal; the composite angle uses the valid signals and the
existing temporal smoothing. The arm signal is supporting evidence and is not
used alone to identify a posture. `leaning_min` and `slouching_min` must be
distinct so the two labels remain reachable.

Thresholds are experimental 2D-image parameters, not a health assessment:
`<=15` is `upright`, `20.. <25` is `leaning`, `>=25` is `slouching`, and the
intermediate uncertainty band is `unknown`. Majority voting runs over the
configured latest frames. The debug MJPEG overlay keeps the instantaneous
per-frame angle, while published MQTT `angles.trunk` reports the median of valid
finite angles in the same `smoothing_window` (or `null` when invalid/`None`
samples form a strict majority of the samples currently in the window).

## Contract and assumptions

Events use the existing `classroom/posture/events` contract and contain only
`event_id`, UTC `ts`, `seat_id`, `label`, `angles.trunk`, `confidence`,
`model`, and optional `occupant_id` (nullable). Publisher defaults are QoS 1
and `retain=false`.

The repository decisions D-01, D-02, D-03, D-09, and D-10 are still OPEN. D-04 defines the separate 10-second heartbeat freshness check; D-12 defines authenticated dashboard control of this process.
This module uses their documented defaults: MVP labels, configured seat regions
using hip/shoulder midpoint, and QoS 1 without retain. It does not settle or
modify those shared decisions. Hip-less fallback geometry is intentionally not
published until the group confirms D-02.

## Validation and limitations

Run `pytest -q` for geometry, boundaries, smoothing, seat mapping, and event
schema tests. Camera, YOLO model download, broker reconnection, FPS, latency,
and accuracy have **not been measured** in this workspace because no approved
camera/video/model/broker was supplied. When data is approved, record lighting,
camera angle, distance, resolution, FPS, sample count, CPU/GPU, confusion
matrix, precision/recall/F1, inference FPS, and end-to-end latency.

## Integration checklist

- TV1 provides an approved reachable `CAM_STREAM_URL`; Vision changes only its
  environment value, never firmware code.
- Configure one anonymous pixel region for every available seat before
  publishing; poses outside those regions are safely ignored.
- TV3 starts the broker and validates a sample Vision event against the shared
  schema. Vision does not import backend code.
- Test camera and broker reconnection on the actual isolated classroom network
  before declaring the module ready for demonstration.
