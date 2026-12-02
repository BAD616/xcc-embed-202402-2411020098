#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lab7 协议单元测试（不依赖串口，直接驱动模块内部对象）。

    python tools/test_protocol.py

覆盖：
1. ``AppState.seed_history``：180 条历史、seq 连续、sample 为最后一点、
   received_ts = now-2 且 stale=False；
2. 虚拟开发板下行协议：0xFF 探测（边界 / 残帧）、合法 7 字节帧（含闰年 2 月 29）、
   非法帧（月份 13、非闰年 2 月 29、秒 60）→ 逐字节 ACK 与 TIME 行；
3. ``validate_time_fields`` 的闰年规则。
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import lab7_host as host  # noqa: E402

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))
    print("[%s] %-52s %s" % ("PASS" if condition else "FAIL", name, detail))


class Collector:
    """收集虚拟板上行的所有行，并回灌到 AppState（模拟真实链路）。"""

    def __init__(self, state):
        self.state = state
        self.lines = []

    def __call__(self, chunk):
        self.state.stats["bytes"] += len(chunk)
        for raw in chunk.decode("ascii", "replace").split("\r\n"):
            if raw:
                self.lines.append(raw)
                self.state.handle_line(raw)


def new_board(scenario="normal"):
    state = host.AppState("SIM", 115200, True)
    state.connected = True
    logger = host.Logger(verbose=False)
    collector = Collector(state)
    board = host.VirtualBoard(scenario, collector, state, logger)
    return state, board, collector


def test_seed():
    state = host.AppState("SIM", 115200, True)
    state.connected = True
    state.seed_history(180)
    payload = state.data_payload()
    history = payload["history"]
    check("seed history 长度 180", len(history) == 180, "len=%d" % len(history))
    check("seed seq 从 1 连续到 180",
          history[0]["seq"] == 1 and history[-1]["seq"] == 180,
          "%s..%s" % (history[0]["seq"], history[-1]["seq"]))
    check("seed 相邻点间隔约 2.1 s",
          all(abs((history[i + 1]["ts"] - history[i]["ts"]) - 2.1) < 0.01
              for i in range(len(history) - 1)))
    check("seed 后 sample.valid", payload["sample"]["valid"] is True)
    check("seed 后 sample.seq = 180", payload["sample"]["seq"] == 180,
          str(payload["sample"]["seq"]))
    age = payload["age_s"]
    check("seed 后 age_s≈2（received_ts=now-2）",
          age is not None and 1.9 <= age <= 2.6, "age_s=%r" % age)
    check("seed 后 stale=False", payload["stale"] is False)
    check("seed 后 stats.env=180", payload["stats"]["env"] == 180,
          str(payload["stats"]["env"]))
    check("seed 后 received_at 与 received_ts 一致",
          payload["sample"]["received_at"]
          == time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(payload["sample"]["received_ts"])))


def test_probe():
    state, board, out = new_board()
    board.feed(b"\xff")
    check("0xFF 边界探测只回 ACK",
          out.lines == ["ACK,1"], str(out.lines))
    out.lines.clear()
    board.feed(bytes([0x1A, 0x0C]))       # 半帧 -> ACK,2 ACK,3
    board.feed(b"\xff")                   # 探测：ACK,4 + 丢弃残帧提示
    check("0xFF 丢弃残帧后补 TIME,INVALID,PROBE",
          out.lines == ["ACK,2", "ACK,3", "ACK,4", "TIME,INVALID,PROBE"],
          str(out.lines))


