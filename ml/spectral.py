"""Normalized spectral features and cosine nearest-centroid inference."""

import numpy as np

from backend.app.core.config import settings
from backend.app.core.schemas import Intent
from backend.app.signal_processing.pipeline import SignalProcessor


def vector(samples):
    x = SignalProcessor().process(samples)
    power = (abs(np.fft.rfft(x)) ** 2).mean(axis=0)[1:46]
    return power / max(float(np.linalg.norm(power)), 1e-12)


def fit(x, y):
    centers = {}
    for label in sorted(set(y)):
        mean = x[y == label].mean(axis=0)
        centers[str(label)] = (mean / max(float(np.linalg.norm(mean)), 1e-12)).tolist()
    return centers


def nearest(v, centers):
    return max(
        ((k, min(1.0, float(v @ c))) for k, c in centers.items()),
        key=lambda pair: pair[1],
    )


def train(samples, labels):
    x = np.array([vector(s) for s in samples])
    y = np.array(labels)
    # Leave one trial out only where a matching training example remains.
    scores = []
    for i, label in enumerate(y):
        if (y == label).sum() > 1:
            keep = np.arange(len(y)) != i
            scores.append(nearest(x[i], fit(x[keep], y[keep]))[0] == label)
    return {
        "centers": fit(x, y),
        "evaluated": len(scores),
        "accuracy": float(np.mean(scores)) if scores else None,
    }


def predict(samples, model, baseline):
    if model:
        label, score = nearest(vector(samples), model["centers"])
        if score >= settings.intent_threshold:
            return (
                (Intent(label), score)
                if label in Intent._value2member_map_
                else (None, 0.0)
            )
    return baseline.predict(SignalProcessor().process(samples), 250)
