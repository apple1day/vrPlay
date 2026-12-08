#!/usr/bin/env python3
"""Unified, read-only development-signing expiry report for three iOS products."""

import argparse
import datetime as dt
import json
import math
from pathlib import Path
import sys

from signing_receipt import (APP_KEYS, SigningRecordError, atomic_json, bundle_info,
                             inspect_artifact, iso_utc, parse_utc, state_directory,
                             utc_now, validate_receipt)

REPO = Path(__file__).resolve().parents[1]
APPS = {
    "vrplay": {"name": "vrPlay", "bundle_id": "com.anxiong.vrplay",
               "renew": "DEVICE=\"你的设备UDID\" bash refresh_ipa_signing.sh"},
    "nice-ios": {"name": "NiceVideos", "bundle_id": "com.anxiong.nicevideos",
                 "renew": "sh refresh.sh --variant ios --renew"},
    "nice-ios15": {"name": "NiceVideos iOS15", "bundle_id": "com.anxiong.nicevideos15",
                   "renew": "sh refresh.sh --variant ios15 --renew"},
    "cassette": {"name": "Cassette", "bundle_id": "com.anxiong.cassette.b",
                 "renew": "sh refresh-cassette-signing.sh --force-renew"},
}
SOURCE_NAMES = {"install_receipt": "上次成功安装", "local_app": "本地构建包",
                "local_ipa": "指定 IPA", "documented_history": "历史记录",
                "missing": "未找到", "error": "读取失败"}
STATUS_NAMES = {"ok": "未临近", "warning": "建议续签", "urgent": "尽快续签",
                "expired": "已到期", "unknown": "待复核"}


def assignments(values, option):
    result = {}
    for value in values:
        key, separator, target = value.partition("=")
        if not separator or key not in APPS or not target.strip() or key in result:
            raise SigningRecordError("{} 需要不重复的 KEY=VALUE；KEY: {}".format(option, ", ".join(APP_KEYS)))
        result[key] = target
    return result


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="一次检查 vrPlay、NiceVideos（含 iOS15）和 Cassette 的签名到期记录。只读，不续签。")
    parser.add_argument("--only", action="append", choices=APP_KEYS, help="只检查指定对象，可重复")
    parser.add_argument("--app", action="append", default=[], metavar="KEY=PATH", help="指定 .app / IPA；覆盖该对象的自动证据")
    parser.add_argument("--bundle-id", action="append", default=[], metavar="KEY=ID", help="指定自定义 Bundle ID")
    parser.add_argument("--state-dir", type=Path, default=state_directory(), help="安装回执目录（支持 SIGNING_MONITOR_DIR）")
    parser.add_argument("--root", action="append", default=[], type=Path, help="补充仓库或仓库父目录，可重复")
    parser.add_argument("--device", help="按回执中的设备标识精确筛选；不会连接设备")
    parser.add_argument("--warn-hours", type=float, default=48, help="提前预警小时数，默认 48")
    parser.add_argument("--json", action="store_true", help="仅向标准输出打印 JSON")
    parser.add_argument("--output", type=Path, help="另存 JSON 报告（仅指定时写文件）")
    parser.add_argument("--no-scan", action="store_true", help="只读安装回执与历史，不搜索本地构建包")
    parser.add_argument("--no-history", action="store_true", help="不显示仓库记载的 vrPlay 历史日期")
    args = parser.parse_args(argv)
    if not math.isfinite(args.warn_hours) or args.warn_hours <= 0 or args.warn_hours > 8760:
        parser.error("--warn-hours 必须大于 0 且不超过 8760")
    try:
        args.apps = assignments(args.app, "--app")
        args.bundles = assignments(args.bundle_id, "--bundle-id")
    except SigningRecordError as error:
        parser.error(str(error))
    return args


def expiry_state(expires_at, now, warn_hours=48):
    if not expires_at:
        return "unknown"
    seconds = (parse_utc(expires_at) - now).total_seconds()
    if seconds <= 0:
        return "expired"
    if seconds <= min(24, warn_hours) * 3600:
        return "urgent"
    if seconds <= warn_hours * 3600:
        return "warning"
    return "ok"


