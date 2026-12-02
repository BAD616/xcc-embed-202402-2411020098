#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lab7 上位机：STM32 环境监测串口 <-> HTTP / 事件流 / TCP 串口桥。

协议契约见同级目录 PROTOCOL.md（v1.0），本文件不改变任何消息格式。

常用命令
--------
    python lab7_host.py --list
    python lab7_host.py --port COM5
    python lab7_host.py --port COM5 --baud 115200 --http-port 8765
    python lab7_host.py --simulate --seed-history 180
    python lab7_host.py --simulate --scenario stale
    python lab7_host.py --port COM5 --inject "1A 0C 01 02 10 14 07"
    python lab7_host.py --port COM5 --probe

真实串口需要 pyserial：python -m pip install pyserial
--simulate 模式只用标准库，不导入 pyserial。
"""

import argparse
import collections
import datetime
import json
import math
import os
import socket
import socketserver
import struct
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

try:  # 仅真实串口需要；模拟模式绝不导入
    import serial  # type: ignore
    from serial.tools import list_ports as serial_list_ports  # type: ignore

    HAVE_SERIAL = True
except Exception:  # noqa: BLE001 - 任何导入失败都视为缺失
    serial = None  # type: ignore
    serial_list_ports = None  # type: ignore
    HAVE_SERIAL = False

VERSION = "1.0"
APP_NAME = "Lab7 上位机"
TIME_FMT = "%Y-%m-%d %H:%M:%S"
HISTORY_MAX = 180
STALE_AFTER_S = 7.0
DEFAULT_HTTP_PORT = 8765
DEFAULT_EVENT_PORT = 8766
DEFAULT_BRIDGE_PORT = 9000
DEFAULT_BAUD = 115200

# 校时流程时间参数（严格按 PROTOCOL.md 3.2）
PROBE_ACK_TIMEOUT = 0.8
FRAME_ACK_TIMEOUT = 3.0
FRAME_ACK_EXPECTED = 8  # 1 个探测字节 + 7 个数据字节
DRAIN_WINDOW = 0.1
RECONNECT_INTERVAL = 2.0

# Windows 的 SO_REUSEADDR 语义允许两个进程同时绑定同一端口（会静默抢端口，
# 端口占用完全报不出来），因此 Windows 上改用独占绑定，占用时立即可见。
ALLOW_REUSE_ADDRESS = os.name != "nt"

ERR_CODES = ("TIMEOUT", "WIDTH", "CHECKSUM")
WEBSITE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

_stop_event = threading.Event()

# 实验要求统一使用北京时间；这里显式按 UTC+8 计算，不依赖电脑系统时区，
# 这样即使上位机跑在 UTC 或其它时区的电脑/分区上，开发板收到的也是北京时间。
BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))


def bj_datetime(ts: Optional[float] = None) -> datetime.datetime:
    """返回北京时间（UTC+8）的 naive datetime。"""
    if ts is None:
        ts = time.time()
    return datetime.datetime.fromtimestamp(ts, BEIJING_TZ).replace(tzinfo=None)


def bj_localtime(ts: Optional[float] = None) -> time.struct_time:
    """返回北京时间对应的 struct_time，可直接交给 time.strftime。"""
    return bj_datetime(ts).timetuple()


def bj_str(fmt: str = TIME_FMT, ts: Optional[float] = None) -> str:
    return time.strftime(fmt, bj_localtime(ts))


# ---------------------------------------------------------------------------
# 时间与日志
# ---------------------------------------------------------------------------
def now_str() -> str:
    return bj_str(TIME_FMT)


def ts_str(moment: time.struct_time) -> str:
    return time.strftime(TIME_FMT, moment)


class Logger:
    """控制台（HH:MM:SS 前缀）+ 可选文件日志。"""

    def __init__(self, verbose: bool = False, path: Optional[str] = None) -> None:
        self.verbose = verbose
        self.path = path
        self._lock = threading.Lock()
        self._file = None
        if path:
            try:
                self._file = open(path, "a", encoding="utf-8")
            except OSError as exc:
                print("[%s] 无法打开日志文件 %s: %s" % (bj_str("%H:%M:%S"), path, exc))
                self._file = None

    def log(self, message: str, level: str = "INFO") -> None:
        stamp = bj_str("%H:%M:%S")
        line = "[%s] %s%s" % (stamp, "" if level == "INFO" else "[%s] " % level, message)
        with self._lock:
            try:
                print(line, flush=True)
            except Exception:  # noqa: BLE001 - Windows 控制台编码异常
                pass
            if self._file is not None:
                try:
                    self._file.write("%s %s\n" % (bj_str(TIME_FMT), line))
                    self._file.flush()
                except Exception:  # noqa: BLE001
                    pass

    def debug(self, message: str) -> None:
        if self.verbose:
            self.log(message, level="DEBUG")

    def warn(self, message: str) -> None:
        self.log(message, level="WARN")

    def error(self, message: str) -> None:
        self.log(message, level="ERROR")

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                finally:
                    self._file = None


# ---------------------------------------------------------------------------
# 帧构造与校验（与固件规则一致）
# ---------------------------------------------------------------------------
def is_leap_year(year: int) -> bool:
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(month: int, year: int) -> int:
    if month == 2 and is_leap_year(year):
        return 29
    return _DAYS[month - 1]


def validate_time_fields(fields: List[int]) -> Optional[str]:
    """按固件规则校验 7 个字段，返回中文错误说明或 None。"""
    year, month, day, week, hour, minute, second = fields
    problems: List[str] = []
    if not 0 <= year <= 99:
        problems.append("年 %d 不在 0..99" % year)
    if not 1 <= month <= 12:
        problems.append("月 %d 不在 1..12" % month)
    if 1 <= month <= 12:
        limit = days_in_month(month, 2000 + year)
        if not 1 <= day <= limit:
            problems.append("日 %d 不在 1..%d" % (day, limit))
    if not 1 <= week <= 7:
        problems.append("星期 %d 不在 1..7" % week)
    if not 0 <= hour <= 23:
        problems.append("时 %d 不在 0..23" % hour)
    if not 0 <= minute <= 59:
        problems.append("分 %d 不在 0..59" % minute)
    if not 0 <= second <= 59:
        problems.append("秒 %d 不在 0..59" % second)
    return "，".join(problems) if problems else None


def build_time_frame(moment: datetime.datetime) -> bytes:
    """把电脑本地时间组包为 7 字节（年%100, 月, 日, isoweekday, 时, 分, 秒）。"""
    return bytes(
        [
            moment.year % 100,
            moment.month,
            moment.day,
            moment.isoweekday(),
            moment.hour,
            moment.minute,
            moment.second,
        ]
    )


def parse_hex_bytes(text: str) -> bytes:
    cleaned = text.replace(",", " ").replace("-", " ").replace("0x", " ").replace("0X", " ")
    parts = [p for p in cleaned.split() if p]
    if not parts:
        raise ValueError("没有可发送的字节")
    values = []
    for part in parts:
        try:
            value = int(part, 16)
        except ValueError:
            raise ValueError("不是合法的十六进制字节: %r" % part) from None
        if not 0 <= value <= 0xFF:
            raise ValueError("字节超出 0x00..0xFF: %r" % part)
        values.append(value)
    return bytes(values)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
def _empty_sample() -> Dict[str, Any]:
    return {
        "seq": None,
        "temp": None,
        "humi": None,
        "status": "WAIT",
        "valid": False,
        "device_date": None,
        "device_time": None,
        "received_at": None,
        "received_ts": None,
    }


def _empty_sync() -> Dict[str, Any]:
    return {
        "id": 0,
        "state": "idle",
        "message": "",
        "pc_time": None,
        "device_time": None,
        "acks": 0,
        "finished_at": None,
    }


class AppState:
    """所有共享状态；任何读写都在 self.lock 内完成。"""

    def __init__(self, port_name: str, baud: int, simulated: bool) -> None:
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()  # 保证下行字节不交错
        self.port_name = port_name
        self.baud = baud
        self.simulated = simulated
        self.connected = False
        self.started_at = time.time()
        self.last_error: Optional[str] = None

        self.sample: Dict[str, Any] = _empty_sample()
        self.sensor_status: str = "WAIT"
        self.history: Deque[Dict[str, Any]] = collections.deque(maxlen=HISTORY_MAX)
        self.stats = {"env": 0, "err": 0, "acks": 0, "reconnects": 0, "bytes": 0}
        self.last_ack: Optional[int] = None
        self.device_ready = False
        self.sync: Dict[str, Any] = _empty_sync()
        self.last_lines: Deque[str] = collections.deque(maxlen=8)

        # 串口 / 虚拟串口句柄由 main 注入
        self.serial: Any = None
        self.board: Optional["VirtualBoard"] = None
        self.sync_busy = threading.Event()
        self.sync_busy.set()  # set 表示空闲
        self.logger: Optional[Logger] = None
        # HostRuntime 注入：把每一行同时送进校时队列和 8766 事件流
        self.on_line = None

    # -- 日志 --------------------------------------------------------------
    def log(self, message: str, level: str = "INFO") -> None:
        if self.logger is not None:
            self.logger.log(message, level)

    # -- 上行行处理 --------------------------------------------------------
    def handle_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        with self.lock:
            self.last_lines.append(text)
        parts = text.split(",")
        kind = parts[0].strip().upper()

        if kind == "ENV":
            self._on_env(parts)
        elif kind == "ERR":
            self._on_err(parts)
        elif kind == "ACK":
            self._on_ack(parts)
        elif kind == "TIME":
            self._on_time(parts)
        elif kind == "READY":
            with self.lock:
                self.device_ready = True
            self.log("设备就绪：%s" % text)
        else:
            self.log("未知上行行：%s" % text, level="WARN")

        # 原始行队列（校时窗口）与 8766 事件流都吃同一份行
        callback = self.on_line
        if callback is not None:
            try:
                callback(text)
            except Exception as exc:  # noqa: BLE001 - 回调故障不影响解析
                self.log("行回调失败：%s" % exc, level="WARN")

    def _on_env(self, parts: List[str]) -> None:
        if len(parts) < 7:
            self.log("ENV 字段不足：%s" % ",".join(parts), level="WARN")
            return
        try:
            seq = int(parts[1])
            temp = float(parts[2])
            humi = float(parts[3])
        except ValueError:
            self.log("ENV 数值非法：%s" % ",".join(parts), level="WARN")
            return
        status = parts[4].strip().upper() or "OK"
        date_text = parts[5].strip()
        time_text = parts[6].strip()
        received_ts = time.time()
        received_at = time.strftime(TIME_FMT, bj_localtime(received_ts))

        with self.lock:
            self.sample = {
                "seq": seq,
                "temp": temp,
                "humi": humi,
                "status": status,
                "valid": True,
                "device_date": date_text,
                "device_time": time_text,
                "received_at": received_at,
                "received_ts": received_ts,
            }
            self.history.append({"ts": received_ts, "seq": seq, "temp": temp, "humi": humi})
            self.sensor_status = status
            self.stats["env"] += 1
        self.log("ENV seq=%d temp=%.1f humi=%.1f" % (seq, temp, humi))

    def _on_err(self, parts: List[str]) -> None:
        code = parts[2].strip().upper() if len(parts) > 2 else "ERROR"
        with self.lock:
            # 只改 status 与 last_error，不改 numeric sample / received_ts
            self.sensor_status = code
            self.stats["err"] += 1
            self.last_error = code
        self.log("ERR 采样失败：%s" % code, level="WARN")

    def _on_ack(self, parts: List[str]) -> None:
        if len(parts) < 2:
            return
        try:
            count = int(parts[1])
        except ValueError:
            return
        with self.lock:
            self.last_ack = count
            self.stats["acks"] += 1

    def _on_time(self, parts: List[str]) -> None:
        self.log("TIME：%s" % ",".join(parts))

    # -- 历史预填 ----------------------------------------------------------
    def seed_history(self, count: int) -> None:
        count = max(0, count)
        base = time.time() - count * 2.1
        now = time.time()
        for index in range(count):
            ts = base + index * 2.1
            temp, humi = simulated_curve(ts - self.started_at)
            sample = {
                "seq": index + 1,
                "temp": temp,
                "humi": humi,
                "status": "OK",
                "valid": True,
                "device_date": time.strftime("%Y-%m-%d", bj_localtime(ts)),
                "device_time": time.strftime("%H:%M:%S", bj_localtime(ts)),
                "received_at": time.strftime(TIME_FMT, bj_localtime(ts)),
                "received_ts": ts,
            }
            with self.lock:
                self.history.append({"ts": ts, "seq": index + 1, "temp": temp, "humi": humi})
                self.sample = sample
                self.sensor_status = "OK"
                self.stats["env"] = count
        # 最后一个预填点就是“当前样本”：接收时间按 2 秒前计，其余间隔保持 2.1 s
        with self.lock:
            self.sample["received_ts"] = now - 2.0
            self.sample["received_at"] = time.strftime(
                TIME_FMT, bj_localtime(now - 2.0)
            )

    # -- 对外快照 ----------------------------------------------------------
    def data_payload(self) -> Dict[str, Any]:
        with self.lock:
            sample = dict(self.sample)
            history = [dict(point) for point in self.history]
            stats = dict(self.stats)
            sync = dict(self.sync)
            sensor_status = self.sensor_status
            last_error = self.last_error
            connected = self.connected
            device_ready = self.device_ready

        request_ts = time.time()
        if sample["valid"] and sample["received_ts"] is not None:
            age = max(0.0, request_ts - float(sample["received_ts"]))
            stale = age > STALE_AFTER_S
            age_s: Optional[float] = round(age, 3)
        else:
            stale = True
            age_s = None

        # status 记录最近一次 DHT 结果：ERR 时体现错误码（数值保持最后一次有效值）
        sample["status"] = sensor_status
        if not sample["valid"]:
            sample["status"] = sensor_status

        return {
            "ok": True,
            "now": time.strftime(TIME_FMT, bj_localtime(request_ts)),
            "server_ts": round(request_ts, 3),
            "connected": bool(connected),
            "port": self.port_name,
            "baud": self.baud,
            "simulated": bool(self.simulated),
            "stale": bool(stale),
            "age_s": age_s,
            "stale_after_s": int(STALE_AFTER_S),
            "sample": sample,
            "history": history,
            "stats": stats,
            "sync": sync,
            "device_ready": device_ready,
            "last_error": last_error,
            "version": VERSION,
        }

    # -- 同步请求 ----------------------------------------------------------
    def snapshot_sync(self) -> Dict[str, Any]:
        with self.lock:
            return dict(self.sync)

    def ack_counter(self) -> int:
        """已收到的 ACK 行总数（校时用它做“本次新增 ACK”的基线）。"""
        with self.lock:
            return int(self.stats["acks"])


def simulated_curve(elapsed: float) -> Tuple[float, float]:
    """虚拟开发板的平滑温湿度曲线（一位小数）。"""
    temp = 20.0 + 2.0 * math.sin(elapsed * 0.55)
    humi = 60.0 + 8.0 * math.sin(elapsed * 0.37 + 0.9)
    return round(temp, 1), round(humi, 1)


# ---------------------------------------------------------------------------
# 虚拟开发板（模拟模式）
# ---------------------------------------------------------------------------
class VirtualBoard:
    """严格重现固件协议的虚拟板：READY / ENV / ERR / ACK / TIME。

    上行通过 ``on_bytes`` 回调交给 Host 的同一套解析流程。
    """

    def __init__(self, scenario: str, on_bytes, state: AppState, logger: Logger) -> None:
        self.scenario = scenario
        self.on_bytes = on_bytes
        self.state = state
        self.logger = logger
        self.boot_ts = time.time()
        self.lock = threading.RLock()
        self.ack_count = 0
        self.pos = 0
        self.frame = bytearray(7)
        self.seq = 0
        self.sample_index = 0
        self.samples_sent = 0
        self.thread: Optional[threading.Thread] = None
        self.running = True
        self.clock_offset = 0.0  # 校时写入后维护的偏移（秒）
        self.synced_clock: Optional[datetime.datetime] = None

    # -- 时钟 --------------------------------------------------------------
    def device_now(self) -> datetime.datetime:
        with self.lock:
            if self.synced_clock is not None:
                return self.synced_clock + datetime.timedelta(
                    seconds=time.time() - self.synced_base
                )
        return bj_datetime()

    def _emit(self, line: str) -> None:
        self.on_bytes((line + "\r\n").encode("ascii", "replace"))

    # -- 生命周期 ----------------------------------------------------------
    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="virtual-board", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        if self.thread is not None:
            self.thread.join(timeout=2.0)

    def _run(self) -> None:
        # 启动 0.3 s 后 READY
        self._sleep_until(self.boot_ts + 0.3)
        if not self.running:
            return
        self._emit("READY,LAB7,1.0")
        # 上电 2.1 s 后开始每 2.1 s 一次采样
        next_sample = self.boot_ts + 2.1
        while self.running:
            self._sleep_until(next_sample)
            if not self.running:
                return
            self._sample()
            next_sample += 2.1

    def _sleep_until(self, target: float) -> None:
        while self.running:
            delay = target - time.time()
            if delay <= 0:
                return
            time.sleep(min(delay, 0.05))

    def _sample(self) -> None:
        with self.lock:
            self.seq += 1
            seq = self.seq
            self.sample_index += 1
            index = self.sample_index
            scenario = self.scenario
            self.samples_sent += 1
            sent = self.samples_sent
            device_time = self.device_now()

        if scenario == "flapping":
            # 每 15 s 断开 2 s，断开期间不产生任何上行
            phase = (time.time() - self.boot_ts) % 15.0
            if 13.0 <= phase < 15.0:
                return

        if scenario == "stale" and sent > 5:
            return

        if scenario == "error" and index % 3 == 0:
            self._emit(
                "ERR,%d,TIMEOUT,%s,%s"
                % (seq, device_time.strftime("%Y-%m-%d"), device_time.strftime("%H:%M:%S"))
            )
            return

        elapsed = time.time() - self.boot_ts
        temp, humi = simulated_curve(elapsed)
        self._emit(
            "ENV,%d,%.1f,%.1f,OK,%s,%s"
            % (
                seq,
                temp,
                humi,
                device_time.strftime("%Y-%m-%d"),
                device_time.strftime("%H:%M:%S"),
            )
        )

    # -- 下行字节 ----------------------------------------------------------
    def feed(self, data: bytes) -> None:
        for byte in data:
            self._on_byte(byte)

    def _on_byte(self, byte: int) -> None:
        if byte == 0xFF:
            with self.lock:
                self.ack_count = (self.ack_count + 1) & 0xFFFFFFFF
                count = self.ack_count
                had_partial = self.pos > 0
                self.pos = 0
            self._emit("ACK,%d" % count)
            if had_partial:
                self._emit("TIME,INVALID,PROBE")
            return

        with self.lock:
            self.ack_count = (self.ack_count + 1) & 0xFFFFFFFF
            count = self.ack_count
            if self.pos < 7:
                self.frame[self.pos] = byte
                self.pos += 1
            full = self.pos >= 7
            fields = list(self.frame) if full else []
            if full:
                self.pos = 0
        self._emit("ACK,%d" % count)
        if not full:
            return

        problem = validate_time_fields(fields)
        if problem is not None:
            self._emit("TIME,INVALID,FIELD")
            self.logger.debug("虚拟板拒绝校时帧：%s" % problem)
            return

        year, month, day, week, hour, minute, second = fields
        moment = datetime.datetime(2000 + year, month, day, hour, minute, second)
        with self.lock:
            self.synced_clock = moment
            self.synced_base = time.time()
        self._emit(
            "TIME,OK,%s,%s,%d"
            % (moment.strftime("%Y-%m-%d"), moment.strftime("%H:%M:%S"), week)
        )


# ---------------------------------------------------------------------------
# 串口读取（真实 / 虚拟共用一套按字节组行逻辑）
# ---------------------------------------------------------------------------
def dispatch_chunk(callback: Optional[Callable[[bytes], None]], chunk: bytes) -> None:
    """把原始字节交给串口桥广播；回调异常不外泄。"""
    if callback is None:
        return
    try:
        callback(chunk)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()


def dispatch_line(
    callback: Optional[Callable[[str], None]], state: "AppState", text: str
) -> None:
    """把一条完整行交给上层（HostRuntime.on_line）或退回默认处理。"""
    if callback is None:
        state.handle_line(text)
        return
    try:
        callback(text)
    except Exception as exc:  # noqa: BLE001 - 单行解析失败不影响后续
        state.log("解析行失败：%s（%r）" % (exc, text), level="WARN")


class LinePump(threading.Thread):
    """后台读串口：按字节组行（容忍 \\r\\n 与单独的 \\n），解析后分发。"""
    def __init__(self, state: AppState, reader, reconnect) -> None:
        super().__init__(name="serial-pump", daemon=True)
        self.state = state
        self.reader = reader  # 返回 bytes 的可调用对象
        self.reconnect = reconnect  # 重开端口的可调用对象，返回 True/False
        self.buffer = bytearray()
        self.buffer_lock = threading.Lock()
        # 每条完整行的回调（HostRuntime.on_line）；为 None 时退回 state.handle_line
        self.on_line: Optional[Callable[[str], None]] = None
        # 每块原始字节的回调（串口桥广播）；为 None 时不广播
        self.on_chunk: Optional[Callable[[bytes], None]] = None

    def run(self) -> None:
        while not _stop_event.is_set():
            try:
                chunk = self.reader()
            except Exception as exc:  # noqa: BLE001 - 串口异常不外出
                self.state.log("串口读取异常：%s" % exc, level="ERROR")
                self._drop_link()
                self._wait_reconnect()
                continue
            if not chunk:
                continue
            self._feed(chunk)

    def _feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self.state.lock:
            self.state.stats["bytes"] += len(chunk)
        dispatch_chunk(self.on_chunk, chunk)
        lines: List[str] = []
        with self.buffer_lock:
            self.buffer.extend(chunk)
            while True:
                index = self.buffer.find(b"\n")
                if index < 0:
                    # 超长行保护：无换行且过长则丢弃，避免无限增长
                    if len(self.buffer) > 512:
                        overflow = len(self.buffer)
                        self.buffer.clear()
                    else:
                        overflow = 0
                    break
                raw = bytes(self.buffer[:index])
                del self.buffer[: index + 1]
                if raw.endswith(b"\r"):
                    raw = raw[:-1]
                if raw:
                    lines.append(raw.decode("ascii", "replace"))
        with self.state.lock:
            stats = self.state.stats
        if overflow:
            self.state.log("丢弃超长无换行数据 %d 字节" % overflow, level="WARN")
        for text in lines:
            dispatch_line(self.on_line, self.state, text)

    def _drop_link(self) -> None:
        with self.state.lock:
            if self.state.connected:
                self.state.stats["reconnects"] += 1
            self.state.connected = False
        self.state.sync_busy.set()

    def _wait_reconnect(self) -> None:
        """每 2 秒重开同一个端口名；成功后继续。"""
        while not _stop_event.is_set():
            if _stop_event.wait(RECONNECT_INTERVAL):
                return
            try:
                ok = self.reconnect()
            except Exception as exc:  # noqa: BLE001
                self.state.log("重新打开串口失败：%s" % exc, level="WARN")
                ok = False
            if ok:
                self.buffer.clear()
                self.state.log("串口已恢复：%s" % self.state.port_name)
                return


# ---------------------------------------------------------------------------
# 模拟模式串口：读写内存缓冲
# ---------------------------------------------------------------------------
class VirtualSerial:
    def __init__(self, board: VirtualBoard) -> None:
        self.board = board
        self.lock = threading.Lock()
        self.inbox = bytearray()
        self.closed = False

    def inject(self, data: bytes) -> None:
        with self.lock:
            self.inbox.extend(data)

    def read(self, size: int = 1, timeout: Optional[float] = None) -> bytes:
        deadline = time.time() + (timeout if timeout is not None else 0.1)
        while time.time() < deadline and not _stop_event.is_set():
            with self.lock:
                if self.inbox:
                    chunk = bytes(self.inbox[:size])
                    del self.inbox[:size]
                    return chunk
            time.sleep(0.01)
        return b""

    def read_some(self) -> bytes:
        with self.lock:
            if not self.inbox:
                return b""
            chunk = bytes(self.inbox)
            self.inbox.clear()
            return chunk

    def write(self, data: bytes) -> int:
        self.board.feed(data)
        return len(data)

    def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# TCP 服务
# ---------------------------------------------------------------------------
class EventHub:
    """8766：每个上行行广播一行 JSON。"""

    def __init__(self, logger: Logger, port: int, host: str) -> None:
        self.logger = logger
        self.port = port
        self.host = host
        self.lock = threading.Lock()
        self.clients: List[socket.socket] = []
        self.server: Optional[socketserver.TCPServer] = None

    def start(self) -> None:
        hub = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                conn: socket.socket = self.request
                try:
                    conn.settimeout(None)
                    hello = json.dumps(
                        {
                            "type": "HELLO",
                            "app": "lab7-host",
                            "version": VERSION,
                            "events": ["ENV", "ERR", "TIME", "ACK", "READY"],
                        },
                        ensure_ascii=False,
                    )
                    conn.sendall((hello + "\n").encode("utf-8"))
                    with hub.lock:
                        hub.clients.append(conn)
                    hub.logger.debug("事件客户端接入 %s" % (self.client_address,))
                    while not _stop_event.is_set():
                        try:
                            conn.settimeout(0.5)
                            data = conn.recv(64)
                        except socket.timeout:
                            continue
                        except OSError:
                            break
                        if not data:
                            break
                except OSError:
                    pass
                finally:
                    with hub.lock:
                        if conn in hub.clients:
                            hub.clients.remove(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass
                    hub.logger.debug("事件客户端离开 %s" % (self.client_address,))

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = ALLOW_REUSE_ADDRESS

        self.server = Server((self.host, self.port), Handler)
        threading.Thread(target=self.server.serve_forever, name="event-server", daemon=True).start()

    def broadcast(self, line_type: str, line: str) -> None:
        payload = (
            json.dumps(
                {"t": round(time.time(), 3), "type": line_type, "line": line},
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
        with self.lock:
            clients = list(self.clients)
        dead = []
        for conn in clients:
            try:
                conn.sendall(payload)
            except OSError:
                dead.append(conn)
        if dead:
            with self.lock:
                for conn in dead:
                    if conn in self.clients:
                        self.clients.remove(conn)
            for conn in dead:
                try:
                    conn.close()
                except OSError:
                    pass

    def stop(self) -> None:
        with self.lock:
            clients = list(self.clients)
            self.clients.clear()
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:  # noqa: BLE001
                pass


class BridgeServer:
    """9000：TCP 串口桥。上行广播给客户端，客户端写入转发到串口。"""

    def __init__(self, state: AppState, logger: Logger, port: int, host: str) -> None:
        self.state = state
        self.logger = logger
        self.port = port
        self.host = host
        self.lock = threading.Lock()
        self.clients: List[socket.socket] = []
        self.server: Optional[socketserver.TCPServer] = None

    def write_downlink(self, data: bytes) -> None:
        """串口桥下行：校时进行中丢弃（避免与 7 字节帧交错）。"""
        if not self.state.sync_busy.is_set():
            self.logger.warn("校时进行中，丢弃串口桥下行 %d 字节" % len(data))
            return
        try:
            with self.state.write_lock:
                target = self.state.serial
                if target is None:
                    return
                target.write(data)
            self.logger.debug("串口桥下行 %s" % data.hex(" ").upper())
        except Exception as exc:  # noqa: BLE001
            self.logger.error("串口桥写入失败：%s" % exc)

    def start(self) -> None:
        bridge = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                conn: socket.socket = self.request
                try:
                    with bridge.lock:
                        bridge.clients.append(conn)
                    bridge.logger.debug("串口桥客户端接入 %s" % (self.client_address,))
                    while not _stop_event.is_set():
                        conn.settimeout(0.5)
                        try:
                            data = conn.recv(256)
                        except socket.timeout:
                            continue
                        except OSError:
                            break
                        if not data:
                            break
                        bridge.write_downlink(data)
                except OSError:
                    pass
                finally:
                    with bridge.lock:
                        if conn in bridge.clients:
                            bridge.clients.remove(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass
                    bridge.logger.debug("串口桥客户端离开 %s" % (self.client_address,))

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = ALLOW_REUSE_ADDRESS

        self.server = Server((self.host, self.port), Handler)
        threading.Thread(target=self.server.serve_forever, name="bridge-server", daemon=True).start()

    def broadcast(self, data: bytes) -> None:
        if not data:
            return
        with self.lock:
            clients = list(self.clients)
        dead = []
        for conn in clients:
            try:
                conn.sendall(data)
            except OSError:
                dead.append(conn)
        if dead:
            with self.lock:
                for conn in dead:
                    if conn in self.clients:
                        self.clients.remove(conn)
            for conn in dead:
                try:
                    conn.close()
                except OSError:
                    pass

    def stop(self) -> None:
        with self.lock:
            clients = list(self.clients)
            self.clients.clear()
        for conn in clients:
            try:
                conn.close()
            except OSError:
                pass
        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# 校时 worker（严格按 PROTOCOL.md 3.2）
# ---------------------------------------------------------------------------
class SyncWorker(threading.Thread):
    def __init__(self, state: AppState, logger: Logger, request_id: int) -> None:
        super().__init__(name="sync-worker", daemon=True)
        self.state = state
        self.logger = logger
        self.request_id = request_id
        self.pending = False

    # -- 行收集 ------------------------------------------------------------
    def _collect(self, deadline: float) -> List[str]:
        """在 deadline 之前尽量收集完整的上行行（不阻塞解析线程）。"""
        writer = getattr(self.state, "writer", None)
        del writer
        lines: List[str] = []
        while time.time() < deadline and not _stop_event.is_set():
            try:
                line = self.state.read_line_blocking(deadline - time.time())
            except Exception:  # noqa: BLE001
                raise
            if line is None:
                break
            lines.append(line)
            if len(lines) >= 32:
                break
        return lines

    def run(self) -> None:
        try:
            self._execute()
        except Exception as exc:  # noqa: BLE001 - 异常不外泄
            self.logger.error("校时线程异常：%s" % exc)
            self.logger.debug(traceback.format_exc())
            self._finish("error", "校时过程出错：%s" % exc)
        finally:
            self.state.sync_busy.set()  # 标记空闲，允许下一次校时

    # -- 主流程 ------------------------------------------------------------
    def _execute(self) -> None:
        state = self.state

        if not state.connected:
            self._finish("no_link", "串口未连接，未发送校时")
            return

        self._set("running", "")
        target = state.serial
        if target is None:
            self._finish("no_link", "串口未连接，未发送校时")
            return

        # 1) 丢弃 100 ms 内到达的行
        drain_deadline = time.time() + DRAIN_WINDOW
        while time.time() < drain_deadline:
            state.pop_line(0.02)

        baseline = state.ack_counter()
        pc_time = bj_datetime()
        self._update_pc_time(pc_time)

        # 2) 探测字节 0xFF
        try:
            with state.write_lock:
                target.write(b"\xff")
            self.logger.debug("已发送探测字节 0xFF")
        except Exception as exc:  # noqa: BLE001
            self._finish("no_link", "串口写入失败：%s" % exc)
            return

        probe_lines = self._gather(time.time() + PROBE_ACK_TIMEOUT, wait_for_ack=True)
        probe_ack = self._count_acks(probe_lines) > 0
        for line in probe_lines:
            if line.startswith("TIME,INVALID,PROBE"):
                self.logger.debug("探测确认残帧已被丢弃（TIME,INVALID,PROBE）")
        if not probe_ack:
            self._finish("timeout", "探测字节未收到 ACK，校时未发送")
            return

        # 3) 7 字节日期时间帧（PC 本地时间）
        frame = build_time_frame(pc_time)
        try:
            with state.write_lock:
                for byte in frame:
                    target.write(bytes([byte]))
                if hasattr(target, "flush"):
                    target.flush()
            self.logger.debug("已发送校时帧 %s" % frame.hex(" ").upper())
        except Exception as exc:  # noqa: BLE001
            self._finish("no_link", "串口写入失败：%s" % exc)
            return

        # 4) 3 s 内收集 ACK 与 TIME 结果
        lines = self._gather(time.time() + FRAME_ACK_TIMEOUT, wait_for_ack=False)
        ack_total = state.ack_counter() - baseline
        result_line = None
        invalid_line = False
        for line in lines:
            if line.startswith("TIME,OK"):
                result_line = line
            elif line.startswith("TIME,INVALID"):
                invalid_line = True

        extra_note = ""
        if ack_total != FRAME_ACK_EXPECTED:
            extra_note = "（实际收到 %d 条 ACK，协议要求 %d 条）" % (
                ack_total,
                FRAME_ACK_EXPECTED,
            )

        if result_line is not None:
            parts = result_line.split(",")
            device_time = ""
            if len(parts) >= 4:
                device_time = "%s %s" % (parts[2].strip(), parts[3].strip())
            message = "开发板已确认校时成功"
            if extra_note:
                message += extra_note
            self._finish("ok", message, device_time=device_time, acks=ack_total)
            return

        if invalid_line:
            message = "设备拒绝校时帧：字段非法，原时钟未修改"
            if extra_note:
                message += extra_note
            self._finish("invalid", message, acks=ack_total)
            return

        message = "等待开发板确认超时，未收到 TIME 行"
        if extra_note:
            message += extra_note
        self._finish("timeout", message, acks=ack_total)

    # -- 收集辅助 ----------------------------------------------------------
    def _gather(self, deadline: float, wait_for_ack: bool) -> List[str]:
        state = self.state
        lines: List[str] = []
        while time.time() < deadline and not _stop_event.is_set():
            line = state.read_line(deadline - time.time())
            if line is None:
                break
            lines.append(line)
            if wait_for_ack and any(item.startswith("ACK") for item in lines):
                # 探测阶段：ACK 到了就够，但短暂再收 TIME,INVALID,PROBE
                if time.time() < deadline:
                    extra = state.read_line(min(0.05, max(0.0, deadline - time.time())))
                    if extra is not None:
                        lines.append(extra)
                break
            # TIME,INVALID,PROBE 属于探测阶段的残帧丢弃提示，不是本次帧的结果
            if line.startswith("TIME,INVALID,PROBE"):
                lines.pop()
                continue
            # TIME 是设备对一帧的最终答复，到了就不必再等满超时
            if line.startswith("TIME,"):
                break
            if len(lines) >= 32:
                break
        return lines

    @staticmethod
    def _count_acks(lines: List[str]) -> int:
        return sum(1 for line in lines if line.startswith("ACK"))

    # -- 状态更新 ----------------------------------------------------------
    def _update_pc_time(self, moment: datetime.datetime) -> None:
        with self.state.lock:
            self.state.sync["pc_time"] = moment.strftime(TIME_FMT)

    def _set(self, sync_state: str, message: str) -> None:
        with self.state.lock:
            self.state.sync["state"] = sync_state
            self.state.sync["message"] = message

    def _finish(
        self,
        sync_state: str,
        message: str,
        device_time: Optional[str] = None,
        acks: int = 0,
    ) -> None:
        with self.state.lock:
            self.state.sync["state"] = sync_state
            self.state.sync["message"] = message
            self.state.sync["acks"] = int(acks)
            self.state.sync["finished_at"] = bj_str(TIME_FMT)
            if device_time:
                self.state.sync["device_time"] = device_time
        level = "INFO" if sync_state == "ok" else "WARN"
        self.logger.log("校时结果：%s（%s）" % (sync_state, message), level=level)
        self.pending = False


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class HostHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = ALLOW_REUSE_ADDRESS

    def __init__(self, address, handler, state: AppState, logger: Logger) -> None:
        super().__init__(address, handler)
        self.state = state
        self.logger = logger


class HostHandler(BaseHTTPRequestHandler):
    server: HostHTTPServer

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        # 默认实现写 stderr，这里收敛到日志器（--verbose 才输出）
        self.server.logger.debug("HTTP " + (fmt % args))

    # -- 工具 --------------------------------------------------------------
    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_text(self, status: int, text: str) -> None:
        self._send_bytes(status, text.encode("utf-8"), "text/plain; charset=utf-8")

    # -- 路由 --------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path in ("/", "/index.html"):
            self._serve_index()
        elif path == "/api/data":
            self._send_json(200, self.server.state.data_payload())
        elif path == "/api/health":
            self._send_json(200, {"ok": True})
        elif path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path != "/api/sync":
            self._send_json(404, {"ok": False, "error": "not found"})
            return

        # 丢弃请求体（允许空 body 或 {}）
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, 65536))
        except (ValueError, OSError):
            pass

        state = self.server.state
        with state.lock:
            busy = not state.sync_busy.is_set() or state.sync["state"] in (
                "queued",
                "running",
            )
            if busy:
                self._send_json(409, {"ok": False, "error": "busy"})
                return
            state.sync_busy.clear()  # 标记占用
            request_id = int(state.sync.get("id") or 0) + 1
            state.sync = {
                "id": request_id,
                "state": "queued",
                "message": "已排队，等待执行",
                "pc_time": None,
                "device_time": None,
                "acks": 0,
                "finished_at": None,
            }

        self._send_json(202, {"ok": True, "queued": True, "request_id": request_id})
        worker = SyncWorker(state, self.server.logger, request_id)
        worker.start()
        self.server.logger.log("校时请求 #%d 已排队" % request_id)

    # -- 静态页面 ----------------------------------------------------------
    def _serve_index(self) -> None:
        base = os.path.abspath(WEBSITE_DIR)
        target = os.path.abspath(os.path.join(base, "index.html"))
        if os.path.commonpath([base, target]) != base or not os.path.isfile(target):
            self._send_text(500, "web/index.html 不存在，请检查 Host\\web 目录")
            return
        try:
            with open(target, "rb") as handle:
                body = handle.read()
        except OSError as exc:
            self._send_text(500, "读取页面失败：%s" % exc)
            return
        self._send_bytes(200, body, "text/html; charset=utf-8")


# ---------------------------------------------------------------------------
# 串口打开 / 探测 / 注入
# ---------------------------------------------------------------------------
def require_serial(logger: Optional[Logger] = None) -> Any:
    if HAVE_SERIAL:
        return serial
    message = (
        "缺少 pyserial，无法打开真实串口。\n"
        "  安装：python -m pip install pyserial\n"
        "  或使用模拟模式：python lab7_host.py --simulate"
    )
    if logger is not None:
        logger.error(message)
    else:
        print(message)
    sys.exit(2)


class Win32Serial:
    """不依赖 pyserial 的 Windows 串口后端（ctypes 调用 kernel32）。

    只实现本工程用到的 115200 8N1、无流控、0.1 s 读超时。
    这样在没有 pip / 没有网络的教室里也能直接连真实串口。
    """

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    PURGE_RXCLEAR = 0x0008
    PURGE_TXCLEAR = 0x0004

    def __init__(self, port_name: str, baud: int = 115200) -> None:
        if os.name != "nt":
            raise OSError("Win32Serial 仅支持 Windows")
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32 = k32

        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        k32.SetCommState.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k32.SetCommState.restype = wintypes.BOOL
        k32.SetCommTimeouts.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k32.SetCommTimeouts.restype = wintypes.BOOL
        k32.PurgeComm.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.PurgeComm.restype = wintypes.BOOL
        k32.ReadFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        k32.ReadFile.restype = wintypes.BOOL
        k32.WriteFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        k32.WriteFile.restype = wintypes.BOOL
        k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        k32.FlushFileBuffers.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        path = port_name if port_name.startswith("\\\\") else "\\\\.\\" + port_name
        handle = k32.CreateFileW(
            path,
            self.GENERIC_READ | self.GENERIC_WRITE,
            0,
            None,
            self.OPEN_EXISTING,
            0,
            None,
        )
        if handle is None or handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self._handle = handle

        try:
            dcb = ctypes.create_string_buffer(28)
            struct.pack_into("<I", dcb, 0, 28)         # DCBlength
            struct.pack_into("<I", dcb, 4, int(baud))  # BaudRate
            # fBinary=1, fDtrControl=1(enable), fRtsControl=1(enable)
            struct.pack_into("<I", dcb, 8, 0x1011)
            struct.pack_into("<HHH", dcb, 12, 0, 4096, 4096)
            struct.pack_into("<BBB", dcb, 18, 8, 0, 0)  # 8N1
            if not k32.SetCommState(self._handle, ctypes.byref(dcb)):
                raise ctypes.WinError(ctypes.get_last_error())

            timeouts = ctypes.create_string_buffer(20)
            # ReadIntervalTimeout=MAXDWORD：有数据立即返回；否则最多等 100 ms
            struct.pack_into("<IIIII", timeouts, 0, 0xFFFFFFFF, 0, 100, 0, 1000)
            if not k32.SetCommTimeouts(self._handle, ctypes.byref(timeouts)):
                raise ctypes.WinError(ctypes.get_last_error())

            k32.PurgeComm(self._handle, self.PURGE_RXCLEAR | self.PURGE_TXCLEAR)
        except Exception:
            k32.CloseHandle(self._handle)
            self._handle = None
            raise

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    def read(self, size: int = 512, timeout: Optional[float] = None) -> bytes:
        if self._handle is None:
            return b""
        ctypes = self._ctypes
        wintypes = self._wintypes
        buffer = ctypes.create_string_buffer(max(1, int(size)))
        got = wintypes.DWORD(0)
        ok = self._k32.ReadFile(
            self._handle, buffer, wintypes.DWORD(int(size)), ctypes.byref(got), None
        )
        if not ok:
            err = ctypes.get_last_error()
            if err == 0:
                return b""
            raise OSError(err, "ReadFile 失败")
        return buffer.raw[: got.value]

    def write(self, data: bytes) -> int:
        if self._handle is None:
            raise OSError("串口已关闭")
        ctypes = self._ctypes
        wintypes = self._wintypes
        total = 0
        view = memoryview(bytes(data))
        while total < len(view):
            chunk = bytes(view[total:])
            buffer = ctypes.create_string_buffer(chunk, len(chunk))
            written = wintypes.DWORD(0)
            ok = self._k32.WriteFile(
                self._handle,
                buffer,
                wintypes.DWORD(len(chunk)),
                ctypes.byref(written),
                None,
            )
            if not ok:
                raise OSError(ctypes.get_last_error(), "WriteFile 失败")
            if written.value == 0:
                break
            total += written.value
        return total

    def flush(self) -> None:
        if self._handle is not None:
            self._k32.FlushFileBuffers(self._handle)

    def reset_input_buffer(self) -> None:
        if self._handle is not None:
            self._k32.PurgeComm(self._handle, self.PURGE_RXCLEAR)

    def close(self) -> None:
        if self._handle is not None:
            self._k32.CloseHandle(self._handle)
            self._handle = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def windows_serial_ports() -> List[Tuple[str, str]]:
    """从注册表读 COM 口，避免为了 --list 再依赖 pyserial。"""
    ports: List[Tuple[str, str]] = []
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM"
        ) as key:
            index = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, index)
                except OSError:
                    break
                ports.append((str(value), str(name)))
                index += 1
    except OSError:
        pass
    return sorted(ports, key=lambda item: item[0])


def list_serial_ports() -> int:
    if HAVE_SERIAL:
        ports = [(port.device, port.description or "") for port in serial_list_ports.comports()]
    elif os.name == "nt":
        ports = windows_serial_ports()
    else:
        print("缺少 pyserial，无法列出串口。")
        print("  安装：python -m pip install pyserial")
        return 2
    if not ports:
        print("未发现串口设备。请确认 USB 线已连接，并安装了 CH340/St-Link 驱动。")
        return 1
    print("可用串口：")
    for device, description in ports:
        print("  %-8s %s" % (device, description))
    return 0


def open_serial_port(port_name: str, baud: int) -> Any:
    if HAVE_SERIAL:
        return serial.Serial(
            port_name,
            baud,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.1,
            write_timeout=1.0,
        )
    if os.name == "nt":
        return Win32Serial(port_name, baud)
    require_serial()


def run_probe_or_inject(args: argparse.Namespace, payload: bytes) -> int:
    """--inject / --probe：发送字节、打印随后收到的行，然后退出。"""
    logger = Logger(verbose=args.verbose, path=args.log_file)
    if not args.port:
        logger.error("--inject/--probe 需要 --port COMx（先用 --list 查看）")
        return 2

    try:
        port = open_serial_port(args.port, args.baud)
    except SystemExit:
        return 2
    except Exception as exc:  # noqa: BLE001
        logger.error("无法打开串口 %s：%s" % (args.port, exc))
        return 2

    try:
        port.reset_input_buffer()
        time.sleep(0.1)
        port.reset_input_buffer()
        logger.log("打开 %s @ %d，发送 %d 字节：%s" % (args.port, args.baud, len(payload), payload.hex(" ").upper()))
        for index, byte in enumerate(payload):
            port.write(bytes([byte]))
            port.flush()
            logger.debug("已发送第 %d 字节 0x%02X" % (index + 1, byte))
        deadline = time.time() + args.probe_wait
        buffer = bytearray()
        while time.time() < deadline:
            chunk = port.read(256)
            if chunk:
                buffer.extend(chunk)
        for line in bytes(buffer).split(b"\n"):
            text = line.decode("ascii", "replace").strip()
            if text:
                logger.log("收到：%s" % text)
        if not buffer:
            logger.log("%.1f 秒内没有收到任何数据" % args.probe_wait)
        return 0
    except Exception as exc:  # noqa: BLE001
        logger.error("串口操作失败：%s" % exc)
        return 2
    finally:
        try:
            port.close()
        except Exception:  # noqa: BLE001
            pass
        logger.close()


# ---------------------------------------------------------------------------
# 主机装配
# ---------------------------------------------------------------------------
class HostRuntime:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.logger = Logger(verbose=args.verbose, path=args.log_file)
        self.state = AppState(
            port_name=("SIM" if args.simulate else (args.port or "")),
            baud=args.baud,
            simulated=bool(args.simulate),
        )
        self.state.logger = self.logger
        self.http: Optional[HostHTTPServer] = None
        self.events: Optional[EventHub] = None
        self.bridge: Optional[BridgeServer] = None
        self.pump: Optional[LinePump] = None
        self.board: Optional[VirtualBoard] = None
        self.virtual_serial: Optional[VirtualSerial] = None
        # 同步读取辅助：解析线程写入的原始行（用于校时窗口）
        self.raw_lines: Deque[str] = collections.deque()
        self.raw_cv = threading.Condition()
        self.state.read_line = self.read_line  # type: ignore[attr-defined]
        self.state.read_line_blocking = self.read_line  # type: ignore[attr-defined]
        self.state.pop_line = self.pop_line  # type: ignore[attr-defined]
        self.state.on_line = self.on_line  # type: ignore[attr-defined]

    # -- 行分发：校时队列 + 事件流 -----------------------------------------
    def on_line(self, line: str) -> None:
        self.push_raw_line(line)
        events = self.events
        if events is not None:
            kind = line.split(",", 1)[0].strip().upper()
            events.broadcast(kind, line)

    # -- 行队列（校时窗口专用） -------------------------------------------
    def push_raw_line(self, line: str) -> None:
        with self.raw_cv:
            self.raw_lines.append(line)
            if len(self.raw_lines) > 256:
                self.raw_lines.popleft()
            self.raw_cv.notify_all()

    def read_line(self, timeout: float) -> Optional[str]:
        deadline = time.time() + max(0.0, timeout)
        with self.raw_cv:
            while True:
                if self.raw_lines:
                    return self.raw_lines.popleft()
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                self.raw_cv.wait(min(remaining, 0.05))

    def pop_line(self, timeout: float) -> Optional[str]:
        return self.read_line(timeout)

    # -- 桥接上行数据到事件流 / 桥 ----------------------------------------
    def make_on_bytes(self):
        runtime = self

        def on_bytes(data: bytes) -> None:
            if runtime.pump is not None:
                runtime.pump._feed(data)

        return on_bytes

    # -- 启动 --------------------------------------------------------------
    def start(self) -> None:
        args = self.args
        state = self.state

        if args.simulate:
            self.board = VirtualBoard(args.scenario, self.make_on_bytes(), state, self.logger)
            self.virtual_serial = VirtualSerial(self.board)
            state.serial = self.virtual_serial
            state.connected = True
            if args.seed_history > 0:
                state.seed_history(args.seed_history)
                # 预填点当作“已经发生的采样”，实时采样从 seq=N+1 继续
                self.board.seq = args.seed_history
                self.board.sample_index = args.seed_history
                self.board.samples_sent = args.seed_history
                self.logger.log("已预填 %d 个历史点" % args.seed_history)
            self.logger.log("模拟模式启动：scenario=%s" % args.scenario)
        else:
            try:
                state.serial = open_serial_port(args.port, args.baud)
            except SystemExit:
                raise
            except Exception as exc:  # noqa: BLE001
                self.logger.error("无法打开串口 %s：%s" % (args.port, exc))
                raise SystemExit(2) from exc
            state.connected = True
            self.logger.log("串口已打开：%s @ %d 8N1" % (args.port, args.baud))

        # 解析泵：真实模式读串口；模拟模式由虚拟板回调喂入
        self.pump = LinePump(state, self._read_chunk, self._reopen)

        # 事件流
        if not args.no_events:
            try:
                self.events = EventHub(self.logger, args.event_port, args.bind_events)
                self.events.start()
            except OSError as exc:
                self.logger.error(
                    "事件端口 %d 监听失败（可能被占用）：%s" % (args.event_port, exc)
                )
                raise SystemExit(2) from exc

        # 串口桥
        if not args.no_bridge:
            try:
                self.bridge = BridgeServer(state, self.logger, args.bridge_port, args.bind_bridge)
                self.bridge.start()
            except OSError as exc:
                self.logger.error(
                    "串口桥端口 %d 监听失败（可能被占用）：%s" % (args.bridge_port, exc)
                )
                raise SystemExit(2) from exc
            # 上行原始字节（真实串口与模拟器）都经解析泵的 on_chunk 广播给桥客户端
            self.pump.on_chunk = self.bridge.broadcast

        # 数据源最后启动：确保 READY / 首条 ENV 也能广播到桥与事件流
        if args.simulate:
            self.board.start()
        else:
            self.pump.start()

        # HTTP（最后启动，端口失败也要清理前面的监听）
        try:
            self.http = HostHTTPServer((args.bind, args.http_port), HostHandler, state, self.logger)
        except OSError as exc:
            self.logger.error(
                "HTTP 端口 %d 监听失败（可能被占用）：%s" % (args.http_port, exc)
            )
            self.shutdown()
            raise SystemExit(2) from exc
        threading.Thread(target=self.http.serve_forever, name="http-server", daemon=True).start()

        self._print_banner()

    def _read_chunk(self) -> bytes:
        target = self.state.serial
        if target is None:
            raise OSError("串口未打开")
        if self.state.simulated:
            return target.read_some()
        return target.read(512)

    def _reopen(self) -> bool:
        """拔插后重开同一个端口名（端口名变化需要用户重启）。"""
        self.logger.log("尝试重新打开 %s …" % self.state.port_name)
        try:
            new_port = open_serial_port(self.state.port_name, self.args.baud)
        except Exception as exc:  # noqa: BLE001
            self.logger.warn("重新打开失败：%s" % exc)
            return False
        old = self.state.serial
        with self.state.write_lock:
            self.state.serial = new_port
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        with self.state.lock:
            self.state.connected = True
        return True

    def _print_banner(self) -> None:
        args = self.args
        local_ip = guess_local_ip()
        self.logger.log("%s v%s 已启动" % (APP_NAME, VERSION))
        if args.simulate:
            self.logger.log("数据源：模拟开发板（scenario=%s）" % args.scenario)
        else:
            self.logger.log("数据源：串口 %s @ %d 8N1" % (args.port, args.baud))
        self.logger.log("网页（本机）：http://127.0.0.1:%d" % args.http_port)
        if args.bind in ("0.0.0.0", ""):
            self.logger.log("网页（手机）：http://%s:%d" % (local_ip, args.http_port))
        else:
            self.logger.log("网页（手机）：未开放，当前只绑定 %s（需要手机访问请用 --bind 0.0.0.0）" % args.bind)
        self.logger.log(
            "事件流 8766：%s" % ("已关闭" if args.no_events else "tcp://%s:%d" % (args.bind, args.event_port))
        )
        self.logger.log(
            "串口桥 9000：%s" % ("已关闭" if args.no_bridge else "tcp://%s:%d" % (args.bind, args.bridge_port))
        )
        self.logger.log("按 Ctrl+C 退出")

    # -- 关闭 --------------------------------------------------------------
    def shutdown(self) -> None:
        _stop_event.set()
        if self.board is not None:
            try:
                self.board.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.http is not None:
            try:
                self.http.shutdown()
                self.http.server_close()
            except Exception:  # noqa: BLE001
                pass
            self.http = None
        if self.events is not None:
            self.events.stop()
            self.events = None
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        target = self.state.serial
        if target is not None:
            try:
                target.close()
            except Exception:  # noqa: BLE001
                pass
            self.state.serial = None
        with self.state.lock:
            self.state.connected = False
        self.logger.log("已停止")


def guess_local_ip() -> str:
    """尽力猜测局域网 IP（不产生真实流量）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except Exception:  # noqa: BLE001
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:  # noqa: BLE001
            return "127.0.0.1"
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lab7_host.py",
        description="Lab7 上位机：串口环境数据 -> 手机网页 / JSON 事件流 / TCP 串口桥",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python lab7_host.py --list\n"
            "  python lab7_host.py --port COM5\n"
            "  python lab7_host.py --simulate --seed-history 180\n"
            '  python lab7_host.py --port COM5 --inject "1A 0C 01 02 10 14 07"\n'
        ),
    )
    parser.add_argument("--port", help="串口名，例如 COM5")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD, help="波特率（默认 115200）")
    parser.add_argument("--http-port", type=int, default=DEFAULT_HTTP_PORT, help="HTTP 端口（默认 8765）")
    parser.add_argument("--event-port", type=int, default=DEFAULT_EVENT_PORT, help="事件流端口（默认 8766）")
    parser.add_argument("--bridge-port", type=int, default=DEFAULT_BRIDGE_PORT, help="串口桥端口（默认 9000）")
    parser.add_argument("--bind", default="0.0.0.0", help="HTTP 绑定地址（默认 0.0.0.0）")
    parser.add_argument("--bind-events", default=None, help="事件流绑定地址（默认同 --bind）")
    parser.add_argument("--bind-bridge", default=None, help="串口桥绑定地址（默认同 --bind）")

    parser.add_argument("--simulate", action="store_true", help="模拟模式：内置虚拟开发板，不需要串口")
    parser.add_argument(
        "--scenario",
        choices=("normal", "error", "stale", "flapping"),
        default="normal",
        help="模拟场景：normal/error/stale/flapping",
    )
    parser.add_argument("--seed-history", type=int, default=0, metavar="N", help="启动时预填 N 个历史点（≤180）")

    parser.add_argument("--no-events", action="store_true", help="关闭 8766 JSON 事件流")
    parser.add_argument("--no-bridge", action="store_true", help="关闭 9000 TCP 串口桥")
    parser.add_argument("--list", action="store_true", help="列出可用串口后退出")
    parser.add_argument("--inject", metavar="HEX", help='向串口发送十六进制字节后退出，例如 "1A 0C 01 02 10 14 07"')
    parser.add_argument("--probe", action="store_true", help="发送 0xFF 探测字节并打印随后收到的行，然后退出")
    parser.add_argument("--probe-wait", type=float, default=1.5, help="--probe/--inject 等待响应的秒数（默认 1.5）")
    parser.add_argument("--log-file", metavar="PATH", help="同时把日志写入文件")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.bind_events is None:
        args.bind_events = args.bind
    if args.bind_bridge is None:
        args.bind_bridge = args.bind

    if args.seed_history < 0:
        parser.error("--seed-history 不能为负数")
    if args.seed_history > HISTORY_MAX:
        args.seed_history = HISTORY_MAX

    if args.list:
        return list_serial_ports()

    if args.inject is not None:
        try:
            payload = parse_hex_bytes(args.inject)
        except ValueError as exc:
            parser.error("--inject 参数非法：%s" % exc)
        return run_probe_or_inject(args, payload)

    if args.probe:
        return run_probe_or_inject(args, b"\xff")

    if args.simulate and args.port:
        parser.error("--simulate 与 --port 不能同时使用")

    if not args.simulate and not args.port:
        print("未指定串口。请用 --port COMx 指定，或先用 --list 查看可用串口，")
        print("也可以直接体验模拟模式：python lab7_host.py --simulate --seed-history 180")
        return 2

    if args.simulate and args.scenario not in ("normal", "error", "stale", "flapping"):
        parser.error("未知 --scenario")

    runtime = HostRuntime(args)
    try:
        runtime.start()
    except SystemExit:
        runtime.shutdown()
        return 2

    try:
        while not _stop_event.is_set():
            time.sleep(0.2)
    except KeyboardInterrupt:
        print()
        runtime.logger.log("收到 Ctrl+C，正在退出…")
    finally:
        runtime.shutdown()
        runtime.logger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
