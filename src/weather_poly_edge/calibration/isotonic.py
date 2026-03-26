from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression


@dataclass(slots=True)
class BucketIsotonicCalibrator:
    model: IsotonicRegression | None = None

    def fit(self, probabilities: list[float], outcomes: list[int]) -> None:
        if len(probabilities) < 2:
            self.model = None
            return
        self.model = IsotonicRegression(out_of_bounds="clip")
        self.model.fit(np.asarray(probabilities), np.asarray(outcomes))

    def predict(self, probability: float) -> float:
        if self.model is None:
            return probability
        return float(self.model.predict([probability])[0])