def load_receipts(state_dir, device=None):
    records, issues, latest = [], [], {}
    directory = Path(state_dir).expanduser()
    if not directory.exists():
        return records, issues
    if not directory.is_dir():
        return records, ["回执目录不是目录：" + str(directory)]
    try:
        paths = sorted(directory.glob("installed-*.json"))
    except OSError as error:
        return records, ["无法读取回执目录：" + str(error)]
    for path in paths:
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                raise SigningRecordError("回执超过 2 MiB")
            value = validate_receipt(json.loads(path.read_text(encoding="utf-8")))
            if device and value["device_id"].casefold() != device.casefold():
                continue
            value["receipt_path"] = str(path)
            identity = (value["app_key"], value["bundle_id"], value["device_id"].casefold())
            previous = latest.get(identity)
            if not previous or parse_utc(value["installed_at"]) > parse_utc(previous["installed_at"]):
                latest[identity] = value
            elif parse_utc(value["installed_at"]) == parse_utc(previous["installed_at"]):
                fields = ("components", "expires_at", "complete", "signature_verified", "version", "build")
                if any(value.get(field) != previous.get(field) for field in fields):
                    message = "相同 App/设备/安装时间存在冲突回执：" + str(path)
                    issues.append(message)
                    known = [r for r in (previous, value) if r.get("expires_at")]
                    conservative = min(known, key=lambda r: parse_utc(r["expires_at"])) if known else previous
                    latest[identity] = dict(conservative, complete=False,
                                            issues=list(conservative["issues"]) + [message])
        except (OSError, ValueError, TypeError) as error:
            issues.append("无法使用回执 {}：{}".format(path.name, error))
    records.extend(latest.values())
    return records, issues


def default_roots(extra):
    home = Path.home()
    return list(dict.fromkeys([REPO, REPO.parent, Path.cwd(), home / "mine/anxiong/app",
                               home / "code/mac_app"] + [Path(p).expanduser() for p in extra]))


def discover_artifacts(roots, bundles, home=None):
    """Search bounded build-output locations; never scan cached profiles/raw IPAs."""
    home = Path(home) if home is not None else Path.home()
    candidates = set()
    derived = home / "Library/Developer/Xcode/DerivedData"
    candidates.update(derived.glob("*/Build/Products/*-iphoneos/*.app"))
    # This is the VRPlay signing-resource build, NOT the final re-signed IPA.
    signing_build = home / "Library/Caches/VRPlay/ipa-signing/Build/Products/Debug-iphoneos/VRPlay.app"
    if signing_build.is_dir():
        candidates.add(signing_build)
    aliases = ("vrPlay", "nice", "git_nice", "cassette", "b_cassette")
    patterns = ("build/Build/Products/*-iphoneos/*.app", "build/*-iphoneos/*.app",
                "DerivedData/Build/Products/*-iphoneos/*.app", "DerivedData/*/Build/Products/*-iphoneos/*.app")
    for root in roots:
        root = Path(root).expanduser()
        for project in [root] + [root / name for name in aliases]:
            if not project.is_dir():
                continue
            for platform in (project, project / "ios", project / "ios15"):
                for pattern in patterns:
                    candidates.update(platform.glob(pattern))
    result = {key: [] for key in bundles}
    for path in sorted(candidates, key=str):
        try:
            identifier = bundle_info(path)["CFBundleIdentifier"]
        except (OSError, ValueError, TypeError):
            # A known app name with unreadable Info.plist remains visible as an
            # error candidate instead of disappearing from the report.
            names = {"VRPlay.app": "vrplay", "NiceVideos.app": "nice-ios", "NiceVideos15.app": "nice-ios15",
                     "Cassette.app": "cassette", "CassettePersonal.app": "cassette"}
            key = names.get(path.name)
            if key in result:
                result[key].append(path)
            continue
        for key, expected in bundles.items():
            if identifier == expected:
                result[key].append(path)
    return result


