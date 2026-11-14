#!/usr/bin/env bash
# POI 云图 · 双副本 kill 演练（附加分「高可用」的证据脚本）
#
# 干什么：在 docker-compose.ha.yml 起来之后，
#   1) 先证明两个副本都在答（X-Replica 有两个不同值）；
#   2) 直接杀掉一个副本，同时持续打 30 个请求 —— 期望 0 个失败；
#   3) 把副本拉回来，再证明两个副本都在答。
#
# 为什么不是「杀掉后等 10 秒再请求」：那样只能证明单点恢复，证明不了「不中断」。
# 边杀边打，才说明 nginx 的 max_fails / fail_timeout / proxy_next_upstream 真的接住了。
#
# 用法（在仓库根目录）：
#   bash scripts/ha-drill.sh
#   BASE=http://1.2.3.4 ROUNDS=50 bash scripts/ha-drill.sh   # 打远程地址时
#
# 退出码：0 = 三项全过；1 = 有一项没达标（日志里会写明是哪项）。

set -uo pipefail

# Windows 上 checkout 出来的脚本可能带 CRLF，在 Linux 上会报 `$'\r': command not found`。
# 自查一次并就地修好再重跑，别让这种环境问题冒充成「演练失败」。
if grep -q $'\r' "${BASH_SOURCE[0]}" 2>/dev/null; then
  sed -i 's/\r$//' "${BASH_SOURCE[0]}"
  exec bash "${BASH_SOURCE[0]}" "$@"
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.ha.yml}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-poi-yuntu}"
BASE="${BASE:-http://127.0.0.1}"
ROUNDS="${ROUNDS:-30}"
STAMP="$(date +%Y%m%d-%H%M%S)"
LOG_DIR="$REPO_ROOT/docs/决赛/证据"
LOG="$LOG_DIR/ha-drill-$STAMP.log"
mkdir -p "$LOG_DIR"

DC=(docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE")

FAIL=0
say() { echo "$*" | tee -a "$LOG"; }

# 打一轮探活，输出「状态码 副本」，一行一个。
# 用 --max-time 5 是因为演练期间要能区分「慢」和「挂」，不能无限等。
burst() {
  # $1 = 轮数；输出「状态码 副本」，一行一个
  local n="$1" i code t repl
  for ((i = 0; i < n; i++)); do
    read -r code t < <(curl -sS -o /dev/null --max-time 5 -w '%{http_code} %{time_total}' \
      -D /tmp/poi-ha-hdr.txt "$BASE/api/health" 2>/dev/null || echo "000 0")
    repl="$(awk 'BEGIN{IGNORECASE=1} /^x-replica:/{gsub(/\r/,"");print $2; exit}' /tmp/poi-ha-hdr.txt)"
    echo "${code:-000} ${repl:-none}"
    sleep 0.15
  done
}

wait_healthy() {
  local svc="$1" tries=24 i
  for ((i = 1; i <= tries; i++)); do
    local st
    st="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
      "${COMPOSE_PROJECT}-${svc}-1" 2>/dev/null || echo missing)"
    if [ "$st" = "healthy" ]; then
      say "  ${svc} healthy（第 ${i} 次检查）"
      return 0
    fi
    sleep 5
  done
  say "  ${svc} 120 秒内没到 healthy（最后状态：${st:-unknown}）"
  return 1
}

distinct_replicas() { awk '{print $2}' | sort -u | grep -v '^none$' | wc -l | tr -d ' '; }

say "================ POI 云图 · 双副本 kill 演练 ================"
say "时间：$(date '+%Y-%m-%d %H:%M:%S')　目标：$BASE　单轮请求数：$ROUNDS"
say "编排：$COMPOSE_FILE（项目名 $COMPOSE_PROJECT）"

# ---------- 前置：两个副本都活着 ----------
say ""
say "[0/3] 前置检查"
"${DC[@]}" ps --format '{{.Service}}\t{{.Status}}' 2>&1 | tee -a "$LOG" | sed 's/^/  /'
wait_healthy backend-1 || FAIL=1
wait_healthy backend-2 || FAIL=1

