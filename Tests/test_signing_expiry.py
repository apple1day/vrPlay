"""Check the user-visible expiry report with decoded profile fixtures only."""

import datetime as dt
import importlib.util
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/signing_expiry.py"
SPEC = importlib.util.spec_from_file_location("signing_expiry", SCRIPT)
expiry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(expiry)


class FixedLocalDatetime(dt.datetime):
    """Model UTC+8 locally without changing TZ or the system timezone."""

    def astimezone(self, tz=None):
        if tz is None:
            tz = dt.timezone(dt.timedelta(hours=8), "SGT")
        return super().astimezone(tz)


class SigningExpiryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vrplay-expiry-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)

    def profile(self, **changes):
        profile = {
            "UUID": "PROFILE-OLD",
            "TeamIdentifier": ["TEAM123"],
            "CreationDate": self.now - dt.timedelta(days=1),
            "ExpirationDate": self.now + dt.timedelta(days=6),
            "Entitlements": {"application-identifier": "TEAM123.com.example.vrplay"},
        }
        profile.update(changes)
        return profile

    def put(self, name, contents):
        path = self.root / name
        path.write_bytes(plistlib.dumps(contents))
        return path

    def run_report(self, profile, previous=None):
        path = self.put("current profile.plist", profile)
        command = [sys.executable, "-X", "utf8", str(SCRIPT), str(path), "--refresh-mode", "force"]
        if previous is not None:
            if isinstance(previous, dict):
                previous = self.put("previous profile.plist", previous)
            command.extend(["--previous-profile", str(previous)])
        return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=10, check=False)

    @staticmethod
    def displayed_date(value):
        return value.replace(tzinfo=dt.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z (UTC%z)")

    def test_extended_expiration_reports_both_real_dates_and_actual_increase(self):
        previous = self.profile(ExpirationDate=self.now + dt.timedelta(days=2))
        current = self.profile(UUID="PROFILE-NEW")
        result = self.run_report(current, previous)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("到期时间已延长 4 天 0 小时 0 分钟", result.stdout)
        self.assertIn("描述文件到期时间：" + self.displayed_date(current["ExpirationDate"]), result.stdout)
        self.assertIn("原到期：" + self.displayed_date(previous["ExpirationDate"]), result.stdout)
        self.assertIn("当前剩余：", result.stdout)
        self.assertIn("以实际 ExpirationDate 为准", result.stdout)

    def test_new_uuid_with_same_expiration_is_not_a_renewal(self):
        previous = self.profile()
        current = self.profile(UUID="DIFFERENT-UUID", CreationDate=self.now)
        result = self.run_report(current, previous)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("描述文件 UUID：DIFFERENT-UUID", result.stdout)
        self.assertIn("到期时间未延长", result.stdout)
        self.assertNotIn("到期时间已延长", result.stdout)

    def test_earlier_expiration_is_reported_as_a_reduction(self):
        result = self.run_report(
            self.profile(ExpirationDate=self.now + dt.timedelta(days=4)), self.profile()
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("到期时间提前 2 天 0 小时 0 分钟", result.stdout)
        self.assertNotIn("到期时间已延长", result.stdout)

    def test_missing_unreadable_or_incompatible_baseline_never_claims_renewal(self):
        corrupt = self.root / "broken previous.plist"
        corrupt.write_bytes(b"not a plist")
        cases = [
            (None, "无可读取的旧描述文件"),
            (self.root / "missing.plist", "旧描述文件无法解析"),
            (corrupt, "旧描述文件无法解析"),
            (self.profile(Entitlements={}), "描述文件缺少 App ID"),
            (self.profile(Entitlements={"application-identifier": "TEAM123.com.example.other"}), "App ID 不同"),
            (self.profile(TeamIdentifier=["OTHERTEAM"]), "开发团队不同"),
        ]
        for previous, expected in cases:
            with self.subTest(expected=expected, previous=previous):
                result = self.run_report(self.profile(), previous)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
                self.assertNotIn("到期时间已延长", result.stdout)

    def test_expired_profile_is_marked_expired_without_positive_remaining_time(self):
        result = self.run_report(self.profile(
            CreationDate=self.now - dt.timedelta(days=9),
            ExpirationDate=self.now - dt.timedelta(days=2),
        ))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("当前状态：已过期", result.stdout)
        self.assertNotIn("当前剩余：", result.stdout)

    def test_plist_naive_date_is_utc_and_local_display_can_cross_year_boundary(self):
        # plistlib dates have no timezone; they still mean UTC, not local time.
        value = FixedLocalDatetime(2026, 12, 31, 20, 15, 30)
        decoded = plistlib.loads(plistlib.dumps({"ExpirationDate": value}))
        normalized = expiry.profile_date(decoded, "ExpirationDate")
        self.assertEqual(normalized.isoformat(), "2026-12-31T20:15:30+00:00")
        # Preserve the parsed instant, supplying an isolated UTC+8 local clock.
        local_clock = FixedLocalDatetime.fromtimestamp(normalized.timestamp(), dt.timezone.utc)
        self.assertEqual(expiry.local_time(local_clock), "2027-01-01 04:15:30 SGT (UTC+0800)")

    def test_invalid_or_inverted_profile_dates_report_an_explicit_error(self):
        missing = self.profile()
        del missing["ExpirationDate"]
        for profile in (
            missing,
            self.profile(ExpirationDate="not a date"),
            self.profile(CreationDate="not a date"),
            self.profile(ExpirationDate=self.now - dt.timedelta(days=2)),
        ):
            with self.subTest(profile=profile):
                result = self.run_report(profile)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("无法读取签名有效期", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("到期时间已延长", result.stdout)

    def test_malformed_xml_date_reports_an_explicit_error_without_traceback(self):
        path = self.root / "malformed date.plist"
        path.write_bytes(b'''<plist version="1.0"><dict>
<key>CreationDate</key><date>2026-12-05T00:00:00Z</date>
<key>ExpirationDate</key><date>not-a-date</date>
</dict></plist>''')
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), str(path), "--refresh-mode", "force"],
            capture_output=True, encoding="utf-8", timeout=10, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("无法读取签名有效期", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
