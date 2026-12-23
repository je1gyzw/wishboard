# WishBoard 一键演示（不修改已有设计工程）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "找不到 .venv，请先创建虚拟环境并安装依赖" }

Write-Host "=== 1. 统一验证：env-monitor（原案例 10/10）===" -ForegroundColor Cyan
& $py -m wishboard.cli verify cases/env-monitor
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== 2. 统一验证：真实 555 验证工程（10/10）===" -ForegroundColor Cyan
& $py -m wishboard.cli verify cases/real-verify2
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== 3. 统一编排 dry-run 阶段计划 ===" -ForegroundColor Cyan
& $py -m wishboard.cli run --case cases/real-verify2 --dry-run

Write-Host "=== 4. PCB 布局经验记忆 ===" -ForegroundColor Cyan
& $py -m wishboard.cli experience --kind pcb

Write-Host "=== 5. 全量单测 ===" -ForegroundColor Cyan
& $py -m pytest tests -q
exit $LASTEXITCODE
