# -*- coding: utf-8 -*-
"""资源路径（兼容源码运行与 PyInstaller 打包）。"""
from __future__ import annotations

import os
import sys


def app_root() -> str:
    """源码根目录或打包后的临时解包目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def asset_path(*parts: str) -> str:
    return os.path.join(app_root(), "assets", *parts)


def user_data_dir() -> str:
    """用户级数据目录（QSettings 由 Qt 管理，这里用于导出默认位置等）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "JianpuStudio")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d