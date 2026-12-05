#!/usr/bin/env python3
"""Resolve a hardware UDID or list devices without waiting indefinitely for CoreDevice."""

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HARDWARE_UDID = re.compile(r"(?:[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{40})\Z")
UDID_PATHS = (
    ("result", "properties", "hardware", "udid"),
    ("result", "properties", "udid"),
    ("result", "hardwareProperties", "udid"),
)


class DeviceQueryError(Exception):
    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status


class QueryInterrupted(Exception):
    def __init__(self, signum):
        self.signum = signum


def progress(message):
    print(message, file=sys.stderr, flush=True)


def timeout_seconds(value):
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("超时必须是 1 到 120 秒之间的数字")
    if not math.isfinite(seconds) or not 1 <= seconds <= 120:
        raise argparse.ArgumentTypeError("超时必须是 1 到 120 秒之间的数字")
    return seconds


def is_hardware_udid(value):
    return isinstance(value, str) and HARDWARE_UDID.fullmatch(value) is not None


def print_log_tail(stream, label):
    stream.seek(0, os.SEEK_END)
    stream.seek(max(0, stream.tell() - 4096))
    tail = stream.read().decode("utf-8", errors="replace").strip()
    if tail:
        progress("{}（末尾）：\n{}".format(label, tail))


def stop_process_group(process):
    # Cancellation must work even if xcrun or a descendant ignores SIGTERM.
    previous = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            progress("已向设备查询进程组发送强制终止信号，但系统尚未回收该进程。")
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def run_bounded(command, timeout, description, copy_stdout=False):
    progress("{}（最多 {:g} 秒）…".format(description, timeout))
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = None
        failed = True
        try:
            process = subprocess.Popen(
                command, stdout=output, stderr=errors, start_new_session=True,
            )
            started = time.monotonic()
            deadline = started + timeout
            next_update = started + 5
            while True:
                now = time.monotonic()
                if now >= deadline:
                    raise DeviceQueryError(
                        "设备查询超时（超过 {:g} 秒），已停止等待。请解锁手机、确认已信任此 Mac，或直接指定硬件 UDID。".format(timeout),
                        status=124,
                    )
                if now >= next_update:
                    progress("仍在等待 CoreDevice 响应（已等待 {:.0f} 秒，最多 {:g} 秒）…".format(now - started, timeout))
                    next_update = now + 5
                try:
                    result = process.wait(timeout=min(deadline - now, next_update - now))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if result != 0:
                raise DeviceQueryError("设备查询失败：xcrun 退出状态为 {}。可直接指定硬件 UDID 重试。".format(result))
            if copy_stdout:
                output.seek(0)
                sys.stdout.write(output.read().decode("utf-8", errors="replace"))
                sys.stdout.flush()
            failed = False
        finally:
            if process is not None:
                stop_process_group(process)
            if failed:
                print_log_tail(output, "xcrun 输出")
                print_log_tail(errors, "xcrun 错误")


def resolve_udid(device, timeout):
    if is_hardware_udid(device):
        progress("已提供硬件 UDID，跳过 CoreDevice 查询。")
        return device
    if not device.strip():
        raise DeviceQueryError("设备名称或 Identifier 不能为空。")
    with tempfile.TemporaryDirectory(prefix="vrplay-device-") as temporary:
        output = Path(temporary) / "device.json"
        run_bounded(
            ["xcrun", "devicectl", "device", "info", "details", "--device", device, "--json-output", str(output)],
            timeout, "正在查询设备 {} 的硬件 UDID".format(device),
        )
        try:
            record = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise DeviceQueryError("无法读取设备查询 JSON（{}）。请直接传入硬件 UDID。".format(error))
        for path in UDID_PATHS:
            value = record
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if is_hardware_udid(value):
                return value
        raise DeviceQueryError(
            "设备查询 JSON 中没有已支持路径下的有效硬件 UDID。Xcode 可能更改了输出结构；请直接传入 8 位-16 位或 40 位十六进制硬件 UDID，不能使用 36 位 CoreDevice UUID。"
        )


def interrupted(signum, _frame):
    raise QueryInterrupted(signum)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--device", help="Device name, CoreDevice Identifier, or hardware UDID")
    selection.add_argument("--list", action="store_true", help="Print the device table without parsing it")
    parser.add_argument("--timeout", type=timeout_seconds, default=15.0, metavar="SECONDS")
    args = parser.parse_args(argv)
    # A shell may start us with SIGINT ignored; install handlers explicitly.
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        if args.list:
            run_bounded(
                ["xcrun", "devicectl", "list", "devices", "--columns", "UDID"],
                args.timeout, "正在列出设备及硬件 UDID", copy_stdout=True,
            )
        else:
            print(resolve_udid(args.device, args.timeout), flush=True)
    except DeviceQueryError as error:
        progress(str(error))
        return error.status
    except QueryInterrupted as error:
        progress("设备查询已取消，查询进程组已清理。")
        return 128 + error.signum
    except KeyboardInterrupt:
        progress("设备查询已取消，查询进程组已清理。")
        return 130
    except OSError as error:
        progress("无法执行设备查询：{}".format(error))
        return 1
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0


if __name__ == "__main__":
    sys.exit(main())
