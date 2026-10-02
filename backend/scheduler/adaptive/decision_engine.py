import time
from backend.scheduler.adaptive.action import DecisionAction
from backend.scheduler.adaptive.decision import Decision
from backend.scheduler.adaptive.priority_engine import PriorityEngine
from backend.scheduler.adaptive.sla_engine import SLAEngine, SLAStatus
from backend.scheduler.adaptive.queue_manager import QueueManager
from backend.scheduler.adaptive.cost_model import CostModel

# Max RPS used for queue-pressure normalisation. 
# This is a design constant, not a magic number — 50 RPS is the maximum
# used consistently in the Phase 8/9 workload generator parameters.
_MAX_RPS_NORMALISE = 50.0


class DecisionEngine:
    def __init__(self):
        self.priority_engine = PriorityEngine()
        self.sla_engine = SLAEngine()
        self.queue_manager = QueueManager()
        self.cost_model = CostModel()

    def _load_config(self) -> dict:
        import os, json
        config_path = os.path.join(os.path.dirname(__file__), 'config.json')
        try:
            with open(config_path, 'r') as f:
                return json.load(f)
        except Exception:
            return {}

    def _normalise_queue_pressure(self, queue_length: int, predicted_rps: float) -> float:
        """
        Queue pressure: how many seconds of backlog exist relative to current throughput.
        Returns a value in [0, 1].
        A value of 1.0 means the queue contains more work than a 1-second burst of traffic.
        """
        if predicted_rps <= 0:
            return min(queue_length / 10.0, 1.0)
        pressure = queue_length / max(predicted_rps, 1.0)
        return min(pressure, 1.0)

    def evaluate_arrival(self, func: dict, current_queue_length: int,
                         current_containers: int, idle_containers: int,
                         predicted_demand: float,
                         predicted_rps: float = 0.0,
                         max_containers: int = None) -> Decision:
        """
        Evaluates an arriving request.
        Returns: MICRO_QUEUE, SCALE_UP, EMERGENCY_REACTIVE, or MAINTAIN_WARM.

        New parameters vs. original:
          predicted_rps   — raw forecast RPS (distinct from container-equivalent predicted_demand)
          max_containers  — passed in to avoid redundant DB lookup in adaptive_policy
        """
        now = time.time()
        max_c = max_containers if max_containers is not None else func.get("max_containers", 5)
        memory_mb = func.get("memory_mb", 128)
        sla_ms = func.get("sla_ms", 1000)

        config = self._load_config()
        enable_micro      = config.get("enable_micro_queue", True)
        enable_priority   = config.get("enable_priority", True)
        enable_cost       = config.get("enable_cost_model", True)
        enable_sla        = config.get("enable_sla", True)        # NEW: ablation toggle
        enable_forecast   = config.get("enable_forecast", True)   # NEW: ablation toggle

        # --- 1. Queue Analysis ---
        queue_info = self.queue_manager.analyze_queue(func['id'], current_queue_length)
        expected_wait = queue_info['expected_wait_ms']

        # --- 2. SLA Evaluation ---
        if enable_sla:
            sla_margin, sla_status = self.sla_engine.evaluate(sla_ms, expected_wait)
        else:
            # No-SLA mode: treat SLA margin as infinite, never VIOLATED
            sla_margin = sla_ms
            sla_status = SLAStatus.LARGE_POSITIVE

        # --- 3. Priority ---
        # Note: enable_priority=false means cold_penalty is fixed, not that the engine is bypassed.
        # Priority was DISABLED in Phase 8/9 (enable_priority=false is the default).
        if enable_priority:
            cold_penalty = self.priority_engine.calculate_cold_start_penalty(func['id'])
            priority = self.priority_engine.calculate_priority(func, current_queue_length, predicted_demand)
        else:
            cold_penalty = 1000.0   # Fixed penalty, matching original behaviour
            priority = 1.0

        # --- 4. Cost model tradeoff ---
        if enable_cost:
            tradeoff = self.cost_model.evaluate_tradeoff(memory_mb, expected_wait, sla_margin, cold_penalty, priority)
        else:
            tradeoff = "PREWARM"   # No-cost mode: always provision if capacity available

        # --- 5. Compute derived telemetry fields ---
        queue_pressure    = self._normalise_queue_pressure(current_queue_length, predicted_rps)
        available_cap     = max(0, max_c - current_containers)

        # Effective predicted demand is 0 if forecast is disabled (no-forecast ablation)
        eff_predicted_demand = predicted_demand if enable_forecast else 0.0
        eff_predicted_rps    = predicted_rps    if enable_forecast else 0.0

        def _make_decision(action, target, reason, confidence, containers_added=0, containers_removed=0):
            cost_est = self.cost_model.estimate_cost(10.0, memory_mb) if containers_added > 0 else 0.0
            return Decision(
                action=action,
                target_containers=target,
                reason=reason,
                confidence=confidence,
                timestamp=now,
                # Forecast signal
                predicted_demand=eff_predicted_demand,
                predicted_rps=eff_predicted_rps,
                # Queue signal
                queue_length=current_queue_length,
                queue_pressure=queue_pressure,
                expected_wait_ms=expected_wait,
                # SLA signal
                sla_margin=sla_margin,
                sla_status=sla_status.value,
                # Capacity signal
                active_containers=current_containers,
                warm_containers=idle_containers,
                available_capacity=available_cap,
                # Resource
                estimated_cost=cost_est,
                # Change accounting
                containers_added=containers_added,
                containers_removed=containers_removed,
            )

        # --- 6. Decision tree (logic identical to original) ---
        if current_containers == 0:
            return _make_decision(
                DecisionAction.SCALE_UP, 1,
                "No containers exist. Must provision.",
                1.0, containers_added=1
            )

        if idle_containers > 0:
            return _make_decision(
                DecisionAction.MAINTAIN_WARM, current_containers,
                "Idle container available.",
                1.0
            )

        if current_containers >= max_c:
            return _make_decision(
                DecisionAction.MICRO_QUEUE, current_containers,
                f"At max capacity ({max_c}). Must queue.",
                1.0
            )

        if sla_status == SLAStatus.VIOLATED:
            return _make_decision(
                DecisionAction.EMERGENCY_REACTIVE, current_containers + 1,
                f"SLA violated if queued (wait {expected_wait:.1f}ms). Must provision immediately.",
                0.9, containers_added=1
            )

        elif sla_status in (SLAStatus.LARGE_POSITIVE, SLAStatus.SMALL_POSITIVE):
            if tradeoff == "PREWARM" or not enable_micro:
                return _make_decision(
                    DecisionAction.SCALE_UP, current_containers + 1,
                    f"SLA safe but tradeoff prefers PREWARM (or MicroQueue disabled).",
                    0.8, containers_added=1
                )
            else:
                return _make_decision(
                    DecisionAction.MICRO_QUEUE, current_containers,
                    f"SLA safe (margin {sla_margin:.1f}ms). Cost model prefers waiting.",
                    0.8
                )

        # Default fallback
        return _make_decision(
            DecisionAction.SCALE_UP, current_containers + 1,
            "Fallback scale up.", 0.5, containers_added=1
        )

    def evaluate_background(self, func: dict, current_containers: int,
                             valid_containers: int, idle_containers: int,
                             predicted_demand: float,
                             predicted_rps: float = 0.0) -> Decision:
        """
        Evaluates background monitoring state.
        Returns: PREWARM, RECLAIM, or MAINTAIN_WARM.

        enable_predictive_reclaim is now properly wired:
          - If True (default): RECLAIM when predicted demand < current pool
          - If False: never reclaim proactively (let idle timeout handle it)

        enable_forecast ablation:
          - If False: predicted_demand forced to 0, background always MAINTAINs (no prewarming)

        enable_capacity_prewarm ablation:
          - If False: suppress PREWARM action from background monitor only
        """
        now = time.time()
        max_c = func.get("max_containers", 5)
        min_c = func.get("min_containers", 0)
        memory_mb = func.get("memory_mb", 128)

        config = self._load_config()
        enable_forecast         = config.get("enable_forecast", True)
        enable_predictive_reclaim = config.get("enable_predictive_reclaim", True)
        enable_capacity_prewarm = config.get("enable_capacity_prewarm", True)  # NEW toggle

        queue_pressure = self._normalise_queue_pressure(0, predicted_rps)
        available_cap  = max(0, max_c - current_containers)

        # No-forecast ablation: treat demand as 0 — background monitor only maintains.
        if not enable_forecast:
            return Decision(
                action=DecisionAction.MAINTAIN_WARM,
                target_containers=valid_containers,
                reason="Forecast disabled (ablation). No predictive action taken.",
                confidence=1.0,
                timestamp=now,
                predicted_demand=0.0,
                predicted_rps=0.0,
                queue_length=0,
                queue_pressure=0.0,
                expected_wait_ms=0.0,
                sla_margin=0.0,
                sla_status="",
                active_containers=current_containers,
                warm_containers=idle_containers,
                available_capacity=available_cap,
                estimated_cost=0.0,
            )

        # Convert predicted RPS to desired containers via service time
        service_time_sec = self.queue_manager.estimate_service_time(func['id']) / 1000.0
        desired_containers = int((predicted_rps * service_time_sec) + 0.999) if predicted_rps > 0 else int(predicted_demand)
        desired_containers = max(min_c, min(desired_containers, max_c))

        def _make_bg_decision(action, target, reason, confidence, added=0, removed=0):
            return Decision(
                action=action,
                target_containers=target,
                reason=reason,
                confidence=confidence,
                timestamp=now,
                predicted_demand=predicted_demand,
                predicted_rps=predicted_rps,
                queue_length=0,
                queue_pressure=queue_pressure,
                expected_wait_ms=0.0,
                sla_margin=0.0,
                sla_status="",
                active_containers=current_containers,
                warm_containers=idle_containers,
                available_capacity=available_cap,
                estimated_cost=0.0,
                containers_added=added,
                containers_removed=removed,
            )

        if valid_containers < desired_containers:
            shortage = desired_containers - valid_containers
            target = min(valid_containers + shortage, max_c)
            if enable_capacity_prewarm:
                return _make_bg_decision(
                    DecisionAction.PREWARM, target,
                    f"Predicted RPS ({predicted_rps:.1f}) requires {desired_containers} containers "
                    f"(currently {valid_containers})",
                    0.9, added=max(0, target - valid_containers)
                )
            else:
                return _make_bg_decision(
                    DecisionAction.MAINTAIN_WARM, valid_containers,
                    "Capacity prewarm disabled (ablation). Demand signal suppressed.",
                    0.9
                )

        elif (enable_predictive_reclaim and
              idle_containers > 0 and
              valid_containers > desired_containers and
              valid_containers > min_c):
            # Predictive reclaim: now properly wired.
            # Reclaim the minimum number of idle containers to reach desired level.
            reclaim_count = min(valid_containers - desired_containers, idle_containers)
            return _make_bg_decision(
                DecisionAction.RECLAIM, desired_containers,
                f"Predictive reclaim: demand ({predicted_rps:.1f} RPS) needs {desired_containers} containers. "
                f"Reclaiming {reclaim_count} idle.",
                0.8, removed=reclaim_count
            )

        return _make_bg_decision(
            DecisionAction.MAINTAIN_WARM, valid_containers,
            "Capacity matches predicted demand.",
            1.0
        )
