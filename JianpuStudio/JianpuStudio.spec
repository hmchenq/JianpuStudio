# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：Windows 10/11 x64 便携版（onedir，单文件夹免解压运行），
内置 RapidOCR(PP-OCRv3) 本地识别模型；设置文件 JianpuStudio.ini 生成在 exe 同目录。"""
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.getcwd())

datas = [
    (os.path.join(ROOT, "assets", "app.ico"), "assets"),
    (os.path.join(ROOT, "assets", "icon.png"), "assets"),
]
binaries = []
hiddenimports = [
    "PySide6.QtSvg",
    "mido",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFont",
    "PIL.ImageOps",
    "cv2",
    "numpy",
    "onnxruntime",
    "yaml",
    "pyclipper",
    "shapely",
]

# RapidOCR 的模型（.onnx）与配置（.yaml）必须作为数据文件一起打包
try:
    datas += collect_data_files("rapidocr_onnxruntime", include_py_files=False)
except Exception as exc:  # pragma: no cover
    print("collect rapidocr data failed:", exc)
try:
    hiddenimports += collect_submodules("rapidocr_onnxruntime")
except Exception:
    pass
try:
    binaries += collect_dynamic_libs("onnxruntime")
except Exception:
    pass

a = Analysis(
    ["main.py"],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "unittest", "pydoc_data", "test", "lib2to3",
        "matplotlib", "scipy", "pandas", "IPython", "pytest",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick",
        "PySide6.QtMultimedia", "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="简谱工坊",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "assets", "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="简谱工坊",
)