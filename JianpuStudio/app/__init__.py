# -*- coding: utf-8 -*-
"""简谱工坊核心模块。"""
import os
import sys

__version__ = "2.8.0"
APP_NAME = "简谱工坊"
APP_EN_NAME = "JianpuStudio"


def portable_settings_path() -> str:
    """打包为冻结程序时，设置文件固定放在 exe 所在目录（便携模式）。"""
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "JianpuStudio.ini")
    return ""


def create_qsettings():
    """统一的 QSettings 工厂：源码运行沿用系统设置；打包版读写 exe 同目录 INI。"""
    from PySide6.QtCore import QSettings
    p = portable_settings_path()
    if p:
        return QSettings(p, QSettings.IniFormat)
    return QSettings("JianpuStudio", "JianpuStudio")


def ensure_portable_settings() -> str:
    """首次启动打包版时在 exe 同目录生成可读写的 JianpuStudio.ini。"""
    p = portable_settings_path()
    if not p:
        return ""
    from PySide6.QtCore import QSettings
    s = QSettings(p, QSettings.IniFormat)
    if not os.path.exists(p):
        s.setValue("app/version", __version__)
        s.sync()
    return p
