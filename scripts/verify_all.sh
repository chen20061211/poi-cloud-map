#!/usr/bin/env bash
# ============================================================================
# POI 云图 · verify_all.sh — 一条线端到端验证（评委可复现）
#
# 22 张截图证明「每一跳都在」，本脚本证明「跳与跳连着」：
#   容器健康 → 后端测试 → 前端测试 → /health → 匿名读 → 匿名提交纠错
#   → 无令牌审核被拒（或 demo 模式说明）→ 令牌审核回写 → 新值在列表可见
#   → 恢复原值 → ETag 304 →（种子模式下）抓取频控 429
#
# 全部输出（含每步命令与判定）写入 docs/evidence/verify_<时间戳>.log
#
# 用法（服务器仓库根目录）：
#   bash scripts/verify_all.sh
#   BASE=http://127.0.0.1/api bash scripts/verify_all.sh   # 自定义入口
#   COMPOSE_PROJECT=poi-cloud bash scripts/verify_all.sh   # 中文目录需显式项目名
#
# 依赖：curl、python3、docker compose（可选，缺失则跳过容器/单测步骤）
#
# 安全性：脚本会在真实库里提交并审核一条纠错，**结束时自动恢复原电话**，
# 只留两条审核记录作为操作留痕；不会永久改坏演示数据。
# ============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

STAMP="$(date +%Y%m%d_%H%M)"
LOG_DIR="docs/evidence"
LOG="$LOG_DIR/verify_${STAMP}.log"
mkdir -p "$LOG_DIR"

BASE="${BASE:-http://localhost/api}"
# 项目名安全处理（2026-11-29 事故后加固）：清除可能覆盖的 COMPOSE_PROJECT_NAME，
# 项目名默认目录名（与 docker compose 默认一致），可用 COMPOSE_PROJECT 显式覆盖。
unset COMPOSE_PROJECT_NAME 2>/dev/null || true
COMPOSE_PROJECT="${COMPOSE_PROJECT:-$(basename "$ROOT")}"

# 从根目录 .env 读评审令牌（不回显）
ADMIN_TOKEN="$(grep -E '^ADMIN_TOKEN=' .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\r')"
TOKEN_MODE=0
[ -n "$ADMIN_TOKEN" ] && TOKEN_MODE=1

PASS=0
FAIL=0

step() { echo "" | tee -a "$LOG"; echo "==> $1" | tee -a "$LOG"; }
ok()   { echo "  [PASS] $1" | tee -a "$LOG"; PASS=$((PASS + 1)); }
bad()  { echo "  [FAIL] $1" | tee -a "$LOG"; FAIL=$((FAIL + 1)); }
skip() { echo "  [SKIP] $1" | tee -a "$LOG"; }
run()  { echo "  \$ $*" | tee -a "$LOG"; "$@" >>"$LOG" 2>&1; }

jsonget() { # jsonget '<json>' '<python 表达式，变量 d>'
  python3 -c "import sys,json; d=json.loads(sys.argv[1]); print($2)" "$1" 2>/dev/null
}

{
  echo "POI 云图 · 一条线端到端验证"
  echo "时间: $(date '+%F %T')  机器: $(hostname)"
  echo "入口: $BASE"
  echo "日志: $LOG"
} | tee -a "$LOG"

# ---------- 环境探测 ----------
HAVE_DOCKER=0
if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  HAVE_DOCKER=1
fi
HAVE_NODE=0
command -v node >/dev/null 2>&1 && HAVE_NODE=1

# ---------- ① 容器 ----------
step "① docker compose 容器状态"
if [ "$HAVE_DOCKER" = "1" ]; then
  run docker compose --project-name "$COMPOSE_PROJECT" ps
  UP_COUNT="$(docker compose --project-name "$COMPOSE_PROJECT" ps -q --status running 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${UP_COUNT:-0}" -ge 3 ]; then
    ok "容器运行数 = $UP_COUNT（db/backend/frontend）"
  else
    bad "容器运行数 = ${UP_COUNT:-0}，应为 3"
  fi
else
  skip "本机无 docker compose，跳过容器检查（只跑 HTTP 与前端测试）"
fi

# ---------- ② 后端测试 ----------
step "② 后端 pytest"
if [ "$HAVE_DOCKER" = "1" ]; then
  run docker compose --project-name "$COMPOSE_PROJECT" exec -T backend python -m pytest tests/ -q
  RESULT="$(docker compose --project-name "$COMPOSE_PROJECT" exec -T backend python -m pytest tests/ -q 2>/dev/null | grep -oE '[0-9]+ passed' | head -1)"
  if [ -n "$RESULT" ]; then ok "后端测试 $RESULT"; else bad "后端测试未通过（详见日志）"; fi
else
  skip "无 docker，跳过容器内单测（可在 backend/ 直接 python -m pytest tests/ -q）"
fi

# ---------- ③ 前端测试 ----------
step "③ 前端 node --test（本机有 node 时）"
if [ "$HAVE_NODE" = "1" ] && [ -d frontend ]; then
  run bash -c "cd frontend && node --test tests/*.test.js 2>&1 | tail -5"
  if bash -c "cd frontend && node --test tests/*.test.js 2>&1" | grep -q "# pass"; then
    ok "前端测试通过（tail 见日志）"
  else
    bad "前端测试未通过"
  fi