def test_valid_frame():
    state, board, out = new_board()
    frame = bytes([0x1A, 0x0C, 0x01, 0x02, 0x10, 0x14, 0x07])  # 2026-12-01 周二 16:20:07
    base = board.ack_count
    board.feed(frame)
    acks = [line for line in out.lines if line.startswith("ACK,")]
    time_lines = [line for line in out.lines if line.startswith("TIME,")]
    check("合法帧逐字节回 7 条 ACK", len(acks) == 7, "acks=%d" % len(acks))
    check("合法帧 ACK 计数连续",
          [int(line.split(",")[1]) for line in acks]
          == list(range(base + 1, base + 8)), str(acks))
    check("合法帧回 TIME,OK", time_lines == ["TIME,OK,2026-12-01,16:20:07,2"],
          str(time_lines))
    check("虚拟板时钟被写入 2026-12-01 16:20:07",
          board.device_now().strftime("%Y-%m-%d %H:%M:%S") == "2026-12-01 16:20:07",
          board.device_now().strftime("%Y-%m-%d %H:%M:%S"))


def test_invalid_frames():
    cases = [
        ("月份 13", bytes([0x1A, 0x0D, 0x01, 0x02, 0x10, 0x14, 0x07])),
        ("非闰年 2 月 29", bytes([0x1A, 0x02, 0x1D, 0x06, 0x10, 0x14, 0x07])),
        ("秒 60", bytes([0x1A, 0x0C, 0x01, 0x02, 0x10, 0x14, 0x3C])),
        ("星期 8", bytes([0x1A, 0x0C, 0x01, 0x08, 0x10, 0x14, 0x07])),
        ("空帧全 0xFF 后剩 6 字节", bytes([0xFF] * 6)),
    ]
    for label, frame in cases:
        state, board, out = new_board()
        board.feed(frame)
        time_lines = [line for line in out.lines if line.startswith("TIME,")]
        acks = [line for line in out.lines if line.startswith("ACK,")]
        if label.startswith("空帧"):
            # 6 个 0xFF：不产生 TIME,INVALID,FIELD，但每次探测都 ACK
            check("%s：0xFF 探测不误报 FIELD" % label,
                  time_lines == [] and len(acks) == 6,
                  "%s / %d acks" % (time_lines, len(acks)))
            continue
        check("%s → TIME,INVALID,FIELD" % label,
              time_lines == ["TIME,INVALID,FIELD"], str(time_lines))
        check("%s → 7 条 ACK" % label, len(acks) == 7, "acks=%d" % len(acks))
        check("%s → 原时钟未改（未写入 synced_clock）" % label,
              board.synced_clock is None, str(board.synced_clock))


def test_leap_year():
    check("validate: 2024-02-29 合法",
          host.validate_time_fields([24, 2, 29, 4, 12, 0, 0]) is None)
    check("validate: 2026-02-29 非法",
          host.validate_time_fields([26, 2, 29, 7, 12, 0, 0]) is not None,
          str(host.validate_time_fields([26, 2, 29, 7, 12, 0, 0])))
    check("validate: 2000-02-29 合法（400 年闰）",
          host.validate_time_fields([0, 2, 29, 2, 12, 0, 0]) is None)
    check("validate: 2100-02-29 非法（百年不闰）",
          host.validate_time_fields([100, 2, 29, 1, 12, 0, 0]) is not None)


def test_err_semantics():
    state, board, _ = new_board()
    state.handle_line("ENV,7,20.8,63.0,OK,2026-12-01,16:20:03")
    first = state.data_payload()["sample"]
    time.sleep(0.05)
    state.handle_line("ERR,8,TIMEOUT,2026-12-01,16:20:05")
    payload = state.data_payload()
    second = payload["sample"]
    check("ERR 不改 temp/humi", (first["temp"], first["humi"]) == (second["temp"], second["humi"]))
    check("ERR 不改 received_ts", first["received_ts"] == second["received_ts"])
    check("ERR 把 status 改为错误码", second["status"] == "TIMEOUT", str(second["status"]))
    check("ERR 后 stats.err=1", payload["stats"]["err"] == 1, str(payload["stats"]))
    check("ERR 后 history 不追加", len(payload["history"]) == 1,
          "len=%d" % len(payload["history"]))


def main():
    test_seed()
    test_probe()
    test_valid_frame()
    test_invalid_frames()
    test_leap_year()
    test_err_semantics()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print("\n== 汇总：%d/%d 通过 ==" % (passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
