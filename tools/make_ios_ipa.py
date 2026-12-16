"""Package the iOS app as an IPA for sideloading on a normal iPhone.

iOS will not install an unsigned app. Sideloadly or AltStore signs this
IPA with an Apple ID. The app itself uses no jailbreak APIs.

Usage:
    python tools/make_ios_ipa.py [path-to-VoicePaste-binary]

The default binary path is dist/ios/VoicePaste. Build that binary with
the Theos Makefile in ios/VoicePaste, or with swiftc and an iPhoneOS SDK.
"""

from __future__ import annotations

import plistlib
import shutil
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "ios" / "VoicePaste"
OUTPUT = ROOT / "dist" / "ios"
APP_NAME = "VoicePaste.app"
EXECUTABLE = "VoicePaste"


def check_binary(path: Path) -> None:
    """Stop on anything that is not a 64-bit arm64 executable."""
    header = path.read_bytes()[:32]
    if len(header) < 32:
        raise SystemExit(f"{path} is too small to be an app binary.")
    magic = int.from_bytes(header[0:4], "little")
    cpu = int.from_bytes(header[4:8], "little")
    file_type = int.from_bytes(header[12:16], "little")
    if magic != 0xFEEDFACF:
        raise SystemExit(f"{path} is not a 64-bit Mach-O file.")
    if cpu != 0x0100000C:
        raise SystemExit(f"{path} is not built for arm64.")
    if file_type != 2:
        raise SystemExit(f"{path} is not an executable.")


def main() -> None:
    binary = Path(sys.argv[1]) if len(sys.argv) > 1 else OUTPUT / EXECUTABLE
    if not binary.is_file():
        raise SystemExit(
            f"Missing app binary: {binary}\n"
            "Build the Swift sources first, then put the binary there."
        )
    check_binary(binary)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    app = OUTPUT / APP_NAME
    if app.exists():
        shutil.rmtree(app)
    app.mkdir()

    shutil.copy2(binary, app / EXECUTABLE)
    (app / EXECUTABLE).chmod(0o755)
    for icon in sorted((SOURCE / "Resources").glob("Icon*.png")):
        shutil.copy2(icon, app / icon.name)

    plist = plistlib.loads((SOURCE / "Resources" / "Info.plist").read_bytes())
    plist["CFBundleExecutable"] = EXECUTABLE
    (app / "Info.plist").write_bytes(plistlib.dumps(plist))
    (app / "PkgInfo").write_bytes(b"APPL????")

    ipa = OUTPUT / "VoicePaste-unsigned.ipa"
    if ipa.exists():
        ipa.unlink()
    with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(app.rglob("*")):
            if not file.is_file():
                continue
            arcname = Path("Payload") / APP_NAME / file.relative_to(app)
            info = zipfile.ZipInfo(str(arcname))
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if file.name == EXECUTABLE else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(info, file.read_bytes())

    size = ipa.stat().st_size / (1024 * 1024)
    print(f"Built {ipa} ({size:.1f} MB)")
    print("Sign it with Sideloadly or AltStore before you install it.")


if __name__ == "__main__":
    main()