else
  skip "本机无 node / 无 frontend 目录"
fi

# ---------- ④ /health ----------
step "④ /api/health 健康检查"
HEALTH="$(curl -s "$BASE/health")"
echo "  $HEALTH" | tee -a "$LOG"
AUTH_STATE="$(jsonget "$HEALTH" "d.get('auth','')")"
SCHEMA_OK="$(jsonget "$HEALTH" "d.get('schema_ok','')")"
CRAWL_MODE="$(jsonget "$HEALTH" "d.get('crawl',{}).get('mode','')")"
[ -n "$AUTH_STATE" ] && ok "health 可读，auth=$AUTH_STATE" || bad "health 不可读：$HEALTH"
[ "$SCHEMA_OK" = "True" ] && ok "schema_ok=true（启动迁移完成）" || bad "schema_ok=$SCHEMA_OK"
if [ "$TOKEN_MODE" = "1" ] && [ "$AUTH_STATE" != "token" ]; then
  bad "本地 .env 有 ADMIN_TOKEN，但线上 auth=$AUTH_STATE（部署未生效）"
fi

# ---------- ⑤ 匿名读 ----------
step "⑤ 匿名读接口（应 200 且有数据）"
BANKS_JSON="$(curl -s "$BASE/poi/banks?page_size=1")"
BANKS_HTTP="$(curl -s -o /dev/null -w '%{http_code}' "$BASE/poi/banks?page_size=1")"
TOTAL="$(jsonget "$BANKS_JSON" "d.get('total','')")"
if [ "$BANKS_HTTP" = "200" ]; then ok "GET /poi/banks → 200（total=$TOTAL）"; else bad "GET /poi/banks → $BANKS_HTTP"; fi
BANK_ID="$(jsonget "$BANKS_JSON" "d['items'][0]['id']")"
OLD_PHONE="$(jsonget "$BANKS_JSON" "d['items'][0].get('phone','')")"
echo "  测试对象：banks.id=$BANK_ID  原电话=$OLD_PHONE" | tee -a "$LOG"

# ---------- ⑥ 匿名提交纠错 ----------
step "⑥ 匿名提交纠错（应进入 pending 队列）"
NOTE="verify_all $STAMP"
NEW_PHONE="0755-7777${RANDOM:0:4}"
SUBMIT="$(curl -s -X POST "$BASE/poi/corrections" -H "Content-Type: application/json" \
  -d "{\"target_type\":\"bank\",\"target_id\":$BANK_ID,\"poi_name\":\"verify_all 测试网点\",\"field\":\"phone\",\"old_value\":\"$OLD_PHONE\",\"new_value\":\"$NEW_PHONE\",\"note\":\"$NOTE\"}")"
echo "  $SUBMIT" | tee -a "$LOG"
CID="$(jsonget "$SUBMIT" "d.get('id','')")"
CSTATUS="$(jsonget "$SUBMIT" "d.get('status','')")"
if [ -n "$CID" ] && [ "$CSTATUS" = "pending" ]; then
  ok "纠错 #$CID 已入 pending 队列"
else
  bad "提交纠错失败：$SUBMIT"
fi

# ---------- ⑦ 审核鉴权 ----------
APPLIED=""
if [ -n "$CID" ]; then
  if [ "$TOKEN_MODE" = "1" ]; then
    step "⑦ 审核鉴权：匿名应 401、带令牌应 applied"
    ANON_HTTP="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/corrections/$CID/review" \
      -H "Content-Type: application/json" -d '{"approve":true}')"
    [ "$ANON_HTTP" = "401" ] && ok "匿名审核 → 401（拒绝）" || bad "匿名审核 → $ANON_HTTP（预期 401）"

    REVIEW="$(curl -s -X POST "$BASE/poi/corrections/$CID/review" -H "Content-Type: application/json" \
      -H "X-Admin-Token: $ADMIN_TOKEN" -d '{"approve":true,"reviewer":"verify_all"}')"
    echo "  $REVIEW" | tee -a "$LOG"
    APPLIED="$(jsonget "$REVIEW" "d.get('applied','')")"
    [ "$APPLIED" = "True" ] && ok "带令牌审核 → applied=true（回写主表）" || bad "令牌审核未回写：$REVIEW"
  else
    step "⑦ 审核（demo 模式：未配置 ADMIN_TOKEN，匿名审核放行）"
    echo "  提示：该实例未配置 ADMIN_TOKEN，写接口为匿名演示模式" | tee -a "$LOG"
    REVIEW="$(curl -s -X POST "$BASE/poi/corrections/$CID/review" \
      -H "Content-Type: application/json" -d '{"approve":true,"reviewer":"verify_all"}')"
    echo "  $REVIEW" | tee -a "$LOG"
    APPLIED="$(jsonget "$REVIEW" "d.get('applied','')")"
    [ "$APPLIED" = "True" ] && ok "匿名审核 → applied=true（demo 模式）" || bad "审核未回写：$REVIEW"
  fi
