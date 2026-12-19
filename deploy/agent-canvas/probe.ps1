# 探测运行中的 Agent Canvas 并写入证据 JSON；默认等待 backend 就绪。
# 用法：pwsh -File deploy/agent-canvas/probe.ps1 -Port 8000 -ApiKey canvas-local-key
param(
    [int]$Port = 8000,
    [string]$ApiKey = "canvas-local-key",
    [string]$Out = "$env:USERPROFILE\.agentcanvas\probe.json",
    [int]$WaitSeconds = 90
)

$base = "http://127.0.0.1:$Port"
$headers = @{ "X-Session-API-Key" = $ApiKey }
$deadline = (Get-Date).AddSeconds($WaitSeconds)

while ($true) {
    $result = [ordered]@{
        probed_at = (Get-Date).ToString("s")
        base = $base
        endpoints = [ordered]@{}
    }
    foreach ($item in @(
        @{ path = "/"; headers = @{} },
        @{ path = "/server_info"; headers = @{} },
        @{ path = "/api/settings"; headers = $headers },
        @{ path = "/api/automation/health"; headers = @{} }
    )) {
        try {
            $r = Invoke-WebRequest ($base + $item.path) -Headers $item.headers -UseBasicParsing -TimeoutSec 10
            $result.endpoints[$item.path] = @{ status = $r.StatusCode; body = $r.Content.Substring(0, [Math]::Min(300, $r.Content.Length)) }
        } catch {
            $code = $_.Exception.Response.StatusCode.value__
            $result.endpoints[$item.path] = @{ status = $code; error = $_.Exception.Message }
        }
    }

    $ok = $result.endpoints["/"].status -eq 200 -and
          $result.endpoints["/server_info"].status -eq 200 -and
          $result.endpoints["/api/settings"].status -eq 200 -and
          $result.endpoints["/api/automation/health"].status -eq 200
    if ($ok -or (Get-Date) -ge $deadline) { break }
    Start-Sleep -Seconds 2
}

$result.status = if ($ok) { "pass" } else { "blocked" }
$json = $result | ConvertTo-Json -Depth 8
$parent = Split-Path -Parent $Out
if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
[System.IO.File]::WriteAllText($Out, $json, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "status=$($result.status) out=$Out"
if (-not $ok) { exit 1 }
exit 0
