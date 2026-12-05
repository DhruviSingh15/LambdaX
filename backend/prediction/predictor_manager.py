import time
import collections
from typing import Dict, Tuple

from backend.prediction.base_predictor import BasePredictor
from backend.prediction.capacity_estimator import CapacityEstimator


class PredictorManager:
    """
    Manages the predictive pipeline for live functions:
    - Maintains the real-time Ring Buffer of incoming request timestamps.
    - Interfaces with the selected statistical Predictor.
    - Translates predicted RPS to Capacity requirements.

    Key guarantee for telemetry integrity:
        get_forecast_and_capacity() returns (predicted_rps, desired_containers)
        from a SINGLE forecast computation. The same RPS value that drives the
        capacity decision is also recorded in telemetry — they are never computed
        from separate predictor calls.
    """

    def __init__(self, predictor: BasePredictor,
                 window_seconds: int = 60,
                 horizon_seconds: int = 10):
        self.predictor = predictor
        self.capacity_estimator = CapacityEstimator(expected_execution_time_sec=0.1)
        self.window_seconds = window_seconds
        self.horizon_seconds = horizon_seconds

        # function_id -> deque of request timestamps
        self.request_buffers: Dict[str, collections.deque] = {}

    def record_request(self, function_id: str):
        """Record the arrival of a new request."""
        now = time.time()
        if function_id not in self.request_buffers:
            self.request_buffers[function_id] = collections.deque()
        self.request_buffers[function_id].append(now)

    def _get_recent_rps_history(self, function_id: str) -> list:
        """
        Converts the raw timestamp ring buffer into a list of RPS values
        over the last `window_seconds`.
        """
        if function_id not in self.request_buffers:
            return []

        now = time.time()
        cutoff = now - self.window_seconds
        buffer = self.request_buffers[function_id]

        # Evict old timestamps
        while buffer and buffer[0] < cutoff:
            buffer.popleft()

        if not buffer:
            return [0.0] * self.window_seconds

        # Bucket timestamps into 1-second intervals
        rps_history = [0.0] * self.window_seconds
        for ts in buffer:
            offset = int(ts - cutoff)
            if 0 <= offset < self.window_seconds:
                rps_history[offset] += 1.0

        return rps_history

    def get_forecast_and_capacity(self, function_id: str) -> Tuple[float, int]:
        """
        Runs the full predictive pipeline in a SINGLE pass and returns both:
            predicted_rps     — the peak forecast RPS over the horizon (what drives capacity)
            desired_containers — the container count required for that RPS

        This is the ONLY method that should be called by AdaptivePolicy.
        Both values come from the same forecast_array, so telemetry is guaranteed
        to record the value that actually drove the decision — never a re-computation.
        """
        try:
            history = self._get_recent_rps_history(function_id)

            forecast_array = []
            for h in range(1, self.horizon_seconds + 1):
                forecast_array.append(self.predictor.predict(history, horizon=h))

            # Expose full horizon to the dashboard without triggering import locks
            import sys
            pm = sys.modules.get('backend.scheduler.policy_manager')
            if pm and hasattr(pm, 'policy_manager'):
                pm.policy_manager.set_last_forecast(function_id, history, forecast_array)

            # Peak RPS over horizon is what the capacity estimator uses
            predicted_rps = max(forecast_array) if forecast_array else 0.0
            predicted_rps = max(0.0, float(predicted_rps))

            desired_containers = self.capacity_estimator.estimate_capacity(predicted_rps)
            return predicted_rps, desired_containers

        except Exception as e:
            print(f"[PredictorManager] Error in get_forecast_and_capacity for {function_id}: {e}")
            return 0.0, 0

    def get_desired_capacity(self, function_id: str) -> int:
        """
        Backwards-compatible wrapper. Prefer get_forecast_and_capacity() for new code
        so that telemetry records the linked RPS value.
        """
        _, desired = self.get_forecast_and_capacity(function_id)
        return desired
