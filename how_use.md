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

## 常见问题

- `BUNDLE_ID�: unbound variable`：旧脚本的 `$BUNDLE_ID` 紧接中文括号，部分区域设置下会误读变量名。执行 `git pull` 后重试；新版已改为 `${BUNDLE_ID}`，无需重新配置 Bundle ID。
- `0xe8008018`：检查证书是否吊销、是否与描述文件匹配；新版使用 Xcode 实际签名证书而非随意选择第一个证书。
- 免费签名 App 达到 3 个：备份后手动卸载不需要的 App。`com.example.vrplay` 与 `com.anxiong.vrplay` 不同，不会互相覆盖。脚本不会自动删除任何 App。
- 免费签名通常 7 天到期；若 Xcode 无法刷新，请检查账号、网络和注册额度。
- 相同 Bundle ID 可能覆盖原有应用并继承其数据，请先备份。签名通过不代表 IPA 安全或一定能启动。
