#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
TEAM_ID="${TEAM_ID:-8S268HD8GR}"
BUNDLE_ID="${BUNDLE_ID:-com.anxiong.vrplay}"
DERIVED="${DERIVED:-$HOME/Library/Caches/VRPlay/ipa-signing}"
BUILD="$DERIVED/Build/Products/Debug-iphoneos/VRPlay.app"
ENTITLEMENTS="$DERIVED/Build/Intermediates.noindex/VRPlay.build/Debug-iphoneos/VRPlay.build/VRPlay.app.xcent"
fail() { echo "错误：$*" >&2; exit 1; }
FORCE_REFRESH="${FORCE_REFRESH:-0}"
IPA=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --force-refresh) FORCE_REFRESH=1 ;;
        -h|--help)
            echo "用法：bash install_ipa_auto.sh [--force-refresh] [IPA 路径]"
            echo "强制刷新：bash refresh_ipa_signing.sh [IPA 路径]"
            echo "可设置 DEVICE、TEAM_ID、BUNDLE_ID、DERIVED；FORCE_REFRESH=1 等同 --force-refresh。"
            exit 0 ;;
        --)
            shift
            [[ $# -le 1 && -z "$IPA" ]] || fail "只能指定一个 IPA"
            IPA="${1:-}"
            break ;;
        -*) fail "未知参数：$1" ;;
        *) [[ -z "$IPA" ]] || fail "只能指定一个 IPA"; IPA="$1" ;;
    esac
    shift
