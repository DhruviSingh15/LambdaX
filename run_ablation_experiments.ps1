# run_ablation_experiments.ps1
# Ablation study for the LambdaX Adaptive Decision Engine.
#
# For each ablation configuration, runs the same workloads and seeds as Phase 9
# so results are directly paired for comparison.
#
# Ablation matrix (7 configurations):
#   full_adaptive       - All signals active (research baseline, priority enabled)
#   no_forecast         - Disables workload prediction
#   no_queue            - Disables micro-queue (always provision)
#   no_sla              - Disables SLA margin contribution
#   no_cost             - Disables cost-model tradeoff (always provision)
#   no_priority         - Disables priority (MATCHES Phase 8/9 production default)
#   no_capacity_prewarm - Disables background prewarming
#
# Results: experiments/results/ablation/ (NOT phase8/ or phase9/)
# Analysis: python analyze_ablation.py

$ablations = @("full_adaptive", "no_forecast", "no_queue", "no_sla", "no_cost", "no_priority", "no_capacity_prewarm")
$workloads = @("burst_001", "periodic_001", "mixed_001")
$seeds     = @(101, 202, 303, 404, 505)

$out_dir  = ".\experiments\results\ablation"
$raw_dir  = "$out_dir\raw"
$csv_path = "$out_dir\ablation_raw_results.csv"

New-Item -ItemType Directory -Force -Path $out_dir | Out-Null
New-Item -ItemType Directory -Force -Path $raw_dir | Out-Null

# Write CSV header
"experiment_id,ablation,workload,seed,repetition,function,sla_compliance,cold_start_rate,p50_latency_ms,p95_latency_ms,p99_latency_ms,p95_queue_ms,container_seconds,invocation_count" | Out-File $csv_path -Encoding utf8

Write-Host "=== LambdaX Ablation Study ==="
Write-Host "Ablations: $($ablations -join ', ')"
Write-Host "Workloads: $($workloads -join ', ')"
Write-Host "Seeds:     $($seeds -join ', ')"
Write-Host "Total runs: $($ablations.Count * $workloads.Count * $seeds.Count)"
Write-Host ""

$rep = 1
foreach ($seed in $seeds) {
    foreach ($wl in $workloads) {
        foreach ($ablation in $ablations) {
            $configPath = ".\experiments\configs\$wl.json"
            $exp_id     = "ablation_${ablation}_${wl}_${seed}"
            $run_dir    = "$raw_dir\run_$exp_id"
            New-Item -ItemType Directory -Force -Path $run_dir | Out-Null

            Write-Host "--- Running: $exp_id ---"

            # 1. Apply ablation configuration
            $env:PYTHONPATH = $PWD.Path
            .\\venv\\Scripts\\python.exe .\\experiments\\ablation_runner.py $ablation
            if ($LASTEXITCODE -ne 0) {
                Write-Host "ERROR: Failed to apply ablation '$ablation'. Skipping."
                continue
            }

            # 2. Clean DB and containers
            Remove-Item -Path "lambdax.db" -Force -ErrorAction SilentlyContinue
            docker rm -f (docker ps -aq) 2>$null

            # 3. Start server
            $job = Start-Job -ScriptBlock {
                param($path)
                Set-Location $path
                $env:PYTHONPATH = $path
                .\\venv\\Scripts\\python.exe -m uvicorn backend.main:app --port 8000
            } -ArgumentList $PWD.Path

            # 4. Wait for server
            $server_up = $false
            for ($i = 0; $i -lt 20; $i++) {
                $tcpCheck = Test-NetConnection -ComputerName 127.0.0.1 -Port 8000 -InformationLevel Quiet -WarningAction SilentlyContinue
                if ($tcpCheck -eq $true) { $server_up = $true; break }
                Start-Sleep -Seconds 1
            }

            if (-not $server_up) {
                Write-Host "ERROR: Server failed to start for $exp_id. Skipping."
                Stop-Job -Job $job -ErrorAction SilentlyContinue
                Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
                .\\venv\\Scripts\\python.exe .\\experiments\\ablation_runner.py --restore
                continue
            }

            # 5. Register functions with adaptive policy
            .\\venv\\Scripts\\python.exe .\\backend\\utils\\register_functions.py $configPath adaptive

            # 6. Run workload with fixed seed
            .\\venv\\Scripts\\python.exe .\\workloads\\runner.py $configPath --seed $seed

            # 7. Validate and record
            $valid = .\\venv\\Scripts\\python.exe .\\backend\\utils\\validate_run.py lambdax.db $configPath
            if ($LASTEXITCODE -eq 0) {
                Write-Host "  VALID: $exp_id"
                $row = .\\venv\\Scripts\\python.exe .\\workloads\\reporter_csv.py $exp_id $ablation $wl $seed $rep 2>&1
                if ($row) { $row | Out-File $csv_path -Append -Encoding utf8 }
            } else {
                Write-Host "  INVALID: $exp_id"
                "INVALID: $valid" | Out-File "$run_dir\invalid.log" -Encoding utf8
            }

            # 8. Save DB snapshot
            Copy-Item -Path "lambdax.db" -Destination "$run_dir\lambdax.db" -Force -ErrorAction SilentlyContinue

            # 9. Stop server
            Stop-Job -Job $job -ErrorAction SilentlyContinue
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
    }
    $rep++
}

# 10. Restore production defaults
.\\venv\\Scripts\\python.exe .\\experiments\\ablation_runner.py --restore
Write-Host ""
Write-Host "=== Ablation Study Complete ==="
Write-Host "Raw CSV: $csv_path"
Write-Host "Run: python analyze_ablation.py"
