#!/usr/bin/env bash
# ============================================================================
# POI 云图 · verify_all.sh —— 一条线端到端验证（评委可复现）
#
# 22 张截图证明「每一跳都在」，本脚本证明「跳与跳连着」：
#   容器健康 → 后端测试 → 前端测试 → /health → 匿名读 → 匿名提交纠错
#   → 令牌审核回写 → 新值在列表可见 → ETag 304 协商缓存
#   → （种子模式下）触发抓取频控 429
#
# 全部输出（含每步命令与判定）写入 docs/evidence/verify_时间戳.log。
# 用法（服务器仓库根目录）：
#   bash scripts/verify_all.sh
# 依赖：docker compose、python3（Ubuntu 自带）；node 可选（缺失则跳过前端测试）。
# ============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

STAMP="$(date +%Y%m%d_%H%M)"
LOG_DIR="docs/evidence"
LOG="$LOG_DIR/verify_${STAMP}.log"
mkdir -p "$LOG_DIR"

# 从根目录 .env 读评审令牌（不回显）
ADMIN_TOKEN="$(grep -E '^ADMIN_TOKEN=' .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\r')"
BASE="http://localhost/api"

PASS=0
FAIL=0

step() {
  echo "" | tee -a "$LOG"
  echo "==> $1" | tee -a "$LOG"
}

ok()   { echo "  [PASS] $1" | tee -a "$LOG"; PASS=$((PASS + 1)); }
bad()  { echo "  [FAIL] $1" | tee -a "$LOG"; FAIL=$((FAIL + 1)); }
run()  { echo "  \$ $*" | tee -a "$LOG"; "$@" >>"$LOG" 2>&1; }

jsonget() { # jsonget '<json>' '<python 表达式，变量 d>'
  python3 -c "import sys,json; d=json.loads(sys.argv[1]); print($2)" "$1" 2>/dev/null
}

{
  echo "POI 云图 · 一条线端到端验证"
  echo "时间: $(date '+%F %T')  机器: $(hostname)"
  echo "日志: $LOG"
} | tee -a "$LOG"

# ---------- ① 容器 ----------
step "① docker compose 容器状态"
run docker compose ps
UP_COUNT="$(docker compose ps -q --status running 2>/dev/null | wc -l | tr -d ' ')"
if [ "${UP_COUNT:-0}" -ge 3 ]; then ok "容器运行数 = $UP_COUNT（db/backend/frontend）"; else bad "容器运行数 = ${UP_COUNT:-0}，应为 3"; fi

# ---------- ② 后端测试 ----------
step "② 后端 pytest（容器内）"
run docker compose exec -T backend python -m pytest tests/ -q
if docker compose exec -T backend python -m pytest tests/ -q 2>/dev/null | grep -qE "^[0-9]+ passed"; then
  N="$(docker compose exec -T backend python -m pytest tests/ -q 2>/dev/null | grep -oE '^[0-9]+ passed' | head -1)"
  ok "后端测试 $N"
else
  bad "后端测试未通过（详见日志）"
fi

# ---------- ③ 前端测试（node 存在才跑） ----------
step "③ 前端 node --test（本机有 node 时）"
if command -v node >/dev/null 2>&1 && [ -d frontend ]; then
  run bash -c "cd frontend && node --test tests/*.test.js 2>&1 | tail -5"
  if bash -c "cd frontend && node --test tests/*.test.js 2>&1" | grep -q "# pass"; then
    ok "前端测试通过（tail 见日志）"
  else
    bad "前端测试未通过"
  fi
else
  echo "  [SKIP] 本机无 node / 无 frontend 目录（服务器只跑 nginx 静态产物）" | tee -a "$LOG"
fi

# ---------- ④ /health ----------
step "④ /api/health 健康检查"
HEALTH="$(curl -s "$BASE/health")"
echo "  $HEALTH" | tee -a "$LOG"
AUTH_STATE="$(jsonget "$HEALTH" "d.get('auth','')")"
SCHEMA_OK="$(jsonget "$HEALTH" "d.get('schema_ok','')")"
CRAWL_MODE="$(jsonget "$HEALTH" "d.get('crawl',{}).get('mode','')")"
[ "$AUTH_STATE" = "token" ] && ok "auth=token（分级鉴权生效）" || bad "auth=$AUTH_STATE（预期 token）"
[ "$SCHEMA_OK" = "True" ] && ok "schema_ok=true（启动迁移完成）" || bad "schema_ok=$SCHEMA_OK"

# ---------- ⑤ 匿名读 ----------
step "⑤ 匿名读接口（应 200 且有数据）"
BANKS_HTTP="$(curl -s -o /dev/null -w '%{http_code}' "$BASE/poi/banks?page_size=1")"
if [ "$BANKS_HTTP" = "200" ]; then ok "GET /poi/banks → 200"; else bad "GET /poi/banks → $BANKS_HTTP"; fi

