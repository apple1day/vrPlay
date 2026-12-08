# IPA 一键安装与统一签名到期检查

仅用于可信且有授权的 IPA。连接并解锁 iPhone，在 Xcode 登录对应 Personal Team；安装 XcodeGen（`brew install xcodegen`）。

## 三个 App 统一签名到期检查

在本仓库运行一次，即可汇总 **vrPlay、NiceVideos、NiceVideos iOS 15 和 Cassette**。NiceVideos 两个版本使用不同的签名，分别显示；Cassette 的 Widget 也参与检查。

公司电脑：

```bash
cd /Users/even/mine/anxiong/app/vrPlay
sh check-app-signatures.sh
```

家里电脑：

```bash
cd /Users/houjiaying/code/mac_app/vrPlay
sh check-app-signatures.sh
```

也可以在 Finder 双击 `check-app-signatures.command`，读完结果按回车关闭。脚本会显示精确到期日期、时区、剩余天/时/分、签名证据来源，以及最早到期的组件；当前未安装的版本可以用 `--only` 排除：

```bash
sh check-app-signatures.sh --only vrplay --only nice-ios --only cassette
```

**只执行检查，不构建、不重签、不安装、不移动任何描述文件，也不创建后台任务。** 读取历史回执不需要连接手机；要读取本地 `.app` 或 IPA 的签名，需要 macOS、Python 3.8+、`security`、`codesign` 和 `openssl`。不需要安装 Python 第三方库。

### 提醒规则与证据

| 日期范围 | 报告 |
| --- | --- |
| 超过 48 小时 | 未临近 |
| 剩余 24–48 小时 | 建议续签 |
| 剩余不超过 24 小时 | 尽快续签 |
| 已到期（包括恰好到期） | 已到期 |
| 缺少、损坏、历史日期或检查不完整 | 待复核，保留已知日期 |

“到期”采用各主 App / 扩展内 `ExpirationDate` 与**实际签名证书** `NotAfter` 的最早值，作为开发签名的保守续签提醒。证书来自 `codesign --extract-certificates` 的实际 leaf；不会对 profile 允许的所有候选证书取最小值。JSON 保留两种日期及最早到期的组件，方便复查。

证据优先级为：用户 `--app` 显式指定的产物 → 上次成功安装回执 → 已知构建目录的本地产物 → 仓库历史记录 → 未知。显式路径错误时直接报告错误，不会静默回退。相同 App 的不同设备/Bundle ID 分行展示；同一设备有多份本地产物时全部列出，**不会挑最晚到期的一份当作手机当前签名**。

默认不读取描述文件缓存或桌面备份；它们可能对应已被替换的旧签名。也不会自动扫描仓库原始 IPA、`.ipa_work` 或任意临时目录。vrPlay 的持久 `~/Library/Caches/VRPlay/ipa-signing/.../VRPlay.app` 仅是获取签名资源的构建包，会单独说明，不能代表最终重签后安装的 IPA。

vrPlay 在本仓库 `how_use.md` 留有 **2026-12-12 11:45:14（UTC+08:00）** 的实测历史到期日期，保存在 `signing-history.json`。没有更新证据时会显示这条记录并标注“待复核”；NiceVideos 和 Cassette 没有日期证据时显示“未知”。工具不会按安装时间加七天推算期限。

### 安装成功后自动记录

三个仓库配套更新后的续签脚本会在**安装命令成功后、临时包删除前**，把实际安装产物的元数据写入：

```text
~/Library/Application Support/AppSigningMonitor/
```

记录包括 App/设备标识、版本、UTC 安装时间、主 App 与扩展的 profile UUID/摘要、实际签名证书摘要和到期时间，不含私钥、证书原文或完整 profile。记录只在本机保存，文件权限为 `0600`；同 App / Bundle ID / 设备原子更新，不同设备互不覆盖。安装失败或取消不产生新回执，写入失败只警告，保留旧文件，不改变已成功安装的结果。

请同时更新 `apple1day/nice` 和 `apple1day/cassette` 的配套脚本，后续正常续签就会自动产生回执；旧脚本产生的桌面 `manifest.json` / `signing-result.json` 不属于安装成功回执。只更新检查器不能追溯补造过去的安装记录。Cassette 的返回码 `2` 可能表示已安装但有效期未延长，这种情况仍会记录真实安装结果。

回执只证明当时安装命令成功，**不等于实时从手机读回签名**。如果之后在 Xcode、另一台电脑或其他脚本里覆盖安装，需按最新安装重新核对；两台 Mac 的本地回执不会自动同步。NiceVideos/Cassette App 内的签名页可用于核对当前安装包。工具不查询证书吊销状态，也不保证 App 一定能够启动。

### 常用参数

提前三天提醒，只看指定手机：

```bash
sh check-app-signatures.sh --warn-hours 72 --device "00008110-00016DD90AD8401E"
```

设备按回执内保存的标识精确筛选，建议续签时使用硬件 UDID。普通 vrPlay 手动安装若用了设备名称，则记录该名称；后续可用同名筛选，或改用硬件 UDID 续签。

