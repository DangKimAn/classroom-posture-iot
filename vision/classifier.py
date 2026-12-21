"""Configurable posture classification and temporal majority smoothing."""

from __future__ import annotations

from collections import Counter, deque
from math import isfinite
from statistics import median

VALID_LABELS = ("upright", "slouching", "leaning", "unknown")


def _is_valid_angle(angle: object) -> bool:
    """Return True for non-boolean, finite, non-negative numeric angles."""
    return (
        not isinstance(angle, bool)
        and isinstance(angle, (int, float))
        and isfinite(angle)
        and angle >= 0
    )


class PostureClassifier:
    """Convert a trunk angle in degrees to a stable MVP posture label."""

    def __init__(
        self,
        upright_max: float = 15.0,
        slouching_min: float = 25.0,
        leaning_min: float = 20.0,
        window_size: int = 5,
    ) -> None:
        if not (0 <= upright_max <= leaning_min and 0 <= upright_max <= slouching_min):
            raise ValueError("Thresholds must satisfy 0 <= upright <= min(leaning, slouching)")
        if window_size < 1:
            raise ValueError("window_size must be positive")
        self.upright_max = upright_max
        self.leaning_min = leaning_min
        self.slouching_min = slouching_min
        self._labels: deque[str] = deque(maxlen=window_size)
        self._angles: deque[float | None] = deque(maxlen=window_size)

    def classify_raw(self, angle: float | None, is_lateral: bool = False) -> str:
        """Classify one angle without temporal smoothing."""
        if not _is_valid_angle(angle):
            return "unknown"
        assert angle is not None
        if angle <= self.upright_max:
            return "upright"
        if is_lateral:
            return "leaning" if angle >= self.leaning_min else "unknown"
        return "slouching" if angle >= self.slouching_min else "unknown"

    def classify(self, angle: float | None, is_lateral: bool = False) -> tuple[str, str]:
        """Return ``(smoothed_label, raw_label)`` for one frame."""
        raw_label = self.classify_raw(angle, is_lateral=is_lateral)
        return self.smooth_label(raw_label), raw_label

    def smooth_label(self, raw_label: str) -> str:
        """Apply the same per-seat voting to a label from any classifier."""
        self._labels.append(raw_label)
        counts = Counter(self._labels)
        # max preserves the latest occurrence as a deterministic tie-breaker.
        return max(reversed(self._labels), key=lambda label: counts[label])

    def smooth_angle(self, angle: float | None) -> float | None:
        """Return the median of valid angles in the window, or None if invalid samples are a strict majority."""
        normalized = float(angle) if _is_valid_angle(angle) else None
        self._angles.append(normalized)
        valid = [value for value in self._angles if value is not None]
        invalid_count = len(self._angles) - len(valid)
        if not valid or invalid_count * 2 > len(self._angles):
            return None
        return float(median(valid))

