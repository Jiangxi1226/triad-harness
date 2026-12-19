# Agent Canvas 本地后端安装：预解析依赖 + uvx.exe 转发。
# 用法：pwsh -File deploy/agent-canvas/setup.ps1
param(
    [string]$Root = "$env:USERPROFILE\.agentcanvas",
    [string]$Python = "3.13"
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $localUv = Join-Path $here "..\..\.venv\Scripts\uv.exe"
    if (Test-Path $localUv) { $uv = (Resolve-Path $localUv).Path }
}
if (-not $uv) {
    throw "未找到 uv，请先安装：pip install uv 或 https://docs.astral.sh/uv/"
}

New-Item -ItemType Directory -Force -Path "$Root\bin" | Out-Null
$oldEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
if (-not (Test-Path "$Root\venv\Scripts\python.exe")) {
    & $uv venv "$Root\venv" --python $Python
    $code = $LASTEXITCODE
    $ErrorActionPreference = $oldEap
    if ($code -ne 0) { throw "uv venv 失败：$code" }
}
$ErrorActionPreference = "Continue"
& $uv pip install --python "$Root\venv\Scripts\python.exe" -r "$here\requirements.lock"
$code = $LASTEXITCODE
$ErrorActionPreference = $oldEap
if ($code -ne 0) { throw "uv pip install 失败：$code" }
Copy-Item "$here\uvx_shim.py" "$Root\bin\uvx_shim.py" -Force

$pythonExe = "$Root\venv\Scripts\python.exe"
$shimPy = "$Root\bin\uvx_shim.py"
$code = @"
using System;
using System.Diagnostics;
using System.Text;

public class UvxShim
{
    static string Quote(string s)
    {
        if (s.Length == 0) return "\"\"";
        var sb = new StringBuilder("\"");
        int backslashes = 0;
        foreach (char c in s)
        {
            if (c == '\\') { backslashes++; sb.Append(c); }
            else if (c == '"') { sb.Append('\\', backslashes * 2 + 1); sb.Append('"'); backslashes = 0; }
            else { backslashes = 0; sb.Append(c); }
        }
        sb.Append('"');
        return sb.ToString();
    }

    public static int Main(string[] args)
    {
        var psi = new ProcessStartInfo();
        psi.FileName = @"$pythonExe";
        var sb = new StringBuilder();
        sb.Append(Quote(@"$shimPy"));
        foreach (var a in args) { sb.Append(' '); sb.Append(Quote(a)); }
        psi.Arguments = sb.ToString();
        psi.UseShellExecute = false;
        var p = Process.Start(psi);
        p.WaitForExit();
        return p.ExitCode;
    }
}
"@

$exe = "$Root\bin\uvx.exe"
Remove-Item $exe -Force -ErrorAction SilentlyContinue
Add-Type -TypeDefinition $code -OutputAssembly $exe -OutputType ConsoleApplication
& $exe --version
Write-Host "Agent Canvas backend installed at $Root"
