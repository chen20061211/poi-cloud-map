#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一页纸三模式 + 基准脚本的自测（纯标准库）。

    python -m unittest -v test_report_modes.py

锁定几条决赛材料红线：human 不伪造、automated 不冒充真人、demo 不能覆盖正稿、
基准日志来自真实 HTTP 请求（本地临时 mock 服务，不碰线上）。
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import make_user_report as m
import run_task_benchmark as b

HERE = Path(__file__).resolve().parent


class _MockHandler(BaseHTTPRequestHandler):
    """只用于自测的最小服务：返回固定结构，404 分支模拟初赛版本缺新接口。"""

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: dict):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.endswith("/stats/freshness") or path.endswith("/stats/closed-loop"):
            return self._send(404, {"detail": "Not Found"})
        if path.endswith("/search"):
            return self._send(200, [{"id": 1, "name": "测试支行"}])
        if path.endswith("/banks"):
            return self._send(200, {"total": 1, "page": 1, "items": [
                {"id": 1, "name": "测试支行", "phone": "0755-1234"}]})
        if path.endswith("/communities"):
            return self._send(200, {"total": 0, "page": 1, "items": []})
        if path.endswith("/stats/bank-density"):
            return self._send(200, {"items": [{"district": "南山区", "count": 3}]})
        if path.endswith("/corrections"):
            return self._send(200, {"items": []})
        return self._send(404, {"detail": "unknown"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.endswith("/corrections"):
            return self._send(200, {"id": 99, "status": "pending",
                                   "ai_suggestion": "规则引擎", "ai_source": "rules"})
        if "/review" in parsed.path:
            return self._send(200, {"id": 99, "status": "rejected", "applied": False})
        return self._send(404, {"detail": "unknown"})


class HumanModeTests(unittest.TestCase):
    def test_empty_csv_never_invents_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            report = m.build_report(Path(d), 10, 30)
        self.assertIn("不得用于答辩", report)
        self.assertIn("0 位", report)
        self.assertIn("0 条", report)
        self.assertIn("不得用演示样例数字填写本表", report)

    def test_example_rows_ignored_and_metrics_computed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / m.CORRECTIONS_CSV).write_text(
                "participant_id,submitted_at,target_type,poi_name,field,old_value,new_value,"
                "is_real_observation,status,reviewed_at,note\n"
                "P001,2026-11-21 10:00,bank,甲,phone,1,2,是,approved,2026-11-21 10:30,\n"
                "P001,2026-11-21 10:05,bank,乙,business_hours,a,b,是,rejected,2026-11-21 10:15,\n"
                "EXAMPLE,2026-11-21 11:00,bank,示例,phone,1,2,是,approved,2026-11-21 11:30,\n",
                encoding="utf-8")
            (p / m.EXPERIENCE_CSV).write_text(
                "participant_id,test_date,seconds_spent,query_success,correction_count,"
                "stuck_step,ease_score,comment\n"
                "P001,2026-11-21,150,是,2,无,4,\n", encoding="utf-8")
            report = m.build_report(p, 1, 2)
        self.assertIn("纠错表 1 行", report)  # EXAMPLE 被忽略
        self.assertIn("审核通过率 | 50.0%", report)
        self.assertIn("20.0 分钟", report)  # (30 + 10) / 2
        self.assertIn("真实观察条数 | 2", report)
        self.assertIn("参与人数 | 1", report)


class AutomatedModeTests(unittest.TestCase):
    def _write_log(self, p: Path):
        rows = [
            ("BOT-001", "search", 200, 1, 10.0, 0),
            ("BOT-001", "freshness", 404, 0, 8.0, 0),
            ("BOT-001", "correction_review", 0, -1, 0.0, 0),
            ("BOT-002", "search", 200, 1, 30.0, 0),
            ("BOT-002", "freshness", 404, 0, 20.0, 0),
            ("BOT-002", "correction_review", 0, -1, 0.0, 0),
        ]
        with (p / m.BENCHMARK_CSV).open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["run_id", "step", "started_at", "duration_ms",
                        "http_status", "ok", "result_count", "detail"])
            for rid, step, status, ok, ms, cnt in rows:
                w.writerow([rid, step, "2026-11-13 20:00:00", ms, status, ok, cnt, ""])

    def test_no_log_is_not_usable(self):
        with tempfile.TemporaryDirectory() as d:
            report = m.build_automated_report(Path(d), 20)
        self.assertIn("不得用于答辩", report)
        self.assertIn("尚未运行任何自动化任务", report)

    def test_metrics_and_no_fake_user_claims(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            self._write_log(p)
            report = m.build_automated_report(p, 2)
        self.assertIn("共执行 **2 轮**", report)
        self.assertIn("步骤成功率 **50.0%**", report)  # 2 成功 / 4 尝试，跳过不算
        self.assertIn("`freshness`", report)  # 404 被如实点名
        self.assertIn("初赛版本上不存在", report)
        self.assertIn("主观易用性评分", report)
        self.assertIn("| 参与人数 | **N/A**", report)
        self.assertIn("| 易用性评分 | **N/A**", report)
        self.assertNotIn("位同学真实使用", report)
        self.assertNotIn("用户满意度均分", report)
        self.assertNotIn("本次共 **2 位**", report)
        # 「请了 N 位用户」只应出现在警示句里，不能出现在结论数字里
        self.assertIn("**不要**把它改成「我们请了 N 位用户」", report)

    def test_demo_is_watermarked_everywhere(self):
        report = m.build_demo_report()
        self.assertGreaterEqual(report.count("样例数据 · 全部数字为编造"), 3)
        self.assertIn("禁止用于答辩", report)
        self.assertIn("不编造主观指标", report)

    def test_demo_cannot_overwrite_official_files(self):
        for target in sorted(m.PROTECTED_OUTPUTS):
            with self.subTest(target=target):
                proc = subprocess.run(
                    [sys.executable, str(HERE / "make_user_report.py"),
                     "--mode", "demo", "--output", target],
                    capture_output=True, text=True, cwd=str(HERE))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("禁止写入正式输出文件", proc.stderr)
        proc = subprocess.run(
            [sys.executable, str(HERE / "make_user_report.py"),
             "--mode", "human", "--output", m.DEMO_OUTPUT],
            capture_output=True, text=True, cwd=str(HERE))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("禁止写入样例文件", proc.stderr)


class BenchmarkScriptTests(unittest.TestCase):
    def test_real_http_calls_produce_the_log(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with tempfile.TemporaryDirectory() as d:
                proc = subprocess.run(
                    [sys.executable, str(HERE / "run_task_benchmark.py"),
                     "--base-url", base, "--rounds", "2",
                     "--with-corrections", "--with-review",
                     "--admin-token", "selftest-token", "--output-dir", d],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                rows = m.read_benchmark(Path(d) / m.BENCHMARK_CSV)
                summary = json.loads((Path(d) / b.SUMMARY_JSON).read_text(encoding="utf-8"))
                # PREP 探测 + 2 轮 × 9 步 = 19 条，全部来自真实 HTTP 请求
                self.assertEqual(len(rows), 19)
                freshness = [r for r in rows if r["step"] == "freshness"]
                self.assertEqual(len(freshness), 2)
                self.assertTrue(all(r["status_i"] == 404 and r["ok_i"] == 0
                                   for r in freshness))
                submits = [r for r in rows if r["step"] == "correction_submit"]
                self.assertTrue(all(r["ok_i"] == 1 for r in submits))
                reviews = [r for r in rows if r["step"] == "correction_review"]
                self.assertTrue(all(r["ok_i"] == 1 for r in reviews))
                self.assertTrue(all(r["ms"] >= 0 for r in rows))
                self.assertTrue(summary["executor"].startswith("automated script"))
                self.assertIn("非真人", summary["executor"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_readonly_default_never_writes_corrections(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with tempfile.TemporaryDirectory() as d:
                subprocess.run(
                    [sys.executable, str(HERE / "run_task_benchmark.py"),
                     "--base-url", base, "--rounds", "1", "--output-dir", d],
                    capture_output=True, text=True, timeout=60)
                rows = m.read_benchmark(Path(d) / m.BENCHMARK_CSV)
                submits = [r for r in rows if r["step"] == "correction_submit"]
                # 只读模式下这两步记为 skipped(-1)，不伪造成功
                self.assertEqual(len(submits), 0)
                skipped = [r for r in rows if r["ok_i"] == -1]
                self.assertEqual(len(skipped), 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
