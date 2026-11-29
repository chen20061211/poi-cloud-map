#!/usr/bin/env bash
# POI 云图 · 备份与恢复演练（pg_dump → 恢复到临时库 → 比对行数 → 清理）
#
# 为什么要在决赛前演练一次：备份文件「生成成功」和「能恢复」是两件不同的事。
# 只 pg_dump 出 100MB 文件、从不 pg_restore 过，等于把灾难恢复押在一条没跑过的命令上。
# 这里把完整链条跑一遍，并且**在另一个库里恢复**，绝不碰线上库。
#
# 用法（仓库根目录）：
#   bash scripts/pg-backup-restore.sh                       # 单副本 compose
#   COMPOSE_FILE=docker-compose.ha.yml bash scripts/pg-backup-restore.sh
#
# 退出码：0 = 备份与恢复都通过、行数一致；1 = 任一环节失败。

set -uo pipefail

if grep -q $'\r' "${BASH_SOURCE[0]}" 2>/dev/null; then
  sed -i 's/\r$//' "${BASH_SOURCE[0]}"
  exec bash "${BASH_SOURCE[0]}" "$@"
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# ============ 项目名安全处理（2026-11-29 事故后加固）============
# 本脚本操作线上单副本（docker-compose.yml），项目名默认是目录名（如 message-hub）。
# 之前硬编码 poi-yuntu 与实际不符；这里改为：默认从目录名推断，可用 COMPOSE_PROJECT 覆盖，
# 但绝不接受 COMPOSE_PROJECT_NAME 环境变量的隐式覆盖（它曾导致 HA 演练误删线上）。
# 注意：本脚本只做 pg_dump/pg_restore 读与临时库操作，不做任何 down/rm，天然安全。
unset COMPOSE_PROJECT_NAME 2>/dev/null || true

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
# 线上项目名：优先环境变量 COMPOSE_PROJECT，其次目录名（与 docker compose 默认一致）
COMPOSE_PROJECT="${COMPOSE_PROJECT:-$(basename "$REPO_ROOT")}"
DB_SERVICE="${DB_SERVICE:-db}"
# 从 .env 读库名/口令，读不到就用 compose 里的默认值
if [ -f .env ]; then set -a; . ./.env; set +a; fi
PG_USER="${POSTGRES_USER:-postgres}"
PG_DB="${POSTGRES_DB:-messagehub}"

STAMP="$(date +%Y%m%d-%H%M%S)"
LOG_DIR="$REPO_ROOT/docs/决赛/证据"
LOG="$LOG_DIR/pg-restore-$STAMP.log"
DUMP_DIR="$REPO_ROOT/.backup_db"
TMP_DB="poi_restore_check_${STAMP//-/_}"
mkdir -p "$LOG_DIR" "$DUMP_DIR"

DC=(docker compose --project-name "$COMPOSE_PROJECT" -f "$COMPOSE_FILE")
FAIL=0
say() { echo "$*" | tee -a "$LOG"; }

# 在 db 容器里跑 psql / pg_dump（-T 关掉 TTY 分配，输出才能被管道接住）
psql_q() { "${DC[@]}" exec -T "$DB_SERVICE" psql -U "$PG_USER" -d "$1" -Atc "$2" 2>/dev/null; }

count_rows() { psql_q "$1" "select count(*) from $2"; }

say "================ POI 云图 · 备份与恢复演练 ================"
say "时间：$(date '+%Y-%m-%d %H:%M:%S')　库：$PG_DB　用户：$PG_USER"

# ---------- 0. 前置：数据库在跑、连通 ----------
say ""
say "[0/5] 前置检查"
if [ "$(psql_q "$PG_DB" 'select 1')" != "1" ]; then
  say "  ✗ 连不上库 $PG_DB（先 docker compose up -d，等 db healthy）"
  exit 1
fi
say "  ✓ 数据库可连"

