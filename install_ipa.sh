#!/bin/bash
set -euo pipefail

# Install an authorized IPA with an existing development profile.
# Run: bash install_ipa.sh [path/to/app.ipa]
# Optional overrides: IDENTITY, DEVICE, BUNDLE_ID, BUILD, ENTITLEMENTS.
ROOT="$(cd "$(dirname "$0")" && pwd)"
IDENTITY="${IDENTITY:-}"
DEVICE="${DEVICE:-}"
BUNDLE_ID="${BUNDLE_ID:-com.anxiong.vrplay}"
BUILD="${BUILD:-/tmp/vrplay_build/Build/Products/Debug-iphoneos/VRPlay.app}"
PROFILE="$BUILD/embedded.mobileprovision"
ENTITLEMENTS="${ENTITLEMENTS:-/tmp/vrplay_build/Build/Intermediates.noindex/VRPlay.build/Debug-iphoneos/VRPlay.build/VRPlay.app.xcent}"

fail() { echo "错误：$*" >&2; exit 1; }
IPA="${1:-}"
if [[ -z "$IPA" ]]; then
    shopt -s nullglob
    files=("$ROOT"/*.ipa)
    [[ ${#files[@]} -eq 1 ]] || fail "请指定 IPA 路径（根目录必须恰好有一个 IPA 才能自动选择）"
    IPA="${files[0]}"
fi
[[ -f "$IPA" ]] || fail "找不到 IPA：$IPA"
[[ -f "$PROFILE" && -f "$ENTITLEMENTS" ]] || fail "缺少签名资源，请先使用 Xcode 编译已有 VRPlay 工程"
command -v python3 >/dev/null || fail "缺少 python3"
[[ -f "$ROOT/scripts/signing_expiry.py" ]] || fail "缺少到期信息脚本，请完整更新仓库后重试"
if [[ -z "$IDENTITY" ]]; then
    IDENTITY="$(security find-identity -v -p codesigning | awk '/Apple Development/ && !/CSSMERR/ && !found {found=1; print $2}')"
fi
[[ -n "$IDENTITY" ]] || fail "找不到可用 Apple Development 证书"
if [[ -z "$DEVICE" ]]; then
    xcrun devicectl list devices
    read -r -p "请输入目标 iPhone 的 Identifier 或设备名称：" DEVICE
fi
[[ -n "$DEVICE" ]] || fail "未指定设备"
echo "IPA: $IPA"
echo "设备: $DEVICE"
echo "Bundle ID: $BUNDLE_ID"
echo "仅安装可信且有授权的 IPA；同一 Bundle ID 可能覆盖现有应用并继承数据。请先备份。"
read -r -p "是否继续 (yes/no)？" CONFIRM
case "$CONFIRM" in yes|YES|Yes|y|Y) ;; *) echo "已取消安装。"; exit 130 ;; esac
WORK="$(mktemp -d /tmp/ipa-install.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
security cms -D -i "$PROFILE" > "$WORK/profile.plist"
APP_ID="$(/usr/libexec/PlistBuddy -c 'Print Entitlements:application-identifier' "$WORK/profile.plist")"
[[ "$APP_ID" == *".$BUNDLE_ID" ]] || fail "描述文件与 Bundle ID 不匹配"
[[ "$(/usr/libexec/PlistBuddy -c 'Print application-identifier' "$ENTITLEMENTS")" == "$APP_ID" ]] || fail "权限文件与描述文件不匹配"
echo "[1/6] 解压 IPA"
unzip -q "$IPA" -d "$WORK"
shopt -s nullglob
apps=("$WORK"/Payload/*.app)
[[ ${#apps[@]} -eq 1 ]] || fail "Payload 中必须恰好有一个 App"
APP="${apps[0]}"
[[ -z "$(find "$APP" -name '*.appex' -print -quit)" ]] || fail "App Extension 需要独立签名配置"
echo "[2/6] 设置 Bundle ID"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$APP/Info.plist"
cp "$PROFILE" "$APP/embedded.mobileprovision"
echo "[3/6] 签名内部组件"
find "$APP" -depth \( -name '*.framework' -o -name '*.dylib' \) -print0 |
while IFS= read -r -d '' ITEM; do
    codesign --force --sign "$IDENTITY" --timestamp=none "$ITEM"
done
echo "[4/6] 签名 App"
codesign --force --sign "$IDENTITY" --entitlements "$ENTITLEMENTS" --generate-entitlement-der --timestamp=none "$APP"
echo "[5/6] 验证签名"
codesign --verify --deep --strict --verbose=4 "$APP"
echo "[6/6] 安装"
xcrun devicectl device install app --device "$DEVICE" "$APP"
echo "安装成功：$BUNDLE_ID"
# Persist the exact final payload while it still exists, only after install.
# A reporting failure must not turn a successful install into a failed renewal.
if ! python3 -X utf8 "$ROOT/scripts/signing_receipt.py" record \
    --app-key vrplay --app "$APP" --device "${SIGNING_DEVICE_ID:-$DEVICE}" --bundle-id "$BUNDLE_ID"; then
    echo "安装已成功，但统一签名到期记录保存失败；请保留下方到期信息并稍后复核。" >&2
fi
# Read the exact profile embedded in the installed payload, after installation succeeds.
if security cms -D -i "$APP/embedded.mobileprovision" > "$WORK/installed-profile.plist" && \
    python3 -X utf8 "$ROOT/scripts/signing_expiry.py" "$WORK/installed-profile.plist" \
      --previous-profile "${SIGNING_PROFILE_BEFORE:-}" \
      --refresh-mode "${SIGNING_REFRESH_MODE:-existing}"; then
    :
else
    echo "安装已成功，但无法读取签名到期信息；请勿将本次安装视为已续期七天。" >&2
fi
