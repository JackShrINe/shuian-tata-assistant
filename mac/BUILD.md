# macOS 14+ 微信测试版

1.0.7 源码包含水岸寻宝、钓鱼空白画面重试、围猎和主线识别改进。Mac 版使用 ScreenCaptureKit 读取游戏窗口，支持前台操作保护、快捷停止和用户目录。夺金仅使用本地模板，保留原作者非商业许可。Python 及第三方组件的许可随应用和源码提供。

## 构建

工具为 CPython 3.12、Pillow 13、Zig 0.14.1 和 rcodesign 0.29.0。无需 Apple 开发者证书，此构建仅进行本地临时签名，不提供公证。

1. 从 [python-build-standalone 20261215](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) 取 `cpython-3.12.16+20261215-{aarch64,x86_64}-apple-darwin-install_only.tar.gz`，分别存为 `cache/aarch64.tgz`、`cache/x86_64.tgz`。
2. 按 mac/wheels.json 从 PyPI 获取对应架构的 wheel，放到 `cache/arm64` 和 `cache/x86_64`。脚本校验每份运行时与依赖包的 SHA-256。Mac 版采用 OpenCV 5.0 以支持 macOS 14。
3. 将 zig 和 rcodesign 加入 PATH。从 GitHub 下载包含识别资源的完整源码，在仓库根目录执行以下命令。

```
python package_macos.py arm64 --cache cache
python package_macos.py x86_64 --cache cache
```

## 在 Mac 上自检

首次确认来源并正常打开后，退出程序，在终端运行下列命令。检查不操作游戏，结果应为 OK。

```
"/Applications/水岸塔塔游戏助手.app/Contents/MacOS/ShuianTata" --check-package
cat "$HOME/Library/Application Support/水岸塔塔游戏助手/check.txt"
```