指定本地产物（路径包含空格时保留引号）：

```bash
sh check-app-signatures.sh --only cassette \
  --app "cassette=$HOME/Library/Developer/Xcode/DerivedData/Cassette-SignRefresh/Build/Products/Debug-iphoneos/Cassette.app"

sh check-app-signatures.sh --only vrplay --app "vrplay=/完整路径/已重签.ipa"
```

自定义 Bundle ID 或增加项目搜索根目录：

```bash
sh check-app-signatures.sh --only nice-ios \
  --app "nice-ios=/完整路径/NiceVideos.app" --bundle-id "nice-ios=你的.Bundle.ID"

sh check-app-signatures.sh --root "/Users/even/mine/anxiong/app"
```

安装回执自动保留真实 Bundle ID，已有自定义 ID 回执无需手工覆盖；`--bundle-id` 也可以用于筛选指定 ID 的回执。

导出 JSON，或仅用回执检查（适合另行接入自己的定时任务）：

```bash
sh check-app-signatures.sh --output "$HOME/Desktop/signing-report.json"
sh check-app-signatures.sh --json --no-scan --no-history
```

默认只向终端输出，只有 `--output` 才另存报告。JSON 内含完整本机路径和目标设备标识，请按自己的本地记录保存。可用 `--state-dir` 指定检查目录；若所有续签入口也要改用相同目录，则在各入口设置 `SIGNING_MONITOR_DIR`。

| 检查器退出码 | 含义 |
| --- | --- |
| `0` | 选中的对象都有完整安装记录，且均未进入预警期 |
| `1` | 记录完整，但至少一项临近或已到期 |
| `2` | 有未知、读取错误、历史日期或仅本地产物，需要复核；报告仍可含已到期项目 |

