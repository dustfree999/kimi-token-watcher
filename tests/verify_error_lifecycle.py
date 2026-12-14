#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集告警生命周期回归验证。

背景（2026-09-12 事故）：截图上「采集告警」横幅（[zcode] row 3149: MemoryError /
db read failed: disk I/O error）无法关闭且每天重现。根因四层：
  1) add_error 只给不以 "[" 开头的消息加时间戳，而采集器消息带 "[zcode]" 前缀，
     存库条目无时间戳；
  2) _is_error_stale 依赖 "[YYYY-MM-DD HH:MM]" 前缀判定过期，无时间戳的条目
     解析失败被保守保留 → 永不过期，且随 meta 持久化、重启复活；
  3) 过期判定只在下一条新告警到达（add_error）时执行，无新告警时旧告警一直
     显示；load_state / build_response 都不做过期过滤；
  4) 前端横幅每 2 秒重绘且没有关闭按钮。

本测试断言：
  T1 add_error 对任何消息（含 "[zcode] ..." 前缀）都带 "[YYYY-MM-DD HH:MM] " 时间戳；
  T2 空消息不写入；同内容重复告警不产生多条（带时间戳前缀归一后比较）；
  T3 旧格式（无时间戳）条目视为无法判断时龄的陈旧告警，一律视为过期；
  T4 超过 24h 的带时间戳条目过期；24h 内保留；
  T5 active_errors() 只返回未过期条目（server 读取层兜底，不依赖新告警触发）；
  T6 load_state 恢复存档时丢弃过期/旧格式条目（重启不再复活）。

安全：state.DB_FILE 指向临时目录，绝不读写生产 data.db。
运行：python tests/verify_error_lifecycle.py
"""

import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import state

TMP = tempfile.mkdtemp(prefix="err_lifecycle_")
state.DB_FILE = os.path.join(TMP, "state.db")

PASS = 0
FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {extra}")


def stamp_of(entry):
    """取条目的 [YYYY-MM-DD HH:MM] 前缀，无则返回 None。"""
    if entry.startswith("[") and len(entry) >= 17:
        try:
            time.strptime(entry[1:17], "%Y-%m-%d %H:%M")
            return entry[1:17]
        except ValueError:
            return None
    return None


print("T1: add_error 对带 [source] 前缀的消息也必须加时间戳")
state.STATE["scan_errors"] = []
state.add_error("[zcode] db read failed: disk I/O error")
e = state.STATE["scan_errors"][-1]
check("带前缀消息有时间戳", stamp_of(e) is not None, repr(e))
check("前缀完整保留", "[zcode]" in e, repr(e))
old_entry = "[zcode] db read failed: disk I/O error"  # 修复前存档里的旧格式条目（无时间戳）

print("T2: 空消息不写入 / 同内容不重复堆积")
state.STATE["scan_errors"] = []
state.add_error("")
state.add_error("   ")
check("空/空白消息不写入", len(state.STATE["scan_errors"]) == 0,
      repr(state.STATE["scan_errors"]))
state.add_error("[zcode] row 3149: MemoryError")
state.add_error("[zcode] row 3149: MemoryError")
state.add_error("[zcode] row 3149: MemoryError")
check("同内容 3 次只留 1 条", len(state.STATE["scan_errors"]) == 1,
      repr(state.STATE["scan_errors"]))

print("T3: 旧格式（无时间戳）条目视为陈旧 → 过期")
now = time.time()
check("无时间戳条目过期", state._is_error_stale(old_entry, now),
      repr(old_entry))

print("T4: 24h 过期窗口")
fresh_ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(now - 2 * 3600))
fresh = f"[{fresh_ts}] [oai] line: TestError: boom"
stale_ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(now - 25 * 3600))
stale = f"[{stale_ts}] save: something broke"
check("25h 前的条目过期", state._is_error_stale(stale, now), stale)
check("24h 内的条目保留", not state._is_error_stale(fresh, now), fresh)
# 用真实当前时间写入再判定：刚写入的绝不能被判过期
state.STATE["scan_errors"] = []
state.add_error("fresh entry")
check("刚写入的条目不过期",
      not state._is_error_stale(state.STATE["scan_errors"][-1], time.time()))

print("T5: active_errors() 读取层过滤（不依赖新告警触发）")
state.STATE["scan_errors"] = [
    stale,          # 25h 前 → 应过滤
    old_entry,      # 旧格式无时间戳 → 应过滤
    fresh,          # 2h 前 → 应保留
]
act = state.active_errors()
check("过期条目被过滤", stale not in act, repr(act))
check("旧格式条目被过滤", old_entry not in act, repr(act))
check("24h 内条目保留", fresh in act, repr(act))
# 空列表不报错
state.STATE["scan_errors"] = []
check("空列表安全", state.active_errors() == [])

print("T6: load_state 恢复时丢弃过期/旧格式存档告警")
state.STATE["scan_errors"] = []
state.add_error("[zcode] will vanish")          # 当前时间写入
keep = list(state.STATE["scan_errors"])
legacy = ["[zcode] row 3149: MemoryError: ",       # 旧格式无时间戳
          "[zcode] db read failed: disk I/O error",
          "plain old format"]
state.STATE["scan_errors"] = legacy + keep
state.save_state()
state.STATE["scan_errors"] = []
state.load_state()
errs = state.STATE["scan_errors"]
check("旧格式条目启动时清除", not any(e2 in errs for e2 in legacy), repr(errs))
check("新写入条目启动后保留", all(e2 in errs for e2 in keep), repr(errs))

print()
print(f"结果: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
