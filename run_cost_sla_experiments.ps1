# run_cost_sla_experiments.ps1
# Cost-SLA operating point experiments.
#
# Tests three named configurations of the Adaptive scheduler that differ only
# in the sla_violation_penalty and sla_threshold parameters. All other signals
# (forecast, queue, capacity) remain active.
#
# Profiles defined in experiments/configs/cost_sla/:
#   cost_sensitive  — sla_violation_penalty=20
#   balanced        — sla_violation_penalty=100  (Phase 8/9 production default)
#   sla_sensitive   — sla_violation_penalty=500
#
# Research question: cost <-> P99 <-> SLA compliance trade-off.
# Results: experiments/results/cost_sla/

$profiles = @("cost_sensitive", "balanced", "sla_sensitive")
$workloads = @("burst_001", "periodic_001", "mixed_001")
$seeds     = @(101, 202, 303, 404, 505)

$out_dir  = ".\experiments\results\cost_sla"
$raw_dir  = "$out_dir\raw"
$csv_path = "$out_dir\cost_sla_raw_results.csv"

New-Item -ItemType Directory -Force -Path $out_dir | Out-Null
New-Item -ItemType Directory -Force -Path $raw_dir | Out-Null

"experiment_id,profile,workload,seed,repetition,function,sla_compliance,cold_start_rate,p50_latency_ms,p95_latency_ms,p99_latency_ms,p95_queue_ms,container_seconds,invocation_count" | Out-File $csv_path -Encoding utf8

$config_path   = "backend\scheduler\adaptive\config.json"
$backup_path   = "backend\scheduler\adaptive\config.backup.json"
Copy-Item $config_path $backup_path -Force

Write-Host "=== LambdaX Cost-SLA Operating Point Experiments ==="
Write-Host "Profiles:  $($profiles -join ', ')"
Write-Host "Workloads: $($workloads -join ', ')"
Write-Host "Total runs: $($profiles.Count * $workloads.Count * $seeds.Count)"
Write-Host ""

$rep = 1
foreach ($seed in $seeds) {
    foreach ($wl in $workloads) {
        foreach ($profile in $profiles) {
            $profile_config = ".\experiments\configs\cost_sla\$profile.json"
            $wl_config      = ".\experiments\configs\$wl.json"
            $exp_id         = "cost_sla_${profile}_${wl}_${seed}"
            $run_dir        = "$raw_dir\run_$exp_id"
            New-Item -ItemType Directory -Force -Path $run_dir | Out-Null

            Write-Host "--- Running: $exp_id ---"

            # 1. Merge profile config into adaptive config.json
            $env:PYTHONPATH = $PWD.Path
            $py_merge = @"
import json, sys
profile_path = sys.argv[1]
config_path  = 'backend/scheduler/adaptive/config.json'
with open(profile_path) as f:
    profile = json.load(f)
# Remove comment keys
profile = {k: v for k, v in profile.items() if not k.startswith('_')}
with open(config_path) as f:
    cfg = json.load(f)
cfg.update(profile)
with open(config_path, 'w') as f:
    json.dump(cfg, f, indent=4)
print(f'Applied profile: {profile_path}')
"@
            $py_merge | Out-File "_apply_profile.py" -Encoding utf8
            .\\venv\\Scripts\\python.exe _apply_profile.py $profile_config

            # 2. Clean
            Remove-Item -Path "lambdax.db" -Force -ErrorAction SilentlyContinue
            docker rm -f (docker ps -aq) 2>$null

            # 3. Start server
            $job = Start-Job -ScriptBlock {
                param($path)
                Set-Location $path
                $env:PYTHONPATH = $path
                .\\venv\\Scripts\\python.exe -m uvicorn backend.main:app --port 8000
            } -ArgumentList $PWD.Path

            $server_up = $false
            for ($i = 0; $i -lt 20; $i++) {
                $tcpCheck = Test-NetConnection -ComputerName 127.0.0.1 -Port 8000 -InformationLevel Quiet -WarningAction SilentlyContinue
                if ($tcpCheck -eq $true) { $server_up = $true; break }
                Start-Sleep -Seconds 1
            }

            if (-not $server_up) {
                Write-Host "ERROR: Server failed for $exp_id. Skipping."
                Stop-Job -Job $job -ErrorAction SilentlyContinue
                Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
                continue
            }

            # 4. Register and run
            .\\venv\\Scripts\\python.exe .\\backend\\utils\\register_functions.py $wl_config adaptive
            .\\venv\\Scripts\\python.exe .\\workloads\\runner.py $wl_config --seed $seed

            # 5. Validate and record
            $valid = .\\venv\\Scripts\\python.exe .\\backend\\utils\\validate_run.py lambdax.db $wl_config
            if ($LASTEXITCODE -eq 0) {
                Write-Host "  VALID: $exp_id"
                $row = .\\venv\\Scripts\\python.exe .\\workloads\\reporter_csv.py $exp_id $profile $wl $seed $rep 2>&1
                if ($row) { $row | Out-File $csv_path -Append -Encoding utf8 }
            } else {
                Write-Host "  INVALID: $exp_id"
                "INVALID: $valid" | Out-File "$run_dir\invalid.log" -Encoding utf8
            }

            Copy-Item -Path "lambdax.db" -Destination "$run_dir\lambdax.db" -Force -ErrorAction SilentlyContinue

            Stop-Job -Job $job -ErrorAction SilentlyContinue
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
    }
    $rep++
}

# Restore original config
Copy-Item $backup_path $config_path -Force
Remove-Item "_apply_profile.py" -Force -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "=== Cost-SLA Experiments Complete ==="
Write-Host "Raw CSV: $csv_path"
Write-Host "Run: python analyze_cost_sla.py"
