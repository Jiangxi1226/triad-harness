<#
.SYNOPSIS
  dev 档一键启动（Windows 原生进程，不需要 Docker）。

.DESCRIPTION
  依赖安装 → PostgreSQL（用户态，无需管理员权限）→ 数据库迁移与演示账号
  → 启动 MCP 网关、执行器、控制面、前端开发服务器 → 就绪检查。
  重复执行是安全的：已完成的手动步骤会跳过。

.EXAMPLE
  .\bootstrap.ps1             启动并等待全部就绪
  .\bootstrap.ps1 -E2E        启动后运行端到端测试
  .\bootstrap.ps1 -Down       停止全部进程
  .\bootstrap.ps1 -NoWeb      不启动前端开发服务器
  .\bootstrap.ps1 -Fresh      重建虚拟环境并重装依赖
  .\bootstrap.ps1 -Stop       停止进程，并停止 PostgreSQL 与对象存储
#>
param(
    [switch]$E2E,
    [switch]$Down,
    [switch]$Stop,
    [switch]$NoWeb,
    [switch]$Fresh
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "失败：$msg" -ForegroundColor Red; exit 1 }

$VenvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$Stamp = Join-Path $PSScriptRoot ".venv\.deps.sha256"
$DependencyFiles = @("requirements.lock", "requirements-product.txt", "packages\core\pyproject.toml")

if ($Down -or $Stop) {
    Step "停止进程"
    & $VenvPy tools\services.py stop
    if ($Stop) {
        Step "停止 PostgreSQL"
        & $VenvPy tools\provision.py down
    }
    exit 0
}

Step "检查 Python（需要 3.12 以上，推荐 3.13）"
if ($Fresh -and (Test-Path ".venv")) { Remove-Item ".venv" -Recurse -Force }
if (-not (Test-Path $VenvPy)) {
    $launcher = $null
    $usePy = $false
    $candidates = @()
    if ($env:pythonLocation) {
        $ciPython = Join-Path $env:pythonLocation "python.exe"
        if (Test-Path $ciPython) { $candidates += $ciPython }
    }
    $candidates += @("python", "py", "python3")
    foreach ($candidate in $candidates) {
        $isPy = (Split-Path $candidate -Leaf) -match "^py(\.exe)?$"
        if (-not $isPy -and $candidate -notmatch "[\\/]") {
            if (-not (Get-Command $candidate -ErrorAction SilentlyContinue)) { continue }
        }
        $probe = "import sys; print('%d.%d' % sys.version_info[:2])"
        $versionArgs = if ($isPy) { @("-3", "-c", $probe) } else { @("-c", $probe) }
        # 用 -c 读 stdout 判断版本：避免 `--version` 走 stderr 时被 ErrorActionPreference=Stop 当成异常中断
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $text = ((& $candidate @versionArgs 2>$null) | Out-String).Trim()
        $ErrorActionPreference = $prevEap
        if ($text -match "^(\d+)\.(\d+)$") {
            $major = [int]$Matches[1]
            $minor = [int]$Matches[2]
            # litellm 1.108.19 要求 Python <3.15，这里只接受 3.12–3.14
            if ($major -eq 3 -and $minor -ge 12 -and $minor -lt 15) {
                $launcher = $candidate
                $usePy = $isPy
                break
            }
        }
    }
    if (-not $launcher) { Fail "没有找到 Python 3.12–3.14 版本（推荐 3.13）。请安装后重试。" }
    $venvArgs = if ($usePy) { @("-3", "-m", "venv", ".venv") } else { @("-m", "venv", ".venv") }
    & $launcher @venvArgs
    if ($LASTEXITCODE -ne 0) { Fail "创建虚拟环境失败" }
}

