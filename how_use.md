# IPA 一键安装使用说明

在 Mac 上连接并解锁 iPhone，确保已有有效的 VRPlay 开发签名资源，然后在终端执行：

```bash
cd /Users/houjiaying/code/mac_app/vrPlay

git pull

bash install_ipa.sh
```

将可信且有授权的 IPA 放在仓库根目录（仅有一个 IPA 时自动选择），按提示选择设备并确认安装。也可以指定文件：`bash install_ipa.sh "/path/to/app.ipa"`。

注意：复用相同 Bundle ID 可能覆盖现有 VRPlay，请先备份数据。签名描述文件过期或临时构建文件丢失时，需要通过 Xcode 重新生成。
