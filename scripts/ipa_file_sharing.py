"""Enable Files access on the extracted main app, or verify its signed plist."""

import argparse
import plistlib
import sys
from pathlib import Path


SHARING_KEYS = ("UIFileSharingEnabled", "LSSupportsOpeningDocumentsInPlace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plist", type=Path)
    parser.add_argument("--check", action="store_true",
                        help="verify without writing and print the app's default display name")
    args = parser.parse_args()
    raw = args.plist.read_bytes()
    info = plistlib.loads(raw)
    if not isinstance(info, dict):
        sys.exit(f"{args.plist} 的根节点必须是字典")

    invalid = [key for key in SHARING_KEYS if info.get(key) is not True]
    if args.check:
        if invalid:
            sys.exit("文件共享校验失败，以下键必须为布尔值 true：" + ", ".join(invalid))
        print(info.get("CFBundleDisplayName") or info.get("CFBundleName") or args.plist.parent.stem)
    elif invalid:
        for key in invalid:
            info[key] = True
        fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist00") else plistlib.FMT_XML
        args.plist.write_bytes(plistlib.dumps(info, fmt=fmt, sort_keys=False))
        print("已将文件共享配置设为布尔值 true：" + ", ".join(invalid))


if __name__ == "__main__":
    main()
