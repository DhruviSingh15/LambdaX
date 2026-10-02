"""
PerturbedPredictor — Controlled forecast error injection for robustness experiments.

Wraps any BasePredictor and applies a controlled perturbation to its output.
This allows testing the Adaptive controller's robustness without modifying
the underlying forecasting code.

Perturbation modes:
    accurate        — No perturbation (pass-through, baseline)
    under           — Multiply forecast by (1 - factor). Simulates under-prediction.
    over            — Multiply forecast by (1 + factor). Simulates over-prediction.
    noisy           — Add Gaussian noise: N(0, factor * mean_forecast).
    sudden_change   — Returns near-zero for the first `warmup_steps` calls,
                      then normal forecast. Simulates a demand spike that the
                      historical window has not yet captured.

Usage in policy_manager.py:
    from backend.prediction.perturbed_predictor import PerturbedPredictor
    PerturbedPredictor(HybridPredictor(), mode='under', factor=0.5)
"""

import random
import math
from backend.prediction.base_predictor import BasePredictor


class PerturbedPredictor(BasePredictor):
    """
    A transparent wrapper around any BasePredictor that injects controlled
    forecast errors for robustness experiments.
    """

    VALID_MODES = ("accurate", "under", "over", "noisy", "sudden_change")

    def __init__(self, base_predictor: BasePredictor,
                 mode: str = "accurate",
                 factor: float = 0.3,
                 warmup_steps: int = 10,
                 random_seed: int = 42):
        """
        Args:
            base_predictor  — The underlying predictor to wrap.
            mode            — Perturbation mode (see module docstring).
            factor          — Perturbation magnitude [0, 1].
                              For under/over: fraction of shift.
                              For noisy: fraction of value used as stddev.
            warmup_steps    — Only used by 'sudden_change': number of predict()
                              calls to return near-zero before handing off.
            random_seed     — Fixed seed for reproducible noise injection.
        """
        super().__init__(f"perturbed_{mode}")
        if mode not in self.VALID_MODES:
            raise ValueError(f"Unknown mode '{mode}'. Valid: {self.VALID_MODES}")
        self.base = base_predictor
        self.mode = mode
        self.factor = factor
        self.warmup_steps = warmup_steps
        self._call_count = 0
        self._rng = random.Random(random_seed)

    def fit(self, data):
        self.base.fit(data)

    def update(self, obs):
        self.base.update(obs)

    def predict(self, history, horizon=1):
        """
        Returns a perturbed version of base_predictor.predict(history, horizon).
        """
        self._call_count += 1
        raw = self.base.predict(history, horizon)
        raw = max(0.0, float(raw))

        if self.mode == "accurate":
            return raw

        elif self.mode == "under":
            # Under-prediction: forecast is systematically lower than actual.
            # Example: factor=0.4 → forecast = 60% of true value.
            return raw * max(0.0, 1.0 - self.factor)

        elif self.mode == "over":
            # Over-prediction: forecast is systematically higher than actual.
            # Example: factor=0.4 → forecast = 140% of true value.
            return raw * (1.0 + self.factor)

        elif self.mode == "noisy":
            # Noisy: add zero-mean Gaussian noise with stddev = factor * raw.
            if raw == 0:
                return 0.0
            noise = self._rng.gauss(0, self.factor * raw)
            return max(0.0, raw + noise)

        elif self.mode == "sudden_change":
            # Sudden change: suppress prediction during warmup, then release.
            # This simulates a demand spike that the history window hasn't captured.
            if self._call_count <= self.warmup_steps:
                # Return near-zero to simulate the predictor being "unaware"
                return raw * 0.1
            else:
                return raw

        return raw