Step "安装 Python 依赖"
$hashOf = ($DependencyFiles | ForEach-Object { (Get-FileHash $_ -Algorithm SHA256).Hash }) -join ""
$installed = (Test-Path $Stamp) -and ((Get-Content $Stamp -Raw).Trim() -eq $hashOf)
if (-not $installed) {
    & $VenvPy -m pip install --upgrade pip --quiet
    if ($LASTEXITCODE -ne 0) { Fail "pip 升级失败" }
    & $VenvPy -m pip install --no-deps -r requirements.lock --quiet
    if ($LASTEXITCODE -ne 0) { Fail "requirements.lock 安装失败" }
    & $VenvPy -m pip install -r requirements-product.txt --quiet
    if ($LASTEXITCODE -ne 0) { Fail "requirements-product.txt 安装失败" }
    & $VenvPy -m pip install --no-deps -e packages\core --quiet
    if ($LASTEXITCODE -ne 0) { Fail "核心包安装失败" }
    Set-Content -Path $Stamp -Value $hashOf -NoNewline
    Write-Host "依赖已安装"
} else {
    Write-Host "依赖已是最新，跳过"
}

Step "启动 PostgreSQL（首次运行会下载，约 20MB）"
& $VenvPy tools\provision.py up
if ($LASTEXITCODE -ne 0) { Fail "PostgreSQL 启动失败，见 .runtime\logs" }

Step "数据库迁移与演示账号"
& $VenvPy -m apps.api db-setup
if ($LASTEXITCODE -ne 0) { Fail "数据库迁移失败" }
& $VenvPy -m apps.api seed
if ($LASTEXITCODE -ne 0) { Fail "演示账号写入失败" }

# dev 档默认接入本地脚本化 Mock 模型（端到端测试依赖）；若已在环境变量或 .env 中配置真实模型出口则沿用
$llmConfigured = [bool]$env:PLATFORM_LITELLM_BASE_URL
$envProfile = if ($env:PLATFORM_PROFILE) { $env:PLATFORM_PROFILE } else { "dev" }
foreach ($envFile in @(".env", ".env.$envProfile")) {
    if (Test-Path $envFile) {
        $envText = Get-Content $envFile -Raw -ErrorAction SilentlyContinue
        if ($envText -match "(?m)^\s*PLATFORM_LITELLM_BASE_URL=\S+") { $llmConfigured = $true }
    }
}
if (-not $llmConfigured) {
    $mockPort = if ($env:PLATFORM_MOCK_LLM_PORT) { $env:PLATFORM_MOCK_LLM_PORT } else { "8899" }
    $env:PLATFORM_LITELLM_BASE_URL = "http://127.0.0.1:$mockPort/v1"
    if (-not $env:PLATFORM_LITELLM_API_KEY) { $env:PLATFORM_LITELLM_API_KEY = "mock-key" }
    $env:PLATFORM_LLM_MODEL = "mock-oh"
    if (-not $env:PLATFORM_PRICE_INPUT_PER_1M) { $env:PLATFORM_PRICE_INPUT_PER_1M = "0" }
    if (-not $env:PLATFORM_PRICE_OUTPUT_PER_1M) { $env:PLATFORM_PRICE_OUTPUT_PER_1M = "0" }
}

$services = @("mock-llm", "mcp-gateway", "worker", "api")
Step "启动进程（日志在 .runtime\logs）"
if (-not $NoWeb) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Host "未找到 npm：跳过前端开发服务器（控制面与 API 不受影响）" -ForegroundColor Yellow
    } else {
        if (-not (Test-Path "apps\web\node_modules")) {
            Push-Location apps\web
            & npm install --no-audit --no-fund
            Pop-Location
        }
        $services += "web"
    }
}
& $VenvPy tools\services.py start @services
if ($LASTEXITCODE -ne 0) { Fail "有进程未能就绪，查看 .runtime\logs 下对应日志" }

Step "就绪检查"
& $VenvPy -m apps.api check
if ($LASTEXITCODE -ne 0) { Fail "依赖检查未通过，见上方报告" }

Step "完成"
Write-Host "控制面文档：http://127.0.0.1:8000/v1/docs"
if (-not $NoWeb) { Write-Host "前端：       http://127.0.0.1:5173    演示账号 admin@example.com / 88888888" }
Write-Host "进程状态：   .\.venv\Scripts\python.exe tools\services.py status"
Write-Host "停止：       .\bootstrap.ps1 -Down"

if ($E2E) {
    Step "端到端测试"
    & $VenvPy -m pytest tests\e2e -q -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) { Fail "端到端测试未通过" }
    Write-Host "端到端测试通过" -ForegroundColor Green
}
