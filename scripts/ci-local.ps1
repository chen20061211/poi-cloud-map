# Local equivalent of .github/workflows/ci.yml (ASCII only, so any PowerShell reads it).
# Runs the exact same four groups of checks without needing a CI platform.
#
#   powershell -ExecutionPolicy Bypass -File scripts/ci-local.ps1
#
# Exit code 0 = all green. Any failing step is collected and reported at the end.

$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
$py = 'C:\Users\28559\AppData\Local\Programs\Python\Python311\python.exe'
if (-not (Test-Path -LiteralPath $py)) {
  $py = (Get-Command python).Source
}

$failed = @()
function Step($name, $block) {
  Write-Host ""
  Write-Host "=== $name ==="
  & $block
  if ($LASTEXITCODE -ne 0) {
    Write-Host "FAILED: $name (exit $LASTEXITCODE)"
    $script:failed += $name
  }
}

Step 'backend: pytest + coverage' {
  Push-Location -LiteralPath "$repo\backend"
  & $py -m pytest -q --cov=app --cov-report=term-missing --cov-report=xml:coverage.xml
  Pop-Location
}

Step 'backend: HTTP smoke' {
  Push-Location -LiteralPath "$repo\backend"
  & $py scripts\smoke_http.py
  Pop-Location
}

Step 'backend: pip-audit' {
  Push-Location -LiteralPath "$repo\backend"
  & $py -m pip_audit -r requirements.txt --desc
  Pop-Location
}

Step 'frontend: npm test' {
  Push-Location -LiteralPath "$repo\frontend"
  npm test
  Pop-Location
}

Step 'frontend: npm run build' {
  Push-Location -LiteralPath "$repo\frontend"
  npm run build
  Pop-Location
}

Step 'frontend: npm audit (high+)' {
  Push-Location -LiteralPath "$repo\frontend"
  # 显式指向官方 registry：国内镜像（npmmirror）没有实现 /-/npm/v1/security/* 接口，
  # 用镜像配置跑 audit 会拿到 404 NOT_IMPLEMENTED，看起来像漏洞其实是接口缺失。
  npm audit --registry=https://registry.npmjs.org --audit-level=high
  Pop-Location
}

Step 'deploy: compose config + shell syntax' {
  Push-Location -LiteralPath $repo
  $code = 0
  # Parse YAML only, do not start containers: this proves the YAML anchors (<<: *x)
  # in docker-compose.ha.yml really expand into two backend replicas.
  docker compose -p poi-yuntu -f docker-compose.yml config --quiet
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  docker compose -p poi-yuntu -f docker-compose.ha.yml config --quiet
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  # The server is Linux, so these two shell scripts cannot be executed here.
  # Syntax-only check now; the real run happens on the server (docs/决赛/部署/).
  $bashExe = 'C:\Program Files\Git\usr\bin\bash.exe'
  if (-not (Test-Path -LiteralPath $bashExe)) {
    $bashExe = (Get-Command bash -ErrorAction SilentlyContinue).Source
  }
  if ($bashExe -and (Test-Path -LiteralPath $bashExe)) {
    & $bashExe -n scripts/ha-drill.sh
    if ($LASTEXITCODE -ne 0) { $code = 1 }
    & $bashExe -n scripts/pg-backup-restore.sh
    if ($LASTEXITCODE -ne 0) { $code = 1 }
    Write-Host "shell syntax checked with $bashExe"
  } else {
    Write-Host 'bash not found, shell syntax check skipped'
  }
  Pop-Location
  $global:LASTEXITCODE = $code
}

Write-Host ""
if ($failed.Count -gt 0) {
  Write-Host ("CI RED: " + ($failed -join ' | '))
  exit 1
}
Write-Host 'CI GREEN: all steps passed'
exit 0
