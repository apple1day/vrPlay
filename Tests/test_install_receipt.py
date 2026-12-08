"""Run the real IPA-install shell flow with fixture Apple tools and receipt CLI.

Only the copied script's absolute PlistBuddy path is redirected. All signing,
installation and receipt I/O stays inside the fixture; no device is contacted.
"""

import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


REPO = Path(__file__).resolve().parents[1]
BUNDLE = "com.anxiong.vrplay"
HARDWARE_ID = "00008110-00016DD90AD8401E"


FAKE_TOOL = r'''#!PYTHON
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile

root = Path(os.environ["VRPLAY_RECEIPT_FIXTURE"])
name = Path(sys.argv[0]).name
args = sys.argv[1:]
mode = os.environ["VRPLAY_RECEIPT_MODE"]
def log(event):
    with (root / "events.jsonl").open("a") as stream:
        stream.write(json.dumps(event) + "\n")
log({"tool": name, "args": args})
if name == "mktemp":
    assert args == ["-d", "/tmp/ipa-install.XXXXXX"], args
    print(tempfile.mkdtemp(prefix="ipa-install.", dir=root / "work"))
elif name == "security":
    assert args[:2] == ["cms", "-D"], args
    sys.stdout.buffer.write(Path(args[args.index("-i") + 1]).read_bytes())
elif name == "PlistBuddy":
    assert args[0] == "-c", args
    action = args[1]
    target = Path(args[2])
    data = plistlib.loads(target.read_bytes())
    if action.startswith("Print "):
        value = data
        for part in action[len("Print "):].lstrip(":").split(":"):
            value = value[part]
        print(value)
    else:
        assert action.startswith("Set :CFBundleIdentifier "), action
        data["CFBundleIdentifier"] = action.split(" ", 2)[2]
        target.write_bytes(plistlib.dumps(data))
elif name == "codesign":
    app = Path(args[-1])
    if "--force" in args:
        (app / "signature-marker").write_text("final re-signed payload")
    elif "--verify" in args:
        assert (app / "signature-marker").read_text() == "final re-signed payload"
        if mode == "verification_failure":
            sys.exit(12)
    else:
        sys.exit("unexpected codesign arguments")
elif name == "xcrun":
    assert args[:5] == ["devicectl", "device", "install", "app", "--device"], args
    if mode == "install_failure":
        sys.exit(17)
    app = Path(args[-1])
    assert app.is_dir()
    log({"tool": "installed", "app": str(app), "device": args[5]})
else:
    sys.exit("unexpected fixture tool " + name)
'''


RECEIPT_CLI = r'''import argparse
import json
import os
from pathlib import Path
import plistlib
import sys

parser = argparse.ArgumentParser()
parser.add_argument("command", choices=["record"])
parser.add_argument("--app-key", required=True)
parser.add_argument("--app", required=True)
parser.add_argument("--device", required=True)
parser.add_argument("--bundle-id", required=True)
args = parser.parse_args()
root = Path(os.environ["VRPLAY_RECEIPT_FIXTURE"])
app = Path(args.app)
events = [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]
event = {
    "tool": "receipt", "app": str(app), "exists": app.is_dir(),
    "key": args.app_key, "device": args.device, "expected_bundle": args.bundle_id,
    "installed_before_record": any(item["tool"] == "installed" and item["app"] == str(app) for item in events),
    "bundle": plistlib.loads((app / "Info.plist").read_bytes())["CFBundleIdentifier"],
    "profile_uuid": plistlib.loads((app / "embedded.mobileprovision").read_bytes())["UUID"],
    "payload": (app / "payload-marker").read_text(),
    "signature": (app / "signature-marker").read_text(),
}
with (root / "events.jsonl").open("a") as stream:
    stream.write(json.dumps(event) + "\n")
if os.environ["VRPLAY_RECEIPT_MODE"] == "recorder_failure":
    sys.exit(27)
(Path(os.environ["SIGNING_MONITOR_DIR"]) / "receipt.json").write_text(json.dumps(event))
'''


EXPIRY_CLI = r'''import json
import os
from pathlib import Path
import sys
root = Path(os.environ["VRPLAY_RECEIPT_FIXTURE"])
assert Path(sys.argv[1]).is_file()
with (root / "events.jsonl").open("a") as stream:
    stream.write(json.dumps({"tool": "expiry"}) + "\n")
print("FIXTURE_EXPIRY_REPORT")
'''