def history_entries():
    path = REPO / "signing-history.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("entries"), list):
        raise SigningRecordError("历史记录格式无法识别")
    result = []
    for value in data["entries"]:
        if not isinstance(value, dict) or value.get("app_key") not in APPS:
            raise SigningRecordError("历史记录 App key 无效")
        parse_utc(value.get("expires_at"))
        result.append(dict(value, source_kind="documented_history", complete=False,
                           current_device_verified=False, issues=["历史安装日期，尚未在本机重新核验"]))
    return result


def decorate(key, value, now, warn_hours):
    result = dict(value, app_key=key, name=APPS[key]["name"], current_device_verified=False)
    result.setdefault("issues", [])
    result.setdefault("complete", False)
    result.setdefault("expires_at", None)
    expires_at = result["expires_at"]
    state = expiry_state(expires_at, now, warn_hours)
    result["expiry_state"] = state
    result["status"] = state if result["complete"] else "unknown"
    result["remaining_seconds"] = math.floor((parse_utc(expires_at) - now).total_seconds()) if expires_at else None
    result["needs_review"] = not result["complete"] or result["source_kind"] != "install_receipt"
    result["renew_command"] = APPS[key]["renew"]
    if result.get("installed_at") and parse_utc(result["installed_at"]) > now + dt.timedelta(minutes=5):
        result["issues"] = list(result["issues"]) + ["安装记录时间在未来，请核对系统时钟"]
        result.update(status="unknown", needs_review=True, complete=False)
    if any(c.get("profile_created_at") and parse_utc(c["profile_created_at"]) > now + dt.timedelta(minutes=5)
           for c in result.get("components", [])):
        result["issues"] = list(result["issues"]) + ["描述文件签发时间在未来，请核对系统时钟和签名资料"]
        result.update(status="unknown", needs_review=True, complete=False)
    return result


def build_report(args, now=None):
    now = now or utc_now()
    keys = [key for key in APPS if not args.only or key in args.only]
    bundles = {key: args.bundles.get(key, APPS[key]["bundle_id"]) for key in keys}
    receipts, issues = load_receipts(args.state_dir, args.device)
    selected = {}
    for key in keys:
        # Receipts preserve custom Bundle IDs automatically unless the caller
        # explicitly selects a particular ID. Show all device/ID groups.
        selected[key] = [r for r in receipts if r["app_key"] == key and
                         (key not in args.bundles or r["bundle_id"] == bundles[key])]
    missing = {key: bundles[key] for key in keys if not selected[key] and key not in args.apps}
    candidates = {key: [] for key in keys}
    if missing and not args.no_scan:
        try:
            candidates.update(discover_artifacts(default_roots(args.root), missing))
        except OSError as error:
            issues.append("本地构建包搜索不完整：" + str(error))
    history = []
    if not args.no_history:
        try:
            history = history_entries()
        except (OSError, ValueError, TypeError) as error:
            issues.append("无法读取历史记录：" + str(error))
    entries = []
    for key in keys:
        values = []
        paths = [Path(args.apps[key]).expanduser()] if key in args.apps else candidates.get(key, [])
        if key not in args.apps and selected[key]:
            values = sorted(selected[key], key=lambda r: (r["device_id"], r["bundle_id"]))
        elif paths:
            for path in paths:
                try:
                    value = inspect_artifact(path, bundles[key])
                    if key == "vrplay" and "ipa-signing/Build/Products" in str(path):
                        value["note"] = "VRPlay 的签名资源构建包；真正安装的重签 IPA 是另一个临时产物"
                    if len(paths) > 1:
                        value["note"] = "找到多份本地产物，分别列出；尚未确认哪份已安装"
                    values.append(value)
                except (OSError, ValueError, TypeError) as error:
                    values.append({"source_kind": "error", "artifact_path": str(path),
                                   "complete": False, "expires_at": None, "issues": [str(error)]})
        else:
            values = [r for r in history if r["app_key"] == key and r.get("bundle_id") == bundles[key]
                      and (not args.device or r.get("device_id", "").casefold() == args.device.casefold())]
            if not values:
                values = [{"source_kind": "missing", "bundle_id": bundles[key], "complete": False,
                           "expires_at": None, "issues": ["没有匹配的安装回执或本地产物；请指定 .app，或在下次续签后检查"]}]
        entries.extend(decorate(key, value, now, args.warn_hours) for value in values)
    needs_review = bool(issues) or any(e["needs_review"] for e in entries)
    due = any(e["expiry_state"] in ("expired", "urgent", "warning") for e in entries)
    return {"schema_version": 1, "checked_at": iso_utc(now),
            "timezone": now.astimezone().strftime("%Z (UTC%z)"), "warn_hours": args.warn_hours,
            "current_device_verified": False, "entries": entries, "issues": issues,
            "exit_code": 2 if needs_review else (1 if due else 0)}


