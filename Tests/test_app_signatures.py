"""Regression tests for expiry evidence, without a Mac or a connected phone.

Fixtures represent local signing metadata, never real installation results.
Only platform commands are mocked; date policy, receipts, selection, and I/O
use the production code and real temporary files.
"""

import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import plistlib
import stat
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_app_signatures as checker
import signing_receipt as receipt


NOW = dt.datetime(2026, 12, 8, 4, 0, tzinfo=dt.timezone.utc)
BUNDLES = {
    "vrplay": "com.anxiong.vrplay",
    "nice-ios": "com.anxiong.nicevideos",
    "nice-ios15": "com.anxiong.nicevideos15",
    "cassette": "com.anxiong.cassette.b",
}


def timestamp(hours):
    return receipt.iso_utc(NOW + dt.timedelta(hours=hours))


def component(bundle_id, expires_hours=96, path="."):
    return {
        "path": path,
        "bundle_id": bundle_id,
        "issues": [],
        "team_ids": ["TESTTEAM01"],
        "profile_uuid": "A2BE48D7-64E9-46EA-BF76-932A01947787",
        "application_identifier": "TESTTEAM01." + bundle_id,
        "profile_created_at": timestamp(-72),
        "profile_expires_at": timestamp(expires_hours),
        "profile_sha256": "a" * 64,
        "signer_not_after": timestamp(720),
        "signer_sha256": "b" * 64,
    }


def signing_record(app_key="vrplay", expires_hours=96, device="PHONE-A"):
    identifier = BUNDLES[app_key]
    return {
        "schema_version": 1,
        "app_key": app_key,
        "source_kind": "install_receipt",
        "install_succeeded": True,
        "installed_at": timestamp(-1),
        "device_id": device,
        "current_device_verified": False,
        "artifact_path": "/tmp/signing-fixture/Installed.app",
        "bundle_id": identifier,
        "version": "1.0",
        "build": "42",
        "observed_at": timestamp(-1),
        "components": [component(identifier, expires_hours)],
        "issues": [],
        "signature_verified": True,
        "complete": True,
        "expires_at": timestamp(expires_hours),
        "limiting_component": identifier,
        "limiting_asset": "profile_expires_at",
    }


def local_record(path, expires_hours):
    value = signing_record(expires_hours=expires_hours)
    for key in ("install_succeeded", "installed_at", "device_id"):
        value.pop(key)
    value.update(source_kind="local_app", artifact_path=str(path))
    return value


def make_app(path, bundle_id, platform="iphoneos"):
    path.mkdir(parents=True)
    (path / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": bundle_id,
        "CFBundleVersion": "42",
        "CFBundleShortVersionString": "1.0",
        "DTPlatformName": platform,
    }))
    return path


class UnifiedExpiryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="signing-monitor-tests-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()

    def save(self, value, name="installed-vrplay-fixture.json"):
        path = self.state / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def args(self, *extra, only="vrplay", scan=False):
        arguments = ["--state-dir", str(self.state), "--no-history"]
        if only is not None:
            arguments += ["--only", only]
        if not scan:
            arguments += ["--no-scan"]
        return checker.parse_args(arguments + list(extra))

    def report(self, *extra, **kwargs):
        return checker.build_report(self.args(*extra, **kwargs), now=NOW)

    def test_expiry_boundaries_use_seconds_not_rounded_days(self):
        cases = [(-1, "expired"), (0, "expired"), (1, "urgent"),
                 (24 * 3600, "urgent"), (24 * 3600 + 1, "warning"),
                 (48 * 3600, "warning"), (48 * 3600 + 1, "ok")]
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                expires = receipt.iso_utc(NOW + dt.timedelta(seconds=seconds))
                self.assertEqual(checker.expiry_state(expires, NOW, 48), expected)
        self.assertEqual(checker.expiry_state(None, NOW, 48), "unknown")
        self.assertEqual(checker.expiry_state(timestamp(12), NOW, 12), "urgent")
        self.assertEqual(checker.expiry_state(timestamp(13), NOW, 12), "ok")

    def test_timezone_equivalence_and_rejection_of_ambiguous_dates(self):
        self.assertEqual(receipt.parse_utc("2026-12-08T12:00:00+08:00"), NOW)
        self.assertEqual(checker.expiry_state("2026-12-09T12:00:00+08:00", NOW, 48),
                         "urgent")
        with self.assertRaises(receipt.SigningRecordError):
            receipt.parse_utc("2026-12-12T12:00:00")

    def test_warning_threshold_rejects_nonfinite_or_negative_values(self):
        for value in ("-1", "nan", "inf", "-inf"):
            with self.subTest(value=value), mock.patch("sys.stderr"):
                with self.assertRaises(SystemExit):
                    checker.parse_args(["--warn-hours=" + value])

    def test_empty_state_keeps_all_four_targets_unknown(self):
        result = self.report(only=None)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual({entry["app_key"] for entry in result["entries"]}, set(BUNDLES))
        self.assertEqual(result["exit_code"], 2)
        for entry in result["entries"]:
            self.assertEqual(entry["status"], "unknown")
            self.assertTrue(entry["needs_review"])
            self.assertIsNone(entry.get("expires_at"))

    def test_complete_successful_receipt_has_known_expiry_without_live_claim(self):
        self.save(signing_record())
        result = self.report()
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(len(result["entries"]), 1)
        entry = result["entries"][0]
        self.assertEqual(entry["source_kind"], "install_receipt")
        self.assertEqual(entry["expiry_state"], "ok")
        self.assertEqual(entry["remaining_seconds"], 96 * 3600)
        self.assertFalse(entry["needs_review"])
        self.assertFalse(entry.get("current_device_verified", False))

    def test_different_devices_are_preserved_and_device_filter_is_exact(self):
        self.save(signing_record(expires_hours=-1, device="PHONE-A"),
                  "installed-vrplay-device-a.json")
        self.save(signing_record(expires_hours=96, device="PHONE-B"),
                  "installed-vrplay-device-b.json")
        result = self.report()
        self.assertEqual({e["device_id"] for e in result["entries"]}, {"PHONE-A", "PHONE-B"})
        self.assertEqual(result["exit_code"], 1)
        filtered = self.report("--device", "PHONE-B")
        self.assertEqual([e["device_id"] for e in filtered["entries"]], ["PHONE-B"])
        self.assertEqual(filtered["exit_code"], 0)

    def test_corrupt_receipt_cannot_be_hidden_by_a_valid_one(self):
        self.save(signing_record())
        (self.state / "installed-vrplay-broken.json").write_text("{broken", encoding="utf-8")
        result = self.report()
        self.assertEqual(result["exit_code"], 2)
        self.assertTrue(result["issues"])
        self.assertTrue(any(e["source_kind"] == "install_receipt" for e in result["entries"]))

    def test_aggregate_expiry_is_recomputed_from_earlier_extension(self):
        value = signing_record(app_key="cassette", expires_hours=96)
        widget_id = BUNDLES["cassette"] + ".widgets"
        value["components"].append(component(widget_id, 8, "PlugIns/Widget.appex"))
        value["expires_at"] = timestamp(10000)
        self.save(value, "installed-cassette-fixture.json")
        entry = self.report(only="cassette")["entries"][0]
        self.assertEqual(entry["expires_at"], timestamp(8))
        self.assertEqual(entry["limiting_component"], widget_id)
        self.assertEqual(entry["expiry_state"], "urgent")

    def test_missing_signer_expiry_is_partial_even_with_a_known_profile_date(self):
        value = signing_record(expires_hours=8)
        value["components"][0].pop("signer_not_after")
        self.save(value)
        result = self.report()
        entry = result["entries"][0]
        self.assertEqual(entry["status"], "unknown")
        self.assertEqual(entry["expiry_state"], "urgent")
        self.assertFalse(entry["complete"])
        self.assertTrue(entry["needs_review"])
        self.assertEqual(result["exit_code"], 2)

    def test_explicit_missing_artifact_does_not_fall_back_to_successful_receipt(self):
        self.save(signing_record())
        missing = self.root / "missing.app"
        result = self.report("--app", "vrplay=" + str(missing))
        self.assertEqual(result["exit_code"], 2)
        self.assertFalse(any(e["source_kind"] == "install_receipt" for e in result["entries"]))
        self.assertTrue(all(e["status"] == "unknown" for e in result["entries"]))

    def test_discovery_does_not_treat_source_ipa_or_unpacked_payload_as_installed(self):
        project = self.root / "vrPlay"
        project.mkdir()
        (project / "rPlayer_source.ipa").write_bytes(b"not an installed artifact")
        make_app(project / ".ipa_work" / "Payload" / "rPlayer.app", BUNDLES["vrplay"])
        fake_home = self.root / "home"
        fake_home.mkdir()
        candidates = checker.discover_artifacts([project], BUNDLES, home=fake_home)
        self.assertEqual(candidates.get("vrplay", []), [])

    def test_multiple_local_candidates_cannot_hide_the_earlier_expiry(self):
        older = make_app(self.root / "old" / "VRPlay.app", BUNDLES["vrplay"])
        newer = make_app(self.root / "new" / "VRPlay.app", BUNDLES["vrplay"])
        records = {str(older): local_record(older, -1), str(newer): local_record(newer, 96)}
        def inspect(path, expected_bundle_id=None):
            return copy.deepcopy(records[str(path)])
        with mock.patch.object(checker, "discover_artifacts", return_value={"vrplay": [older, newer]}), \
             mock.patch.object(checker, "inspect_artifact", side_effect=inspect):
            result = self.report(scan=True)
        self.assertEqual(result["exit_code"], 2)
        self.assertTrue(all(e["needs_review"] for e in result["entries"]))
        self.assertTrue(any(e.get("expires_at") == timestamp(-1) for e in result["entries"]))

    def test_profile_matching_does_not_accept_shell_glob_characters(self):
        profile = {
            "CreationDate": NOW - dt.timedelta(days=1),
            "ExpirationDate": NOW + dt.timedelta(days=6),
            "ApplicationIdentifierPrefix": ["TESTTEAM01"],
            "TeamIdentifier": ["TESTTEAM01"],
            "Entitlements": {"application-identifier": "TESTTEAM01.com.anxiong.*"},
        }
        self.assertEqual(receipt.profile_metadata(profile, BUNDLES["vrplay"])["team_ids"],
                         ["TESTTEAM01"])
        profile["Entitlements"]["application-identifier"] = "TESTTEAM01.com.anxiong.vrpla?"
        with self.assertRaises(receipt.SigningRecordError):
            receipt.profile_metadata(profile, BUNDLES["vrplay"])

    def test_app_inspection_includes_earlier_widget_profile(self):
        app = make_app(self.root / "Cassette.app", BUNDLES["cassette"])
        widget = make_app(app / "PlugIns" / "Widgets.appex", BUNDLES["cassette"] + ".widgets")
        def read_profile(path):
            identifier = BUNDLES["cassette"] + (".widgets" if path == widget else "")
            return ({"CreationDate": NOW - dt.timedelta(days=1),
                     "ExpirationDate": NOW + dt.timedelta(hours=6 if path == widget else 96),
                     "TeamIdentifier": ["TESTTEAM01"],
                     "Entitlements": {"application-identifier": "TESTTEAM01." + identifier}}, "a" * 64)
        with mock.patch.object(receipt, "run_tool", return_value=b""), \
             mock.patch.object(receipt, "read_embedded_profile", side_effect=read_profile), \
             mock.patch.object(receipt, "signer_metadata", return_value={
                 "signer_not_after": timestamp(720), "signer_sha256": "b" * 64}):
            result = receipt.inspect_app(app, BUNDLES["cassette"])
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["components"]), 2)
        self.assertEqual(result["expires_at"], timestamp(6))
        self.assertEqual(result["limiting_component"], BUNDLES["cassette"] + ".widgets")

    def test_actual_signer_is_extracted_instead_of_using_first_allowed_certificate(self):
        used = b"actual-signing-certificate"
        unrelated = b"unused-expired-certificate"
        def command(arguments, cwd=None):
            if arguments[0] == "codesign":
                (Path(cwd) / "codesign0").write_bytes(used)
                return b""
            self.assertEqual(Path(arguments[arguments.index("-in") + 1]).read_bytes(), used)
            return b"notAfter=Dec 20 04:00:00 2026 GMT\n"
        with mock.patch.object(receipt, "run_tool", side_effect=command):
            result = receipt.signer_metadata(self.root / "App.app", {
                "DeveloperCertificates": [unrelated, used]})
        self.assertEqual(result["signer_sha256"], hashlib.sha256(used).hexdigest())
        self.assertEqual(result["signer_not_after"], "2026-12-20T04:00:00Z")

    def test_actual_signer_not_allowed_by_profile_is_rejected(self):
        def command(arguments, cwd=None):
            (Path(cwd) / "codesign0").write_bytes(b"not-in-profile")
            return b""
        with mock.patch.object(receipt, "run_tool", side_effect=command):
            with self.assertRaises(receipt.SigningRecordError):
                receipt.signer_metadata(self.root / "App.app", {"DeveloperCertificates": [b"other"]})

    def test_recording_a_second_device_keeps_the_first_receipt(self):
        value = local_record(self.root / "App.app", 96)
        with mock.patch.object(receipt, "inspect_app", side_effect=lambda *a, **k: copy.deepcopy(value)), \
             mock.patch.object(receipt, "utc_now", return_value=NOW):
            first = receipt.record_install("vrplay", self.root / "App.app", "PHONE-A",
                                           BUNDLES["vrplay"], self.state)
            second = receipt.record_install("vrplay", self.root / "App.app", "PHONE-B",
                                            BUNDLES["vrplay"], self.state)
        self.assertNotEqual(first, second)
        for path, device in ((first, "PHONE-A"), (second, "PHONE-B")):
            saved = receipt.validate_receipt(json.loads(path.read_text(encoding="utf-8")))
            self.assertEqual(saved["device_id"], device)
            self.assertTrue(saved["install_succeeded"])
            self.assertFalse(saved["current_device_verified"])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_failed_atomic_write_preserves_previous_successful_record(self):
        value = local_record(self.root / "App.app", 96)
        with mock.patch.object(receipt, "inspect_app", side_effect=lambda *a, **k: copy.deepcopy(value)):
            destination = receipt.record_install("vrplay", self.root / "App.app", "PHONE-A",
                                                 BUNDLES["vrplay"], self.state)
            before = destination.read_bytes()
            value["components"][0]["profile_expires_at"] = timestamp(168)
            with mock.patch.object(receipt.os, "replace", side_effect=OSError("disk unavailable")):
                with self.assertRaises(OSError):
                    receipt.record_install("vrplay", self.root / "App.app", "PHONE-A",
                                           BUNDLES["vrplay"], self.state)
        self.assertEqual(destination.read_bytes(), before)
        self.assertEqual(list(self.state.iterdir()), [destination])

    def test_ipa_path_traversal_and_symlinks_are_rejected_before_inspection(self):
        for index, entry_name in enumerate(("Payload/../../escape.txt", "/absolute.txt", "Payload/link")):
            with self.subTest(entry_name=entry_name):
                path = self.root / ("malformed-{}.ipa".format(index))
                with zipfile.ZipFile(path, "w") as archive:
                    member = zipfile.ZipInfo(entry_name)
                    if index == 2:
                        member.create_system = 3
                        member.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(member, "outside")
                with mock.patch.object(receipt, "inspect_app") as inspect:
                    with self.assertRaises(receipt.SigningRecordError):
                        receipt.inspect_artifact(path)
                    inspect.assert_not_called()

    def test_simulator_bundle_is_not_accepted_as_a_phone_signature(self):
        app = make_app(self.root / "VRPlay.app", BUNDLES["vrplay"], platform="iphonesimulator")
        with self.assertRaises(receipt.SigningRecordError):
            receipt.inspect_app(app, BUNDLES["vrplay"])

    def test_same_time_same_expiry_partial_receipt_cannot_be_hidden_by_complete_copy(self):
        complete = signing_record()
        partial = copy.deepcopy(complete)
        # A damaged critical identity field leaves dates unchanged. This must
        # still be treated as conflicting evidence, regardless of file order.
        partial["components"][0].pop("signer_sha256")
        for first, second in ((complete, partial), (partial, complete)):
            with self.subTest(first_complete="signer_sha256" in first["components"][0]):
                self.save(first, "installed-vrplay-a.json")
                self.save(second, "installed-vrplay-z.json")
                result = self.report()
                self.assertEqual(result["exit_code"], 2)
                self.assertTrue(result["issues"])
                self.assertEqual(len(result["entries"]), 1)
                self.assertEqual(result["entries"][0]["status"], "unknown")
                self.assertTrue(result["entries"][0]["needs_review"])

    def test_profile_created_beyond_clock_tolerance_is_unknown(self):
        for seconds, expected_code in ((300, 0), (301, 2)):
            with self.subTest(seconds=seconds):
                value = signing_record()
                value["components"][0]["profile_created_at"] = receipt.iso_utc(
                    NOW + dt.timedelta(seconds=seconds))
                self.save(value)
                result = self.report()
                self.assertEqual(result["exit_code"], expected_code)
                if expected_code == 2:
                    self.assertEqual(result["entries"][0]["status"], "unknown")
                    self.assertFalse(result["entries"][0]["complete"])

    def test_explicit_ipa_preserves_executable_permissions_for_codesign(self):
        path = self.root / "signed.ipa"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Payload/VRPlay.app/Info.plist", plistlib.dumps({
                "CFBundleIdentifier": BUNDLES["vrplay"],
                "CFBundleExecutable": "VRPlay",
            }))
            executable = zipfile.ZipInfo("Payload/VRPlay.app/VRPlay")
            executable.create_system = 3
            executable.external_attr = (stat.S_IFREG | 0o755) << 16
            archive.writestr(executable, b"fixture executable")
        def inspect(app, expected_bundle_id=None):
            self.assertEqual(expected_bundle_id, BUNDLES["vrplay"])
            binary = Path(app) / "VRPlay"
            self.assertEqual(stat.S_IMODE(binary.stat().st_mode), 0o755)
            self.assertEqual(binary.read_bytes(), b"fixture executable")
            return local_record(app, 96)
        with mock.patch.object(receipt, "inspect_app", side_effect=inspect) as inspected:
            result = receipt.inspect_artifact(path, BUNDLES["vrplay"])
            inspected.assert_called_once()
        self.assertEqual(result["source_kind"], "local_ipa")
        self.assertEqual(result["artifact_path"], str(path))


if __name__ == "__main__":
    unittest.main()
