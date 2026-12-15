"""Opt-in inference using a local Posture Lab checkpoint."""

from pathlib import Path

import torch

from vision_lab.train_classifier import KEYPOINT_NAMES, THREE_CLASS_LABELS, PostureMLP, keypoint_features

from .pose_estimator import Pose


class LearnedPostureClassifier:
    def __init__(self, path: Path) -> None:
        checkpoint = torch.load(path, map_location="cpu", weights_only=True)
        self.labels = tuple(checkpoint["labels"])
        input_size = 4 * len(KEYPOINT_NAMES)
        if (
            self.labels != THREE_CLASS_LABELS
            or tuple(checkpoint["keypoint_names"]) != KEYPOINT_NAMES
            or checkpoint["input_size"] != input_size
        ):
            raise ValueError("Incompatible three-class posture checkpoint")
        self.model = PostureMLP(input_size, len(self.labels))
        self.model.load_state_dict(checkpoint["state_dict"])
        self.model.eval()

    @torch.inference_mode()
    def __call__(self, pose: Pose) -> str:
        features = keypoint_features(pose.keypoints, pose.keypoint_confidences or {})
        prediction = self.model(torch.tensor([features], dtype=torch.float32))
        return self.labels[int(prediction.argmax(dim=1).item())]
