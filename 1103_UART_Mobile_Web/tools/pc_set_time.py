#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Host side time setter for the Lab6 assignment (STM32F407 + USART1).

Protocol (7 bytes, no header, no checksum):

    byte 0 : year, last two digits, 0..99
    byte 1 : month, 1..12
    byte 2 : day,   1..(days of that month, leap years included)
    byte 3 : week day, 1..7 (1 = Monday)
    byte 4 : hour,   0..23
    byte 5 : minute, 0..59
    byte 6 : second, 0..59

The target answers every received byte with exactly one acknowledge byte, a
free running counter that starts at 0 after reset and wraps at 256.  This tool
checks that the acknowledge stream is contiguous, which also proves that no
byte of the frame was lost or duplicated.

Examples
--------
    python pc_set_time.py --list
    python pc_set_time.py --port COM7 --now
    python pc_set_time.py --port COM7 --time "2026-11-28 09:41:33"
    python pc_set_time.py --port COM7 --hex "1A 0B 1C 06 09 29 21"
    python pc_set_time.py --port COM7 --time "2026-11-28 09:41:33" \\
        --repeat 40 --interval 0.2
    python pc_set_time.py --dry-run --time "2026-11-28 09:41:33"
    python pc_set_time.py --port COM7 --now --sync-every 600
    python pc_set_time.py --port COM7 --now --tz local
    python pc_set_time.py --port COM7 --now --tz=-05:00

``--sync-every`` keeps the board aligned with the PC clock: the frame is taken
right after a full second of the host clock and the firmware restarts its 1 Hz
time base on every applied frame, so the sub second offset stays at a few tens
of milliseconds instead of drifting away between two syncs.

