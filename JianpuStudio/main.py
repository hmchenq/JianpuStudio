# -*- coding: utf-8 -*-
"""简谱工坊 JianpuStudio 入口。"""
from __future__ import annotations

import os
import sys


def _resource_base() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    # 让 Windows 任务栏正确显示应用图标与分组
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JianpuStudio.App.1")
    except Exception:
        pass

    from PySide6.QtCore import Qt, QSettings
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication

    from app import APP_NAME, APP_EN_NAME, __version__, ensure_portable_settings
    from app.theme import app_stylesheet
    from app.main_window import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_EN_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("JianpuStudio")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    # 便携版（PyInstaller 冻结）：所有设置写入 exe 同目录的 JianpuStudio.ini，
    # 不依赖注册表/系统用户目录，整个文件夹可直接拷贝携带。
    if getattr(sys, "frozen", False):
        try:
            _pdir = os.path.dirname(os.path.abspath(sys.executable))
            QSettings.setDefaultFormat(QSettings.IniFormat)
            QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, _pdir)
            ensure_portable_settings()
        except Exception:
            pass
    f = QFont("Microsoft YaHei UI", 9)
    f.setHintingPreference(QFont.PreferDefaultHinting)
    app.setFont(f)
    app.setStyleSheet(app_stylesheet())

    # 打包后自检：JianpuStudio.exe --selftest --selftest-out=结果.json
    if "--selftest" in sys.argv:
        out = None
        for a in sys.argv:
            if a.startswith("--selftest-out="):
                out = a.split("=", 1)[1]
        from app.selftest import run_selftest
        return run_selftest(out)

    base = _resource_base()
    for cand in ("assets/app.ico", "assets/icon.png"):
        p = os.path.join(base, *cand.split("/"))
        if os.path.exists(p):
            app.setWindowIcon(QIcon(p))
            break

    win = MainWindow()
    # 支持命令行直接打开文件：JianpuStudio.exe 曲谱.mid / 图片.png / 文本.txt
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        ext = arg.lower().rsplit(".", 1)[-1] if "." in arg else ""
        try:
            if ext in ("mid", "midi"):
                win.open_midi_dialog(arg)
            elif ext in ("txt", "jianpu", "jp"):
                win.open_text_dialog(arg)
            elif ext in ("png", "jpg", "jpeg", "bmp", "webp", "tif", "tiff"):
                from PySide6.QtCore import QTimer
                QTimer.singleShot(300, lambda: win.recognize_dialog(arg))
        except Exception:
            pass
    win.show()
    return app.exec()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())