@unittest.skipUnless(shutil.which("bash") and shutil.which("unzip"), "Requires bash and unzip")
class InstallReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vrplay-install-receipt-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "仓库 with spaces"
        self.bin = self.root / "fake tools"
        self.work = self.root / "work"
        self.state = self.root / "signing state"
        for path in (self.repo / "scripts", self.bin, self.work, self.state):
            path.mkdir(parents=True)
        for name in ("security", "PlistBuddy", "codesign", "xcrun", "mktemp"):
            target = self.bin / name
            target.write_text(FAKE_TOOL.replace("#!PYTHON", "#!" + sys.executable, 1))
            target.chmod(0o755)
        script = (REPO / "install_ipa.sh").read_text()
        script = script.replace("/usr/libexec/PlistBuddy", shlex.quote(str(self.bin / "PlistBuddy")))
        (self.repo / "install_ipa.sh").write_text(script)
        (self.repo / "scripts/signing_receipt.py").write_text(RECEIPT_CLI)
        (self.repo / "scripts/signing_expiry.py").write_text(EXPIRY_CLI)

        self.build = self.root / "build signing resource" / "VRPlay.app"
        self.build.mkdir(parents=True)
        profile = {"UUID": "NEW-BUILD-PROFILE", "Entitlements": {
            "application-identifier": "FIXTURETEAM." + BUNDLE}}
        self.profile = plistlib.dumps(profile)
        (self.build / "embedded.mobileprovision").write_bytes(self.profile)
        (self.build / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": BUNDLE}))
        (self.build / "payload-marker").write_text("BUILD resource, not installed IPA")
        (self.build / "signature-marker").write_text("BUILD signature, not final signature")
        self.entitlements = self.root / "permissions with spaces.xcent"
        self.entitlements.write_bytes(plistlib.dumps(profile["Entitlements"]))
        self.ipa = self.repo / "视频 & video.ipa"
        with zipfile.ZipFile(self.ipa, "w") as archive:
            archive.writestr("Payload/Original App.app/Info.plist", plistlib.dumps({
                "CFBundleIdentifier": "com.fixture.original"}))
            archive.writestr("Payload/Original App.app/embedded.mobileprovision", b"OLD IPA PROFILE")
            archive.writestr("Payload/Original App.app/payload-marker", "IPA payload content")

        self.receipt = self.state / "receipt.json"
        self.previous_receipt = b'{"previous": "successful installation"}\n'
        self.receipt.write_bytes(self.previous_receipt)
        self.env = dict(os.environ)
        for name in ("SIGNING_DEVICE_ID", "SIGNING_PROFILE_BEFORE", "SIGNING_REFRESH_MODE"):
            self.env.pop(name, None)
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + self.env["PATH"],
            "VRPLAY_RECEIPT_FIXTURE": str(self.root),
            "VRPLAY_RECEIPT_MODE": "success",
            "SIGNING_MONITOR_DIR": str(self.state),
            "DEVICE": "CoreDevice Identifier with spaces",
            "IDENTITY": "Fixture Apple Development identity",
            "BUNDLE_ID": BUNDLE,
            "BUILD": str(self.build),
            "ENTITLEMENTS": str(self.entitlements),
        })

    def run_install(self, mode="success", answer="yes\n"):
        self.env["VRPLAY_RECEIPT_MODE"] = mode
        return subprocess.run(["bash", str(self.repo / "install_ipa.sh"), str(self.ipa)],
                              env=self.env, input=answer, text=True, capture_output=True, timeout=20)

    def events(self):
        log = self.root / "events.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def assert_cleaned(self):
        self.assertEqual(list(self.work.iterdir()), [], "temporary re-signed payload must be removed")
        self.assertEqual((self.build / "embedded.mobileprovision").read_bytes(), self.profile)
        self.assertEqual((self.build / "signature-marker").read_text(), "BUILD signature, not final signature")

    def assert_no_new_receipt(self):
        self.assertFalse(any(event["tool"] == "receipt" for event in self.events()))
        self.assertEqual(self.receipt.read_bytes(), self.previous_receipt)

    def test_success_records_final_payload_after_install_before_cleanup(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = self.events()
        receipt = json.loads(self.receipt.read_text())
        self.assertTrue(receipt["exists"])
        self.assertTrue(receipt["installed_before_record"])
        self.assertEqual(receipt["key"], "vrplay")
        self.assertEqual(receipt["bundle"], BUNDLE)
        self.assertEqual(receipt["expected_bundle"], BUNDLE)
        self.assertEqual(receipt["device"], self.env["DEVICE"])
        self.assertEqual(receipt["profile_uuid"], "NEW-BUILD-PROFILE")
        self.assertEqual(receipt["payload"], "IPA payload content")
        self.assertEqual(receipt["signature"], "final re-signed payload")
        self.assertNotEqual(Path(receipt["app"]), self.build)
        self.assertFalse(Path(receipt["app"]).exists())
        order = [event["tool"] for event in events]
        self.assertLess(order.index("installed"), order.index("receipt"))
        self.assertLess(order.index("receipt"), order.index("expiry"))
        self.assert_cleaned()

    def test_hardware_udid_takes_precedence_over_coredevice_identifier(self):
        self.env["SIGNING_DEVICE_ID"] = HARDWARE_ID
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.receipt.read_text())["device"], HARDWARE_ID)
        installed = next(event for event in self.events() if event["tool"] == "installed")
        self.assertEqual(installed["device"], self.env["DEVICE"])
        self.assert_cleaned()

    def test_install_failure_preserves_previous_record_and_exit_code(self):
        result = self.run_install(mode="install_failure")
        self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
        self.assertNotIn("安装成功：", result.stdout)
        self.assert_no_new_receipt()
        self.assert_cleaned()

    def test_user_cancellation_preserves_previous_record(self):
        result = self.run_install(answer="no\n")
        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertIn("已取消安装", result.stdout)
        self.assert_no_new_receipt()
        self.assertEqual(self.events(), [])
        self.assert_cleaned()

    def test_recorder_failure_only_warns_and_keeps_successful_install(self):
        result = self.run_install(mode="recorder_failure")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("安装成功：", result.stdout)
        self.assertIn("统一签名到期记录保存失败", result.stderr)
        self.assertIn("FIXTURE_EXPIRY_REPORT", result.stdout)
        receipts = [event for event in self.events() if event["tool"] == "receipt"]
        self.assertEqual(len(receipts), 1)
        self.assertTrue(receipts[0]["installed_before_record"])
        self.assertEqual(self.receipt.read_bytes(), self.previous_receipt)
        self.assert_cleaned()

    def test_signature_verification_failure_never_records_or_installs(self):
        result = self.run_install(mode="verification_failure")
        self.assertEqual(result.returncode, 12, result.stdout + result.stderr)
        self.assert_no_new_receipt()
        self.assertFalse(any(event["tool"] == "xcrun" for event in self.events()))
        self.assert_cleaned()


if __name__ == "__main__":
    unittest.main()