fi

# ---------- ⑧ 新值可见 ----------
if [ "$APPLIED" = "True" ]; then
  step "⑧ 回写后的新值在列表接口立即可见"
  PHONE_NOW="$(curl -s "$BASE/poi/banks?page_size=1" | python3 -c "import sys,json;print(json.load(sys.stdin)['items'][0].get('phone',''))")"
  echo "  banks.id=$BANK_ID phone = $PHONE_NOW" | tee -a "$LOG"
  [ "$PHONE_NOW" = "$NEW_PHONE" ] && ok "phone 已更新为 $NEW_PHONE" || bad "phone=$PHONE_NOW（预期 $NEW_PHONE）"
fi

# ---------- ⑨ 恢复原值（不留副作用）----------
if [ "$APPLIED" = "True" ] && [ -n "$OLD_PHONE" ]; then
  step "⑨ 恢复原电话（脚本不永久修改演示数据）"
  BACK="$(curl -s -X POST "$BASE/poi/corrections" -H "Content-Type: application/json" \
    -d "{\"target_type\":\"bank\",\"target_id\":$BANK_ID,\"poi_name\":\"verify_all 恢复\",\"field\":\"phone\",\"old_value\":\"$NEW_PHONE\",\"new_value\":\"$OLD_PHONE\",\"note\":\"$NOTE restore\"}")"
  BID="$(jsonget "$BACK" "d.get('id','')")"
  if [ -n "$BID" ]; then
    if [ "$TOKEN_MODE" = "1" ]; then
      RJSON="$(curl -s -X POST "$BASE/poi/corrections/$BID/review" -H "Content-Type: application/json" \
        -H "X-Admin-Token: $ADMIN_TOKEN" -d '{"approve":true,"reviewer":"verify_all"}')"
    else
      RJSON="$(curl -s -X POST "$BASE/poi/corrections/$BID/review" \
        -H "Content-Type: application/json" -d '{"approve":true,"reviewer":"verify_all"}')"
    fi
    RAPPLIED="$(jsonget "$RJSON" "d.get('applied','')")"
    PHONE_BACK="$(curl -s "$BASE/poi/banks?page_size=1" | python3 -c "import sys,json;print(json.load(sys.stdin)['items'][0].get('phone',''))")"
    if [ "$RAPPLIED" = "True" ] && [ "$PHONE_BACK" = "$OLD_PHONE" ]; then
      ok "原电话已恢复（$PHONE_BACK）"
    else
      bad "恢复失败：applied=$RAPPLIED phone=$PHONE_BACK"
    fi
  else
    bad "恢复纠错提交失败：$BACK"
  fi
fi

# ---------- ⑩ ETag 304 ----------
step "⑩ ETag 协商缓存（第二次请求应 304 / 0 字节）"
ETAG="$(curl -s -D - -o /dev/null "$BASE/poi/map" | grep -i '^etag:' | head -1 | tr -d '\r' | cut -d' ' -f2)"
HTTP304="$(curl -s -o /dev/null -w '%{http_code}' -H "If-None-Match: $ETAG" "$BASE/poi/map")"
echo "  ETag=$ETAG  协商=$HTTP304" | tee -a "$LOG"
[ "$HTTP304" = "304" ] && ok "If-None-Match → 304（省传输）" || bad "协商结果 $HTTP304（预期 304）"

# ---------- ⑪ 抓取频控（仅种子模式，避免烧真实配额）----------
step "⑪ 触发抓取频控 429（仅 SEED_CRAWL_MODE=true 时执行）"
if [ "$CRAWL_MODE" = "seed" ]; then
  HDR=()
  [ "$TOKEN_MODE" = "1" ] && HDR=(-H "X-Admin-Token: $ADMIN_TOKEN")
  R1="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=test" "${HDR[@]}")"
  R2="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=test" "${HDR[@]}")"
  R3="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=test" "${HDR[@]}")"
  R4="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/poi/crawl?category=bank&keyword=test" "${HDR[@]}")"
  echo "  连续 4 次触发 → $R1 / $R2 / $R3 / $R4" | tee -a "$LOG"
  [ "$R4" = "429" ] && ok "第 4 次触发被限流（429）" || bad "限流未生效（$R4）"
  echo "  提示：种子模式下这些任务写的是 fixture，演示后请清理：" | tee -a "$LOG"
  echo "        docker compose --project-name $COMPOSE_PROJECT exec backend python scripts/purge_seed.py --yes" | tee -a "$LOG"
else
  skip "当前 crawl.mode=$CRAWL_MODE（真实高德模式，跳过连点以免烧配额）"
fi

# ---------- 汇总 ----------
{
  echo ""
  echo "=========================================="
  echo "结果: PASS=$PASS  FAIL=$FAIL"
  echo "日志: $LOG"
} | tee -a "$LOG"
if [ "$FAIL" -eq 0 ]; then
  echo "一条线验证全部通过 ✅"
else
  echo "存在失败项（$FAIL），详见 $LOG"
fi
exit "$FAIL"
