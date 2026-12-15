# Local posture evaluation lab

This tool is for private model testing only. It binds to loopback, processes one
image in memory, and does not publish MQTT events or write to PostgreSQL.

## Run

From the repository root:

```bash
.venv/bin/python -m vision_lab.local_web
```

Open `http://127.0.0.1:8765`, then paste an image with `Ctrl+V`, drag an image
into the drop area, or choose a file. The result contains the annotated image,
label, angle, confidence, and a download button.

Posture Lab hiển thị cảnh báo ngả sau riêng với nhãn tư thế. Cảnh báo dùng
góc vai–hông có hướng từ ảnh nhìn ngang, với ngưỡng thử nghiệm 15°. Ảnh
chính diện hoặc thiếu keypoint đáng tin sẽ hiện chưa đánh giá được.

The evaluator applies the same hip quality gate as the live Vision pipeline. In
profile-like views it removes a low-confidence or geometrically implausible far
hip before calculating the trunk angle. This improves robustness but is not a
substitute for calibration on labeled data.

After inference, choose the ground-truth label for each detected person and add
optional comments for each visible keypoint. Click the save button to store the
original image, annotated image, prediction, confirmed labels, coordinates,
confidence values, and comments in local `vision_lab/data/labels.sqlite3`.
Only confirmed labels are intended for later training; model predictions remain
stored separately for error analysis.

Export confirmed people for a later classifier-training step:

```bash
.venv/bin/python -m vision_lab.export_dataset
```

The JSONL export is also ignored under `vision_lab/data/`. It is an intermediate
dataset, not a YOLO pose-training dataset; fine-tuning YOLO still requires
manually annotated 17-point keypoint targets.

Train the local experimental classifier on all confirmed labels:

```bash
.venv/bin/python -m vision_lab.train_classifier
```

The model is saved under the ignored `vision_lab/data/models/` directory. The
reported training accuracy is only a fit-to-collected-data check; it is not a
validation or generalization score.

Để so sánh classifier ba nhãn với luật hình học ngay trên trang, thêm
`--classifier-checkpoint đường-dẫn-checkpoint.pt` vào lệnh chạy Posture Lab.

The default model is `yolov8n-pose.pt`. Override it or the Vision configuration
when needed:

```bash
.venv/bin/python -m vision_lab.local_web \
  --model /path/to/model.pt \
  --config vision/config.yaml
```

Images and generated outputs belong under the ignored `vision_lab/data/`,
`vision_lab/uploads/`, or `vision_lab/runs/` directories. Do not put classroom
photos or credentials into Git.
