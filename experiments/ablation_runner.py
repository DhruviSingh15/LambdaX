#!/usr/bin/env python3
"""
Ablation Experiment Engine for LambdaX Adaptive Decision Engine.

Usage (called by run_ablation_experiments.ps1):
    python ablation_runner.py <ablation_name> <workload_config> <seed> <output_csv>

Each ablation configuration disables exactly one signal from the Adaptive Decision Engine.
The config.json is temporarily overridden and restored after each run.

Ablation matrix:
    full_adaptive          — All signals active (baseline)
    no_forecast            — Disables predictive demand forecast
    no_queue               — Disables micro-queue (always provision when capacity available)
    no_sla                 — Disables SLA margin evaluation
    no_cost                — Disables cost-model tradeoff (always provision)
    no_priority            — Disables priority-weighted signals
    no_capacity_prewarm    — Disables background capacity prewarming

NOTE: The 'no_priority' configuration matches the PRODUCTION default (enable_priority=false).
      Phase 8/9 experiments ran with priority disabled. This ablation makes that explicit.
"""

import sys
import os
import json
import shutil
import subprocess
import time

CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "backend", "scheduler", "adaptive", "config.json"
)

ABLATION_OVERRIDES = {
    "full_adaptive": {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": True,
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_forecast": {
        "enable_forecast": False,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": False,   # match production baseline
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_queue": {
        "enable_forecast": True,
        "enable_micro_queue": False,   # Never micro-queue: always provision
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": False,
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_sla": {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": False,           # SLA margin treated as always infinite
        "enable_cost_model": True,
        "enable_priority": False,
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_cost": {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": False,    # Always prewarm if capacity available
        "enable_priority": False,
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_priority": {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": False,      # Matches production Phase 8/9 default
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    },
    "no_capacity_prewarm": {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": False,
        "enable_capacity_prewarm": False,  # Background monitor won't prewarm
        "enable_predictive_reclaim": True,
    },
}


def load_config():
    with open(CONFIG_PATH, "r") as f:
        return json.load(f)


def save_config(cfg):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=4)


def apply_ablation(ablation_name: str):
    """Merge ablation overrides into the live config.json."""
    if ablation_name not in ABLATION_OVERRIDES:
        raise ValueError(f"Unknown ablation: {ablation_name}. "
                         f"Valid: {list(ABLATION_OVERRIDES.keys())}")
    cfg = load_config()
    cfg.update(ABLATION_OVERRIDES[ablation_name])
    save_config(cfg)
    print(f"[ablation_runner] Applied config for '{ablation_name}': "
          f"{ABLATION_OVERRIDES[ablation_name]}")


def restore_defaults():
    """Restore production defaults (matching Phase 8/9 baseline)."""
    defaults = {
        "enable_forecast": True,
        "enable_micro_queue": True,
        "enable_sla": True,
        "enable_cost_model": True,
        "enable_priority": False,           # Phase 8/9 production default
        "enable_capacity_prewarm": True,
        "enable_predictive_reclaim": True,
    }
    cfg = load_config()
    cfg.update(defaults)
    save_config(cfg)
    print("[ablation_runner] Config restored to production defaults.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    ablation_name = sys.argv[1]

    if ablation_name == "--list":
        for name, overrides in ABLATION_OVERRIDES.items():
            print(f"  {name:30s} {overrides}")
        sys.exit(0)

    if ablation_name == "--restore":
        restore_defaults()
        sys.exit(0)

    apply_ablation(ablation_name)
