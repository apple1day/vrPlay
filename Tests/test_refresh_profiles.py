"""Exercise cache selection and recovery without touching real Apple profiles."""

import contextlib
import datetime as dt
import importlib.util
import io
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    "refresh_profiles", Path(__file__).resolve().parents[1] / "scripts/refresh_profiles.py"
)
refresh = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(refresh)


def profile(team="TEAM123", bundle="com.example.vrplay", expires=None, development=True):
    return {
        "TeamIdentifier": [team],
        "UUID": "fixture",
        "CreationDate": dt.datetime(2026, 12, 1),
        "ExpirationDate": expires or dt.datetime(2026, 12, 8),
        "Entitlements": {
            "application-identifier": team + "." + bundle,
            "get-task-allow": development,
        },
    }


class ProfileRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.backup = self.root / "backup"
        self.directories = refresh.cache_directories(self.home)
        for directory in self.directories:
            directory.mkdir(parents=True)
        self.output = io.StringIO()
        self.stdout_context = contextlib.redirect_stdout(self.output)
        self.stderr_context = contextlib.redirect_stderr(self.output)
        self.stdout_context.__enter__()
        self.stderr_context.__enter__()
        self.addCleanup(self.stdout_context.__exit__, None, None, None)
        self.addCleanup(self.stderr_context.__exit__, None, None, None)
        self.decoder = mock.patch.object(refresh, "decode_profile", side_effect=lambda path: plistlib.loads(path.read_bytes()))
        self.decoder.start()
        self.addCleanup(self.decoder.stop)

    def put(self, name="target.mobileprovision", contents=None, directory=0):
        path = self.directories[directory] / name
        path.write_bytes(plistlib.dumps(profile() if contents is None else contents))
        return path

    def prepare(self, embedded=""):
        return refresh.prepare("TEAM123", "com.example.vrplay", self.backup, embedded, home=self.home)

    def restore(self):
        return refresh.restore(self.backup, home=self.home)

    def baseline(self):
        return plistlib.loads((self.backup / "previous-profile.plist").read_bytes())

    def test_both_cache_locations_and_duplicate_names_are_recoverable(self):
        first = self.put("same.mobileprovision")
        second = self.put("same.mobileprovision", profile(expires=dt.datetime(2026, 12, 9)), 1)
        originals = {path: path.read_bytes() for path in (first, second)}
        self.assertEqual(self.prepare(), 2)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertEqual(self.backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.restore(), 2)
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.restore(), 0)

    def test_unrelated_shared_distribution_bad_and_symlink_profiles_are_untouched(self):
        selected = self.put()
        preserved = [
            self.put("other-app.mobileprovision", profile(bundle="com.example.music")),
            self.put("other-team.mobileprovision", profile(team="OTHER")),
            self.put("distribution.mobileprovision", profile(development=False)),
            self.put("wildcard.mobileprovision", profile(bundle="com.example.*")),
            self.put("bad-date.mobileprovision", dict(profile(), ExpirationDate="invalid")),
        ]
        broken = self.directories[0] / "broken.mobileprovision"
        broken.write_text("broken CMS", encoding="utf-8")
        preserved.append(broken)
        symlink = self.directories[0] / "linked.mobileprovision"
        symlink.symlink_to(selected)
        originals = {path: path.read_bytes() for path in preserved}
        self.assertEqual(self.prepare(), 1)
        self.assertTrue(symlink.is_symlink())
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertIn("共享通配描述文件", self.output.getvalue())

    def test_previous_build_is_preferred_even_when_expired(self):
        self.put(contents=profile(expires=dt.datetime(2026, 12, 14)))
        embedded = self.root / "embedded.mobileprovision"
        old = profile(expires=dt.datetime(2026, 12, 2))
        embedded.write_bytes(plistlib.dumps(old))
        self.prepare(embedded)
        self.assertEqual(self.baseline(), old)

    def test_mismatched_build_falls_back_to_latest_matching_cache(self):
        self.put("earlier.mobileprovision", profile(expires=dt.datetime(2026, 12, 6)))
        later = profile(expires=dt.datetime(2026, 12, 12))
        self.put("later.mobileprovision", later, 1)
        self.put("wrong-app.mobileprovision", profile(bundle="com.example.other", expires=dt.datetime(2026, 12, 20)))
        embedded = self.root / "embedded.mobileprovision"
        embedded.write_bytes(plistlib.dumps(profile(team="OTHER")))
        self.prepare(embedded)
        self.assertEqual(self.baseline(), later)

    def test_empty_cache_has_no_invented_baseline(self):
        self.assertEqual(self.prepare(), 0)
        self.assertFalse((self.backup / "previous-profile.plist").exists())
        self.assertEqual(self.restore(), 0)

    def test_failure_while_recording_backup_removes_no_cache(self):
        first = self.put("a.mobileprovision")
        second = self.put("b.mobileprovision", directory=1)
        original_write = refresh.write_manifest
        calls = 0

        def fail_late(directory, entries):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("simulated backup failure")
            original_write(directory, entries)

        with mock.patch.object(refresh, "write_manifest", side_effect=fail_late):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.restore(), 0)

    def test_failure_after_one_removal_can_restore_every_profile(self):
        first = self.put("a.mobileprovision")
        second = self.put("b.mobileprovision")
        unlink = Path.unlink

        def fail_second(path, *args, **kwargs):
            if path == second:
                raise OSError("simulated interrupted removal")
            return unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", fail_second):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.restore(), 1)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())

    def test_restore_preserves_new_profile_and_keeps_old_backup(self):
        destination = self.put()
        original = destination.read_bytes()
        self.prepare()
        new = plistlib.dumps(profile(expires=dt.datetime(2026, 12, 15)))
        destination.write_bytes(new)
        self.assertEqual(self.restore(), 0)
        self.assertEqual(destination.read_bytes(), new)
        self.assertEqual((self.backup / "0" / destination.name).read_bytes(), original)
        self.assertIn("未覆盖", self.output.getvalue())

    def test_restore_refuses_altered_backup(self):
        destination = self.put()
        self.prepare()
        (self.backup / "0" / destination.name).write_bytes(b"damaged backup")
        with self.assertRaisesRegex(ValueError, "备份校验失败"):
            self.restore()
        self.assertFalse(destination.exists())

    def test_restore_without_manifest_is_noop(self):
        self.assertEqual(self.restore(), 0)

    def test_nonempty_backup_directory_is_never_reused(self):
        source = self.put()
        self.backup.mkdir()
        unrelated = self.backup / "existing.txt"
        unrelated.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertTrue(source.exists())
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

    def test_restore_manifest_cannot_target_an_unrelated_directory(self):
        self.put()
        self.prepare()
        manifest = self.backup / "manifest.json"
        record = json.loads(manifest.read_text(encoding="utf-8"))
        outside = self.root / "unrelated.mobileprovision"
        record["entries"][0]["source"] = str(outside)
        manifest.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "非预期路径"):
            self.restore()
        self.assertFalse(outside.exists())


class ProfileDecodeTests(unittest.TestCase):
    def test_malformed_plist_date_becomes_a_recoverable_decode_error(self):
        xml = b'<plist version="1.0"><dict><key>ExpirationDate</key><date>bad-date</date></dict></plist>'
        with mock.patch.object(refresh.subprocess, "run", return_value=mock.Mock(stdout=xml)):
            with self.assertRaisesRegex(ValueError, "无法解析"):
                refresh.decode_profile(Path("fixture.mobileprovision"))


if __name__ == "__main__":
    unittest.main()
