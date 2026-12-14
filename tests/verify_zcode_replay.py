#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归验证：zcode 水位回退触发的整表重放不得重复计数。

背景（2026-09-10 事故）：zcode 会周期性清理 model_usage 行（含最大 rowid 行），
collector_zcode._fetch 的水位守卫检测到 max_rowid <= 水位后把水位重置为 0、
整表重放；重放依赖 ("ext", "zcode:<rowid>", ...) 指纹去重，但 ext 指纹按来源
容量裁剪（EXT_FP_KEEP），一旦表行数超过保留量，重放时被裁剪指纹的行被当作
新行重复计数并加回其原始日期 —— 30 天虚增 ~2000 亿 tokens（真实约 1.2k 次/天，
虚增后单日显示 18 万次）。

本测试在真实默认 EXT_FP_KEEP 下构造「表行数 > 指纹保留量 + 水位回退 + 重放 +
rowid 复用插入新行」场景，断言：
  1) 重放前后日聚合 calls 不变（已计数行被指纹挡住）；
  2) rowid 复用的新行照常计数（守卫重置的价值所在）；
  3) 无采集告警。

运行：python tests/verify_zcode_replay.py
"""

import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import state
import collector_zcode
from collector_zcode import scan_once

TMP = tempfile.mkdtemp(prefix="zcode_replay_")
state.DB_FILE = os.path.join(TMP, "state.db")          # 隔离，绝不写真实 data.db
collector_zcode.DB_PATH = os.path.join(TMP, "zcode.sqlite")

N = 8500        # 高于旧默认 EXT_FP_KEEP(5000)、低于新默认(50000)：复现生产表规模
TOP_DEL = 60    # 模拟 zcode 清理最大 rowid 的行（生产观察到水位 8996 > max_rowid 8936）

now_ms = int(time.time() * 1000)
con = sqlite3.connect(collector_zcode.DB_PATH)
con.execute("""CREATE TABLE model_usage (
    status TEXT, session_id TEXT, model_id TEXT, input_tokens INTEGER,
    output_tokens INTEGER, cache_creation_input_tokens INTEGER,
    cache_read_input_tokens INTEGER, started_at INTEGER, completed_at INTEGER,
    turn_id TEXT, logical_request_id TEXT, error_type TEXT, error_code TEXT,
    error_message TEXT, query_source TEXT, assistant_message_id TEXT,
    parent_user_message_id TEXT)""")
rows = []
for i in range(1, N + 1):
    ts = now_ms - (86400 * 1000 if i <= N // 2 else 0) + i  # 错开毫秒数，跨两天
    rows.append(("completed", f"s{i % 7}", "deepseek-v4-flash", 100, 50, 0, 1000,
                 ts - 1000, ts, f"t{i}", f"r{i}", None, None, None, "main", None, None))
con.executemany(
    "INSERT INTO model_usage VALUES (" + ",".join("?" * 17) + ")", rows)
con.commit()
con.close()


def zcode_totals():
    calls = tokens = 0
    for s in state.STATE["days"].values():
        z = (s.get("by_source") or {}).get("zcode")
        if z:
            calls += z.get("calls") or 0
            tokens += ((z.get("inputOther") or 0) + (z.get("inputCacheRead") or 0)
                       + (z.get("inputCacheCreation") or 0) + (z.get("output") or 0))
    return calls, tokens


# 首次扫描：全量入库（first_batch 重放）
scan_once()
c1, t1 = zcode_totals()
assert c1 == N, f"首次扫描应计数 {N} 行，实际 {c1}"

# 生产节奏：collector_loop 每 30s 触发一次 prune_seen，ext 桶按容量裁剪
state.prune_seen(force=True)

# 模拟 zcode 清理最大 rowid 行 + 插入新行（rowid 复用被删行的低位段，低于水位；
# token 值与旧行不同，确保指纹唯一、不受「同 rowid 同 token」可忽略误判影响）
con = sqlite3.connect(collector_zcode.DB_PATH)
con.execute("DELETE FROM model_usage WHERE rowid > ?", (N - TOP_DEL,))
ts_new = now_ms + 1
con.execute(
    "INSERT INTO model_usage VALUES (" + ",".join("?" * 17) + ")",
    ("completed", "sX", "deepseek-v4-flash", 111, 222, 0, 333, ts_new - 1000, ts_new,
     "tNew", "rNew", None, None, None, "main", None, None))
con.commit()
con.close()

# 再次扫描：max_rowid <= 水位 → 守卫重置水位整表重放。
# 正确行为：8500 行旧记录全部被指纹挡住，仅新行 +1 → calls == N+1
scan_once()
c2, t2 = zcode_totals()
assert c2 == N + 1, (
    f"重放重复计数！calls {c1} -> {c2}（虚增 {c2 - c1 - 1} 条，"
    f"tokens {t1} -> {t2}）。EXT_FP_KEEP={state.EXT_FP_KEEP} 小于表行数 {N}，"
    f"被裁剪指纹的行在重放时被重复计数")
assert t2 == t1 + 555, (
    f"tokens 增量应仅为新行的 555（inputOther=max(111-333,0)=0 + 缓存读 333 "
    f"+ 输出 222），实际 {t2 - t1}")

assert not state.STATE["scan_errors"], f"出现采集告警: {state.STATE['scan_errors']}"

print(f"OK: 重放不重复计数（{c1} -> {c2}，恰 +1 新行），tokens 稳定"
      f"（{t1} -> {t2}），EXT_FP_KEEP={state.EXT_FP_KEEP} 覆盖表行数 {N}")
