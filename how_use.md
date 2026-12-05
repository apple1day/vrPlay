# IPA 一键安装使用说明

仅用于可信且有授权的 IPA。连接并解锁 iPhone，在 Xcode 登录对应 Personal Team；安装 XcodeGen（`brew install xcodegen`）。

## 家里电脑

```bash
cd /Users/houjiaying/code/mac_app/vrPlay
git pull
bash install_ipa_auto.sh
```

## 公司电脑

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

## 强制刷新签名

公司电脑，给 `xiong` 这台 iPhone 刷新并重新安装：

```bash
cd /Users/even/mine/anxiong/app/vrPlay
git pull --ff-only origin main
DEVICE=xiong bash refresh_ipa_signing.sh
```

家里电脑：

```bash
cd /Users/houjiaying/code/mac_app/vrPlay
git pull --ff-only origin main
DEVICE=xiong bash refresh_ipa_signing.sh
```

不指定 `DEVICE` 会列出设备并让你选择；也可以填 `devicectl` 显示的 Identifier。指定 IPA：

```bash
DEVICE=xiong bash refresh_ipa_signing.sh "rPlayer_VR_&_3D_Video_Player_v8_1_2_blatant.ipa"
```

等价入口：`DEVICE=xiong bash install_ipa_auto.sh --force-refresh`，或 `FORCE_REFRESH=1 DEVICE=xiong bash install_ipa_auto.sh`。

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

- `BUNDLE_ID�: unbound variable`：旧脚本的 `$BUNDLE_ID` 紧接中文括号，部分区域设置下会误读变量名。执行 `git pull` 后重试；新版已改为 `${BUNDLE_ID}`，无需重新配置 Bundle ID。
- `0xe8008018`：检查证书是否吊销、是否与描述文件匹配；新版使用 Xcode 实际签名证书而非随意选择第一个证书。
- 免费签名 App 达到 3 个：备份后手动卸载不需要的 App。`com.example.vrplay` 与 `com.anxiong.vrplay` 不同，不会互相覆盖。脚本不会自动删除任何 App。
- 免费签名通常 7 天到期；若 Xcode 无法刷新，请检查账号、网络和注册额度。
- 相同 Bundle ID 可能覆盖原有应用并继承其数据，请先备份。签名通过不代表 IPA 安全或一定能启动。
