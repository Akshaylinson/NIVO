import numpy as np

from backend.app.core.config import settings
from ml.spectral import vector


class WakeDetector:
    def __init__(
        self, threshold=settings.wake_threshold, cooldown_seconds=2, model=None
    ):
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._last = -1e9
        self.model = model

    def predict(self, samples, timestamp=0):
        if self.model:
            v = vector(samples)
            centers = self.model["centers"]
            confidence = min(1.0, float(v @ centers["NIVO"]))
            if any(v @ c >= confidence for k, c in centers.items() if k != "NIVO"):
                confidence = 0.0
        else:
            p = (abs(np.fft.rfft(samples)) ** 2).sum(axis=0)
            f = np.fft.rfftfreq(len(samples[0]), 1 / settings.sampling_rate)
            confidence = float(p[(f >= 14) & (f <= 19)].sum() / (p[1:].sum() + 1e-9))
        wake = (
            confidence >= self.threshold
            and timestamp - self._last >= self.cooldown_seconds
        )
        if wake:
            self._last = timestamp
        return {"wake": wake, "confidence": confidence}
