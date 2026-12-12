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

# pip-audit 的 `--desc` 说明列含非 GBK 字符，Windows 默认控制台编码会抛
# UnicodeDecodeError，看起来像「依赖扫描失败」其实是编码问题。统一成 UTF-8。
# pip-audit 会建临时 venv 并 `pip install --upgrade pip` —— 部分公司网络用自签
# 证书做 TLS 拦截，venv 里 pip 会因 CERTIFICATE_VERIFY_FAILED 失败，看起来像
# 「依赖扫描失败」。这只是本机证书链问题，不是项目漏洞；CI（Linux）无此现象。
# 下面两行让 pip 在这些机器上也能跑通依赖扫描（不影响安全结论：扫描的仍是
# requirements.txt 的真实版本与公开漏洞库）。
$env:PIP_TRUSTED_HOST = 'pypi.org files.pythonhosted.org'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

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

Step 'backend: ruff (E9 + F)' {
  Push-Location -LiteralPath "$repo\backend"
  # 配置见 backend/pyproject.toml：只开语法/未定义/未使用类规则，不做全量风格重排。
  # 成败用 $? 判定而不是 $LASTEXITCODE：在 powershell.exe 5.1 的脚本块里，
  # `& $py -m ruff` 之后 $LASTEXITCODE 可能读到空值，空值与 0 比较会被判成失败，
  # 造成「明明 All checks passed 却把 CI 判红」。$? 只反映上一条命令是否成功。
  & $py -m ruff check app tests scripts
  $ok = $?
  Pop-Location
  if ($ok) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }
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

Step 'frontend: eslint + npm run build' {
  Push-Location -LiteralPath "$repo\frontend"
  $code = 0
  # 前端此前完全没有静态检查（docs/决赛/CI说明.md 里记过这个缺口）。
  # 只开「能抓真 bug」的规则：no-undef / no-dupe-keys / no-unreachable / no-debugger / eqeqeq。
  npx eslint .
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  npm run build
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  Pop-Location
  $global:LASTEXITCODE = $code
}

Step 'frontend: playwright e2e' {
  Push-Location -LiteralPath "$repo\frontend"
  # 9 条浏览器级用例：搜索/一句话查、样式表、错误文案（429/502/断连）、
  # 图层渲染→图钉→信息卡→周边、聚合簇翻页放大、框选、热力图。
  # 全部 /api 由 route mock，不需要后端与高德 Key；假 AMap 顶替真实 JS API。
  npx playwright test --reporter=line
  Pop-Location
}

Step 'frontend: npm audit (high+)' {
  Push-Location -LiteralPath "$repo\frontend"
  # 显式指向官方 registry：国内镜像（npmmirror）没有实现 /-/npm/v1/security/* 接口，
  # 用镜像配置跑 audit 会拿到 404 NOT_IMPLEMENTED，看起来像漏洞其实是接口缺失。
  # 直连 npm（不要 npx：npx 会临时装新 npm，本机踩到过 0xC0000409 崩溃）。
  # npm 自身偶发崩溃（无输出、异常退出码）时重试一次；真有漏洞两次都会非 0。
  npm audit --registry=https://registry.npmjs.org --audit-level=high
  if ($LASTEXITCODE -ne 0) {
    Write-Host "  （首次非 0，可能为 npm 自身崩溃，重试一次）"
    npm audit --registry=https://registry.npmjs.org --audit-level=high
  }
  Pop-Location
}

Step 'deploy: compose config + HA 静态断言 + shell syntax' {
  Push-Location -LiteralPath $repo
  $code = 0
  # Parse YAML only, do not start containers: this proves the YAML anchors (<<: *x)
  # in docker-compose.ha.yml really expand into two backend replicas.
  # 用 --project-name 而非 -p，避免被 COMPOSE_PROJECT_NAME 环境变量覆盖项目名。
  # compose 里 POSTGRES_PASSWORD 用 :? 断言强密码，本机 .env 没有该项时
  # `config` 会因插值失败而报错——这一步只解析 YAML、不启动容器，给占位值即可。
  $env:POSTGRES_PASSWORD = 'ci-placeholder-not-a-real-secret'
  docker compose --project-name poi-yuntu -f docker-compose.yml config --quiet
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  docker compose --project-name poi-ha -f docker-compose.ha.yml config --quiet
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
  # 附加分「高可用 +3」的本地可验证部分：两个副本、按自己端口探活、备副本关调度、
  # upstream 两个 server + 被动健康检查 + 请求改派、脚本关键动作都在。
  # 运行期证据（kill 演练、pg_dump 恢复）只能在服务器上产生，脚本里明说。
  & $py scripts\check_ha_config.py
  if ($LASTEXITCODE -ne 0) { $code = 1 }
  Pop-Location
  $global:LASTEXITCODE = $code
}

Step 'docs: 数字一致性' {
  Push-Location -LiteralPath $repo
  # 决赛六份文档里的关键实测数字必须与 docs/决赛/构建/metrics.json 一致。
  # 起因是二轮体检：单测 217 → 234、覆盖率 75% → 79% 散落在六份文档里手改，
  # 只要漏一处，评委会读到两个互相矛盾的数字。现在这些数字只写一处。
  & $py scripts\check_docs_numbers.py
  Pop-Location
}

Write-Host ""
if ($failed.Count -gt 0) {
  Write-Host ("CI RED: " + ($failed -join ' | '))
  exit 1
}
Write-Host 'CI GREEN: all steps passed'
exit 0
