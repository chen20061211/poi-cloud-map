#!/usr/bin/env python3
"""从 git HEAD 生成「源代码初版」离线快照 zip。

用途：初赛提交 `04_源代码/源码快照_<short>.zip` 必须与仓库当前 HEAD 一致。
早前快照停在 `83202af`（116 项单测），而线上证据已是 138 项、仓库 `main` 为 144 项——本脚本按白名单
从指定提交导出，保证「快照 == 仓库 HEAD」，与线上证据基线的测试数差异在材料里如实注明。

用法（仓库根目录）：
    python scripts/make_source_snapshot.py                 # 用 HEAD
    python scripts/make_source_snapshot.py --rev 83202af   # 指定提交
    python scripts/make_source_snapshot.py --out ../x.zip  # 指定输出

白名单与排除规则见 INCLUDE_PREFIXES / EXCLUDE_PARTS；不会包含：
  .git 历史、docs/（设计文档与证据单独提交）、node_modules、dist、.env（含密钥）、
  根目录的比赛设计文档与提交包。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from pathlib import Path

INCLUDE_PREFIXES = (
    "README.md", "docker-compose.yml", "deploy.sh", "deploy-offline.sh",
    "clean.sh", ".env.example",
    "backend/", "frontend/", "db/", "scripts/",
)

EXCLUDE_PARTS = (
    "/node_modules/", "/dist/", "/__pycache__/", "/.pytest_cache/",
    "/.ds_store",
)

DEFAULT_OUT = Path("初赛提交_2026-11-20/04_源代码")


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def list_files(rev: str) -> list[str]:
    raw = git("ls-tree", "-r", "--name-only", rev).decode("utf-8")
    out = []
    for path in raw.splitlines():
        low = path.lower()
        if not path.startswith(INCLUDE_PREFIXES):
            continue
        if any(part in f"/{low}" for part in EXCLUDE_PARTS):
            continue
        if path.rsplit("/", 1)[-1] == ".env":
            continue
        if path.endswith("~") or path.endswith(".pyc"):
            continue
        out.append(path)
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", default="HEAD", help="提交号，默认 HEAD")
    ap.add_argument("--out", default=None, help="输出目录或 zip 路径")
    args = ap.parse_args()

    rev = git("rev-parse", "--short", args.rev).decode().strip()
    files = list_files(args.rev)
    if not files:
        print("没有匹配白名单的文件，检查 INCLUDE_PREFIXES 或 rev", file=sys.stderr)
        return 1

    if args.out:
        out = Path(args.out)
        if out.suffix.lower() != ".zip":
            out = out / f"源码快照_{rev}.zip"
    else:
        DEFAULT_OUT.mkdir(parents=True, exist_ok=True)
        out = DEFAULT_OUT / f"源码快照_{rev}.zip"

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            blob = git("show", f"{args.rev}:{path}")
            zf.writestr(path, blob)

    size_kb = out.stat().st_size / 1024
    print(f"rev={rev}  files={len(files)}  size={size_kb:.0f} KB  -> {out}")
    leaked = [p for p in files if p.endswith(".env")]
    if leaked:
        print(f"警告：产物包含疑似密钥文件 {leaked}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
