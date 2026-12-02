#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lab7 上位机自测脚本（只用标准库）。

    python tools/test_api.py --base http://127.0.0.1:18765 \
        --event-port 18766 --bridge-port 19000

覆盖：/api/data 字段与 stale 计算、/api/sync 202/ok/acks/409、/api/health、
404、favicon、网页关键元素、8766 事件流、9000 串口桥原始字节。
"""

import argparse
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print("[%s] %-46s %s" % (mark, name, detail))
    return bool(condition)


def get_json(base, path, timeout=3.0):
    req = urllib.request.Request(base + path, headers={"Cache-Control": "no-store"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def post_json(base, path, timeout=5.0):
    req = urllib.request.Request(
        base + path,
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def http_get_text(base, path, timeout=3.0):
    with urllib.request.urlopen(base + path, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8")


def wait_sync_done(base, request_id, timeout=3.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        _, data = get_json(base, "/api/data")
        last = data.get("sync") or {}
        if last.get("id") == request_id and last.get("state") in (
            "ok",
            "invalid",
            "timeout",
            "no_link",
            "error",
        ):
            return last
        time.sleep(0.05)
    return last


def test_data(base):
    status, data = get_json(base, "/api/data")
    check("GET /api/data 状态码 200", status == 200, "status=%s" % status)
    expected = {
        "ok",
        "now",
        "server_ts",
        "connected",
        "port",
        "baud",
        "simulated",
        "stale",
        "age_s",
        "stale_after_s",
        "sample",
        "history",
        "stats",
        "sync",
    }
    check("GET /api/data 顶层字段齐全", expected.issubset(data.keys()),
          "缺少 %s" % sorted(expected - data.keys()))
    sample = data.get("sample") or {}
    sample_fields = {
        "seq",
        "temp",
        "humi",
        "status",
        "valid",
        "device_date",
        "device_time",
        "received_at",
        "received_ts",
    }
    check("sample 字段齐全", sample_fields.issubset(sample.keys()),
          "缺少 %s" % sorted(sample_fields - sample.keys()))
    stats = data.get("stats") or {}
    check("stats 字段齐全",
          {"env", "err", "acks", "reconnects", "bytes"}.issubset(stats.keys()),
          str(sorted(stats.keys())))
    check("sample.valid 为 true", sample.get("valid") is True)
    check("sample.status 为 OK", sample.get("status") == "OK")
    check("history 恰好 180 条（--seed-history 180）", len(data.get("history") or []) == 180,
          "len=%d" % len(data.get("history") or []))
    history = data.get("history") or []
    if history:
        first, last = history[0], history[-1]
        check("history 点字段齐全",
              set(first.keys()) == {"ts", "seq", "temp", "humi"},
              str(sorted(first.keys())))
        check("history 按时间递增", all(
            history[i]["ts"] <= history[i + 1]["ts"] for i in range(len(history) - 1)))
        check("history seq 连续", all(
            history[i + 1]["seq"] == history[i]["seq"] + 1
            for i in range(len(history) - 1)))
    check("seed 后 stale=false", data.get("stale") is False,
          "stale=%s age_s=%s" % (data.get("stale"), data.get("age_s")))
    age = data.get("age_s")
    check("age_s 与 2.1 s 采样周期相符", age is not None and 0.0 <= age <= 3.6,
          "age_s=%r" % age)
    check("stale_after_s == 7", data.get("stale_after_s") == 7)
    check("simulated == true", data.get("simulated") is True)
    check("connected == true", data.get("connected") is True)
    check("port == SIM", data.get("port") == "SIM", "port=%r" % data.get("port"))

    # 中文不被转义（ensure_ascii=False）
    with urllib.request.urlopen(base + "/api/data", timeout=3) as response:
        raw = response.read().decode("utf-8")
    check("JSON 未使用 \\u 转义（ensure_ascii=False）", "\\u" not in raw,
          "转义出现 %d 次" % raw.count("\\u"))
    return data


def test_sync(base, label):
    status, body = post_json(base, "/api/sync")
    check("%s POST /api/sync 返回 202" % label, status == 202, "status=%s body=%s" % (status, body))
    check("%s 202 响应字段" % label,
          body.get("ok") is True and body.get("queued") is True and isinstance(body.get("request_id"), int),
          str(body))
    request_id = body.get("request_id")
    result = wait_sync_done(base, request_id, timeout=3.0)
    check("%s 3 秒内到达 ok" % label, result.get("state") == "ok", "state=%r" % (result or {}).get("state"))
    check("%s acks == 8" % label, (result or {}).get("acks") == 8, "acks=%r" % (result or {}).get("acks"))
    device_time = (result or {}).get("device_time") or ""
    check("%s device_time 格式 YYYY-MM-DD HH:MM:SS" % label,
          len(device_time) == 19 and device_time[10] == " ",
          device_time)
    check("%s message 说明已确认" % label,
          "已确认" in ((result or {}).get("message") or ""),
          (result or {}).get("message"))
    check("%s finished_at 非空" % label, bool((result or {}).get("finished_at")),
          str((result or {}).get("finished_at")))
    with urllib.request.urlopen(base + "/api/data", timeout=3) as response:
        raw = response.read().decode("utf-8")
    check("%s 中文消息以 UTF-8 原样返回" % label,
          "开发板已确认校时成功" in raw and "\\u" not in raw,
          "含转义：%s" % ("\\u" in raw))
    return request_id


def test_busy(base):
    """并发两次 POST：一个 202，一个 409。"""
    codes = []

    def fire():
        status, body = post_json(base, "/api/sync")
        codes.append((status, body))

    threads = [threading.Thread(target=fire) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    statuses = sorted(code for code, _ in codes)
    check("并发校时出现 409 busy", 409 in statuses and 202 in statuses, str(statuses))
    busy = [body for code, body in codes if code == 409]
    check("409 响应体 error=busy", busy and busy[0].get("error") == "busy", str(busy))
    # 等这轮结束，避免影响后续
    deadline = time.time() + 4
    while time.time() < deadline:
        _, data = get_json(base, "/api/data")
        if (data.get("sync") or {}).get("state") not in ("queued", "running"):
            break
        time.sleep(0.1)


def test_misc(base):
    status, body = get_json(base, "/api/health")
    check("GET /api/health", status == 200 and body.get("ok") is True, str(body))

    try:
        with urllib.request.urlopen(base + "/nope", timeout=3) as response:
            code = response.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    check("GET /nope 返回 404", code == 404, "status=%s" % code)

    with urllib.request.urlopen(base + "/favicon.ico", timeout=3) as response:
        check("GET /favicon.ico 返回 204", response.status == 204, "status=%s" % response.status)

    status, html = http_get_text(base, "/")
    check("GET / 返回 200", status == 200)
    for marker in ("trend-canvas", "temp-value", "humi-value", "sync-btn",
                   "status-text", "stat-received", "stat-seq", "stat-sensor",
                   "stat-age", "samples-count", "temp-spark", "humi-spark"):
        check("页面包含 id=%s" % marker, ('id="%s"' % marker) in html)
    check("页面无外部依赖", "http://" not in html and "https://" not in html,
          "外部 URL：%d 处" % (html.count("http://") + html.count("https://")))
    check("页面含中文标题", "感知此刻的环境" in html)
    for label, needle in (
        ("深色背景 #070d18", "#070d18"),
        ("温度色 #4fe0c8", "#4fe0c8"),
        ("湿度色 #6ea8ff", "#6ea8ff"),
        ("等宽数字 tabular-nums", "tabular-nums"),
        ("viewBox/宽度 480 居中", "max-width: 480px"),
        ("iOS 安全区", "safe-area-inset-bottom"),
        ("toFixed(1)", "toFixed(1)"),
        ("使用 textContent 而非 innerHTML", "textContent"),
        ("每秒轮询", "window.setTimeout(loop, 1000)"),
        ("缓存禁用", "cache: 'no-store'"),
        ("状态文案 已断开", "已断开"),
        ("状态文案 数据过期", "数据过期"),
        ("状态文案 等待数据", "等待数据"),
        ("状态文案 采集异常", "采集异常"),
        ("校时成功文案", "开发板已确认校时成功"),
        ("校时失败文案 invalid", "校时被拒绝"),
        ("无法连接上位机提示", "无法连接上位机"),
        ("页脚 SERIAL TO WEB", "SERIAL TO WEB"),
        ("环境趋势标题", "环境趋势"),
        ("双曲线绘制函数 drawTrend", "function drawTrend"),
        ("迷你曲线绘制函数 drawSpark", "function drawSpark"),
    ):
        check("页面包含 %s" % label, needle in html)
    check("页面不使用 innerHTML", "innerHTML" not in html,
          "innerHTML 出现 %d 次" % html.count("innerHTML"))


def test_events(host, port, timeout=6.0):
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    buffer = b""
    hello = None
    lines = []
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and len(lines) < 3:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buffer += chunk
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                if not raw.strip():
                    continue
                item = json.loads(raw.decode("utf-8"))
                if item.get("type") == "HELLO":
                    hello = item
                else:
                    lines.append(item)
    finally:
        sock.close()
    check("8766 首行是 HELLO", hello is not None, str(hello))
    check("8766 HELLO 声明事件类型", bool(hello and hello.get("events")), str(hello))
    check("8766 收到 ≥1 条事件", len(lines) >= 1, "lines=%d" % len(lines))
    if lines:
        item = lines[0]
        check("8766 事件字段 t/type/line",
              set(("t", "type", "line")).issubset(item.keys()), str(sorted(item.keys())))
        print("       事件示例：%s" % json.dumps(lines[0], ensure_ascii=False))
    return lines


def test_bridge(host, port, timeout=6.0):
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    data = b""
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and b"ENV" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    text = data.decode("ascii", "replace")
    check("9000 收到原始串口字节", "ENV," in text, text.strip().splitlines()[:1])
    return text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:18765")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--event-port", type=int, default=18766)
    parser.add_argument("--bridge-port", type=int, default=19000)
    parser.add_argument("--skip-sync", action="store_true")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    try:
        test_data(base)
        test_misc(base)
        if not args.skip_sync:
            test_sync(base, "第一次")
            test_sync(base, "第二次")
            test_busy(base)
        test_events(args.host, args.event_port)
        test_bridge(args.host, args.bridge_port)
    except Exception as exc:  # noqa: BLE001
        check("脚本异常", False, repr(exc))
        raise

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print("\n== 汇总：%d/%d 通过 ==" % (passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