done
[[ "$FORCE_REFRESH" == 0 || "$FORCE_REFRESH" == 1 ]] || fail "FORCE_REFRESH 只能为 0 或 1"
if [[ -z "$IPA" ]]; then
    shopt -s nullglob
    files=("$ROOT"/*.ipa)
    [[ ${#files[@]} -gt 0 ]] || fail "根目录没有 IPA"
    if [[ ${#files[@]} -eq 1 ]]; then
        IPA="${files[0]}"
    else
        PS3="请选择 IPA 序号："
        select IPA in "${files[@]}"; do
            [[ -n "$IPA" ]] && break
        done
    fi
fi
[[ -n "$IPA" && -f "$IPA" ]] || fail "IPA 不存在"
IPA="$(cd "$(dirname "$IPA")" && pwd)/$(basename "$IPA")"
DEVICE="${DEVICE:-}"
if [[ -z "$DEVICE" ]]; then
    xcrun devicectl list devices
    read -r -p "请输入 iPhone 设备名称或 Identifier：" DEVICE
fi
[[ -n "$DEVICE" ]] || fail "未指定设备"
command -v xcodegen >/dev/null || fail "请先安装 XcodeGen：brew install xcodegen"
command -v python3 >/dev/null || fail "缺少 python3"
for tool in xcodebuild xcrun security codesign unzip; do
    command -v "$tool" >/dev/null || fail "缺少命令：$tool"
done
[[ -f "$ROOT/scripts/signing_expiry.py" && -f "$ROOT/scripts/refresh_profiles.py" ]] || fail "缺少签名辅助脚本，请完整更新仓库"
CHECK="$(mktemp -d)"
REFRESH_BACKUP_DIR=""
INSTALL_SUCCEEDED=0
cleanup() {
    local status=$?
    trap - EXIT
    if [[ -n "$REFRESH_BACKUP_DIR" && "$INSTALL_SUCCEEDED" != 1 ]]; then
        echo "本次未完成安装，正在恢复已备份的旧描述文件……" >&2
        if ! python3 -X utf8 "$ROOT/scripts/refresh_profiles.py" restore --backup-dir "$REFRESH_BACKUP_DIR"; then
            echo "自动恢复未完成，旧文件仍保存在：$REFRESH_BACKUP_DIR" >&2
        fi
    fi
    rm -rf "$CHECK"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
SIGNING_PROFILE_BEFORE=""
SIGNING_REFRESH_MODE=xcode
DESTINATION='generic/platform=iOS'
DEVICE_UDID=""
BUILD_ACTIONS=(build)
if [[ "$FORCE_REFRESH" == 1 ]]; then
    # CoreDevice Identifier and the hardware UDID are not interchangeable.
    # Resolve the selected phone before moving any signing resources.
    xcrun devicectl device info details --device "$DEVICE" --json-output "$CHECK/device.json" >/dev/null
    DEVICE_UDID="$(python3 - "$CHECK/device.json" <<'PY'
import json, re, sys
from pathlib import Path
device = json.loads(Path(sys.argv[1]).read_text())["result"]
udid = device.get("hardwareProperties", {}).get("udid", "")
if not re.fullmatch(r"[A-Fa-f0-9-]{16,64}", udid):
    sys.exit("无法读取所选设备的真实 UDID；请解锁手机并确认已信任此 Mac。")
print(udid)
PY
)"
    DESTINATION="platform=iOS,id=${DEVICE_UDID}"
    BUILD_ACTIONS=(clean build)
    SIGNING_REFRESH_MODE=force
fi
# Keep a read-only snapshot so a successful build is not mistaken for renewal.
if [[ -f "$BUILD/embedded.mobileprovision" ]]; then
    if security cms -D -i "$BUILD/embedded.mobileprovision" > "$CHECK/previous-profile.plist"; then
        SIGNING_PROFILE_BEFORE="$CHECK/previous-profile.plist"
    else
        echo "提示：无法读取构建前的描述文件，本次仅显示实际到期时间。" >&2
    fi
fi
cd "$ROOT"
# Delimit the variable before UTF-8 punctuation; parsing is locale-dependent.
echo "准备本机签名资源（复用已有 Bundle ID：${BUNDLE_ID}）"
xcodegen generate
if [[ "$FORCE_REFRESH" == 1 ]]; then
    BACKUP_PARENT="$HOME/Library/Application Support/VRPlay/SigningBackups"
    mkdir -p "$BACKUP_PARENT"
    REFRESH_BACKUP_DIR="$(mktemp -d "$BACKUP_PARENT/refresh-$(date +%Y%m%d-%H%M%S).XXXXXX")"
    echo "强制刷新：备份本 App 的开发描述文件缓存，再请求 Xcode 重新生成。"
    echo "目标设备 UDID：$DEVICE_UDID"
    python3 -X utf8 "$ROOT/scripts/refresh_profiles.py" prepare \
      --team-id "$TEAM_ID" --bundle-id "$BUNDLE_ID" \
      --backup-dir "$REFRESH_BACKUP_DIR" --embedded-profile "$BUILD/embedded.mobileprovision"
    SIGNING_PROFILE_BEFORE=""
    if [[ -f "$REFRESH_BACKUP_DIR/previous-profile.plist" ]]; then
        SIGNING_PROFILE_BEFORE="$REFRESH_BACKUP_DIR/previous-profile.plist"
    fi
else
    echo "允许 Xcode 按需更新描述文件；若复用旧文件，到期时间不会延长。"
fi
xcodebuild -project VRPlay.xcodeproj -scheme VRPlay -configuration Debug \
  -destination "$DESTINATION" -derivedDataPath "$DERIVED" \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration \
  DEVELOPMENT_TEAM="$TEAM_ID" CODE_SIGN_STYLE=Automatic \
  PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID" "${BUILD_ACTIONS[@]}"
[[ -f "$BUILD/embedded.mobileprovision" && -f "$ENTITLEMENTS" ]] || fail "Xcode 未生成签名资源"
codesign --verify --deep --strict "$BUILD"
security cms -D -i "$BUILD/embedded.mobileprovision" > "$CHECK/profile.plist"
(cd "$CHECK" && codesign -d --extract-certificates "$BUILD")
IDENTITY="$(python3 - "$CHECK/profile.plist" "$CHECK/codesign0" "$TEAM_ID" "$BUNDLE_ID" "$DEVICE_UDID" <<'PY'
import sys, plistlib, hashlib, datetime
from pathlib import Path
p = plistlib.loads(Path(sys.argv[1]).read_bytes())
cert = Path(sys.argv[2]).read_bytes()
if cert not in p.get("DeveloperCertificates", []):
    sys.exit("Xcode 签名证书不在描述文件中")
expires = p["ExpirationDate"]
if expires.tzinfo is None:
    expires = expires.replace(tzinfo=datetime.timezone.utc)
if expires <= datetime.datetime.now(datetime.timezone.utc):
    sys.exit("描述文件已过期")
if p["Entitlements"]["application-identifier"] != sys.argv[3] + "." + sys.argv[4]:
    sys.exit("描述文件 App ID 不匹配")
if sys.argv[3] not in p.get("TeamIdentifier", []):
    sys.exit("描述文件开发团队不匹配")
if sys.argv[5] and sys.argv[5] not in p.get("ProvisionedDevices", []):
    sys.exit("新描述文件不包含所选设备；请在 Xcode 中确认设备注册状态。")
print(hashlib.sha1(cert).hexdigest().upper())
PY
)"
[[ -n "$IDENTITY" ]] || fail "无法匹配 Xcode 使用的证书"
security find-identity -v -p codesigning | awk -v id="$IDENTITY" '$2==id && !/CSSMERR/{ok=1} END{exit !ok}' || fail "签名证书不可用"
echo "匹配证书：$IDENTITY"
echo "若提示免费签名 App 已达 3 个，请先备份并手动卸载不需要的 App；脚本不会自动删除。"
echo "旧版 com.example.vrplay 与 com.anxiong.vrplay 是不同 App ID。"
SIGNING_PROFILE_BEFORE="$SIGNING_PROFILE_BEFORE" SIGNING_REFRESH_MODE="$SIGNING_REFRESH_MODE" \
  IDENTITY="$IDENTITY" DEVICE="$DEVICE" BUNDLE_ID="$BUNDLE_ID" BUILD="$BUILD" ENTITLEMENTS="$ENTITLEMENTS" \
  bash "$ROOT/install_ipa.sh" "$IPA"
INSTALL_SUCCEEDED=1
if [[ -n "$REFRESH_BACKUP_DIR" ]]; then
    echo "旧描述文件备份保留在：$REFRESH_BACKUP_DIR"
fi
