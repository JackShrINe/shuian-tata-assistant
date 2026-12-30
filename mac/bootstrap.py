"""Entry point for the isolated, read-only Mac bundle."""
import os
from pathlib import Path
import runpy
import sys
import traceback


def main():
    app_dir = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(app_dir))
    sys.argv[0] = str(app_dir / "app.py")
    log_file = Path.home() / "Library" / "Logs" / "ShuianTata.log"
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("w", encoding="utf-8") as log:
            os.dup2(log.fileno(), 2)
    except OSError:
        pass
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except Exception as error:
        traceback.print_exc()
        try:
            from AppKit import NSAlert
            alert = NSAlert.alloc().init()
            alert.setMessageText_("水岸塔塔游戏助手启动失败")
            alert.setInformativeText_(f"{error}\n\n请反馈此窗口及日志文件 {log_file}")
            alert.runModal()
        except Exception:
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
