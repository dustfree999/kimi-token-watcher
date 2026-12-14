#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""稳定性、并发隔离与本机安全回归验证。

覆盖 v1.2.1 新增修复：
  T1 脏标记与按需落库：save_state(force=False) 空闲跳过、有变更落库并清零 DIRTY，
     重复指纹记录不误置 DIRTY；
  T2 session_meta 刷新隔离：_refresh_kimi_session_meta 保留 zcode:/dsh: 外部源标题；
  T3 collector_dsh._fix_title：GBK/UTF-8 乱码恢复不抛 TypeError；
  T4 open_local_dir 跨平台命令分发：darwin -> open，linux -> xdg-open；
  T5 /api/open 安全门禁：GET -> 405、缺自定义头 -> 403、跨站 Origin -> 403、
     合法本机同源 POST + X-Kimi-Watcher: 1 -> 200。

安全：state.DB_FILE 指向临时目录，绝不读写生产 data.db；不弹出系统目录窗口。
运行：python tests/verify_stability.py
"""

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import aggregate
import collector
import collector_dsh
import server
import state

TMP = tempfile.mkdtemp(prefix="kimi_stability_")
state.DB_FILE = os.path.join(TMP, "state.db")
state.SESSION_ROOT = os.path.join(TMP, "sessions")
os.makedirs(state.SESSION_ROOT, exist_ok=True)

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


try:
    print("T1: 脏标记与按需落库")
    state.STATE["days"].clear()
    state.STATE["recent"].clear()
    state.SEEN_USAGE.clear()
    state.SEEN_USAGE_G.clear()
    state.DIRTY = False
    check("空闲时 save_state(force=False) 直接跳过", state.save_state(force=False) is False)
    check("空闲跳过后未创建空库", not os.path.exists(state.DB_FILE))

    rec = {
        "time": int(time.time() * 1000),
        "session_id": "session_t1",
        "model": "k3",
        "scope": "main",
        "source": "kimi",
        "src": "t1/wire.jsonl",
        "usage": {"inputOther": 100, "inputCacheRead": 20, "inputCacheCreation": 0, "output": 50},
    }
    aggregate.apply_record(rec)
    check("新记录置位 DIRTY", state.DIRTY is True)
    check("有变更时 save_state(force=False) 执行写库", state.save_state(force=False) is True)
    check("落库成功后 DIRTY 清零", state.DIRTY is False)
    check("落库后 data.db 已生成", os.path.exists(state.DB_FILE))

    aggregate.apply_record(rec)  # 同指纹重复记录
    check("重复记录不误置 DIRTY", state.DIRTY is False)

    print("T2: session_meta 刷新保留外部源条目")
    state.STATE["session_meta"] = {
        "zcode:abc": {"title": "ZCode 会话", "cwd": "/tmp/z", "is_custom": False},
        "dsh:xyz": {"title": "DSH 会话", "cwd": "/tmp/d", "is_custom": False},
        "old_kimi": {"title": "已删除的 kimi 会话"},
    }
    sess_dir = os.path.join(state.SESSION_ROOT, "proj", "session_1234abcd")
    os.makedirs(sess_dir, exist_ok=True)
    with open(os.path.join(sess_dir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"title": "新 Kimi 会话", "cwd": "/tmp/k"}, fh)
    collector._refresh_kimi_session_meta()
    meta = state.STATE["session_meta"]
    check("保留 zcode 会话标题", "zcode:abc" in meta and meta["zcode:abc"]["title"] == "ZCode 会话")
    check("保留 dsh 会话标题", "dsh:xyz" in meta and meta["dsh:xyz"]["title"] == "DSH 会话")
    check("写入新 kimi 会话标题", "session_1234abcd" in meta and meta["session_1234abcd"]["title"] == "新 Kimi 会话")
    check("清理已消失的 kimi 旧条目", "old_kimi" not in meta)

    print("T3: collector_dsh._fix_title 乱码修复无 TypeError")
    mojibake = "测试标题".encode("gbk").decode("latin-1")
    fixed = collector_dsh._fix_title(mojibake)
    check("GBK 乱码正确恢复为中文", fixed == "测试标题", repr(fixed))
    check("正常中文原样保留", collector_dsh._fix_title("正常中文") == "正常中文")

    print("T4: open_local_dir 跨平台命令分发")
    calls = []
    orig_popen = server.subprocess.Popen
    orig_os_name = server.os.name
    orig_platform = server.sys.platform
    try:
        server.subprocess.Popen = lambda cmd, *a, **kw: calls.append(cmd)
        server.os.name = "posix"
        server.sys.platform = "darwin"
        server.open_local_dir("/tmp/mac-dir")
        server.sys.platform = "linux"
        server.open_local_dir("/tmp/linux-dir")
    finally:
        server.subprocess.Popen = orig_popen
        server.os.name = orig_os_name
        server.sys.platform = orig_platform
    check("macOS 使用 open", calls[:1] == [["open", "/tmp/mac-dir"]], repr(calls))
    check("Linux 使用 xdg-open", calls[1:2] == [["xdg-open", "/tmp/linux-dir"]], repr(calls))

    print("T5: /api/open 安全门禁（仅同源 POST + 自定义头）")
    opened = []
    orig_open_local_dir = server.open_local_dir
    server.open_local_dir = lambda target: opened.append(target)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = httpd.server_port
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        def req(method, path, headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, headers=headers or {})
            r = c.getresponse()
            body = r.read().decode("utf-8", errors="replace")
            c.close()
            return r.status, body

        st, _ = req("GET", "/api/open?source=kimi")
        check("GET /api/open 返回 405", st == 405, str(st))

        st, _ = req("POST", "/api/open?source=kimi")
        check("缺 X-Kimi-Watcher 头返回 403", st == 403, str(st))

        st, _ = req("POST", "/api/open?source=kimi", {
            "X-Kimi-Watcher": "1",
            "Origin": "https://evil.example",
        })
        check("跨站 Origin 返回 403", st == 403, str(st))

        st, body = req("POST", "/api/open?source=kimi", {
            "X-Kimi-Watcher": "1",
            "Origin": f"http://127.0.0.1:{port}",
        })
        check("合法同源 POST 返回 200", st == 200 and json.loads(body).get("ok") is True, f"{st} {body}")
        check("仅合法请求触发目录打开", opened == [state.SESSION_ROOT], repr(opened))
    finally:
        httpd.shutdown()
        httpd.server_close()
        server.open_local_dir = orig_open_local_dir

    print(f"\n结果: {PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
