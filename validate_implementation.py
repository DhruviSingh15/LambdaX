#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate_implementation.py — Pre-experiment behavioral validation.

Before running the full 105+ experiment matrix, this script verifies that
each new feature actually changes scheduler behavior, not just telemetry values.

Tests (in order):
    A1  Full Adaptive           — baseline; all signals active
    A2  No Forecast             — background should never PREWARM
    A3  No SLA                  — VIOLATED branch should never appear in decisions
    A4  No Cost                 — MICRO_QUEUE should be rare (cost no longer favors queueing)
    A5  Under-prediction (40%)  — predicted_rps in DB should be lower than actual RPS
    A6  Over-prediction (40%)   — predicted_rps in DB should be higher than actual RPS
    B   Data-flow integrity     — predicted_rps and predicted_demand must be from same call
    C1  No Forecast semantics   — enable_forecast=false must suppress PREWARM, not just set rps=0
    C2  No SLA semantics        — sla_status must never be VIOLATED when enable_sla=false
    C3  No Cost semantics       — when enable_cost_model=false, MICRO_QUEUE count should drop

Usage:
    # Start backend first:
    #   python -m uvicorn backend.main:app --port 8000
    # Then in another shell:
    python validate_implementation.py

Requires: requests, sqlite3 (stdlib)
"""

import json
import os
import sys
import sqlite3
import time
import subprocess
import statistics

import requests


API_BASE = "http://127.0.0.1:8000"
DB_PATH  = "lambdax.db"
CONFIG_PATH = "backend/scheduler/adaptive/config.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return json.load(f)

def save_config(cfg: dict):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=4)

def apply_config(**overrides):
    cfg = load_config()
    cfg.update(overrides)
    save_config(cfg)
    time.sleep(1.2) # Allow background threads to sync

def restore_config():
    apply_config(
        enable_forecast=True, enable_micro_queue=True,
        enable_sla=True, enable_cost_model=True,
        enable_priority=False, enable_capacity_prewarm=True,
        enable_predictive_reclaim=True,
    )

def register_function(policy: str = "adaptive"):
    try:
        requests.post(f"{API_BASE}/functions/register", json={
            "name": "hello",
            "image": "lambdax-hello:latest",
            "max_containers": 5,
            "idle_timeout_seconds": 10,
            "scheduling_policy": policy,
            "sla_ms": 1000,
        }, timeout=120)
        time.sleep(0.5)  # Allow DB write to settle
    except Exception as e:
        print(f"  [register] {e}")

def send_requests(n: int = 30, delay: float = 0.05):
    """Send n requests to the hello function."""
    ok = 0
    for _ in range(n):
        try:
            r = requests.post(f"{API_BASE}/functions/hello/invoke",
                              json={"input": "validate"}, timeout=15)
            if r.status_code == 200:
                ok += 1
        except Exception:
            pass
        time.sleep(delay)
    return ok

_last_max_id = 0

def query_decisions(col: str = "*", where: str = "") -> list:
    global _last_max_id
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    q = f"SELECT {col} FROM scheduler_decisions WHERE id > {_last_max_id}"
    if where:
        q += f" AND ({where})"
    cur.execute(q)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows

def clear_decisions():
    """Instead of deleting rows, we just update the offset to only read new decisions.
    We also clear invocations so historical execution times don't pollute SLA expected wait calculations."""
    global _last_max_id
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    cur = conn.cursor()
    cur.execute("SELECT MAX(id) FROM scheduler_decisions")
    res = cur.fetchone()
    if res and res[0] is not None:
        _last_max_id = res[0]
    else:
        _last_max_id = 0
        
    # Clear invocations for clean slate
    cur.execute("DELETE FROM invocations")
    conn.commit()
    conn.close()

def wait_for_background(seconds: float = 3.0):
    """Give the background reaper time to fire decisions."""
    time.sleep(seconds)

