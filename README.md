# LambdaX

LambdaX is an experimental serverless computing platform designed to evaluate and optimize the trade-offs between cold-start latency and infrastructure cost through intelligent container pool scheduling. 

## Overview
Unlike standard reactive serverless platforms (which spawn containers strictly on-demand, causing high cold starts) or static provisioned platforms (which keep containers warm indefinitely, wasting resources), LambdaX uses a **Closed-Loop Adaptive Scheduling Engine**. It combines time-series Machine Learning forecasting (ARIMA + XGBoost) with a dynamic cost-model to mathematically optimize the resource-latency Pareto frontier.

## Architecture and Phases
The project was developed in 8 rigorous phases:

- **Phase 1**: Basic Serverless Runtime (FastAPI + Docker API)
- **Phase 2**: Container Lifecycle & Warm Pool Management
- **Phase 3**: Concurrency, SQLite Telemetry, & Stochastic Workload Generators (Poisson, Periodic, Bursty)
- **Phase 4**: Baseline Scheduling Policies (Reactive, Fixed Pool, Threshold)
- **Phase 5**: Workload Analysis & Statistical Prediction (EMA, Moving Averages)
- **Phase 6**: Machine Learning Hybrid Forecasting (Multi-Horizon XGBoost + ARIMA)
- **Phase 7**: Adaptive Decision Engine (Micro-queueing + SLA/Cost Optimization)
- **Phase 8**: Final System Evaluation & Benchmarking
- **Phase 9**: Model Predictive Control (MPC) Baseline & Comparison
- **Phase 10**: Live Control Plane Dashboard (React/Vite)

## Phase 8 & 9 Evaluation Results (Empirical)
In a 150-run rigorously paired benchmark matrix comparing the Adaptive engine against standard industry baselines and a classical Model Predictive Control (MPC) baseline, LambdaX identified a distinct Pareto frontier:

- **Cost Reduction**: The Adaptive policy achieved the lowest overall infrastructure cost (231.8s), reducing container-seconds by **29.3%** compared to MPC (328.0s), **23.8%** compared to Reactive, and **19.9%** against the optimized Hybrid ML model.
- **Latency & SLA Trade-off**: Rather than aggressively over-provisioning to eliminate all queueing, the Adaptive engine intelligently tolerates bounded micro-queueing. This resulted in a deliberate dip in strict SLA compliance (47.1% vs MPC's 59.9%) and slightly higher P99 tail latency (4983ms vs MPC's 4760ms).
- **Cold Start Minimization**: Despite the lower cost footprint, the Adaptive policy achieved the lowest cold-start rate (6.5%) across all workloads.
- **Scientific Contribution**: The results demonstrate that an SLA-aware adaptive controller can achieve substantially lower resource consumption by intelligently accepting bounded queueing, instead of aggressively provisioning capacity to perfectly maximize SLA compliance like MPC.

*Note on Configuration: The default `adaptive` policy in `config.json` uses `enable_priority: false` to ensure fair apples-to-apples comparison against baselines. Priority-based preemption is specifically activated during priority ablation tests.*

All raw data, validation tests, capacity stress tests, and fault-injection analyses are available in `experiments/results/phase8/`.

## Running the Platform
1. **Prerequisites**: Python 3.11+, Docker Engine, PowerShell.
2. **Environment**: `python -m venv venv` followed by `pip install -r requirements.txt`.
3. **Run Server**: `Start-Process -FilePath ".\venv\Scripts\python.exe" -ArgumentList "-m uvicorn backend.main:app --host 127.0.0.1 --port 8000"`
4. **Execute Tests**: Use `run_tests.ps1` for basic validation or `run_phase8_all.ps1` to execute the full evaluation suite.
