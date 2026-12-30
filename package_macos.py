"""Offline macOS build with native Zig launcher, standalone CPython and locked wheels."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from PIL import Image, ImageDraw
from package_check import TREASURE_SOURCES, VERSION, treasure_resources

ROOT = Path(__file__).resolve().parent
MAC = ROOT / "mac"
NAME = "水岸塔塔游戏助手"
EXE = "ShuianTata"
RUNTIME = {
    "arm64": ("aarch64", "AppleSilicon", "8f49cf65aeaf5f9e412ba809c8fd298bdd062e51995dcbe68fc566d70495ead4"),
    "x86_64": ("x86_64", "Intel", "b97d29d167d50b9e266b853edfcf8a2ff7923fb063cdf72c7e8f62e4ea9fc2f6"),
}


def verified(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Wrong file hash: {path}")
    return path


def icon(out):
    im = Image.new("RGBA", (1024, 1024))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((79, 79, 945, 945), radius=195, fill="#007971")
    d.polygon([(224, 274), (389, 367), (512, 196), (635, 367), (800, 274),
               (716, 547), (308, 547)], fill="#ffe5a3")
    d.ellipse((465, 396, 559, 490), fill="#007971")
    for x in (251, 501):
        d.arc((x, 470, x+272, 724), 0, 180, fill="white", width=53)
    im.save(out, "ICNS")


def install_runtime(cache, resources, arch):
    target, _, digest = RUNTIME[arch]
    with tarfile.open(verified(cache / (target + ".tgz"), digest)) as tf:
        for item in tf:
            if not item.isfile() or not item.name.startswith("python/lib/"):
                continue
            if any(s in item.name for s in ("/site-packages/", "/pkgconfig/", "/config-3.",
                                             "/__pycache__/", "/idlelib/", "/ensurepip/")):
                continue
            if item.name.endswith((".pyc", ".a", ".tbd.in")):
                continue
            tf.extract(item, resources, filter="data")
    packages = resources / "python/lib/python3.12/site-packages"
    for wheel, digest in json.loads((MAC / "wheels.json").read_text())[arch].items():
        with zipfile.ZipFile(verified(cache / arch / wheel, digest)) as z:
            # The locked wheels all use purelib/platlib at the archive root.
            if any(".data/" in s for s in z.namelist()):
                raise ValueError("wheel needs .data relocation: " + wheel)
            z.extractall(packages)


def copy_app(dest):
    code = [ROOT / name for name in (
        "app.py local_ocr.py desktop_ui.py wechat_backend.py macos_backend.py wechat_hunt.py "
        "wechat_lineups.py wechat_tasks.py engine.py hunt.py audio_alert.py activity_transport.py "
        "fishing_adb.py visual.py adb_backend.py package_check.py package_windows.py package_macos.py "
        "LICENSE NOTICE.md requirements.txt assets/hunt/wx/NOTICE.md mac/launcher.c mac/bootstrap.py "
        "mac/wheels.json mac/使用说明.txt mac/BUILD.md"
    ).split()]
    code += [ROOT / name for name in TREASURE_SOURCES]
    code += [p for p in (ROOT / "third_party").rglob("*") if p.is_file() and (
        p.name in ("LICENSE", "NOTICE.md", "INTEGRATION.md") or
        (p.suffix == ".py" and ("tt_fish" not in p.parts or "fisher" in p.parts)))]
    assets = [ROOT / path for path in treasure_resources(ROOT)]
    for folder in ("assets", "third_party/tt_mainline", "third_party/tt_fish/assets",
                   "third_party/gold_local/templates"):
        assets.extend(p for p in (ROOT / folder).rglob("*")
                      if p.suffix in (".png", ".json", ".onnx", ".txt", ".wav"))
    boards = (ROOT / "assets/mainline/reference_boards.txt").read_text(encoding="utf-8")
    assets += [ROOT / "data/formation_test" / line for line in boards.splitlines()]
    for path in code + assets:
        out = dest / path.relative_to(ROOT)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, out)
    (dest / "resources.txt").write_text("\n".join(sorted(p.relative_to(ROOT).as_posix()
                                                       for p in assets)), encoding="utf-8")
    with zipfile.ZipFile(dest / "sources.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(code):
            z.write(p, p.relative_to(ROOT))
        for p in (dest.parent / "python").rglob("*"):
            if p.is_file() and ("license" in p.name.lower() or "notice" in p.name.lower()):
                z.write(p, "licenses/" + p.relative_to(dest.parent).as_posix())


def archive(bundle, output):
    def store(z, path, key, mode):
        info = zipfile.ZipInfo(key)
        info.create_system = 3
        info.external_attr = (stat.S_IFREG | mode) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, path.read_bytes(), compresslevel=5)
    with zipfile.ZipFile(output, "w") as z:
        store(z, MAC / "使用说明.txt", "使用说明.txt", 0o644)
        for p in sorted(bundle.rglob("*")):
            if p.is_file():
                mode = 0o755 if p.name == EXE or p.suffix in (".so", ".dylib") else 0o644
                store(z, p, NAME + ".app/" + p.relative_to(bundle).as_posix(), mode)


def build(opts):
    target, flavor, _ = RUNTIME[opts.arch]
    opts.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=opts.cache, prefix="stage-") as stage:
        bundle = Path(stage) / (EXE + ".app")
        contents = bundle / "Contents"
        resources = contents / "Resources"
        (contents / "MacOS").mkdir(parents=True)
        resources.mkdir()
        icon(resources / "Water.icns")
        info = dict(CFBundleDevelopmentRegion="zh_CN", CFBundleDisplayName=NAME,
                    CFBundleName=NAME, CFBundleIdentifier="com.jackshrine.shuiantata",
                    CFBundleExecutable=EXE, CFBundlePackageType="APPL", CFBundleIconFile="Water.icns",
                    CFBundleInfoDictionaryVersion="6.0", CFBundleShortVersionString=VERSION,
                    CFBundleVersion="10701", LSMinimumSystemVersion="14.0", NSHighResolutionCapable=True,
                    NSPrincipalClass="NSApplication", NSRequiresAquaSystemAppearance=True,
                    NSScreenCaptureUsageDescription="仅截取绑定的微信游戏窗口，在本机识别活动画面。",
                    NSAccessibilityUsageDescription="仅在开启自动操作后，用于点击前台微信游戏窗口。")
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run([opts.zig, "cc", "-target", target + "-macos.14.0", "-Os",
                        "-Wl,-headerpad,0x1000", "-Wl,-rpath,@executable_path/../Resources/python/lib",
                        "-Wl,-rpath,/usr/lib/swift",
                        MAC / "launcher.c", "-o", contents / "MacOS" / EXE], check=True)
        install_runtime(opts.cache, resources, opts.arch)
        copy_app(resources / "assistant")
        subprocess.run([opts.signer, "sign", bundle], check=True)
        outfile = opts.out / f"ShuianTata-{VERSION}-macOS-{flavor}.zip"
        temp = Path(stage) / outfile.name
        archive(bundle, temp)
        with zipfile.ZipFile(temp) as z:
            if z.testzip() is not None:
                raise RuntimeError("CRC error")
        shutil.move(str(temp), str(outfile))
        print(flavor, outfile, hashlib.sha256(outfile.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch", choices=RUNTIME)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--signer", default="rcodesign")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    build(parser.parse_args())
