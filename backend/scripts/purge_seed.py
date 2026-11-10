#!/usr/bin/env python3
"""清理离线种子数据（source=seed）。

用途：种子模式（SEED_CRAWL_MODE=true）演示「反馈 → 审核 → 重抓 → 入库」之后，
把演示写入的种子银行 / 小区及其关联纠错删掉，避免 fixture 永久混进真实数据。
公共查询在种子模式关闭后已自动隐藏种子行（poi_service._visible），本脚本用于
把它们真正从库里移除。

用法（容器内，推荐）：
    docker compose exec backend python scripts/purge_seed.py          # 只统计
    docker compose exec backend python scripts/purge_seed.py --yes    # 真删

用法（本机，需 DATABASE_URL 指向目标库）：
    python scripts/purge_seed.py --yes

安全：只删 source='seed' 的行；真实高德数据（amap/NULL）不受影响。
"""
from __future__ import annotations

import argparse
import os
import sys

# 容器内工作目录是 /app，但直接 `python scripts/purge_seed.py` 时 sys.path[0]
# 是 scripts/，需要把后端根目录补进去才能 import app.*
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import SessionLocal  # noqa: E402
from app.services.seed_service import count_seed_rows, purge_seed_rows  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="清理 source=seed 的离线种子数据")
    parser.add_argument("--yes", action="store_true", help="确认执行删除（不加只统计）")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        before = count_seed_rows(db)
        print(f"当前种子行：banks={before['banks']} communities={before['communities']}")
        if not args.yes:
            print("未加 --yes，仅统计。确认删除请重跑并加 --yes。")
            return 0
        if not before["banks"] and not before["communities"]:
            print("没有种子行，无需清理。")
            return 0
        result = purge_seed_rows(db)
        print(f"已清理：banks={result['banks']} communities={result['communities']} "
              f"corrections={result['corrections']}（已写 data_versions 留痕）")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
