$env:PYTHONPATH = $PWD.Path


# Register Hello
$payload_hello = @{
    name = "hello"
    image = "lambdax-hello:latest"
    max_containers = 5
    idle_timeout_seconds = 300
}
Invoke-RestMethod -Uri "http://127.0.0.1:8000/functions/register" -Method Post -Body ($payload_hello | ConvertTo-Json -Depth 10) -ContentType "application/json"

# Register Compute
$payload_compute = @{
    name = "compute"
    image = "lambdax-compute:latest"
    max_containers = 3
    idle_timeout_seconds = 300
}
Invoke-RestMethod -Uri "http://127.0.0.1:8000/functions/register" -Method Post -Body ($payload_compute | ConvertTo-Json -Depth 10) -ContentType "application/json"

# Run workload
.\venv\Scripts\python.exe .\workloads\runner.py .\experiments\configs\mixed_001.json

# Run reporter
.\venv\Scripts\python.exe .\workloads\reporter.py
