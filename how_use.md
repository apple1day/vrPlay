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

`install_ipa_auto.sh` 自动列出根目录 IPA，选择设备，通过 Xcode 编译已有 VRPlay App ID（默认 `com.anxiong.vrplay`，Team `8S268HD8GR`），提取 Xcode 实际使用的证书并验证其属于描述文件，然后调用原有 `install_ipa.sh`。构建缓存位于 `~/Library/Caches/VRPlay/ipa-signing`。每次运行尝试刷新签名，不会主动注册其他 Bundle ID。

指定文件：

```bash
bash install_ipa_auto.sh "rPlayer_VR_&_3D_Video_Player_v8_1_2_blatant.ipa"
```

指定已连接设备（两台 Mac 均可）：

```bash
DEVICE=xiong bash install_ipa_auto.sh
```

原有 `bash install_ipa.sh` 仍可在已准备好 `/tmp/vrplay_build` 签名资源时使用；多 IPA 需要指定路径。旧脚本可通过 `IDENTITY` 指定与描述文件匹配的证书。

## 在 iPhone 或 iPad 的“文件”中查看视频

公司和家里的脚本都会在签名前检查所选 IPA 中主 App 的 `Info.plist`。如果 `UIFileSharingEnabled` 或 `LSSupportsOpeningDocumentsInPlace` 缺失、关闭或类型错误，脚本会将其改为布尔值 `true`。签名后再次读取即将安装的 App，两个键都通过校验才安装。修改只发生在临时解压的 App 中，原 IPA 可重复使用。仓库中的 `project.yml` 用于生成本地 VRPlay 工程的配置。

1. 安装后打开播放器，再进入“文件”→“浏览”→“我的 iPhone”（iPad 上为“我的 iPad”）。脚本会打印应用的默认名称。仓库自带 IPA 对应的文件夹是 `rPlayer`。
2. 如果还找不到，连接 Mac，在 Finder 侧边栏选择设备，打开“文件”标签，将仓库的 `Tests/Fixtures/VRPlaySmoke_360_LR.mp4` 拖到对应播放器上。传输完成后，回到手机的“我的 iPhone”查看该视频。这一步可以用一份已知的本地文件验证共享的 `Documents` 目录。

## 常见问题

- `0xe8008018`：检查证书是否吊销、是否与描述文件匹配；新版使用 Xcode 实际签名证书而非随意选择第一个证书。
- 免费签名 App 达到 3 个：备份后手动卸载不需要的 App。`com.example.vrplay` 与 `com.anxiong.vrplay` 不同，不会互相覆盖。脚本不会自动删除任何 App。
- 免费签名通常 7 天到期；若 Xcode 无法刷新，请检查账号、网络和注册额度。
- 相同 Bundle ID 可能覆盖原有应用并继承其数据，请先备份。签名通过不代表 IPA 安全或一定能启动。