官方依据：[Apple 个人开发者账号期限](https://developer.apple.com/help/account/basics/about-your-developer-account/)、[TN3125 描述文件与允许签名者](https://developer.apple.com/documentation/technotes/tn3125-inside-code-signing-provisioning-profiles)、[TN3161 实际签名证书及本地校验边界](https://developer.apple.com/documentation/technotes/tn3161-inside-code-signing-certificates)。该工具用于这三个 App 的开发签名，不能将其结果直接套用于 App Store 或 Developer ID 分发。

## 普通安装：家里电脑

```bash
cd /Users/houjiaying/code/mac_app/vrPlay
git pull
bash install_ipa_auto.sh
```

## 普通安装：公司电脑

```bash
cd /Users/even/mine/anxiong/app/vrPlay
git pull
bash install_ipa_auto.sh
```

## 通用脚本

`install_ipa_auto.sh` 自动列出根目录 IPA，选择设备，通过 Xcode 编译已有 VRPlay App ID（默认 `com.anxiong.vrplay`，Team `8S268HD8GR`），提取 Xcode 实际使用的证书并验证其属于描述文件，然后调用原有 `install_ipa.sh`。构建缓存位于 `~/Library/Caches/VRPlay/ipa-signing`。每次运行允许 Xcode 按需更新签名资源，不保证每次都获得新的七天有效期。

指定文件：

```bash
bash install_ipa_auto.sh "rPlayer_VR_&_3D_Video_Player_v8_1_2_blatant.ipa"
```

指定已连接设备（两台 Mac 均可）：

```bash
DEVICE=xiong bash install_ipa_auto.sh
```

原有 `bash install_ipa.sh` 仍可在已准备好 `/tmp/vrplay_build` 签名资源时使用；多 IPA 需要指定路径。旧脚本可通过 `IDENTITY` 指定与描述文件匹配的证书。

## 强制刷新签名（推荐）

### 公司电脑（2026-12-05 真机验证通过）

给 `xiong` 这台 iPhone 刷新并重新安装，直接使用已验证的硬件 UDID：

```bash
cd /Users/even/mine/anxiong/app/vrPlay
git pull --ff-only origin main
DEVICE="00008110-00016DD90AD8401E" bash refresh_ipa_signing.sh
```

出现 `是否继续 (yes/no)？` 时输入 `yes`。本次实测已成功安装 `com.anxiong.vrplay`，新描述文件自签发起有效 7 天：签发于 **2026-12-05 11:45:14**，到期时间由 **2026-12-06 16:58:55** 延长至 **2026-12-12 11:45:14**（以上均为 UTC+08:00）。这是本次验证记录，后续以每次运行末尾显示的实际日期为准。

### 家里电脑（同一台 xiong 手机）

```bash
cd /Users/houjiaying/code/mac_app/vrPlay
git pull --ff-only origin main
DEVICE="00008110-00016DD90AD8401E" bash refresh_ipa_signing.sh
```

以上硬件 UDID 属于 `xiong`，直接使用会跳过 CoreDevice 详情查询；换手机时需修改 `DEVICE`。不指定 `DEVICE` 会列出设备并让你选择；也可以填设备名称或 `devicectl` 显示的 Identifier。指定 IPA：

```bash
DEVICE="00008110-00016DD90AD8401E" bash refresh_ipa_signing.sh "rPlayer_VR_&_3D_Video_Player_v8_1_2_blatant.ipa"
```

等价入口：保留上述 `DEVICE`，把 `bash refresh_ipa_signing.sh` 换成 `bash install_ipa_auto.sh --force-refresh`；也支持通过 `FORCE_REFRESH=1` 启用强制刷新。

如果设备详情查询没有响应，可以把 `DEVICE` 换成手机的**真实硬件 UDID**。硬件 UDID（新设备通常是 `8 位十六进制-16 位十六进制`）会直接用于构建和安装，跳过详情查询；`8-4-4-4-12` 格式的 CoreDevice Identifier 仍需要转换。可在 Xcode 的设备信息中查看，或手动运行 `xcrun devicectl list devices --columns UDID` 查看。

新版启动即显示 `[1/5]` 至 `[5/5]` 的阶段进度。设备列表与详情查询默认最多等待 15 秒，等待时每 5 秒显示状态；超时会明确报错，查询阶段尚未移走旧签名缓存。`Ctrl-C` 会终止本次查询的子进程。需要调整查询上限时可设置 `DEVICE_QUERY_TIMEOUT=30`（1–120 秒）；此设置只控制设备查询，不限制 Xcode 编译时间。

强制流程先确认所选设备的真实 UDID，再备份并移走**指定 Team 与 Bundle ID 精确匹配的开发描述文件**，执行 Xcode `clean build` 申请签名资源，检查新描述文件包含该设备，最后重新签名并安装。会同时检查旧缓存目录和 [Xcode 16 起的新缓存目录](https://developer.apple.com/documentation/xcode-release-notes/xcode-16-release-notes)。通配描述文件可能被其他 App 共用，会保留并提示；最终仍以到期日期的比较结果判断是否延长。

备份在 `~/Library/Application Support/VRPlay/SigningBackups/`，每次结束显示本次具体目录。构建、签名、安装失败或取消时自动恢复旧缓存，已有的新文件不会被覆盖；成功后旧文件继续保存在备份目录。需要手动恢复时：

```bash
python3 scripts/refresh_profiles.py restore --backup-dir "运行末尾显示的完整备份目录"
```

## 签名到期与续期

安装成功后，脚本从最终安装包的 `embedded.mobileprovision` 读取签发时间、到期时间和剩余天／小时／分钟，按当前 Mac 的本地时区显示。自动脚本还会与构建前本机缓存的同一 App 描述文件比较，明确显示到期时间已延长、未延长或提前；没有旧缓存时会说明无法比较。取消或安装失败不会输出安装成功后的有效期摘要。

[Personal Team 描述文件自签发起有效七天](https://developer.apple.com/help/account/basics/about-your-developer-account/)，并非每次安装后重新计时。[Xcode 默认会复用本地满足要求的描述文件](https://developer.apple.com/help/account/provisioning-profiles/edit-download-or-delete-profiles/)，所以 `-allowProvisioningUpdates` 只是允许更新，重新签名或安装本身不会延长旧文件的 `ExpirationDate`。以末尾实际到期时间为准。

需要主动刷新时连接手机运行 `refresh_ipa_signing.sh`；这是按 Apple 官方方法强制触发申请，**不保证 Apple 每次都签发更晚到期的描述文件**。末尾明确显示“到期时间已延长”“到期时间未延长”或“到期时间提前”；没有旧快照时说明无法比较。判断依据是实际 `ExpirationDate`，不是 `BUILD SUCCEEDED` 或 UUID 是否变化。比较对象为构建前本机缓存，不是直接读取手机里旧安装的签名。

`install_ipa.sh` 单独运行只复用已有签名资源。所有入口都没有后台定时续期功能。显示日期为描述文件的有效期；证书被吊销等情况仍可能使 App 提前不可用。

## 常见问题

- `git pull` 后运行刷新脚本一直空白：旧版在第一条提示前调用了隐藏输出、没有超时的设备详情查询。更新后会显示当前阶段并限制查询时间；也可直接用硬件 UDID 跳过这次查询。若后续停在 Xcode 构建或安装阶段，请解锁手机、确认信任并检查连接，同时保留对应阶段的完整输出。
- `BUNDLE_ID�: unbound variable`：旧脚本的 `$BUNDLE_ID` 紧接中文括号，部分区域设置下会误读变量名。执行 `git pull` 后重试；新版已改为 `${BUNDLE_ID}`，无需重新配置 Bundle ID。
- `0xe8008018`：检查证书是否吊销、是否与描述文件匹配；新版使用 Xcode 实际签名证书而非随意选择第一个证书。
- 免费签名 App 达到 3 个：备份后手动卸载不需要的 App。`com.example.vrplay` 与 `com.anxiong.vrplay` 不同，不会互相覆盖。脚本不会自动删除任何 App。
- 免费签名通常 7 天到期；若 Xcode 无法刷新，请检查账号、网络和注册额度。
- 相同 Bundle ID 可能覆盖原有应用并继承其数据，请先备份。签名通过不代表 IPA 安全或一定能启动。
