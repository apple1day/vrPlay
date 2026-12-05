"""Exercise signing refresh orchestration with fake Apple tools, without a Mac.

The temporary script copies redirect their home-directory references to the
fixture explicitly. The process HOME and the user's real signing caches are
never changed or used.
"""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
TEAM = "8S268HD8GR"
BUNDLE = "com.anxiong.vrplay"
UDID = "00008110-00016DD90AD8401E"
CERT = b"fixture signing certificate"


FAKE_TOOL = r'''#!PYTHON
import json
import os
from pathlib import Path
import plistlib
import sys

root = Path(os.environ["VRPLAY_TEST_ROOT"])
name = Path(sys.argv[0]).name
args = sys.argv[1:]
mode = os.environ["VRPLAY_TEST_MODE"]
cache_paths = [Path(p) for p in json.loads(os.environ["VRPLAY_TEST_CACHES"])]
event = {"tool": name, "args": args}
if name == "xcodebuild":
    event["cached_profiles_present"] = [p.exists() for p in cache_paths]
with (root / "events.jsonl").open("a") as log:
    log.write(json.dumps(event) + "\n")

if name == "security":
    if args[:2] == ["cms", "-D"]:
        try:
            sys.stdout.buffer.write(Path(args[args.index("-i") + 1]).read_bytes())
        except OSError:
            sys.exit(1)
    elif args and args[0] == "find-identity":
        print('1) ' + os.environ["VRPLAY_TEST_IDENTITY"] + ' "Apple Development: Fixture"')
        print('   1 valid identities found')
    else:
        sys.exit("Unexpected security invocation")
elif name == "codesign":
    if "--extract-certificates" in args:
        Path("codesign0").write_bytes(b"fixture signing certificate")
elif name == "xcrun":
    if args[:4] == ["devicectl", "device", "info", "details"]:
        result = {"result": {"hardwareProperties": {"udid": os.environ["VRPLAY_TEST_UDID"]}}}
        Path(args[args.index("--json-output") + 1]).write_text(json.dumps(result))
    else:
        sys.exit("Unexpected xcrun invocation")
elif name == "xcodebuild":
    if mode == "build_failure":
        sys.exit(65)
    derived = Path(args[args.index("-derivedDataPath") + 1])
    app = derived / "Build/Products/Debug-iphoneos/VRPlay.app"
    entitlements = derived / "Build/Intermediates.noindex/VRPlay.build/Debug-iphoneos/VRPlay.build/VRPlay.app.xcent"
    app.mkdir(parents=True, exist_ok=True)
    entitlements.parent.mkdir(parents=True, exist_ok=True)
    new_profile = plistlib.loads((root / "new.plist").read_bytes())
    if mode == "unchanged":
        new_profile = plistlib.loads((root / "old.plist").read_bytes())
        new_profile["UUID"] = "NEW-UUID-SAME-EXPIRY"
    if mode == "wrong_device":
        new_profile["ProvisionedDevices"] = ["a-different-device"]
    data = plistlib.dumps(new_profile)
    (app / "embedded.mobileprovision").write_bytes(data)
    entitlements.write_bytes(plistlib.dumps(new_profile["Entitlements"]))
    # Xcode may replace one old UUID-named cache path while requesting a profile.
    # The failure/abort restoration must preserve that newly downloaded file.
    if mode != "normal":
        cache_paths[0].write_bytes(data)
elif name != "xcodegen":
    sys.exit("Unexpected fake tool: " + name)
'''


FAKE_INSTALLER = r'''#!/bin/bash
set -euo pipefail
python3 - <<'PY'
import json, os
from pathlib import Path
with (Path(os.environ["VRPLAY_TEST_ROOT"]) / "events.jsonl").open("a") as log:
    log.write(json.dumps({"tool": "install", "refresh_mode": os.environ.get("SIGNING_REFRESH_MODE")}) + "\n")
PY
case "$VRPLAY_TEST_MODE" in
    cancel) echo "已取消安装"; exit 130 ;;
    install_failure) echo "模拟安装失败" >&2; exit 17 ;;
esac
echo "MOCK_INSTALL_SUCCESS"
python3 -X utf8 "$(dirname "$0")/scripts/signing_expiry.py" "$BUILD/embedded.mobileprovision" \
    --previous-profile "${SIGNING_PROFILE_BEFORE:-}" --refresh-mode "${SIGNING_REFRESH_MODE:-existing}"
'''


class InstallWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vrplay-workflow-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "仓库 with spaces"
        self.repo.mkdir()
        self.fixture_home = self.root / "测试用户 home"
        self.fixture_home.mkdir()
        self.derived = self.root / "derived with spaces"
        shutil.copytree(REPO / "scripts", self.repo / "scripts")
        for name in ("install_ipa_auto.sh", "refresh_ipa_signing.sh"):
            original = (REPO / name).read_text()
            text = original.replace("${HOME}", "${VRPLAY_TEST_HOME}")
            text = text.replace("$HOME", "${VRPLAY_TEST_HOME}")
            (self.repo / name).write_text(text)
        helper = self.repo / "scripts/refresh_profiles.py"
        helper_text = helper.read_text().replace(
            "Path.home()", '__import__("pathlib").Path(__import__("os").environ["VRPLAY_TEST_HOME"])'
        )
        helper.write_text(helper_text)
        (self.repo / "install_ipa.sh").write_text(FAKE_INSTALLER)
        self.ipa = self.repo / "视频 & video.ipa"
        self.ipa.write_bytes(b"The fake installer does not unpack this fixture.")
        self.cache_paths = [
            self.fixture_home / "Library/MobileDevice/Provisioning Profiles/target.mobileprovision",
            self.fixture_home / "Library/Developer/Xcode/UserData/Provisioning Profiles/target.mobileprovision",
        ]
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
        profile = {
            "UUID": "OLD-UUID",
            "Name": "Fixture development profile",
            "TeamIdentifier": [TEAM],
            "CreationDate": now - dt.timedelta(days=5),
            "ExpirationDate": now + dt.timedelta(days=2),
            "DeveloperCertificates": [CERT],
            "ProvisionedDevices": [UDID],
            "Entitlements": {
                "application-identifier": TEAM + "." + BUNDLE,
                "com.apple.developer.team-identifier": TEAM,
                "get-task-allow": True,
            },
        }
        self.old = plistlib.dumps(profile)
        new_profile = dict(profile, UUID="NEW-UUID", CreationDate=now, ExpirationDate=now + dt.timedelta(days=7))
        self.new = plistlib.dumps(new_profile)
        (self.root / "old.plist").write_bytes(self.old)
        (self.root / "new.plist").write_bytes(self.new)
        old_app = self.derived / "Build/Products/Debug-iphoneos/VRPlay.app"
        old_app.mkdir(parents=True)
        (old_app / "embedded.mobileprovision").write_bytes(self.old)
        for path in self.cache_paths:
            path.parent.mkdir(parents=True)
            path.write_bytes(self.old)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("xcrun", "xcodegen", "xcodebuild", "security", "codesign"):
            path = self.bin / name
            path.write_text(FAKE_TOOL.replace("#!PYTHON", "#!" + sys.executable, 1))
            path.chmod(0o755)
        self.env = dict(os.environ)
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + self.env["PATH"],
            "VRPLAY_TEST_ROOT": str(self.root),
            "VRPLAY_TEST_HOME": str(self.fixture_home),
            "VRPLAY_TEST_CACHES": json.dumps([str(p) for p in self.cache_paths]),
            "VRPLAY_TEST_IDENTITY": hashlib.sha1(CERT).hexdigest().upper(),
            "VRPLAY_TEST_UDID": UDID,
            "TEAM_ID": TEAM,
            "BUNDLE_ID": BUNDLE,
            "DERIVED": str(self.derived),
            "DEVICE": "core-device-fixture-identifier",
        })
        # An inherited force preference must not change an individual test case.
        self.env.pop("FORCE_REFRESH", None)

    def run_installer(self, mode="success", force=True, wrapper=False, env_force=False):
        self.env["VRPLAY_TEST_MODE"] = mode
        name = "refresh_ipa_signing.sh" if wrapper else "install_ipa_auto.sh"
        # The documented wrapper also supports users who invoke it with `sh`.
        args = ["sh" if wrapper else "bash", str(self.repo / name)]
        if force and not wrapper and not env_force:
            args.append("--force-refresh")
        if env_force:
            self.env["FORCE_REFRESH"] = "1"
        args.append(str(self.ipa))
        return subprocess.run(args, env=self.env, input="yes\n", text=True, capture_output=True, timeout=30)

    def events(self):
        path = self.root / "events.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def build_event(self):
        return next(event for event in self.events() if event["tool"] == "xcodebuild")

    def assert_not_installed(self, result):
        self.assertNotIn("MOCK_INSTALL_SUCCESS", result.stdout)
        self.assertNotIn("签名有效期（本次安装", result.stdout)

    def test_force_refresh_targets_real_udid_and_reports_extension(self):
        result = self.run_installer(wrapper=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        build = self.build_event()
        self.assertEqual(build["cached_profiles_present"], [False, False])
        self.assertIn("clean", build["args"])
        self.assertIn("build", build["args"])
        self.assertEqual(build["args"][build["args"].index("-destination") + 1], "platform=iOS,id=" + UDID)
        self.assertIn("到期时间已延长", result.stdout)
        self.assertIn("描述文件到期时间", result.stdout)
        self.assertIn("当前剩余", result.stdout)
        self.assertEqual(self.cache_paths[0].read_bytes(), self.new)
        self.assertFalse(self.cache_paths[1].exists(), "Successful refresh should keep old profiles only in its backup")
        self.assertTrue(list(self.fixture_home.rglob("previous-profile.plist")))
        self.assertEqual([e["refresh_mode"] for e in self.events() if e["tool"] == "install"], ["force"])

    def test_failed_build_restores_both_original_cache_files_and_exit_status(self):
        result = self.run_installer(mode="build_failure", env_force=True)
        self.assertEqual(result.returncode, 65, result.stdout + result.stderr)
        self.assert_not_installed(result)
        for path in self.cache_paths:
            self.assertEqual(path.read_bytes(), self.old)
        self.assertFalse(any(e["tool"] == "install" for e in self.events()))

    def test_cancel_restores_missing_cache_and_preserves_new_cache(self):
        result = self.run_installer(mode="cancel")
        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assert_not_installed(result)
        self.assertEqual(self.cache_paths[0].read_bytes(), self.new)
        self.assertEqual(self.cache_paths[1].read_bytes(), self.old)

    def test_install_failure_restores_missing_cache_and_preserves_exit_status(self):
        result = self.run_installer(mode="install_failure")
        self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
        self.assert_not_installed(result)
        self.assertEqual(self.cache_paths[0].read_bytes(), self.new)
        self.assertEqual(self.cache_paths[1].read_bytes(), self.old)

    def test_normal_build_keeps_profiles_and_avoids_clean(self):
        result = self.run_installer(mode="normal", force=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        build = self.build_event()
        self.assertEqual(build["cached_profiles_present"], [True, True])
        self.assertNotIn("clean", build["args"])
        for path in self.cache_paths:
            self.assertEqual(path.read_bytes(), self.old)
        self.assertFalse(list(self.fixture_home.rglob("manifest.json")))
        self.assertEqual([e["refresh_mode"] for e in self.events() if e["tool"] == "install"], ["xcode"])

    def test_changed_uuid_without_later_expiry_does_not_claim_renewal(self):
        result = self.run_installer(mode="unchanged")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("到期时间未延长", result.stdout)
        self.assertNotIn("到期时间已延长", result.stdout)

    def test_profile_missing_selected_device_is_rejected_before_install(self):
        result = self.run_installer(mode="wrong_device")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_not_installed(result)
        self.assertFalse(any(e["tool"] == "install" for e in self.events()))
        self.assertEqual(self.cache_paths[1].read_bytes(), self.old)

    def test_missing_ipa_fails_before_profile_cache_changes(self):
        self.ipa.unlink()
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assert_not_installed(result)
        for path in self.cache_paths:
            self.assertEqual(path.read_bytes(), self.old)
        self.assertFalse(list(self.fixture_home.rglob("manifest.json")))

    def test_real_installer_cancel_returns_nonzero_without_signing_or_reporting(self):
        installer = self.repo / "install_real.sh"
        shutil.copyfile(REPO / "install_ipa.sh", installer)
        entitlements = self.root / "existing-entitlements.plist"
        entitlements.write_bytes(plistlib.dumps(plistlib.loads(self.old)["Entitlements"]))
        self.env.update({
            "BUILD": str(self.derived / "Build/Products/Debug-iphoneos/VRPlay.app"),
            "ENTITLEMENTS": str(entitlements),
            "IDENTITY": hashlib.sha1(CERT).hexdigest().upper(),
            "VRPLAY_TEST_MODE": "cancel",
        })
        result = subprocess.run(
            ["bash", str(installer), str(self.ipa)], env=self.env,
            input="no\n", text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertIn("已取消安装", result.stdout)
        self.assertNotIn("安装成功", result.stdout)
        self.assertNotIn("签名有效期", result.stdout)
        self.assertEqual(self.events(), [], "Cancellation should not reach any signing or device tool")


if __name__ == "__main__":
    unittest.main()
