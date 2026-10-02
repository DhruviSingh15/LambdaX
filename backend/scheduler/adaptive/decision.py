from dataclasses import dataclass, field
from backend.scheduler.adaptive.action import DecisionAction

@dataclass
class Decision:
    # --- Core decision ---
    action: DecisionAction
    target_containers: int
    reason: str
    confidence: float
    timestamp: float

    # --- Forecast signal ---
    predicted_demand: float          # Desired containers from capacity estimator
    predicted_rps: float = 0.0       # Raw predicted RPS (before container conversion)

    # --- Queue signal ---
    queue_length: int = 0            # Actual integer queue depth at decision time
    queue_pressure: float = 0.0      # Normalised queue pressure [0, 1]
    expected_wait_ms: float = 0.0    # Expected wait for arriving request

    # --- SLA signal ---
    sla_margin: float = 0.0          # sla_ms - expected_wait_ms
    sla_status: str = ""             # LARGE_POSITIVE / SMALL_POSITIVE / CRITICAL / VIOLATED

    # --- Capacity signal ---
    active_containers: int = 0       # Total containers NOT removed
    warm_containers: int = 0         # Idle containers available right now
    available_capacity: int = 0      # max_containers - active_containers

    # --- Resource signal ---
    estimated_cost: float = 0.0      # Cost model estimate

    # --- Change accounting ---
    containers_added: int = 0        # Containers provisioned by this decision
    containers_removed: int = 0      # Containers reclaimed by this decision