def local_date(value):
    return parse_utc(value).astimezone().strftime("%Y-%m-%d %H:%M:%S %z") if value else "未知"


def remaining(seconds):
    if seconds is None:
        return "未知"
    if seconds <= 0:
        return "已到期"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    return "{}天{}时{}分".format(days, hours, rest // 60) if seconds >= 60 else "不足1分钟"


def print_report(report):
    print("三个 App 签名到期检查（NiceVideos 两个版本独立统计）")
    print("检查时间：{}；提前 {:g} 小时预警".format(local_date(report["checked_at"]), report["warn_hours"]))
    print("到期取主 App / 扩展描述文件与实际签名证书的最早日期。")
    print("\nApp | 到期时间（本地时区） | 剩余 | 状态 | 依据")
    for entry in report["entries"]:
        state = STATUS_NAMES[entry["status"]]
        if entry["status"] == "unknown" and entry["expiry_state"] in ("expired", "urgent", "warning"):
            state += " / 记录" + STATUS_NAMES[entry["expiry_state"]]
        print("{} | {} | {} | {} | {}".format(entry["name"], local_date(entry["expires_at"]),
              remaining(entry["remaining_seconds"]), state, SOURCE_NAMES[entry["source_kind"]]))
        details = []
        if entry.get("bundle_id"):
            details.append("Bundle ID=" + entry["bundle_id"])
        if entry.get("device_id"):
            device = entry["device_id"]
            details.append("设备=" + ("…" + device[-6:] if len(device) > 8 else device))
        if entry.get("installed_at"):
            details.append("记录于 " + local_date(entry["installed_at"]))
        if details:
            print("  " + "；".join(details))
        if entry.get("artifact_path") and entry["source_kind"] != "install_receipt":
            print("  产物：" + entry["artifact_path"])
        if entry.get("limiting_component"):
            asset = "描述文件" if entry.get("limiting_asset") == "profile_expires_at" else "实际签名证书"
            print("  最早到期：{}（{}）".format(entry["limiting_component"], asset))
        if entry.get("note"):
            print("  " + entry["note"])
        for issue in entry["issues"]:
            print("  提示：" + issue)
    if report["issues"]:
        print("\n其他检查问题：")
        for issue in report["issues"]:
            print("- " + issue)
    keys = list(dict.fromkeys(e["app_key"] for e in report["entries"] if e["needs_review"] or e["expiry_state"] != "ok"))
    if keys:
        print("\n需要续签时，在对应仓库运行（本工具只展示命令）：")
        for key in keys:
            print("  {}: {}".format(APPS[key]["name"], APPS[key]["renew"]))
    print("\n依据为上次安装记录或本地产物，未实时读取手机；通过 Xcode/其他电脑覆盖安装后需重新核对。")
    print("退出码：{}（0=记录齐全且未临近；1=临近/已到期；2=有未知、历史或本地产物需复核）".format(report["exit_code"]))


def main(argv=None):
    args = parse_args(argv)
    try:
        report = build_report(args)
        if args.output:
            atomic_json(args.output.expanduser(), report)
    except (OSError, ValueError, TypeError) as error:
        print("检查未完成：{}".format(error), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print_report(report)
        if args.output:
            print("JSON 报告：" + str(args.output.expanduser().resolve()))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
