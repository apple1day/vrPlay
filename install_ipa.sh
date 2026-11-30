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
command -v python3 >/dev/null || fail "缺少 python3，无法检查 IPA 文件共享配置"
[[ -f "$PROFILE" && -f "$ENTITLEMENTS" ]] || fail "缺少签名资源，请先使用 Xcode 编译已有 VRPlay 工程"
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
case "$CONFIRM" in yes|YES|Yes|y|Y) ;; *) exit 0 ;; esac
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
echo "[2/6] 设置 Bundle ID 和主 App 文件共享配置"
PLIST="$APP/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$PLIST"
python3 "$ROOT/scripts/ipa_file_sharing.py" "$PLIST"
cp "$PROFILE" "$APP/embedded.mobileprovision"
echo "[3/6] 签名内部组件"
find "$APP" -depth \( -name '*.framework' -o -name '*.dylib' \) -print0 |
while IFS= read -r -d '' ITEM; do
    codesign --force --sign "$IDENTITY" --timestamp=none "$ITEM"
done
echo "[4/6] 签名 App"
codesign --force --sign "$IDENTITY" --entitlements "$ENTITLEMENTS" --generate-entitlement-der --timestamp=none "$APP"
echo "[5/6] 验证签名和文件共享配置"
codesign --verify --deep --strict --verbose=4 "$APP"
APP_NAME="$(python3 "$ROOT/scripts/ipa_file_sharing.py" "$PLIST" --check)"
echo "已核验 UIFileSharingEnabled 和 LSSupportsOpeningDocumentsInPlace 均为布尔值 true"
echo "[6/6] 安装"
xcrun devicectl device install app --device "$DEVICE" "$APP"
echo "安装成功：$BUNDLE_ID"
echo "在“文件”→“浏览”→“我的 iPhone”（iPad 上为“我的 iPad”）中查找 $APP_NAME。名称可能随系统语言变化。"
