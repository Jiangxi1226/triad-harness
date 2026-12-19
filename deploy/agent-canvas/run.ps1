# 启动 Agent Canvas 全栈（agent-server + automation + 静态前端）。
# 用法：pwsh -File deploy/agent-canvas/run.ps1 -Port 8000
param(
    [int]$Port = 8000,
    [string]$ApiKey = "canvas-local-key",
    [string]$Root = "$env:USERPROFILE\.agentcanvas"
)

$ErrorActionPreference = "Stop"
$npmRoot = (& npm root -g 2>$null | Select-Object -Last 1)
if ($npmRoot) { $npmRoot = $npmRoot.Trim() }
if (-not $npmRoot) { $npmRoot = Join-Path $env:APPDATA "npm\node_modules" }
$candidates = @(
    (Join-Path $npmRoot "@openhands\agent-canvas\bin\agent-canvas.mjs"),
    (Join-Path $env:APPDATA "npm\node_modules\@openhands\agent-canvas\bin\agent-canvas.mjs")
)
$bin = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $bin) {
    throw "未找到 Agent Canvas，请先安装：npm i -g @openhands/agent-canvas@1.46.0"
}
if (-not (Test-Path "$Root\bin\uvx.exe")) {
    throw "未找到 uvx shim，请先运行 deploy/agent-canvas/setup.ps1"
}

$env:PATH = "$Root\bin;" + $env:PATH
$env:LOCAL_BACKEND_API_KEY = $ApiKey
$env:UV_PYTHON = "3.13"
$env:OPENHANDS_SUPPRESS_BANNER = "1"
$env:LITELLM_LOCAL_MODEL_COST_MAP = "True"
$env:PYTHONUNBUFFERED = "1"

$ErrorActionPreference = "Continue"
node $bin --port $Port
exit $LASTEXITCODE