# ---------- 1. 备份 ----------
say ""
say "[1/5] pg_dump（custom 格式 -Fc，支持按表恢复与压缩）"
DUMP="$DUMP_DIR/${PG_DB}_${STAMP}.dump"
START=$(date +%s)
if "${DC[@]}" exec -T "$DB_SERVICE" pg_dump -U "$PG_USER" -d "$PG_DB" -Fc > "$DUMP" 2>>"$LOG"; then
  COST=$(( $(date +%s) - START ))
  SIZE="$(du -h "$DUMP" | awk '{print $1}')"
  say "  ✓ 备份完成：$(basename "$DUMP")　$SIZE　耗时 ${COST}s"
else
  say "  ✗ pg_dump 失败"; exit 1
fi

# 备份文件非空是最低要求：一次静默失败的 dump 会是 0 字节
[ -s "$DUMP" ] || { say "  ✗ 备份文件是空的"; exit 1; }
# pg_restore -l 能列出归档目录，说明它不是截断的半个文件
if "${DC[@]}" exec -T "$DB_SERVICE" pg_restore -l > /dev/null 2>&1 < "$DUMP"; then
  TABLES_LISTED="$("${DC[@]}" exec -T "$DB_SERVICE" pg_restore -l < "$DUMP" 2>/dev/null | grep -c 'TABLE DATA' || true)"
  say "  归档目录可读，含 $TABLES_LISTED 个表的 TABLE DATA 段（截断的文件这里就会失败）"
else
  say "  ✗ 归档文件不可读"; FAIL=1
fi

# ---------- 2. 记录源库行数 ----------
say ""
say "[2/5] 记录源库行数"
declare -A SRC
for t in banks communities query_logs; do
  SRC[$t]="$(count_rows "$PG_DB" "$t")"
  say "  $t = ${SRC[$t]}"
done

# ---------- 3. 恢复到临时库 ----------
say ""
say "[3/5] 新建临时库 $TMP_DB 并恢复（绝不写回 $PG_DB）"
psql_q postgres "drop database if exists $TMP_DB" > /dev/null
if [ "$(psql_q postgres "create database $TMP_DB")" != "CREATE DATABASE" ]; then
  say "  ✗ 建临时库失败"; exit 1
fi
# --no-owner：临时库不建原 owner 角色；--no-acl 同理，避免恢复被角色权限卡住
if "${DC[@]}" exec -T "$DB_SERVICE" pg_restore -U "$PG_USER" -d "$TMP_DB" --no-owner --no-acl < "$DUMP" 2>>"$LOG"; then
  say "  ✓ 恢复完成"
else
  # pg_restore 对「已存在的对象」会给非零退出码，但数据通常已恢复；
  # 所以这里不直接判失败，交给第 4 步的行数比对来裁决。
  say "  ⚠ pg_restore 报了警告（详见日志），继续用行数比对判断是否真的恢复成功"
fi

# ---------- 4. 行数比对 ----------
say ""
say "[4/5] 行数比对（源库 vs 恢复库）"
for t in banks communities query_logs; do
  REST="$(count_rows "$TMP_DB" "$t")"
  if [ "${SRC[$t]}" = "$REST" ]; then
    say "  ✓ $t：${SRC[$t]} = $REST"
  else
    say "  ✗ $t：源 ${SRC[$t]} ≠ 恢复 $REST"
    FAIL=1
  fi
done

# 顺带验一下 PostGIS 扩展在恢复库里也还在（空间查询依赖它）
EXT="$(psql_q "$TMP_DB" "select count(*) from pg_extension where extname='postgis'")"
if [ "$EXT" = "1" ]; then
  say "  ✓ postgis 扩展在恢复库中可用"
else
  say "  ⚠ 恢复库里没有 postgis 扩展（若备份来自单机版，需在建库后 CREATE EXTENSION postgis）"
fi

# ---------- 5. 清理 ----------
say ""
say "[5/5] 清理临时库（备份文件保留，用于真实恢复时使用）"
psql_q postgres "drop database if exists $TMP_DB" > /dev/null && say "  ✓ 临时库已删除"
say "  备份文件：$DUMP"

say ""
if [ "$FAIL" -eq 0 ]; then
  say "结论：备份可用、恢复后行数一致 —— 这份 dump 在真出事时能顶上去。"
else
  say "结论：有未达标项，见上面的 ✗ 标记。"
fi
say "日志已写入：docs/决赛/证据/pg-restore-$STAMP.log"
exit "$FAIL"
