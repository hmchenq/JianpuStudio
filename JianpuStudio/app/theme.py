# -*- coding: utf-8 -*-
"""界面主题（QSS）与配色常量 —— Windows 10 扁平黑色风格。"""
from __future__ import annotations

ACCENT = "#0078D7"
ACCENT_DARK = "#005A9E"
BG = "#111111"
PANEL = "#1C1C1C"
BORDER = "#333333"
TEXT = "#E6E6E6"
MUTED = "#9A9A9A"

_QSS = r"""
* { outline: 0; }
QMainWindow, QDialog { background: #111111; }
QWidget { color: #E6E6E6; font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", sans-serif; font-size: 13px; }
QToolTip { background: #2B2B2B; color: #F2F2F2; border: 1px solid #4A4A4A; padding: 5px 8px; border-radius: 0px; }

/* ---------- 顶部工具栏 ---------- */
QToolBar { background: #1C1C1C; border: none; border-bottom: 1px solid #2E2E2E; spacing: 2px; padding: 4px 8px; }
QToolBar QToolButton { background: transparent; border: 1px solid transparent; border-radius: 0px; padding: 6px 12px; color: #E6E6E6; font-size: 13px; }
QToolBar QToolButton:hover { background: #2D2D2D; border: 1px solid #454545; color: #FFFFFF; }
QToolBar QToolButton:pressed { background: #3A3A3A; }
QToolBar QToolButton::menu-indicator { image: none; width: 0px; }
QToolBar::separator { background: #3A3A3A; width: 1px; margin: 6px 8px; }

/* ---------- 分组卡片（扁平、直角、黑灰） ---------- */
QGroupBox { background: #1C1C1C; border: 1px solid #2E2E2E; border-radius: 0px; margin-top: 12px; padding: 14px 12px 10px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 10px; top: 1px; padding: 0 6px; color: #4DA3FF; font-size: 12px; font-weight: 600; background: #111111; }
QFrame#card { background: #1C1C1C; border: 1px solid #2E2E2E; border-radius: 0px; }

/* ---------- 输入控件 ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QFontComboBox {
    background: #262626; border: 1px solid #3F3F3F; border-radius: 0px; padding: 5px 7px; color: #E6E6E6;
    selection-background-color: #0078D7; selection-color: #FFFFFF; min-height: 20px;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QFontComboBox:hover { border-color: #5A5A5A; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QFontComboBox:focus { border: 1px solid #0078D7; background: #2B2B2B; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color: #6E6E6E; background: #202020; border-color: #2E2E2E; }
QComboBox QAbstractItemView { background: #262626; border: 1px solid #4A4A4A; border-radius: 0px; padding: 2px; selection-background-color: #0078D7; selection-color: #FFFFFF; color: #E6E6E6; outline: 0; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { background: #2D2D2D; border: none; width: 14px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: #3C3C3C; }

/* ---------- 按钮 ---------- */
QPushButton { background: #2D2D2D; border: 1px solid #4A4A4A; border-radius: 0px; padding: 6px 14px; color: #E6E6E6; }
QPushButton:hover { background: #383838; border-color: #6A6A6A; color: #FFFFFF; }
QPushButton:pressed { background: #444444; }
QPushButton:disabled { color: #666666; background: #222222; border-color: #333333; }
QPushButton#primary { background: #0078D7; border: 1px solid #0078D7; color: #FFFFFF; font-weight: 600; padding: 7px 18px; }
QPushButton#primary:hover { background: #1985E0; border-color: #1985E0; color: #FFFFFF; }
QPushButton#primary:pressed { background: #005A9E; }
QPushButton#primary:disabled { background: #27445C; border-color: #27445C; color: #8E9AA5; }
QPushButton#playBtn { background: #0078D7; color: #FFFFFF; border: 1px solid #0078D7; border-radius: 0px; padding: 6px 20px; font-weight: 600; min-width: 76px; }
QPushButton#playBtn:hover { background: #1985E0; border-color: #1985E0; color: #FFFFFF; }
QPushButton#playBtn:pressed { background: #005A9E; }
QPushButton#playBtn[playing="true"] { background: #1C1C1C; color: #4DA3FF; border: 1px solid #0078D7; }
QPushButton#playBtn[playing="true"]:hover { background: #243447; }
QPushButton#chip { border-radius: 0px; padding: 7px 4px; background: #262626; border: 1px solid #3A3A3A; font-weight: 500; }
QPushButton#chip:hover { border-color: #5A5A5A; background: #2F2F2F; color: #FFFFFF; }
QPushButton#chip:checked { background: #123A5A; border: 1px solid #0078D7; color: #7CC0FF; font-weight: 600; }
QPushButton#colorBtn { text-align: left; padding: 6px 10px; font-family: "Consolas", monospace; font-size: 12px; }
QPushButton#ghost { background: transparent; border: 1px solid transparent; color: #4DA3FF; padding: 4px 8px; }
QPushButton#ghost:hover { background: #202E3B; border: 1px solid #2F4A61; }
QPushButton#linkBtn { background: transparent; border: none; color: #4DA3FF; padding: 2px 4px; text-align: left; }
QPushButton#linkBtn:hover { text-decoration: underline; }

/* ---------- 列表 / 复选框 ---------- */
QListWidget { background: transparent; border: none; }
QListWidget::item { border-bottom: 1px solid #2A2A2A; border-radius: 0px; padding: 2px 0; }
QListWidget::item:hover { background: #252525; }
QListWidget::item:selected { background: #1F3A52; }
QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 0px; border: 1px solid #7A7A7A; background: #1E1E1E; }
QCheckBox::indicator:hover { border-color: #4DA3FF; }
QCheckBox::indicator:checked { background: #0078D7; border-color: #0078D7; image: url(__CHECK__); }
QRadioButton { spacing: 6px; }
QRadioButton::indicator { width: 15px; height: 15px; border-radius: 8px; border: 1px solid #7A7A7A; background: #1E1E1E; }
QRadioButton::indicator:hover { border-color: #4DA3FF; }
QRadioButton::indicator:checked { border: 1px solid #0078D7; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 #4DA3FF, stop:0.4 #0078D7, stop:0.55 #1E1E1E, stop:1 #1E1E1E); }

/* ---------- 滚动区 / 标签页 ---------- */
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QTabWidget::pane { border: none; background: transparent; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab { background: transparent; padding: 8px 18px; color: #9A9A9A; border-bottom: 2px solid transparent; font-weight: 500; }
QTabBar::tab:selected { color: #FFFFFF; border-bottom: 2px solid #0078D7; font-weight: 600; }
QTabBar::tab:hover { color: #FFFFFF; background: #202020; }

/* ---------- 滚动条（Win10 扁平） ---------- */
QScrollBar:vertical { background: #1A1A1A; width: 12px; margin: 0px; border: none; }
QScrollBar::handle:vertical { background: #4A4A4A; min-height: 26px; border-radius: 0px; }
QScrollBar::handle:vertical:hover { background: #6A6A6A; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: none; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #1A1A1A; }
QScrollBar:horizontal { background: #1A1A1A; height: 12px; margin: 0px; border: none; }
QScrollBar::handle:horizontal { background: #4A4A4A; min-width: 26px; border-radius: 0px; }
QScrollBar::handle:horizontal:hover { background: #6A6A6A; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; background: none; border: none; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: #1A1A1A; }

/* ---------- 文本编辑 / 滑块 / 进度 ---------- */
QPlainTextEdit, QTextEdit, QTextBrowser { background: #1A1A1A; border: 1px solid #2E2E2E; border-radius: 0px; padding: 10px; color: #E6E6E6; selection-background-color: #0078D7; selection-color: #FFFFFF; }
QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid #0078D7; }
QSlider::groove:horizontal { height: 3px; background: #3A3A3A; border-radius: 0px; }
QSlider::sub-page:horizontal { background: #0078D7; border-radius: 0px; }
QSlider::handle:horizontal { background: #E6E6E6; border: 1px solid #0078D7; width: 12px; height: 12px; margin: -6px 0; border-radius: 0px; }
QSlider::handle:horizontal:hover { background: #FFFFFF; }
QProgressBar { border: none; background: #2E2E2E; border-radius: 0px; max-height: 8px; min-height: 8px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #0078D7; border-radius: 0px; }

/* ---------- 菜单 / 状态栏 ---------- */
QMenuBar { background: #1C1C1C; border-bottom: 1px solid #2A2A2A; padding: 2px 6px; }
QMenuBar::item { background: transparent; padding: 5px 10px; border-radius: 0px; color: #DCDCDC; }
QMenuBar::item:selected { background: #2D2D2D; color: #FFFFFF; }
QMenu { background: #252525; border: 1px solid #454545; border-radius: 0px; padding: 4px 0px; color: #E6E6E6; }
QMenu::item { padding: 7px 28px 7px 14px; border-radius: 0px; }
QMenu::item:selected { background: #0078D7; color: #FFFFFF; }
QMenu::item:disabled { color: #6E6E6E; }
QMenu::separator { height: 1px; background: #3A3A3A; margin: 4px 0px; }
QStatusBar { background: #1C1C1C; border-top: 1px solid #2A2A2A; color: #9A9A9A; }
QStatusBar::item { border: none; }
QSplitter::handle { background: #2A2A2A; width: 1px; }

/* ---------- 小小组件 ---------- */
QLabel#hint { color: #9A9A9A; font-size: 12px; }
QLabel#sectionTitle { font-weight: 600; color: #E6E6E6; font-size: 13px; }
QLabel#okText { color: #4CC38A; font-size: 12px; }
QLabel#errText { color: #F26B6B; font-size: 12px; }
QLabel#bigTitle { font-size: 15px; font-weight: 600; color: #FFFFFF; }
QFrame#transport { background: #1C1C1C; border: 1px solid #2E2E2E; border-radius: 0px; }
QFrame#divider { background: #2E2E2E; max-height: 1px; min-height: 1px; border: none; }

/* ---------- v2.7 单行标题栏（程序名 + 菜单 + 短分隔线 + 窗口控制；功能按钮在下方独立工具栏） ---------- */
QWidget#centralRoot, QWidget#bodyRoot { background: #111111; }
QWidget#appTitleBar { background: #1C1C1C; border-bottom: 1px solid #2A2A2A; }
QLabel#brandLabel { color: #D6D6D6; font-size: 13px; font-weight: 400; padding: 0px 14px 0px 14px; background: transparent; }
QFrame#titleSep { background: #313846; border: none; }
QMenuBar#titleMenuBar { background: transparent; border: none; padding: 0px; margin: 0px; }
QMenuBar#titleMenuBar::item { padding: 11px 10px; margin: 0px; background: transparent; color: #D6D6D6; }
QMenuBar#titleMenuBar::item:selected { background: #2B303B; color: #FFFFFF; }
QToolBar#mainToolBar { background: #1C1C1C; border: none; border-bottom: 1px solid #2E2E2E; padding: 1px 8px; spacing: 0px; }
QToolBar#mainToolBar QToolButton { background: transparent; border: 1px solid transparent; border-radius: 0px; padding: 4px 12px; color: #E6E6E6; font-size: 13px; }
QToolBar#mainToolBar QToolButton:hover { background: #2D2D2D; border: 1px solid #454545; color: #FFFFFF; }
QToolBar#mainToolBar QToolButton:pressed { background: #3A3A3A; }
QToolBar#mainToolBar::separator { background: #3A3A3A; width: 1px; margin: 6px 6px; }
QPushButton#winMinBtn, QPushButton#winMaxBtn, QPushButton#winCloseBtn {
    background: transparent; border: none; border-radius: 0px; padding: 0px; color: #CFD6E4; font-size: 13px;
}
QPushButton#winMinBtn:hover, QPushButton#winMaxBtn:hover { background: #2B303B; color: #FFFFFF; }
QPushButton#winMinBtn:pressed, QPushButton#winMaxBtn:pressed { background: #363E4D; }
QPushButton#winCloseBtn:hover { background: #E81123; color: #FFFFFF; }
QPushButton#winCloseBtn:pressed { background: #B20F1D; }

/* ---------- v2.7 组别胶囊标签 ---------- */
QPushButton#groupPill {
    background: #1B2D43; border: 1px solid #34567B; border-radius: 11px; padding: 1px 9px;
    color: #A9CDF6; font-size: 11px; font-weight: 600;
}
QPushButton#groupPill:hover { background: #24405F; border-color: #5B9BE0; color: #FFFFFF; }
QPushButton#groupPill:pressed { background: #15263A; }
QWidget#rightDock { background: transparent; }
"""


def _check_icon_path() -> str:
    """生成白色对勾小图标（用于复选框选中态），返回正斜杠路径。"""
    import os
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "JianpuStudio_ui")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "check.png")
    if not os.path.exists(p):
        try:
            from PySide6.QtCore import QPoint, Qt
            from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygon
            img = QImage(32, 32, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            pt = QPainter(img)
            pt.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor("#FFFFFF"), 4.2)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            pt.setPen(pen)
            pt.drawPolyline(QPolygon([QPoint(7, 17), QPoint(14, 24), QPoint(26, 8)]))
            pt.end()
            img.save(p)
        except Exception:
            return ""
    return p.replace("\\", "/")


def app_stylesheet() -> str:
    check = _check_icon_path()
    return _QSS.replace("__CHECK__", check)