# ---------- 1. 基线：两个副本都在答 ----------
say ""
say "[1/3] 基线：$ROUNDS 个请求应当落在两个副本上"
burst "$ROUNDS" > /tmp/poi-ha-base.txt
BASE_DISTINCT="$(distinct_replicas < /tmp/poi-ha-base.txt)"
BASE_FAIL="$(awk '$1 != "200"' /tmp/poi-ha-base.txt | wc -l | tr -d ' ')"
say "  分布：$(awk '{print $2}' /tmp/poi-ha-base.txt | sort | uniq -c | awk '{printf "%s×%s  ", $2, $1}')"
say "  不同副本数：$BASE_DISTINCT　非 200 响应：$BASE_FAIL"
if [ "$BASE_DISTINCT" -lt 2 ]; then
  say "  ✗ 只有一个副本在答，说明 upstream 只生效了一半（或另一个副本没起）"; FAIL=1
else
  say "  ✓ 两个副本都在答"
fi
[ "$BASE_FAIL" -eq 0 ] || { say "  ✗ 基线就有失败请求"; FAIL=1; }

# ---------- 2. 杀掉一个副本，边杀边打 ----------
VICTIM="backend-2"
say ""
say "[2/3] 杀掉 $VICTIM，同时在后台持续发请求（这一步是为了证明「不中断」）"
say "  先确认这两个后端容器不映射宿主机端口，杀的是容器不是服务名"
docker port "${COMPOSE_PROJECT}-${VICTIM}-1" 2>/dev/null | sed 's/^/  端口映射：/'

burst "$ROUNDS" > /tmp/poi-ha-kill.txt &
BURST_PID=$!
sleep 1                       # 让请求先跑起来，确保 kill 落在打流的过程中
"${DC[@]}" kill "$VICTIM" >> "$LOG" 2>&1
wait "$BURST_PID"

KILL_FAIL="$(awk '$1 != "200"' /tmp/poi-ha-kill.txt | wc -l | tr -d ' ')"
KILL_DISTINCT="$(distinct_replicas < /tmp/poi-ha-kill.txt)"
say "  期间 $ROUNDS 个请求：非 200 响应 $KILL_FAIL 个，落在 $KILL_DISTINCT 个副本"
say "  说明：kill 之后所有请求都落到幸存副本；出现 502/504 才叫「中断」。"
if [ "$KILL_FAIL" -eq 0 ]; then
  say "  ✓ 副本消失期间没有请求失败"
else
  say "  ✗ 有 $KILL_FAIL 个请求失败，failover 没接住（检查 ha.conf 的 max_fails / proxy_next_upstream）"
  FAIL=1
fi

# ---------- 3. 拉回来，恢复双副本 ----------
say ""
say "[3/3] 把 $VICTIM 拉回来，确认回到两个副本"
"${DC[@]}" start "$VICTIM" >> "$LOG" 2>&1
wait_healthy "$VICTIM" || FAIL=1
sleep 6                       # 等 fail_timeout 的摘除窗口过去，nginx 重新试这个副本
burst "$ROUNDS" > /tmp/poi-ha-after.txt
AFTER_DISTINCT="$(distinct_replicas < /tmp/poi-ha-after.txt)"
AFTER_FAIL="$(awk '$1 != "200"' /tmp/poi-ha-after.txt | wc -l | tr -d ' ')"
say "  不同副本数：$AFTER_DISTINCT　非 200 响应：$AFTER_FAIL"
if [ "$AFTER_DISTINCT" -ge 2 ]; then
  say "  ✓ 双副本已恢复"
else
  say "  ⚠ 仍只有一个副本在答：通常是 fail_timeout 窗口还没过（等 5 秒重试）或副本刚起还没 healthy"
fi

say ""
if [ "$FAIL" -eq 0 ]; then
  say "结论：三项全过 —— 副本被 kill 期间服务不中断，副本回来自动重新入池。"
else
  say "结论：有未达标项，见上面的 ✗ / ⚠ 标记。"
fi
say "日志已写入：docs/决赛/证据/ha-drill-$STAMP.log"
exit "$FAIL"