``pyserial`` is required for real transfers:  pip install pyserial
"""

import argparse
import datetime
import math
import sys
import time

FRAME_LEN = 7


# --------------------------------------------------------------------------
# framing helpers
# --------------------------------------------------------------------------
def is_leap(year):
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(month, year):
    if month == 2 and is_leap(year):
        return 29
    return DAYS[month - 1]


def build_frame(year, month, day, week, hour, minute, second):
    """Build and validate the 7 byte frame, mirroring the firmware rules."""
    errors = []

    if not 2000 <= year <= 2099:
        errors.append("year %d is outside 2000..2099" % year)
    if not 1 <= month <= 12:
        errors.append("month %d is outside 1..12" % month)
    else:
        limit = days_in_month(month, year)
        if not 1 <= day <= limit:
            errors.append("day %d is outside 1..%d" % (day, limit))
    if not 1 <= week <= 7:
        errors.append("week day %d is outside 1..7" % week)
    if not 0 <= hour <= 23:
        errors.append("hour %d is outside 0..23" % hour)
    if not 0 <= minute <= 59:
        errors.append("minute %d is outside 0..59" % minute)
    if not 0 <= second <= 59:
        errors.append("second %d is outside 0..59" % second)

    if errors:
        raise ValueError("; ".join(errors))

    return bytes([year % 100, month, day, week, hour, minute, second])


def frame_from_datetime(moment, week=None):
    if week is None:
        week = moment.isoweekday()          # Monday = 1 ... Sunday = 7
    return build_frame(moment.year, moment.month, moment.day,
                       week, moment.hour, moment.minute, moment.second)


BEIJING = datetime.timezone(datetime.timedelta(hours=8))


def parse_tz(text):
    """'+08:00' -> fixed offset, 'local' -> the PC time zone (naive)."""
    body = (text or "").strip()
    if body.lower() in ("local", "system"):
        return None

    sign = 1
    if body and body[0] in "+-":
        if body[0] == "-":
            sign = -1
        body = body[1:]

    parts = body.replace(":", " ").split()
    if not parts:
        return BEIJING
    hours = int(parts[0])
    minutes = int(parts[1]) if len(parts) > 1 else 0
    return datetime.timezone(sign * datetime.timedelta(hours=hours,
                                                       minutes=minutes))


def now_in(tz):
    """Current moment in ``tz``; None means the PC local time."""
    if tz is None:
        return datetime.datetime.now()
    return datetime.datetime.now(tz)


def parse_hex(text):
    parts = text.replace(",", " ").replace("-", " ").split()
    values = [int(p, 16) for p in parts]
    if len(values) != FRAME_LEN:
        raise ValueError("expected %d bytes, got %d" % (FRAME_LEN, len(values)))
    return bytes(v & 0xFF for v in values)


def describe(frame):
    week_names = ("Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday")
    week = frame[3] if 1 <= frame[3] <= 7 else 0
    return "20%02d-%02d-%02d %s %02d:%02d:%02d" % (
        frame[0], frame[1], frame[2],
        week_names[week - 1] if week else "?", frame[4], frame[5], frame[6])


# --------------------------------------------------------------------------
# serial port
# --------------------------------------------------------------------------
def require_serial():
    try:
        import serial                                   # noqa: F401
        return serial
    except ImportError:
        sys.exit("pyserial is missing:  python -m pip install pyserial")


def list_ports():
    serial = require_serial()
    from serial.tools import list_ports as lp
    ports = list(lp.comports())
    if not ports:
        print("no serial port found")
        return 1
    for port in ports:
        print("%-10s %s" % (port.device, port.description))
    return 0


def pick_port():
    """Pick the serial port that most likely belongs to the board."""
    serial = require_serial()
    from serial.tools import list_ports as lp

    ports = list(lp.comports())
    if not ports:
        sys.exit("no serial port found")

    keywords = ("stlink", "st-link", "ch340", "cp210", "ft232", "usb-serial",
                "usb serial", "uart", "cdc", "usb")
    for port in ports:
        text = ("%s %s" % (port.device, port.description or "")).lower()
        if any(key in text for key in keywords):
            print("auto port  : %s (%s)" % (port.device, port.description))
            return port.device

    port = ports[0]
    print("auto port  : %s (%s), first available"
          % (port.device, port.description))
    return port.device


def run(port_name, baud, frame, repeat, interval, timeout, no_ack):
    serial = require_serial()

    try:
        port = serial.Serial(port_name, baud, bytesize=8, parity="N",
                             stopbits=1, timeout=timeout, write_timeout=1.0)
    except Exception as exc:                            # noqa: BLE001
        sys.exit("cannot open %s: %s" % (port_name, exc))

    sent = 0
    acks = []
    ack_errors = 0
    base = None

    try:
        port.reset_input_buffer()
        time.sleep(0.1)
        port.reset_input_buffer()

        for group in range(repeat):
            for index, byte in enumerate(frame):
                port.write(bytes([byte]))
                port.flush()
                sent += 1

                if no_ack:
                    continue

                answer = port.read(1)
                if not answer:
                    print("  no acknowledge for byte %d (0x%02X)" % (index, byte))
                    ack_errors += 1
                    continue

                value = answer[0]
                acks.append(value)
                if base is None:
                    base = value
                expected = (base + len(acks) - 1) & 0xFF
                if value != expected:
                    ack_errors += 1
                    print("  acknowledge out of sequence: got 0x%02X, expected 0x%02X"
                          % (value, expected))

            if repeat > 1:
                print("  group %2d / %d sent" % (group + 1, repeat))
                if group + 1 < repeat:
                    time.sleep(interval)
    finally:
        port.close()

    # ------------------------------------------------------------------
    print()
    print("frame      : %s" % frame.hex(" ").upper())
    print("decoded    : %s" % describe(frame))
    if no_ack:
        print("bytes sent : %d" % sent)
        return 0

    wraps = 0
    for previous, current in zip(acks, acks[1:]):
        if current < previous:
            wraps += 1

    print("bytes sent : %d" % sent)
    print("acks read  : %d" % len(acks))
    if acks:
        print("ack range  : 0x%02X .. 0x%02X, wraps %d" % (acks[0], acks[-1], wraps))
    print("ack errors : %d" % ack_errors)

    ok = (len(acks) == sent) and (ack_errors == 0)
    print("result     : %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 2


# --------------------------------------------------------------------------
def sleep_to_next_second(tz, lead=0.02):
    """Sleep until just after the next full second of the host clock."""
    now = time.time()
    target = math.floor(now) + 1.0 + lead
    delay = target - now
    if delay > 0.0:
        time.sleep(delay)
    return now_in(tz)


def sync_forever(port_name, baud, sync_every, timeout, no_ack, tz):
    """Re-send the PC time every ``sync_every`` seconds, phase aligned."""
    serial = require_serial()

    try:
        port = serial.Serial(port_name, baud, bytesize=8, parity="N",
                             stopbits=1, timeout=timeout, write_timeout=1.0)
    except Exception as exc:                            # noqa: BLE001
        sys.exit("cannot open %s: %s" % (port_name, exc))

    syncs = 0
    sent = 0
    acks = []
    ack_errors = 0
    base = None

    print("sync every : %.1f s, press Ctrl+C to stop" % sync_every)
    print()

    try:
        port.reset_input_buffer()
        while True:
            moment = sleep_to_next_second(tz)
            frame = frame_from_datetime(moment)
            started = time.monotonic()

            for index, byte in enumerate(frame):
                port.write(bytes([byte]))
                port.flush()
                sent += 1

                if no_ack:
                    continue

                answer = port.read(1)
                if not answer:
                    ack_errors += 1
                    print("  %s  no acknowledge for byte %d (0x%02X)"
                          % (moment.strftime("%H:%M:%S"), index, byte))
                    continue

                value = answer[0]
                acks.append(value)
                if base is None:
                    base = value
                expected = (base + len(acks) - 1) & 0xFF
                if value != expected:
                    ack_errors += 1
                    print("  %s  acknowledge out of sequence: got 0x%02X, "
                          "expected 0x%02X"
                          % (moment.strftime("%H:%M:%S"), value, expected))

            syncs += 1
            print("  sync %4d  %s  %s" % (syncs, frame.hex(" ").upper(),
                                          describe(frame)))

            elapsed = time.monotonic() - started
            remaining = sync_every - elapsed
            if remaining > 0.0:
                time.sleep(remaining)
    except KeyboardInterrupt:
        print()
        print("stopped after %d sync(s)" % syncs)
        if not no_ack:
            print("bytes sent : %d" % sent)
            print("acks read  : %d" % len(acks))
            if acks:
                print("ack range  : 0x%02X .. 0x%02X"
                      % (acks[0], acks[-1]))
            print("ack errors : %d" % ack_errors)
            ok = (len(acks) == sent) and (ack_errors == 0)
            print("result     : %s" % ("PASS" if ok else "FAIL"))
            return 0 if ok else 2
        return 0
    finally:
        port.close()


# --------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="set the date / time of the Lab6 USART clock",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    parser.add_argument("--list", action="store_true", help="list serial ports")
    parser.add_argument("--port", help="serial port, for example COM7")
    parser.add_argument("--auto-port", action="store_true",
                        help="pick the serial port of the board automatically")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--time", help='date and time, "YYYY-MM-DD HH:MM:SS"')
    parser.add_argument("--now", action="store_true", help="use the PC clock")
    parser.add_argument("--tz", default="+08:00", metavar="OFFSET",
                        help="time zone used by --now, '+08:00' = Beijing "
                             "(default), 'local' = the PC time zone")
    parser.add_argument("--week", type=int,
                        help="override the week day, 1 = Monday .. 7 = Sunday")
    parser.add_argument("--hex", help='raw frame, for example "1A 0B 1C 06 09 29 21"')
    parser.add_argument("--repeat", type=int, default=1,
                        help="send the frame N times (default 1)")
    parser.add_argument("--interval", type=float, default=0.2,
                        help="delay between two frames in seconds (default 0.2)")
    parser.add_argument("--timeout", type=float, default=0.5,
                        help="read timeout in seconds (default 0.5)")
    parser.add_argument("--no-ack", action="store_true",
                        help="do not wait for the acknowledge bytes")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the frame without opening the port")
    parser.add_argument("--sync-every", type=float, metavar="SECONDS",
                        help="keep the board aligned with the PC clock: repeat "
                             "the PC time every N seconds (implies --now, "
                             "stop with Ctrl+C)")
    args = parser.parse_args(argv)

    if args.sync_every is not None:
        args.now = True

    if args.list:
        return list_ports()

    if args.auto_port and not args.port:
        args.port = pick_port()

    try:
        tz = parse_tz(args.tz)
    except ValueError as exc:
        sys.exit("invalid --tz: %s" % exc)

    given = [bool(args.hex), bool(args.time), args.now]
    if sum(given) != 1:
        parser.error("give exactly one of --hex, --time, --now")

    try:
        if args.hex:
            frame = parse_hex(args.hex)
        elif args.now:
            frame = frame_from_datetime(now_in(tz), args.week)
        else:
            moment = datetime.datetime.strptime(args.time, "%Y-%m-%d %H:%M:%S")
            frame = frame_from_datetime(moment, args.week)
    except ValueError as exc:
        sys.exit("invalid input: %s" % exc)

    if args.repeat < 1:
        sys.exit("--repeat must be at least 1")

    if args.sync_every is not None:
        if args.sync_every < 1.0:
            sys.exit("--sync-every must be at least 1 second")
        if not args.port:
            sys.exit("--port is required (use --list to find it)")
        return sync_forever(args.port, args.baud, args.sync_every,
                            args.timeout, args.no_ack, tz)

    print("frame      : %s" % frame.hex(" ").upper())
    print("decoded    : %s" % describe(frame))

    if args.dry_run:
        payload = frame * args.repeat
        print("dry run    : %d bytes would be sent (%d x %d)"
              % (len(payload), args.repeat, FRAME_LEN))
        print("expected   : %d acknowledge bytes" % len(payload))
        return 0

    if not args.port:
        sys.exit("--port is required (use --list to find it)")

    return run(args.port, args.baud, frame, args.repeat, args.interval,
               args.timeout, args.no_ack)


if __name__ == "__main__":
    sys.exit(main())
