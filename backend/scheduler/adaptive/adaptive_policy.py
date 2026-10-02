from typing import Dict, Any
from backend.scheduler.base_policy import SchedulingPolicy
from backend.prediction.predictor_manager import PredictorManager
from backend.prediction.exponential_smoothing import ExponentialSmoothingPredictor
from backend.scheduler.adaptive.decision_engine import DecisionEngine
from backend.scheduler.adaptive.action import DecisionAction
from backend.database import db


class AdaptivePolicy(SchedulingPolicy):
    """
    Adaptive Decision Engine policy.

    Design note — Priority:
        The Adaptive framework supports priority-aware decisions via PriorityEngine,
        but priority was disabled (enable_priority=false) in the default Phase 8/9
        configuration for controlled comparison against baselines.
        Priority-aware scheduling can be enabled in config.json for ablation studies.
    """

    def __init__(self, predictor=None, config_override: dict = None):
        """
        config_override: if provided, merges with the JSON config so that
        experiment scripts can set operating-point parameters without writing
        temporary files.
        """
        if predictor is None:
            predictor = ExponentialSmoothingPredictor(alpha=0.5)

        self.predictor_manager = PredictorManager(predictor=predictor)
        self.decision_engine = DecisionEngine()
        self._last_predicted_demand = {}   # func_id -> int (containers)
        self._last_predicted_rps = {}      # func_id -> float (raw RPS)
        self._config_override = config_override or {}

    # ------------------------------------------------------------------
    # Config override support (used by Cost-SLA and Ablation experiments)
    # ------------------------------------------------------------------
    def _apply_config_override(self):
        """Temporarily merge config_override into config.json for this call."""
        if not self._config_override:
            return
        import os, json
        config_path = os.path.join(
            os.path.dirname(__file__), 'adaptive', 'config.json'
        )
        # Find actual path relative to this file
        config_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), 'config.json'
        )
        try:
            with open(config_path, 'r') as f:
                cfg = json.load(f)
            cfg.update(self._config_override)
            with open(config_path, 'w') as f:
                json.dump(cfg, f, indent=4)
        except Exception:
            pass

    def _get_predicted_demand_and_rps(self, func_id: str):
        """
        Returns (desired_containers: int, predicted_rps: float).

        PredictorManager.get_desired_capacity() returns containers.
        The raw predicted RPS is extracted separately from the request buffer
        via the predictor's predict() call so both metrics are captured.
        """
        history = self.predictor_manager._get_recent_rps_history(func_id)

        # Get raw RPS prediction for the next horizon step
        try:
            predicted_rps = float(self.predictor_manager.predictor.predict(history, horizon=1))
        except Exception:
            predicted_rps = 0.0

        # Get capacity (containers) from the full pipeline
        desired_containers = float(self.predictor_manager.get_desired_capacity(func_id))

        return desired_containers, max(0.0, predicted_rps)

    def _log_decision(self, func_id: str, decision) -> None:
        """Write all telemetry fields to scheduler_decisions."""
        try:
            query = """
                INSERT INTO scheduler_decisions
                (function_id, timestamp, action, target_containers, reason, confidence,
                 predicted_demand, predicted_rps,
                 queue_length, queue_pressure, expected_wait_ms,
                 sla_margin_ms, sla_status,
                 active_containers, warm_containers, available_capacity,
                 estimated_cost, containers_added, containers_removed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            params = (
                func_id,
                decision.timestamp,
                decision.action.value,
                decision.target_containers,
                decision.reason,
                decision.confidence,
                decision.predicted_demand,
                decision.predicted_rps,
                decision.queue_length,
                decision.queue_pressure,
                decision.expected_wait_ms,
                decision.sla_margin,
                decision.sla_status,
                decision.active_containers,
                decision.warm_containers,
                decision.available_capacity,
                decision.estimated_cost,
                decision.containers_added,
                decision.containers_removed,
            )
            db.execute_write(query, params)
        except Exception:
            pass  # Never let telemetry errors surface to the request path

    # ------------------------------------------------------------------
    # SchedulingPolicy interface
    # ------------------------------------------------------------------

    def on_request_arrival(self, func: Dict[str, Any], queue_length: int, pool_manager) -> Any:
        self.predictor_manager.record_request(func['id'])

        current_containers = pool_manager.get_container_count(func['id'])
        idle_containers    = pool_manager.get_idle_container_count(func['id'])
        max_containers     = func.get('max_containers', 5)

        predicted_demand, predicted_rps = self._get_predicted_demand_and_rps(func['id'])

        try:
            decision = self.decision_engine.evaluate_arrival(
                func=func,
                current_queue_length=queue_length,
                current_containers=current_containers,
                idle_containers=idle_containers,
                predicted_demand=predicted_demand,
                predicted_rps=predicted_rps,
                max_containers=max_containers,
            )

            self._log_decision(func['id'], decision)
            return decision.action
        except Exception as e:
            print(f"Adaptive decision engine failed: {e}. Falling back to EMA.")
            desired_containers = self.predictor_manager.get_desired_capacity(func['id'])
            if current_containers < desired_containers:
                return DecisionAction.SCALE_UP
            return True  # Fallback: reactive handling

    def on_background_monitor(self, func: Dict[str, Any], pool_manager):
        predicted_demand, predicted_rps = self._get_predicted_demand_and_rps(func['id'])
        self._last_predicted_demand[func['id']] = predicted_demand
        self._last_predicted_rps[func['id']]    = predicted_rps

        current_containers = pool_manager.get_container_count(func['id'])
        valid_containers   = pool_manager.get_valid_container_count(func['id'])
        idle_containers    = pool_manager.get_idle_container_count(func['id'])

        try:
            decision = self.decision_engine.evaluate_background(
                func=func,
                current_containers=current_containers,
                valid_containers=valid_containers,
                idle_containers=idle_containers,
                predicted_demand=predicted_demand,
                predicted_rps=predicted_rps,
            )

            self._log_decision(func['id'], decision)

            if decision.action == DecisionAction.PREWARM:
                shortage = decision.target_containers - valid_containers
                if shortage > 0:
                    for _ in range(shortage):
                        pool_manager.provision_async(func['id'])

            elif decision.action == DecisionAction.RECLAIM:
                # Reclaim is handled passively: can_reap() will confirm each idle container.
                # The decision is logged so the reaper knows how many to allow.
                pass

        except Exception as e:
            print(f"Adaptive background monitor failed: {e}. Falling back to EMA.")
            desired_containers = self.predictor_manager.get_desired_capacity(func['id'])
            if desired_containers > valid_containers:
                shortage = desired_containers - valid_containers
                for _ in range(min(shortage, func.get('max_containers', 5))):
                    pool_manager.provision_async(func['id'])

    def can_reap(self, func: Dict[str, Any], container_record: Dict[str, Any],
                 current_pool_size: int, pool_manager=None) -> bool:
        predicted_demand  = self._last_predicted_demand.get(func['id'], 0.0)
        predicted_rps     = self._last_predicted_rps.get(func['id'], 0.0)
        valid_containers  = current_pool_size

        try:
            decision = self.decision_engine.evaluate_background(
                func=func,
                current_containers=pool_manager.get_container_count(func['id']) if pool_manager else valid_containers,
                valid_containers=valid_containers,
                idle_containers=pool_manager.get_idle_container_count(func['id']) if pool_manager else 1,
                predicted_demand=predicted_demand,
                predicted_rps=predicted_rps,
            )

            if decision.action == DecisionAction.RECLAIM and valid_containers > decision.target_containers:
                return True
            return False
        except Exception as e:
            print(f"Adaptive can_reap failed: {e}. Falling back to EMA.")
            desired_containers = self.predictor_manager.get_desired_capacity(func['id'])
            return valid_containers > desired_containers
