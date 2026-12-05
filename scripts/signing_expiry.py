#!/usr/bin/env python3
"""Report expiry from the provisioning profile actually embedded in an app."""

import argparse
import datetime as dt
import plistlib
import sys
from pathlib import Path
from xml.parsers.expat import ExpatError

UTC = dt.timezone.utc
READ_ERRORS = (OSError, ValueError, TypeError, OverflowError, ExpatError)


def read_profile(path):
    with Path(path).open("rb") as stream:
        try:
            profile = plistlib.load(stream)
        except AttributeError as error:
            # Some Python versions leak AttributeError for malformed <date> tags.
            raise ValueError("描述文件包含无法解析的 plist 日期或字段") from error
    if not isinstance(profile, dict):
        raise ValueError("描述文件内容不是字典")
    return profile


def profile_date(profile, key):
    value = profile.get(key)
    if not isinstance(value, dt.datetime):
        raise ValueError("描述文件缺少有效日期：" + key)
    # plistlib normally returns naive dates, which are UTC in Apple plists.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def local_time(value):
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z (UTC%z)")


def duration(delta):
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 60:
        return "不足 1 分钟（{} 秒）".format(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    return "{} 天 {} 小时 {} 分钟".format(days, hours, minutes)


def application_id(profile):
    entitlements = profile.get("Entitlements")
    value = entitlements.get("application-identifier") if isinstance(entitlements, dict) else None
    return value if isinstance(value, str) and value else None


def comparison(profile, expires, previous_path):
    prefix = "刷新结果：与构建前本机缓存相比，"
    if not previous_path:
        return prefix + "无可读取的旧描述文件，无法判断本次是否延长。"
    try:
        previous = read_profile(previous_path)
        old_expiry = profile_date(previous, "ExpirationDate")
    except READ_ERRORS as error:
        return prefix + "旧描述文件无法解析，不能比较（{}）。".format(error)
    current_id, previous_id = application_id(profile), application_id(previous)
    if not current_id or not previous_id:
        return prefix + "描述文件缺少 App ID，无法确认比较对象。"
    if current_id != previous_id:
        return prefix + "App ID 不同，不能用于判断本次续期。"
    current_team, previous_team = profile.get("TeamIdentifier"), previous.get("TeamIdentifier")
    if current_team and previous_team and current_team != previous_team:
        return prefix + "开发团队不同，不能用于判断本次续期。"
    difference = expires - old_expiry
    if difference.total_seconds() > 0:
        return prefix + "到期时间已延长 {}（原到期：{}）。".format(duration(difference), local_time(old_expiry))
    if difference.total_seconds() < 0:
        return prefix + "到期时间提前 {}（原到期：{}）。".format(duration(-difference), local_time(old_expiry))
    return prefix + "到期时间未延长；本次重新签名没有重置有效期。"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", help="Decoded embedded.mobileprovision plist")
    parser.add_argument("--previous-profile", default="")
    parser.add_argument("--refresh-mode", choices=("xcode", "force", "existing"), default="existing")
    args = parser.parse_args()
    try:
        profile = read_profile(args.profile)
        created = profile_date(profile, "CreationDate")
        expires = profile_date(profile, "ExpirationDate")
        if expires <= created:
            raise ValueError("描述文件到期时间必须晚于签发时间")
    except READ_ERRORS as error:
        print("无法读取签名有效期：{}".format(error), file=sys.stderr)
        return 1

    now = dt.datetime.now(UTC)
    print("\n签名有效期（本次安装所用描述文件）")
    print("描述文件 UUID：" + str(profile.get("UUID", "未知")))
    print("描述文件签发时间：" + local_time(created))
    print("描述文件到期时间：" + local_time(expires))
    print("签发至到期的有效期：" + duration(expires - created))
    if expires <= now:
        print("当前状态：已过期，距到期已过去 " + duration(now - expires))
    else:
        print("当前剩余：" + duration(expires - now))
    if args.refresh_mode == "force":
        print("本次操作：已执行缓存刷新及 Xcode clean build；是否延长见下方比较。")
    if args.refresh_mode in ("xcode", "force"):
        print(comparison(profile, expires, args.previous_profile))
    else:
        print("刷新结果：此入口复用现有签名资源，未请求 Xcode 更新描述文件。")
    print("重新签名不保证从现在重新计 7 天，以实际 ExpirationDate 为准。")
    print("脚本没有后台自动续期；需要主动刷新时运行 bash refresh_ipa_signing.sh。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