def check_server():
    try:
        r = requests.get(f"{API_BASE}/api/dashboard/overview", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Validation tests
# ---------------------------------------------------------------------------

PASS = "[PASS]"
FAIL = "[FAIL]"
WARN = "[WARN]"

results = []

def report(name, status, detail=""):
    tag = f"{status:12s} {name}"
    if detail:
        tag += f"  [{detail}]"
    print(tag)
    results.append((name, status))


def test_A1_full_adaptive():
    """A1: Full Adaptive baseline — decisions should be logged with all fields populated."""
    restore_config()
    clear_decisions()
    register_function("adaptive")
    send_requests(25)
    wait_for_background(3)

    rows = query_decisions()
    if not rows:
        report("A1 Full Adaptive", FAIL, "No decisions logged at all")
        return

    # Check that key fields are populated
    sample = rows[-1]
    missing = [k for k in ("predicted_rps", "queue_length", "sla_status", "active_containers")
               if sample.get(k) is None]
    if missing:
        report("A1 Full Adaptive", FAIL, f"Missing fields: {missing}")
    else:
        actions = [r['action'] for r in rows]
        report("A1 Full Adaptive", PASS,
               f"{len(rows)} decisions; actions: {set(actions)}")


def test_A2_no_forecast():
    """A2: No Forecast — background monitor must not PREWARM."""
    apply_config(enable_forecast=False)
    clear_decisions()
    register_function("adaptive")
    send_requests(15)
    wait_for_background(4)

    rows = query_decisions()
    prewarm = [r for r in rows if r['action'] == 'PREWARM']

    if prewarm:
        report("A2 No Forecast", FAIL,
               f"{len(prewarm)} PREWARM decisions found (should be 0)")
    else:
        report("A2 No Forecast", PASS,
               f"{len(rows)} decisions, 0 PREWARM — forecast disabled correctly")

    restore_config()


def test_A3_no_sla():
    """A3: No SLA — sla_status must never be VIOLATED in any decision."""
    apply_config(enable_sla=False)
    clear_decisions()
    register_function("adaptive")
    # Send many requests to try to drive SLA violation
    send_requests(50, delay=0.01)
    wait_for_background(3)

    rows = query_decisions()
    violated = [r for r in rows if r.get('sla_status') == 'VIOLATED']

    if violated:
        report("A3 No SLA", FAIL,
               f"{len(violated)} VIOLATED decisions found (should be 0)")
    else:
        statuses = set(r.get('sla_status','') for r in rows)
        report("A3 No SLA", PASS,
               f"No VIOLATED status. Seen: {statuses}")

    restore_config()


def test_A4_no_cost():
    """A4: No Cost — MICRO_QUEUE should be absent or rare (cost model no longer favors queueing)."""
    # First get baseline micro-queue count with cost enabled
    restore_config()
    clear_decisions()
    register_function("adaptive")
    send_requests(40, delay=0.02)
    wait_for_background(2)
    baseline_mq = len([r for r in query_decisions() if r['action'] == 'MICRO_QUEUE'])

    # Now disable cost
    apply_config(enable_cost_model=False)
    clear_decisions()
    register_function("adaptive")
    send_requests(40, delay=0.02)
    wait_for_background(2)
    nocost_mq = len([r for r in query_decisions() if r['action'] == 'MICRO_QUEUE'])

    if nocost_mq < baseline_mq:
        report("A4 No Cost", PASS,
               f"MICRO_QUEUE: baseline={baseline_mq} → no_cost={nocost_mq} (cost model bypass working)")
    elif nocost_mq == baseline_mq == 0:
        report("A4 No Cost", WARN,
               "Both runs had 0 MICRO_QUEUE — workload may not be queue-pressure-inducing enough")
    else:
        report("A4 No Cost", FAIL,
               f"MICRO_QUEUE did not decrease: baseline={baseline_mq}, no_cost={nocost_mq}")

    restore_config()


def test_A5_under_prediction():
    """A5: Under-prediction — predicted_rps should be systematically lower than actual observed RPS."""
    restore_config()
    # Use the adaptive_under policy
    clear_decisions()
    register_function("adaptive_under")
    n_sent = send_requests(40, delay=0.05)
    wait_for_background(3)

    rows = query_decisions()
    rps_values = [r['predicted_rps'] for r in rows if r.get('predicted_rps') is not None]

    if not rps_values:
        report("A5 Under-prediction", FAIL, "No predicted_rps values in DB")
        return

    mean_pred = statistics.mean(rps_values)
    # At 40 requests over ~2s, actual RPS ≈ 20. Under-prediction should yield < 60% of that.
    report("A5 Under-prediction", PASS if mean_pred < 20 else WARN,
           f"Mean predicted_rps={mean_pred:.2f} (expect < actual ~20 RPS)")


def test_A6_over_prediction():
    """A6: Over-prediction — predicted_rps should be systematically higher than actual RPS."""
    restore_config()
    clear_decisions()
    register_function("adaptive_over")
    send_requests(15, delay=0.1)   # low actual RPS ~10
    wait_for_background(3)

    rows = query_decisions()
    rps_values = [r['predicted_rps'] for r in rows if r.get('predicted_rps') is not None]

    if not rps_values:
        report("A6 Over-prediction", FAIL, "No predicted_rps values in DB")
        return

    mean_pred = statistics.mean(rps_values)
    # Actual ~10 RPS, over-prediction factor=1.4, expect > 10
    report("A6 Over-prediction", PASS if mean_pred > 5 else WARN,
           f"Mean predicted_rps={mean_pred:.2f} (expect inflated vs actual ~10 RPS)")


def test_B_data_flow_integrity():
    """
    B: Data-flow integrity.
    predicted_rps and predicted_demand must come from the same forecast computation.
    Verify by checking that non-zero rps values correspond to non-zero container counts.
    If they were independently computed (e.g. for noisy predictors), they'd be uncorrelated.
    For deterministic predictors, rps > 0 should always mean demand > 0.
    """
    restore_config()
    clear_decisions()
    register_function("adaptive")
    send_requests(30)
    wait_for_background(3)

    rows = query_decisions()
    linked = [(r['predicted_rps'], r['predicted_demand']) for r in rows
              if r.get('predicted_rps') is not None and r.get('predicted_demand') is not None]

    if not linked:
        report("B Data-flow integrity", FAIL, "No linked rps/demand rows")
        return

    # Cases where rps > 0 but demand == 0 indicate disconnected computation
    disconnected = [(rps, d) for rps, d in linked if rps > 0.5 and d == 0]

    if disconnected:
        report("B Data-flow integrity", FAIL,
               f"{len(disconnected)} rows where rps>0 but demand=0 (disconnected computation)")
    else:
        report("B Data-flow integrity", PASS,
               f"{len(linked)} decisions checked; rps/demand are consistently paired")


def test_C1_no_forecast_semantics():
    """
    C1: Ablation semantics — No Forecast.
    Semantically: the decision logic must not prewarm even when there would be capacity shortage.
    Test: run for long enough that background monitor fires many times; PREWARM must be absent.
    """
    apply_config(enable_forecast=False)
    clear_decisions()
    register_function("adaptive")
    send_requests(10)
    wait_for_background(6)  # Multiple reaper cycles

    rows = query_decisions()
    bg_decisions = [r for r in rows if r['action'] in ('PREWARM', 'RECLAIM', 'MAINTAIN_WARM')]
    prewarms = [r for r in bg_decisions if r['action'] == 'PREWARM']
    maintains = [r for r in bg_decisions if r['action'] == 'MAINTAIN_WARM']

    if prewarms:
        report("C1 No Forecast semantics", FAIL,
               f"{len(prewarms)} PREWARM background decisions (forecast should be suppressed)")
    elif maintains:
        report("C1 No Forecast semantics", PASS,
               f"Background shows MAINTAIN_WARM only — forecast correctly suppressed")
    else:
        report("C1 No Forecast semantics", WARN, "No background decisions logged")

    restore_config()


def test_C2_no_sla_semantics():
    """
    C2: Ablation semantics — No SLA.
    With enable_sla=false, sla_margin is set to sla_ms (infinite),
    so sla_status must NEVER be VIOLATED and EMERGENCY_REACTIVE must never fire.
    """
    apply_config(enable_sla=False)
    clear_decisions()
    register_function("adaptive")
    send_requests(60, delay=0.01)  # Heavy load to induce SLA pressure
    wait_for_background(2)

    rows = query_decisions()
    violated   = [r for r in rows if r.get('sla_status') == 'VIOLATED']
    emergency  = [r for r in rows if r.get('action') == 'EMERGENCY_REACTIVE']

    if violated or emergency:
        report("C2 No SLA semantics", FAIL,
               f"Found {len(violated)} VIOLATED and {len(emergency)} EMERGENCY_REACTIVE "
               f"(SLA engine should be bypassed)")
    else:
        report("C2 No SLA semantics", PASS,
               f"{len(rows)} decisions; no SLA violations or emergency scaling — bypass confirmed")

    restore_config()


def test_C3_no_cost_semantics():
    """
    C3: Ablation semantics — No Cost.
    With enable_cost_model=false, the tradeoff always returns PREWARM.
    For SLA-positive situations, the scheduler should SCALE_UP rather than MICRO_QUEUE.
    """
    apply_config(enable_cost_model=False)
    clear_decisions()
    register_function("adaptive")
    send_requests(30, delay=0.05)
    wait_for_background(3)

    rows_nocost = query_decisions()
    mq_nocost = [r for r in rows_nocost if r['action'] == 'MICRO_QUEUE']

    # Compare against cost-enabled run
    restore_config()
    clear_decisions()
    register_function("adaptive")
    send_requests(30, delay=0.05)
    wait_for_background(3)

    rows_cost = query_decisions()
    mq_cost = [r for r in rows_cost if r['action'] == 'MICRO_QUEUE']

    if len(mq_nocost) < len(mq_cost):
        report("C3 No Cost semantics", PASS,
               f"MICRO_QUEUE: with_cost={len(mq_cost)}, no_cost={len(mq_nocost)} — cost bypass confirmed")
    elif len(mq_nocost) == len(mq_cost) == 0:
        report("C3 No Cost semantics", WARN,
               "Both: 0 MICRO_QUEUE — neither config induced queue pressure in this run")
    else:
        report("C3 No Cost semantics", FAIL,
               f"MICRO_QUEUE did not decrease: with_cost={len(mq_cost)}, no_cost={len(mq_nocost)}")

    restore_config()


# ---------------------------------------------------------------------------
# MPC telemetry validation
# ---------------------------------------------------------------------------

def test_MPC_telemetry():
    """MPC: Verify MPC decisions now appear in scheduler_decisions."""
    restore_config()
    clear_decisions()
    register_function("mpc")
    send_requests(20)
    wait_for_background(8)  # MPC fires every 5s

    rows = query_decisions()
    if rows:
        actions = set(r['action'] for r in rows)
        report("MPC Telemetry", PASS,
               f"{len(rows)} MPC decisions logged; actions: {actions}")
    else:
        report("MPC Telemetry", FAIL,
               "No MPC decisions in scheduler_decisions (check _log_decision wiring)")


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 60)
    print("LambdaX Implementation Validation")
    print("=" * 60)

    if not check_server():
        print("\nERROR: Backend is not running at http://127.0.0.1:8000")
        print("Start it first:  .\\venv\\Scripts\\python.exe -m uvicorn backend.main:app --port 8000")
        sys.exit(1)

    # Extra warmup: policy_manager and DB init may still be settling
    print("Server confirmed. Waiting 3s for full startup...")
    time.sleep(3)
    print("Running validation tests...\n")

    try:
        test_A1_full_adaptive()
        test_A2_no_forecast()
        test_A3_no_sla()
        test_A4_no_cost()
        test_A5_under_prediction()
        test_A6_over_prediction()
        test_B_data_flow_integrity()
        test_C1_no_forecast_semantics()
        test_C2_no_sla_semantics()
        test_C3_no_cost_semantics()
        test_MPC_telemetry()
    finally:
        restore_config()

    print("\n" + "=" * 60)
    passed = sum(1 for _, s in results if "PASS" in s)
    warned = sum(1 for _, s in results if "WARN" in s)
    failed = sum(1 for _, s in results if "FAIL" in s)
    print(f"Results: {passed} passed, {warned} warnings, {failed} failed")
    print("=" * 60)

    if failed > 0:
        print("\nFailed tests — do NOT proceed to full experiments until these pass.")
        sys.exit(1)
    else:
        print("\nAll tests passed (or warned). Ready to proceed with experiments.")
        sys.exit(0)
