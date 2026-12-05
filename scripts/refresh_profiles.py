#!/usr/bin/env python3
"""Back up only one app's cached development profiles before requesting renewal."""

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.parsers.expat import ExpatError

READ_ERRORS = (OSError, ValueError, TypeError, ExpatError, subprocess.SubprocessError)


def cache_directories(home=None):
    home = Path.home() if home is None else Path(home)
    return (
        home / "Library/MobileDevice/Provisioning Profiles",
        home / "Library/Developer/Xcode/UserData/Provisioning Profiles",
    )


def decode_profile(path):
    result = subprocess.run(
        ["security", "cms", "-D", "-i", str(path)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
    )
    try:
        profile = plistlib.loads(result.stdout)
    except AttributeError as error:
        raise ValueError("描述文件包含无法解析的 plist 日期或字段") from error
    if not isinstance(profile, dict):
        raise ValueError("描述文件内容不是字典")
    return profile


def identity(profile):
    entitlements = profile.get("Entitlements", {})
    teams = profile.get("TeamIdentifier", [])
    if not isinstance(entitlements, dict) or not isinstance(teams, list):
        return [], "", False
    app_id = entitlements.get("application-identifier", "")
    return teams, app_id if isinstance(app_id, str) else "", entitlements.get("get-task-allow") is True


def same_app(profile, team_id, bundle_id):
    teams, app_id, _ = identity(profile)
    return team_id in teams and app_id == team_id + "." + bundle_id


def expiry(profile):
    value = profile.get("ExpirationDate")
    if not isinstance(value, dt.datetime):
        raise ValueError("缺少有效 ExpirationDate")
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value.astimezone(dt.timezone.utc)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_manifest(backup_dir, entries):
    temporary = backup_dir / "manifest.json.tmp"
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump({"version": 1, "entries": entries}, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(backup_dir / "manifest.json")


def prepare(team_id, bundle_id, backup_dir, embedded_profile, home=None):
    backup_dir = Path(backup_dir).absolute()
    if backup_dir.is_symlink() or (backup_dir.exists() and (not backup_dir.is_dir() or any(backup_dir.iterdir()))):
        raise ValueError("备份目录必须是空目录，且不能是符号链接")
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_dir.chmod(0o700)
    print("签名描述文件备份：{}".format(backup_dir), flush=True)

    candidates = []
    previous = None
    embedded_profile = Path(embedded_profile) if embedded_profile else None
    if embedded_profile and embedded_profile.is_file() and not embedded_profile.is_symlink():
        try:
            profile = decode_profile(embedded_profile)
            if same_app(profile, team_id, bundle_id):
                expiry(profile)
                previous = profile
        except READ_ERRORS:
            print("提示：旧构建描述文件无法解析，将尝试从缓存选择比较基准。", file=sys.stderr)

    for index, directory in enumerate(cache_directories(home)):
        if not directory.exists():
            continue
        for path in sorted(directory.iterdir()):
            if path.suffix not in (".mobileprovision", ".provisionprofile") or path.is_symlink() or not path.is_file():
                continue
            try:
                data = path.read_bytes()
                profile = decode_profile(path)
                if path.is_symlink() or path.read_bytes() != data:
                    raise ValueError("读取期间文件发生变化")
            except READ_ERRORS:
                print("提示：保留无法可靠解析的描述文件：{}".format(path), file=sys.stderr)
                continue
            teams, app_id, development = identity(profile)
            if team_id not in teams or not development:
                continue
            if "*" in app_id and fnmatch.fnmatchcase(team_id + "." + bundle_id, app_id):
                print("提示：保留共享通配描述文件，Xcode 可能继续复用：{}".format(path), file=sys.stderr)
                continue
            if not same_app(profile, team_id, bundle_id):
                continue
            try:
                expiry(profile)
            except READ_ERRORS:
                print("提示：保留缺少有效到期日期的描述文件：{}".format(path), file=sys.stderr)
                continue
            candidates.append((index, path, data, profile))

    if previous is None:
        dated = []
        for _, _, _, profile in candidates:
            try:
                dated.append((expiry(profile), profile))
            except READ_ERRORS:
                pass
        if dated:
            previous = max(dated, key=lambda item: item[0])[1]
    if previous is not None:
        with (backup_dir / "previous-profile.plist").open("xb") as stream:
            plistlib.dump(previous, stream)

    # Finish every backup and its recovery record before removing any cache file.
    entries = []
    write_manifest(backup_dir, entries)
    for index, source, data, _ in candidates:
        relative = str(Path(str(index)) / source.name)
        target = backup_dir / relative
        target.parent.mkdir(mode=0o700, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        entries.append({"source": str(source.absolute()), "backup": relative, "sha256": digest(data)})
        write_manifest(backup_dir, entries)

    moved = 0
    for entry in entries:
        source = Path(entry["source"])
        if source.is_symlink() or digest(source.read_bytes()) != entry["sha256"]:
            raise ValueError("缓存发生变化，停止移除：{}".format(source))
        source.unlink()
        moved += 1
    print("已备份并移走 {} 个匹配的开发描述文件；原文件可从备份恢复。".format(moved), flush=True)
    return moved


def restore(backup_dir, home=None):
    backup_dir = Path(backup_dir).absolute()
    manifest = backup_dir / "manifest.json"
    if not manifest.exists():
        return 0
    if backup_dir.is_symlink() or manifest.is_symlink():
        raise ValueError("恢复目录或清单不能是符号链接")
    with manifest.open(encoding="utf-8") as stream:
        record = json.load(stream)
    if not isinstance(record, dict) or record.get("version") != 1 or not isinstance(record.get("entries"), list):
        raise ValueError("恢复清单格式无效")
    allowed_directories = {str(path.absolute()) for path in cache_directories(home)}
    restored = 0
    for entry in record["entries"]:
        source = Path(entry["source"])
        relative = Path(entry["backup"])
        if (str(source.parent) not in allowed_directories or source.suffix not in (".mobileprovision", ".provisionprofile")
                or relative.is_absolute() or ".." in relative.parts):
            raise ValueError("恢复清单包含非预期路径")
        saved = backup_dir / relative
        if saved.is_symlink() or not saved.is_file() or backup_dir.resolve() not in saved.resolve().parents:
            raise ValueError("备份文件路径无效")
        data = saved.read_bytes()
        if digest(data) != entry["sha256"]:
            raise ValueError("备份校验失败：{}".format(saved))
        source.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".vrplay-profile-restore-", dir=str(source.parent))
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # A hard link publishes a complete file and atomically refuses to overwrite.
            os.link(str(temporary), str(source))
        except FileExistsError:
            if source.is_symlink() or not source.is_file() or source.read_bytes() != data:
                print("提示：保留现有描述文件，未覆盖；旧文件仍在：{}".format(saved), file=sys.stderr)
            continue
        finally:
            temporary.unlink()
        restored += 1
    if restored:
        print("已恢复 {} 个旧描述文件缓存；备份保留在：{}".format(restored, backup_dir), flush=True)
    return restored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("--team-id", required=True)
    prepare_parser.add_argument("--bundle-id", required=True)
    prepare_parser.add_argument("--backup-dir", required=True)
    prepare_parser.add_argument("--embedded-profile", default="")
    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("--backup-dir", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.team_id, args.bundle_id, args.backup_dir, args.embedded_profile)
        else:
            restore(args.backup_dir)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print("签名缓存操作失败：{}".format(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
