#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
TEAM_ID="${TEAM_ID:-8S268HD8GR}"
BUNDLE_ID="${BUNDLE_ID:-com.anxiong.vrplay}"
DERIVED="${DERIVED:-$HOME/Library/Caches/VRPlay/ipa-signing}"
BUILD="$DERIVED/Build/Products/Debug-iphoneos/VRPlay.app"
ENTITLEMENTS="$DERIVED/Build/Intermediates.noindex/VRPlay.build/Debug-iphoneos/VRPlay.build/VRPlay.app.xcent"
fail() { echo "错误：$*" >&2; exit 1; }
IPA="${1:-}"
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
cd "$ROOT"
# Delimit the variable before UTF-8 punctuation; parsing is locale-dependent.
echo "准备本机签名资源（复用已有 Bundle ID：${BUNDLE_ID}）"
xcodegen generate
xcodebuild -project VRPlay.xcodeproj -scheme VRPlay -configuration Debug \
  -destination 'generic/platform=iOS' -derivedDataPath "$DERIVED" \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration \
  DEVELOPMENT_TEAM="$TEAM_ID" CODE_SIGN_STYLE=Automatic \
  PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID" build
[[ -f "$BUILD/embedded.mobileprovision" && -f "$ENTITLEMENTS" ]] || fail "Xcode 未生成签名资源"
codesign --verify --deep --strict "$BUILD"
CHECK="$(mktemp -d)"
trap 'rm -rf "$CHECK"' EXIT
security cms -D -i "$BUILD/embedded.mobileprovision" > "$CHECK/profile.plist"
(cd "$CHECK" && codesign -d --extract-certificates "$BUILD")
IDENTITY="$(python3 - "$CHECK/profile.plist" "$CHECK/codesign0" "$TEAM_ID" "$BUNDLE_ID" <<'PY'
import sys, plistlib, hashlib, datetime
from pathlib import Path
p = plistlib.loads(Path(sys.argv[1]).read_bytes())
cert = Path(sys.argv[2]).read_bytes()
if cert not in p.get("DeveloperCertificates", []):
    sys.exit("Xcode 签名证书不在描述文件中")
if p["ExpirationDate"] <= datetime.datetime.utcnow():
    sys.exit("描述文件已过期")
if p["Entitlements"]["application-identifier"] != sys.argv[3] + "." + sys.argv[4]:
    sys.exit("描述文件 App ID 不匹配")
print(hashlib.sha1(cert).hexdigest().upper())
PY
)"
[[ -n "$IDENTITY" ]] || fail "无法匹配 Xcode 使用的证书"
security find-identity -v -p codesigning | awk -v id="$IDENTITY" '$2==id && !/CSSMERR/{ok=1} END{exit !ok}' || fail "签名证书不可用"
echo "匹配证书：$IDENTITY"
echo "若提示免费签名 App 已达 3 个，请先备份并手动卸载不需要的 App；脚本不会自动删除。"
echo "旧版 com.example.vrplay 与 com.anxiong.vrplay 是不同 App ID。"
IDENTITY="$IDENTITY" DEVICE="$DEVICE" BUNDLE_ID="$BUNDLE_ID" BUILD="$BUILD" ENTITLEMENTS="$ENTITLEMENTS" \
  bash "$ROOT/install_ipa.sh" "$IPA"