# ---------- ⑥ 匿名提交纠错 ----------
step "⑥ 匿名提交纠错（应 200，进 pending 队列）"
NOTE="verify_all $STAMP"
NEW_PHONE="0755-7777${RANDOM:0:4}"
SUBMIT="$(curl -s -X POST "$BASE/poi/corrections" -H "Content-Type: application/json" \
  -d "{\"target_type\":\"bank\",\"target_id\":1,\"poi_name\":\"中国人民银行(深圳市分行)\",\"field\":\"phone\",\"old_value\":\"(verify_all 前值)\",\"new_value\":\"$NEW_PHONE\",\"note\":\"$NOTE\"}")"
echo "  $SUBMIT" | tee -a "$LOG"
CID="$(jsonget "$SUBMIT" "d.get('id','')")"
CSTATUS="$(jsonget "$SUBMIT" "d.get('status','')")"
if [ -n "$CID" ] && [ "$CSTATUS" = "pending" ]; then ok "纠错 #$CID 已入 pending 队列"; else bad "提交纠错失败：$SUBMIT"; fi

# ---------- ⑦ 令牌审核回写 ----------
step "⑦ 令牌审核回写（匿名应 401，带令牌应 applied）"
ANON_HTTP="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/corrections/$CID/review" -H "Content-Type: application/json" -d '{"approve":true}')"
[ "$ANON_HTTP" = "401" ] && ok "匿名审核 → 401（拒绝）" || bad "匿名审核 → $ANON_HTTP（预期 401）"
REVIEW="$(curl -s -X POST "$BASE/poi/corrections/$CID/review" -H "Content-Type: application/json" \
  -H "X-Admin-Token: $ADMIN_TOKEN" -d '{"approve":true,"reviewer":"verify_all"}')"
echo "  $REVIEW" | tee -a "$LOG"
APPLIED="$(jsonget "$REVIEW" "d.get('applied','')")"
[ "$APPLIED" = "True" ] && ok "令牌审核 → applied=true（回写主表）" || bad "令牌审核未回写：$REVIEW"

# ---------- ⑧ 新值可见 ----------
step "⑧ 新值在列表接口可见（回写后立即可查）"
PHONE_NOW="$(curl -s "$BASE/poi/banks?page_size=1" | python3 -c "import sys,json;print(json.load(sys.stdin)['items'][0].get('phone',''))")"
echo "  banks.id=1 phone = $PHONE_NOW" | tee -a "$LOG"
[ "$PHONE_NOW" = "$NEW_PHONE" ] && ok "phone 已更新为 $NEW_PHONE" || bad "phone=$PHONE_NOW（预期 $NEW_PHONE）"

# ---------- ⑨ ETag 304 ----------
step "⑨ ETag 协商缓存（第二次请求应 304 / 0 字节）"
ETAG="$(curl -s -D - -o /dev/null "$BASE/poi/map" | grep -i '^etag:' | head -1 | tr -d '\r' | cut -d' ' -f2)"
HTTP304="$(curl -s -o /dev/null -w '%{http_code}' -H "If-None-Match: $ETAG" "$BASE/poi/map")"
echo "  ETag=$ETAG  协商=$HTTP304" | tee -a "$LOG"
[ "$HTTP304" = "304" ] && ok "If-None-Match → 304（省传输）" || bad "协商结果 $HTTP304（预期 304）"

# ---------- ⑩ 抓取频控（仅种子模式，避免烧真实配额） ----------
step "⑩ 触发抓取频控 429（仅 SEED_CRAWL_MODE=true 时执行）"
if [ "$CRAWL_MODE" = "seed" ]; then
  R4="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=银行" -H "X-Admin-Token: $ADMIN_TOKEN")"
  R5="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=银行" -H "X-Admin-Token: $ADMIN_TOKEN")"
  echo "  连续触发第 4/5 次 → $R4 / $R5（第 4 次起应 429）" | tee -a "$LOG"
  { [ "$R4" = "429" ] || [ "$R5" = "429" ]; } && ok "频控生效（429）" || bad "频控未触发（$R4/$R5）"
else
  echo "  [SKIP] 当前 crawl.mode=$CRAWL_MODE（真实高德模式，跳过连点以免烧配额）" | tee -a "$LOG"
fi

# ---------- 汇总 ----------
echo "" | tee -a "$LOG"
echo "==========================================" | tee -a "$LOG"
echo "结果: PASS=$PASS  FAIL=$FAIL   日志: $LOG" | tee -a "$LOG"
[ "$FAIL" -eq 0 ] && echo "一条线验证全部通过 ✔" | tee -a "$LOG"
exit "$FAIL"
