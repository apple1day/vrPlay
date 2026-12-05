"""Test bounded device discovery using an isolated fake xcrun, never a real phone."""

import contextlib
import importlib.util
import io
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HELPER = Path(__file__).resolve().parents[1] / "scripts/device_udid.py"
SPEC = importlib.util.spec_from_file_location("device_udid", HELPER)
device = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(device)
UDID = "00008110-00016DD90AD8401E"
CORE_ID = "7951E2F9-5B0B-50F9-BF92-4387024D96BF"

FAKE_XCRUN = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path
mode = os.environ.get("VRPLAY_DEVICE_MODE", "normal")
Path(os.environ["VRPLAY_DEVICE_CALLED"]).write_text(json.dumps(sys.argv[1:]))
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"])
    Path(os.environ["VRPLAY_DEVICE_PIDS"]).write_text(json.dumps([os.getpid(), child.pid]))
    time.sleep(60)
if mode == "fail":
    print("fixture query failed", file=sys.stderr, flush=True)
    sys.exit(7)
if sys.argv[1:4] == ["devicectl", "list", "devices"]:
    print("Name      UDID\nFixture   00008110-00016DD90AD8401E")
else:
    target = Path(sys.argv[sys.argv.index("--json-output") + 1])
    target.write_text(os.environ["VRPLAY_DEVICE_JSON"], encoding="utf-8")
'''


class DeviceUDIDTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        binary = self.root / "xcrun"
        binary.write_text(FAKE_XCRUN, encoding="utf-8")
        binary.chmod(0o755)
        self.called = self.root / "called.json"
        self.pids = self.root / "pids.json"
        self.environment = dict(os.environ)
        self.environment.update({
            "PATH": str(self.root) + os.pathsep + os.environ.get("PATH", ""),
            "VRPLAY_DEVICE_CALLED": str(self.called),
            "VRPLAY_DEVICE_PIDS": str(self.pids),
            "VRPLAY_DEVICE_JSON": json.dumps({"result": {"hardwareProperties": {"udid": UDID}}}),
        })

    def run_helper(self, *arguments, mode="normal", payload=None):
        environment = dict(self.environment, VRPLAY_DEVICE_MODE=mode)
        if payload is not None:
            environment["VRPLAY_DEVICE_JSON"] = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run(
            [sys.executable, "-B", str(HELPER), *arguments], env=environment,
            capture_output=True, text=True, timeout=6,
        )

    def assert_not_running(self, pid):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
            if not result.stdout.strip() or result.stdout.strip().startswith("Z"):
                return
            time.sleep(0.02)
        self.fail("查询子进程仍在运行：{}".format(pid))

    def wait_for_pid_file(self):
        deadline = time.monotonic() + 2
        while not self.pids.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.pids.exists(), "fake xcrun 未启动")
        return json.loads(self.pids.read_text())

    def test_explicit_modern_and_legacy_udids_skip_query(self):
        for value in (UDID, "a" * 40):
            with self.subTest(value=value):
                result = self.run_helper("--device", value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, value + "\n")
                self.assertIn("跳过 CoreDevice", result.stderr)
                self.assertFalse(self.called.exists())

    def test_supported_json_paths_and_coredevice_identifier(self):
        for payload in (
            {"result": {"hardwareProperties": {"udid": UDID}}},
            {"result": {"properties": {"hardware": {"udid": UDID}}}},
            {"result": {"properties": {"udid": UDID}}},
        ):
            with self.subTest(payload=payload):
                result = self.run_helper("--device", CORE_ID, payload=payload)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, UDID + "\n")
                arguments = json.loads(self.called.read_text())
                self.assertEqual(arguments[:4], ["devicectl", "device", "info", "details"])
                self.assertIn(CORE_ID, arguments)

    def test_unknown_schema_bad_json_and_coredevice_uuid_as_udid_are_rejected(self):
        for payload in (
            "{bad json",
            {"result": {"identifier": CORE_ID}},
            {"result": {"hardwareProperties": {"udid": CORE_ID}}},
            {"unexpected": {"udid": UDID}},
        ):
            with self.subTest(payload=payload):
                result = self.run_helper("--device", "Fixture", payload=payload)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("JSON", result.stderr)
                self.assertIn("硬件 UDID", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_timeout_kills_xcrun_and_descendant(self):
        started = time.monotonic()
        result = self.run_helper("--device", "Fixture", "--timeout", "1", mode="hang")
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(result.stdout, "")
        self.assertIn("超时", result.stderr)
        for pid in self.wait_for_pid_file():
            self.assert_not_running(pid)

    def test_prompt_is_immediate_and_interrupts_clean_process_group(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                self.pids.unlink(missing_ok=True)
                process = subprocess.Popen(
                    [sys.executable, "-B", str(HELPER), "--device", "Fixture", "--timeout", "10"],
                    env=dict(self.environment, VRPLAY_DEVICE_MODE="hang"),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    start_new_session=True,
                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN),
                )
                try:
                    ready, _, _ = select.select([process.stderr], [], [], 2)
                    self.assertTrue(ready, "查询前没有立即显示进度")
                    self.assertIn("正在查询设备", process.stderr.readline())
                    pids = self.wait_for_pid_file()
                    process.send_signal(sig)
                    output, errors = process.communicate(timeout=4)
                    self.assertEqual(process.returncode, 128 + sig, errors)
                    self.assertEqual(output, "")
                    self.assertIn("已取消", errors)
                    for pid in pids:
                        self.assert_not_running(pid)
                finally:
                    if process.poll() is None:
                        process.send_signal(signal.SIGTERM)
                        process.communicate(timeout=4)

    def test_waiting_status_is_printed_after_five_seconds(self):
        process = mock.Mock(pid=987654)
        process.wait.side_effect = [subprocess.TimeoutExpired("xcrun", 5), 0, 0]
        errors = io.StringIO()
        with mock.patch.object(device.subprocess, "Popen", return_value=process) as start, \
                mock.patch.object(device.os, "killpg"), \
                mock.patch.object(device.time, "monotonic", side_effect=[0, 0, 5]), \
                contextlib.redirect_stderr(errors):
            device.run_bounded(["xcrun"], 15, "正在查询设备")
        self.assertTrue(start.call_args.kwargs["start_new_session"])
        self.assertIn("已等待 5 秒", errors.getvalue())

    def test_list_prints_original_table_and_uses_bounded_command(self):
        result = self.run_helper("--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Name      UDID\nFixture   " + UDID + "\n")
        self.assertEqual(json.loads(self.called.read_text()), ["devicectl", "list", "devices", "--columns", "UDID"])
        timeout = self.run_helper("--list", "--timeout", "1", mode="hang")
        self.assertEqual(timeout.returncode, 124, timeout.stderr)
        for pid in self.wait_for_pid_file():
            self.assert_not_running(pid)

    def test_invalid_timeout_and_mutually_exclusive_modes_fail_before_query(self):
        for value in ("0", "121", "-1", "nan", "inf", "oops"):
            with self.subTest(value=value):
                result = self.run_helper("--device", UDID, "--timeout", value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("1 到 120", result.stderr)
                self.assertFalse(self.called.exists())
        result = self.run_helper("--list", "--device", UDID)
        self.assertEqual(result.returncode, 2)

    def test_failed_query_reports_error_tail_without_stdout(self):
        result = self.run_helper("--device", "Fixture", mode="fail")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("fixture query failed", result.stderr)
        self.assertIn("退出状态为 7", result.stderr)


if __name__ == "__main__":
    unittest.main()
