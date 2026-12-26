# -*- coding: utf-8 -*-
"""简谱工坊主窗口。"""
from __future__ import annotations

import copy
import ctypes
import json
import os
import re
import sys
import time
import traceback
from fractions import Fraction

from PySide6.QtCore import (QEasingCurve, QEvent, QMimeData, QPoint, QPropertyAnimation, QRectF, QSettings, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QDesktopServices, QDrag, QFont, QFontMetrics, QIcon, QKeySequence,
                           QPainter, QPen, QShortcut, QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import (QAbstractItemView, QAbstractButton, QApplication, QButtonGroup, QCheckBox, QColorDialog,
                               QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFontComboBox, QFrame, QGridLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMenuBar, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QStatusBar,
                               QTabWidget, QTextEdit, QToolBar, QToolButton, QVBoxLayout, QWidget)

from . import APP_EN_NAME, APP_NAME, __version__, create_qsettings
from .demo import DEMOS
from .dialogs import (API_BASE_KEY, API_KEY_KEY, API_MODEL_KEY, EXPORT_SCALE_KEY, HelpDialog,
                      RecognizeDialog, SettingsDialog, StaffTrackDialog)
from .ocr_local import (OCR_CLS_KEY, OCR_DET_KEY, OCR_REC_KEY, configure_local_ocr)
from .entry_keys import (ENTRY_ACTION_LABELS, key_event_token, load_entry_keys, normalize_key_token, pretty_key)
from .fuzzy import FUZZY_CHOICES, FUZZY_DEFAULT, FUZZY_KEYS, fuzzy_correct
from .jianpu_line import convert_notes_to_grace
from .jianpu_text import (JianpuParseError, group_is_text, normalize_group_name, parse_jianpu_text,
                          score_to_text)
from .layout import PRESETS, RenderOptions, layout_score, options_from_preset
from .midi_io import export_midi, load_midi
from .model import (CUSTOM_INSTRUMENTS_KEY, GM_NAMES_ZH, TEMPO_TEXT_PRESETS, Note, Score, Track,
                    format_custom_instruments, gm_name, load_custom_instruments, make_blank_score,
                    parse_custom_instruments, resolve_instrument)
from .paths import asset_path
from .player import MidiIn, PlaybackEngine
from .preview import PreviewCanvas
from .text_locator import measure_segment, scan_text_tokens
from .renderer import export_pdf, export_png, export_svg
from .theory import KEY_CHOICES, jianpu_to_pitch, key_label, pitch_to_jianpu, tonic_base_midi

PRESET_ORDER = ["经典", "雅致", "现代", "简约", "夜色"]
TIME_CHOICES = ["4/4", "3/4", "2/4", "6/8", "3/8", "2/2", "4/8", "9/8", "12/8"]
TEMPO_NUM_CHOICES = ["♩=60", "♩=72", "♩=82", "♩=96", "♩=108", "♩=120", "♩=144", "♩=168"]
TEMPO_TEXT_CHOICES = ["柔情的", "如歌的慢板", "抒情的慢板", "庄严的慢板", "慢板", "柔板", "行板",
                      "如歌的中板", "小行板", "中板", "小快板", "快板", "活泼的快板", "急板", "自由的散板"]

# 辅助记号一览：分组 -> [(动作, 按钮符号, 中文名, 语法/用法提示)]
PALETTE_GROUPS = [
    ("装饰音", [
        ("grace_pre", "^5", "前倚音", "短倚音带斜线：^5 3（选中主音后点击，自动在主音前加 ^ 小音符）"),
        ("grace_pre_long", "^l5", "长前倚音", "长倚音不带斜线：^l5 3"),
        ("grace_post", "1^2", "后倚音", "写在主音右上方：1^2"),
        ("grace_post_long", "1^l2", "长后倚音", "长后倚音不带斜线：1^l2"),
        ("orn_slide_up", "↗", "上滑音", "上滑音：1↑（符号写在音符上方）"),
        ("orn_slide_down", "↘", "下滑音", "下滑音：1↓"),
        ("orn_mordent", "〰", "波音", "波音/上波音：1w（锯齿形）"),
        ("orn_mordent_lower", "〰↓", "下波音", "下波音：1W（带下垂竖线）"),
        ("orn_mordent_double", "〰〰", "复波音", "复波音：1x（加长锯齿）"),
        ("orn_trill", "tr", "短颤音", "短颤音 tr：1t"),
        ("orn_trill_long", "tr~", "长颤音", "长颤音 tr~~~~：1T"),
        ("orn_turn", "∿", "顺回音", "顺回音：1u"),
        ("orn_turn_inv", "∿↓", "逆回音", "逆回音：1U"),
    ]),
    ("奏法 / 变音 / 时值", [
        ("acc:#", "♯", "升号", "升号浮标：写在音符左上角，不占间距：#4"),
        ("acc:b", "♭", "降号", "降号浮标：写在音符左上角，不占间距：b7"),
        ("mark:accent", ">", "重音", "重音记号 >：1>"),
        ("mark:fermata", "⌒•", "延长", "延长记号（弧+点）：1*"),
        ("mark:breath", "❜", "换气", "换气记号：1!"),
        ("mark:dot", "·", "附点", "附点：1. 或 1_."),
        ("mark:underline", "_", "减时线", "减时线（每点一次多一条）：1_ / 1__"),
        ("mark:tie", "~", "连音线", "同音连音线：1~ 1"),
        ("insert:-", "—", "增时线", "增时线 -（每个加一拍）"),
    ]),
    ("力度 / 表情", [
        ("insert:@p", "p", "弱", "力度：弱 p（写在目标音轨小节内；预览中右键音符也可设置）"),
        ("insert:@pp", "pp", "很弱", "力度：很弱 pp"),
        ("insert:@ppp", "ppp", "极弱", "力度：极弱 ppp"),
        ("insert:@mp", "mp", "中弱", "力度：中弱 mp"),
        ("insert:@mf", "mf", "中强", "力度：中强 mf"),
        ("insert:@f", "f", "强", "力度：强 f"),
        ("insert:@ff", "ff", "很强", "力度：很强 ff"),
        ("insert:@fff", "fff", "极强", "力度：极强 fff"),
        ("insert:@sfz", "sfz", "突强", "力度：突强 sfz"),
        ("insert:@fp", "fp", "强后弱", "力度：强后弱 fp"),
        ("insert:@cresc", "＜", "渐强", "渐强 @cresc（发夹线）"),
        ("insert:@dim", "＞", "渐弱", "渐弱 @dim"),
    ]),
    ("结构 / 括号 / 小节", [
        ("wrap:chord", "[ ]", "和弦", "和弦：选中音符后点击用方括号包裹；或插入 [1 3 5]"),
        ("wrap:tuplet", "( )", "连音组", "连音符：选中音符后用圆括号包裹；或插入 ( 5_ 6_ 7_ )"),
        ("insert:|", "|", "小节线", "小节线 |"),
        ("insert:||:", "||:", "反复开始", "反复开始记号 ||:"),
        ("insert::||", ":||", "反复结束", "反复结束记号 :||"),
        ("insert:@1.", "1.", "第一房子", "第一房子（跳房子）@1."),
        ("insert:@2.", "2.", "第二房子", "第二房子 @2."),
        ("insert:@转1=G", "转1=", "转调", "转调 @转1=G"),
        ("insert:@♩=96", "♩=", "变速", "小节变速 @♩=96"),
    ]),
]

ORN_ACTION_CODES = {
    "orn_slide_up": "↑", "orn_slide_down": "↓",
    "orn_mordent": "w", "orn_mordent_lower": "W", "orn_mordent_double": "x",
    "orn_trill": "t", "orn_trill_long": "T", "orn_turn": "u", "orn_turn_inv": "U",
}
MIDI_FILTER = "MIDI 文件 (*.mid *.midi);;所有文件 (*.*)"
TEXT_FILTER = "简谱文本 (*.txt *.jianpu *.jp);;所有文件 (*.*)"
IMG_FILTER = "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)"


def _safe_name(s: str, default: str = "简谱") -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (s or "").strip()).strip(". ")
    return s or default


def _parse_tempo_input(raw: str, current_bpm: float) -> tuple[float, str]:
    """把“曲速”输入框文本解析为 (数值 BPM, 文字描述)。
    纯数字 / ♩=82 / 82 BPM 视为数值速度（文字描述为空）；
    “柔情的”“如歌的慢板”等文字视为文字描述（表头不显示 ♩=，播放使用预设建议速度）。"""
    cur = max(20.0, min(320.0, float(current_bpm or 96.0)))
    s = (raw or "").strip()
    if not s:
        return cur, ""
    m = re.fullmatch(r"[♩=＝\s]*(\d+(?:\.\d+)?)\s*(?:bpm|拍/分)?\s*", s, re.I)
    if m:
        raw_v = float(m.group(1))
        # 低于 20 的单个/半个数字视为输入过程中（如输入 82 时先敲出的“8”），暂不应用，避免中途跳成 20
        if raw_v < 20.0:
            return cur, ""
        v = min(320.0, raw_v)
        return v, ""
    # 输入过程中的不完整数值（如只敲了“♩=”或“90 BPM”的 bpm 部分）先保持原值，不误当文字描述
    if re.fullmatch(r"[♩=＝\s\d.]+", s) or re.fullmatch(r"[♩=＝\s\d.]+bpm", s, re.I):
        return cur, ""
    preset = TEMPO_TEXT_PRESETS.get(s)
    return (float(preset) if preset is not None else cur), s


def _fmt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = int(round(sec - m * 60))
    if s >= 60:
        m += 1
        s = 0
    return f"{m:02d}:{s:02d}"


class ColorButton(QPushButton):
    """显示当前颜色并在点击时打开取色器的按钮。"""

    def __init__(self, color: str = "#000000", parent=None):
        super().__init__(parent)
        self._color = color or "#000000"
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(96)
        self.setToolTip("点击选择颜色")
        self._refresh()

    def color(self) -> str:
        return self._color

    def set_color(self, color: str):
        if not color:
            return
        self._color = color
        self._refresh()

    def _refresh(self):
        c = QColor(self._color)
        lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
        fg = "#FFFFFF" if lum < 135 else "#111111"
        self.setText("  " + self._color.upper())
        self.setStyleSheet(
            f"QPushButton{{background:{self._color};color:{fg};border:1px solid #4A4A4A;border-radius:0px;"
            f"padding:6px 10px;font-family:Consolas,monospace;font-size:12px;text-align:left;}}"
            f"QPushButton:hover{{border:1px solid #0078D7;}}")

    def pick(self, parent=None):
        c = QColorDialog.getColor(QColor(self._color), parent or self, "选择颜色")
        if c.isValid():
            self.set_color(c.name().upper())
            return True
        return False


class _TitleBar(QWidget):
    """单行自定义标题栏：承载品牌、菜单、功能按钮和窗口控制；空白处可拖动/双击最大化。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("appTitleBar")
        self.setFixedHeight(42)
        self._drag_offset: QPoint | None = None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            win = self.window()
            self._drag_offset = e.globalPosition().toPoint() - win.frameGeometry().topLeft()
            wh = win.windowHandle()
            if wh is not None and hasattr(wh, "startSystemMove") and not win.isMaximized() and not win.isFullScreen():
                if wh.startSystemMove():
                    self._drag_offset = None
                    e.accept()
                    return
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and (e.buttons() & Qt.LeftButton):
            win = self.window()
            if not win.isMaximized() and not win.isFullScreen():
                win.move(e.globalPosition().toPoint() - self._drag_offset)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag_offset = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and hasattr(self.window(), "_toggle_maximize"):
            self.window()._toggle_maximize()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)


class _SideCollapseRail(QWidget):
    """右侧外观栏左缘的细窄折叠条：箭头 + 竖排“外观”，点击折叠/展开。"""

    toggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sideCollapseRail")
        self.setFixedWidth(26)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)
        self._collapsed = False
        self._hover = False
        self.setToolTip("折叠右侧外观栏")

    def set_collapsed(self, collapsed: bool):
        self._collapsed = bool(collapsed)
        self.setToolTip("展开右侧外观栏" if self._collapsed else "折叠右侧外观栏")
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.toggled.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#252B36") if self._hover else QColor("#1A1D24"))
        p.setPen(QPen(QColor("#2D3340"), 1))
        p.drawLine(0, 0, 0, self.height())
        cx = self.width() / 2.0
        y = 18.0
        pen = QPen(QColor("#A9C7F2") if self._hover else QColor("#7F8CA3"), 1.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        if self._collapsed:   # 指向左：展开
            pts = [QPoint(int(cx + 3), int(y - 5)), QPoint(int(cx - 3), int(y)), QPoint(int(cx + 3), int(y + 5))]
        else:                 # 指向右：折叠
            pts = [QPoint(int(cx - 3), int(y - 5)), QPoint(int(cx + 3), int(y)), QPoint(int(cx - 3), int(y + 5))]
        p.drawPolyline(pts)
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#DCE6F7") if self._hover else QColor("#8B95A8"))
        for i, ch in enumerate("外观"):
            p.drawText(QRectF(0, 42 + i * 15, self.width(), 14), Qt.AlignHCenter | Qt.AlignVCenter, ch)


class _GroupTagButton(QPushButton):
    """音轨行里的“组别”胶囊标签：只显示组名，点击后再弹出选择/编辑面板。"""

    def __init__(self, group: str = "1", parent=None):
        super().__init__(parent)
        self.setObjectName("groupPill")
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setFixedHeight(22)
        self.setFocusPolicy(Qt.NoFocus)
        self.group_value = normalize_group_name(group)
        self._refresh()

    @staticmethod
    def pretty_group(group: str) -> str:
        g = normalize_group_name(group)
        return f"组 {g}" if not group_is_text(g) else g

    def set_group(self, group: str):
        self.group_value = normalize_group_name(group)
        self._refresh()

    def _refresh(self):
        g = self.group_value
        self.setText(f"{self.pretty_group(g)}  ▾")
        self.setToolTip(f"组别：{g}（点击修改或选择组别；同组音轨共用左侧括号）")


class _GroupPickerPopup(QFrame):
    """点击组别胶囊后弹出的轻量面板：输入新组名回车，或点选已有组别。"""

    chosen = Signal(str)
    closed = Signal()

    def __init__(self, current_group: str, candidates: list[str], anchor: QWidget):
        super().__init__(anchor.window(), Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("groupPicker")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._anchor = anchor
        self._closed_sent = False
        self.setFixedWidth(226)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(6)
        cap = QLabel("组别")
        cap.setObjectName("groupPickerCap")
        lay.addWidget(cap)
        self.edit = QLineEdit(current_group)
        self.edit.setPlaceholderText("输入组名，回车确认")
        self.edit.setMaxLength(20)
        lay.addWidget(self.edit)
        hint = QLabel("纯数字组名不上谱面（1、2…）；文字组名显示在括号左侧")
        hint.setWordWrap(True)
        hint.setObjectName("groupPickerHint")
        lay.addWidget(hint)
        self.list = QListWidget()
        self.list.setObjectName("groupList")
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)
        rows = 0
        seen: set[str] = set()
        for g in candidates:
            g = normalize_group_name(g)
            if not g or g in seen:
                continue
            seen.add(g)
            label = f"组 {g} · 不上谱面" if not group_is_text(g) else g
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, g)
            it.setSizeHint(QSize(0, 27))
            self.list.addItem(it)
            rows += 1
        self.list.setFixedHeight(max(30, min(rows, 6) * 27 + 4))
        lay.addWidget(self.list)
        self.setStyleSheet(
            "QFrame#groupPicker{background:#22262E;border:1px solid #3F4A5E;border-radius:10px;}"
            "QFrame#groupPicker QLabel{background:transparent;color:#8E99AD;font-size:11px;border:none;}"
            "QFrame#groupPicker QLabel#groupPickerCap{color:#B9C7DC;font-weight:700;font-size:11px;}"
            "QFrame#groupPicker QLineEdit{background:#151920;border:1px solid #42617F;border-radius:6px;"
            "padding:5px 8px;color:#EAF1FB;font-size:12px;selection-background-color:#2E6CA8;}"
            "QFrame#groupPicker QLineEdit:focus{border:1px solid #6EA8E6;}"
            "QListWidget#groupList{background:transparent;border:none;color:#D6DEEA;font-size:12px;outline:0;}"
            "QListWidget#groupList::item{padding:4px 7px;border-radius:5px;}"
            "QListWidget#groupList::item:hover{background:#2D3645;color:#FFFFFF;}"
            "QListWidget#groupList::item:selected{background:#2F4E78;color:#FFFFFF;}")
        self.edit.returnPressed.connect(self._commit_text)
        self.list.itemClicked.connect(self._commit_item)
        self._closed_sent = False

    def show_at_anchor(self):
        self.adjustSize()
        pos = self._anchor.mapToGlobal(QPoint(0, self._anchor.height() + 4))
        scr = self._anchor.screen()
        if scr is not None:
            av = scr.availableGeometry()
            if pos.x() + self.width() > av.right():
                pos.setX(max(av.left(), av.right() - self.width()))
            if pos.y() + self.height() > av.bottom():
                pos.setY(max(av.top(), self._anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4))
        self.move(pos)
        self.show()
        self.edit.setFocus(Qt.PopupFocusReason)
        self.edit.selectAll()

    def _commit_text(self):
        g = normalize_group_name(self.edit.text()) or "1"
        self.chosen.emit(g)
        self.close()

    def _commit_item(self, item: QListWidgetItem):
        g = normalize_group_name(str(item.data(Qt.UserRole) or "1")) or "1"
        self.chosen.emit(g)
        self.close()

    def hideEvent(self, e):
        if not self._closed_sent:
            self._closed_sent = True
            self.closed.emit()
        super().hideEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            e.accept()
            return
        super().keyPressEvent(e)


class _DragHandle(QLabel):
    """排版规则行的拖动手柄 ≡：按住上下拖动即可调整规则优先级。"""

    def __init__(self, text: str = "≡"):
        super().__init__(text)
        self._panel: "_RuleList | None" = None
        self._row: "_RuleRow | None" = None
        self._dragging = False
        self.setFixedWidth(14)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("按住拖动调整该规则的优先级（越靠上越先计算）")
        self.setStyleSheet("color:#9A9A9A;font-weight:700;font-size:12px;")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._panel is not None and self._row is not None:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            self._panel.begin_drag(self._row)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and self._panel is not None:
            self._panel.drag_to(event.globalPosition().toPoint().y())
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._dragging and self._panel is not None:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            self._panel.end_drag()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class _RuleRow(QFrame):
    """一行排版规则：拖动柄 + 启用勾选框 + 标题 + 可选参数控件。"""

    def __init__(self, rid: str, title: str, tip: str = "", control: QWidget | None = None):
        super().__init__()
        self.rid = rid
        self.setObjectName("ruleRow")
        self.setStyleSheet("QFrame#ruleRow{border-bottom:1px solid #2A2A2A;}")
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 1, 2, 1)
        h.setSpacing(3)
        self.handle = _DragHandle()
        self.cb = QCheckBox()
        self.cb.setToolTip(tip or title)
        self.title = QLabel(title)
        self.title.setToolTip(tip or title)
        self.title.setStyleSheet("font-size:12px;")
        self.title.setMinimumWidth(52)
        h.addWidget(self.handle)
        h.addWidget(self.cb)
        h.addWidget(self.title, 1)
        if control is not None:
            h.addWidget(control)
        self.control = control


class _RuleList(QWidget):
    """排版规则列表：支持按住 ≡ 拖动排序；顺序变化时发出 orderChanged。"""

    orderChanged = Signal()

    def __init__(self):
        super().__init__()
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(0, 0, 0, 0)
        self._v.setSpacing(0)
        self.rows: list[_RuleRow] = []
        self._drag_row: _RuleRow | None = None
        self._drag_start_order: list[str] = []

    def clear_rows(self):
        for r in list(self.rows):
            self._v.removeWidget(r)
            r.setParent(None)
            r.deleteLater()
        self.rows = []

    def add_row(self, row: _RuleRow):
        row.handle._panel = self
        row.handle._row = row
        self.rows.append(row)
        self._v.addWidget(row)

    def ids(self) -> list[str]:
        return [r.rid for r in self.rows]

    def begin_drag(self, row: _RuleRow):
        self._drag_row = row
        self._drag_start_order = self.ids()
        row.setStyleSheet("QFrame#ruleRow{border-bottom:1px solid #2A2A2A;background:#1F3A52;}")

    def drag_to(self, gy: int):
        row = self._drag_row
        if row is None:
            return
        idx = self.rows.index(row)
        cur = idx

        def center(r: _RuleRow) -> int:
            p = r.mapToGlobal(QPoint(0, r.height() // 2))
            return p.y()

        while cur + 1 < len(self.rows) and gy > center(self.rows[cur + 1]):
            self.rows[cur], self.rows[cur + 1] = self.rows[cur + 1], self.rows[cur]
            self._v.removeWidget(row)
            self._v.insertWidget(cur + 1, row)
            cur += 1
        while cur > 0 and gy < center(self.rows[cur - 1]):
            self.rows[cur], self.rows[cur - 1] = self.rows[cur - 1], self.rows[cur]
            self._v.removeWidget(row)
            self._v.insertWidget(cur - 1, row)
            cur -= 1

    def end_drag(self):
        row = self._drag_row
        self._drag_row = None
        if row is not None:
            row.setStyleSheet("QFrame#ruleRow{border-bottom:1px solid #2A2A2A;}")
        if self.ids() != self._drag_start_order:
            self.orderChanged.emit()


TRACK_MIME = "application/x-jianpu-track-row"


class _TrackDragHandle(QLabel):
    """音轨行左侧的拖动手柄（≡）：按住拖动调整音轨上下顺序。"""

    def __init__(self, idx: int, parent=None):
        super().__init__("≡", parent)
        self._idx = idx
        self._press_pos: QPoint | None = None
        self.setFixedSize(17, 28)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.OpenHandCursor)
        self.setStyleSheet("color:#B0B0B0;font-size:14px;font-weight:700;background:transparent;")
        self.setToolTip("按住拖动，调整音轨的上下顺序（合唱总谱 / 多轨分行按此顺序排列）")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        if self._press_pos is None or not (e.buttons() & Qt.LeftButton):
            super().mouseMoveEvent(e)
            return
        if (e.position().toPoint() - self._press_pos).manhattanLength() < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(TRACK_MIME, str(self._idx).encode("utf-8"))
        drag.setMimeData(mime)
        row = self.parentWidget()
        if row is not None:
            pix = row.grab()
            if pix.width() > 280:
                pix = pix.scaledToWidth(280, Qt.SmoothTransformation)
            drag.setPixmap(pix)
            drag.setHotSpot(QPoint(18, min(24, pix.height() // 2)))
        self._press_pos = None
        drag.exec(Qt.MoveAction)
        self.setCursor(Qt.OpenHandCursor)


class TrackListWidget(QListWidget):
    """支持拖拽手柄排序的音轨列表（发出 (源行, 插入位置) 信号，由主窗口重排并重建行控件）。"""
    track_moved = Signal(int, int)
    empty_menu_requested = Signal(object)   # 在列表空白处右键：发出全局坐标

    def contextMenuEvent(self, e):
        pos = e.pos()
        if self.itemAt(pos) is None:
            self.empty_menu_requested.emit(e.globalPos())
            e.accept()
            return
        super().contextMenuEvent(e)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setDropIndicatorShown(False)
        self._indicator_y: int | None = None

    def _drop_insert(self, pos: QPoint) -> int:
        n = self.count()
        if n == 0:
            return 0
        item = self.itemAt(pos)
        if item is None:
            last_rect = self.visualItemRect(self.item(n - 1))
            return n if pos.y() > last_rect.center().y() else 0
        r = self.visualItemRect(item)
        row = self.row(item)
        return row if pos.y() < r.center().y() else row + 1

    def _indicator_pos(self, ins: int) -> int:
        n = self.count()
        if n == 0:
            return 0
        if ins <= 0:
            return self.visualItemRect(self.item(0)).top()
        if ins >= n:
            return self.visualItemRect(self.item(n - 1)).bottom()
        return self.visualItemRect(self.item(ins)).top()

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(TRACK_MIME):
            e.setDropAction(Qt.MoveAction)
            e.accept()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(TRACK_MIME):
            pos = e.position().toPoint()
            self._indicator_y = self._indicator_pos(self._drop_insert(pos))
            self.viewport().update()
            e.setDropAction(Qt.MoveAction)
            e.accept()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._indicator_y = None
        self.viewport().update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._indicator_y = None
        self.viewport().update()
        if not e.mimeData().hasFormat(TRACK_MIME):
            super().dropEvent(e)
            return
        try:
            src = int(bytes(e.mimeData().data(TRACK_MIME)).decode("utf-8"))
        except Exception:
            return
        ins = self._drop_insert(e.position().toPoint())
        e.setDropAction(Qt.MoveAction)
        e.accept()
        self.track_moved.emit(src, ins)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._indicator_y is None:
            return
        p = QPainter(self.viewport())
        pen = QPen(QColor("#818CF8"))
        pen.setWidth(2)
        p.setPen(pen)
        y = int(self._indicator_y)
        p.drawLine(4, y, self.viewport().width() - 4, y)
        p.end()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = create_qsettings()
        self.mode = str(self.settings.value("output/mode", "multi") or "multi")
        if self.mode not in ("multi", "single", "choir", "score", "staff"):
            self.mode = "multi"
        # 本地 OCR 模型路径：留空使用内置模型；路径来自设置页“本地 OCR 模型”
        try:
            configure_local_ocr(
                str(self.settings.value(OCR_DET_KEY, "") or ""),
                str(self.settings.value(OCR_REC_KEY, "") or ""),
                str(self.settings.value(OCR_CLS_KEY, "") or ""),
            )
        except Exception:
            configure_local_ocr("", "", "")
        self.score: Score = Score()
        self.opts: RenderOptions = self._load_opts()
        self.player = PlaybackEngine()
        try:
            self.player.device_id = int(self.settings.value("play/device", -1))
            self._device_saved = self.settings.contains("play/device")
        except Exception:
            self.player.device_id = -1
            self._device_saved = False
        self._play_highlight = bool(self.settings.value("play/highlight", True, type=bool))
        self._play_autoscroll = bool(self.settings.value("play/autoscroll", True, type=bool))
        self._export_scale = float(self.settings.value(EXPORT_SCALE_KEY, 3.0) or 3.0)
        self.custom_instruments = load_custom_instruments(self.settings)
        self.player.custom_instruments = self.custom_instruments
        self._paren_pending = None   # 右键“前奏括号”设定起点后暂存 (track_idx, start_beat)

        self._loading_opts = False
        self._loading_info = False
        self._track_rebuilding = False
        self._updating_text = False
        self._setting_slider = False
        self._seeking = False
        self._was_playing = False
        self._resume_beat = 0.0
        self._total_beats = 0.0
        self._play_pos_sec = 0.0
        self._total_sec = 0.0
        self._last_scroll_target = None
        self._rec_dialog: RecognizeDialog | None = None
        self._current_path: str | None = None
        self._page_count = 1
        self._zoom_mode = str(self.settings.value("view/zoom_mode", "适应宽度") or "适应宽度")
        # ---- 点选编辑 / MIDI 键盘 / 模糊处理状态
        self._sel_box = None
        self._sel_tone_idx = 0
        self._fuzzy_strength = str(self.settings.value("edit/fuzzy", FUZZY_DEFAULT) or FUZZY_DEFAULT)
        if self._fuzzy_strength not in FUZZY_KEYS:
            self._fuzzy_strength = FUZZY_DEFAULT
        self.midi_in = MidiIn()
        self._midi_enabled = False
        self._midi_recording = False
        self._midi_rec: list[Note] = []
        self._midi_active: dict[int, tuple[Fraction, int]] = {}
        self._midi_rec_t0 = 0.0
        self._midi_rec_start_beat = 0.0
        self._midi_rec_events: list[tuple] = []       # 录制时尚未处理的 note 事件（用于停止时收尾）
        # ---- 预览中键盘 / MIDI 直接输入简谱
        self.entry_keys: dict = load_entry_keys(self.settings)
        self._input_mode = False
        self._entry_track_idx = 0
        self._entry_cursor: Fraction = Fraction(0)
        self._entry_last_note: int | None = None
        self._entry_underlines = 0            # 待输入前缀：0 四分、1 八分（半拍）、2 十六分（1/4 拍）
        self._entry_acc = ""                  # 待输入前缀：# 或 b
        self._entry_undo: list[dict] = []
        self._track_info_labels: list[tuple[int, QLabel]] = []
        self._track_name_edits: list[tuple[int, QLineEdit]] = []
        self._track_group_buttons: list[tuple[int, _GroupTagButton]] = []
        self._group_popup: _GroupPickerPopup | None = None
        self._left_panel_width = 354
        self._right_scroll_width = 326
        self._right_panel_width = 352
        self._right_width_saved = 352
        self._right_collapsed = False

        self.setWindowTitle(APP_NAME)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.resize(1440, 920)
        self.setMinimumSize(1100, 700)
        self.setAcceptDrops(True)
        icon_path = asset_path("app.ico")
        if not os.path.exists(icon_path):
            icon_path = asset_path("icon.png")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        # 定时器
        self._meta_timer = QTimer(self)
        self._meta_timer.setSingleShot(True)
        self._meta_timer.setInterval(220)
        self._meta_timer.timeout.connect(self._apply_meta_from_widgets)
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(600)
        self._text_timer.timeout.connect(self._apply_text_silent)
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(130)
        self._relayout_timer.timeout.connect(self._relayout_now)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(40)
        self._tick_timer.timeout.connect(self._on_tick)
        self._midi_timer = QTimer(self)
        self._midi_timer.setInterval(25)
        self._midi_timer.timeout.connect(self._poll_midi_in)

        self._build_ui()
        self._build_actions()

        # 初始乐谱：内置示例
        self._load_demo(0, silent=True)
        self._fill_devices()
        self._fill_midi_in_devices()

        geo = self.settings.value("window/geometry")
        if geo is not None:
            try:
                self.restoreGeometry(geo)
            except Exception:
                pass
        try:
            if bool(self.settings.value("view/right_collapsed", False, type=bool)):
                QTimer.singleShot(0, lambda: self._set_right_collapsed(True, persist=False))
        except Exception:
            pass

    # ================================================================== 设置读写
    def _load_opts(self) -> RenderOptions:
        raw = self.settings.value("appearance", "")
        if raw:
            try:
                return RenderOptions.from_dict(json.loads(str(raw)))
            except Exception:
                pass
        return options_from_preset("经典")

    def _save_opts(self):
        try:
            self.settings.setValue("appearance", json.dumps(self.opts.to_dict(), ensure_ascii=False))
        except Exception:
            pass

    # ================================================================== 界面搭建
    def _build_ui(self):
        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._build_title_bar(outer)
        self._build_main_toolbar(outer)

        body = QWidget()
        body.setObjectName("bodyRoot")
        outer.addWidget(body, 1)
        root = QHBoxLayout(body)
        root.setContentsMargins(10, 8, 10, 6)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(8)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter)

        self.splitter.addWidget(self._build_left_panel())
        self.splitter.addWidget(self._build_center_panel())
        self.splitter.addWidget(self._build_right_panel())
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        lw = int(getattr(self, "_left_panel_width", 410) or 410)
        rw = int(getattr(self, "_right_panel_width", 352) or 352)
        self.splitter.setSizes([lw + 6, max(460, 1440 - lw - 6 - rw), rw])
        self.splitter.splitterMoved.connect(lambda *_: self._sync_left_scroll_height())

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.lbl_counts = QLabel("")
        self.lbl_counts.setObjectName("hint")
        self.status.addPermanentWidget(self.lbl_counts)
        self.status.showMessage("就绪")

    def _build_title_bar(self, outer_layout: QVBoxLayout):
        """单行标题栏：纯文字程序名 + 菜单栏 + 短分隔线 + 窗口控制（与深色界面同色调）。"""
        bar = _TitleBar(self)
        self.title_bar = bar
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        # v2.7.1：程序名去掉图标与蓝色高亮，字号/字重/颜色与菜单一致，垂直居中
        brand = QLabel("简谱工坊")
        brand.setObjectName("brandLabel")
        brand.setFixedHeight(42)
        brand.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        brand.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.brand_label = brand
        lay.addWidget(brand)

        self.title_menu_bar = QMenuBar(bar)
        self.title_menu_bar.setObjectName("titleMenuBar")
        self.title_menu_bar.setNativeMenuBar(False)
        self.title_menu_bar.setFixedHeight(42)
        self.title_menu_bar.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Expanding)
        lay.addWidget(self.title_menu_bar, 0)

        # 标题栏内菜单右侧的短竖线（普通分隔线，不贯穿整行；贯穿竖线在简谱每行头部）
        sep = QFrame(bar)
        sep.setObjectName("titleSep")
        sep.setFixedSize(1, 20)
        sep.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title_sep = sep
        lay.addSpacing(3)
        lay.addWidget(sep)
        lay.addSpacing(3)

        lay.addStretch(1)
        wc = QHBoxLayout()
        wc.setContentsMargins(0, 0, 0, 0)
        wc.setSpacing(0)
        self.btn_win_min = self._make_win_btn("—", "winMinBtn", "最小化")
        self.btn_win_max = self._make_win_btn("□", "winMaxBtn", "最大化")
        self.btn_win_close = self._make_win_btn("✕", "winCloseBtn", "关闭")
        self.btn_win_min.clicked.connect(self.showMinimized)
        self.btn_win_max.clicked.connect(self._toggle_maximize)
        self.btn_win_close.clicked.connect(self.close)
        wc.addWidget(self.btn_win_min)
        wc.addWidget(self.btn_win_max)
        wc.addWidget(self.btn_win_close)
        lay.addLayout(wc)
        outer_layout.addWidget(bar)

    def _build_main_toolbar(self, outer_layout: QVBoxLayout):
        """功能按钮放回标题栏下方的独立工具栏行（原位置）。"""
        tb = QToolBar("主功能", self)
        tb.setObjectName("mainToolBar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        tb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.main_toolbar = tb
        outer_layout.addWidget(tb)

    @staticmethod
    def _make_win_btn(text: str, obj_name: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(obj_name)
        b.setFixedSize(44, 42)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip(tip)
        return b

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_window_buttons()

    def _sync_window_buttons(self):
        b = getattr(self, "btn_win_max", None)
        if b is None:
            return
        m = self.isMaximized()
        b.setText("❐" if m else "□")
        b.setToolTip("还原" if m else "最大化")

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self._sync_window_buttons()
        super().changeEvent(event)

    def nativeEvent(self, eventType, message):
        """无边框窗口的 5px 边缘缩放命中测试（Windows WM_NCHITTEST）。"""
        try:
            if sys.platform == "win32" and not self.isMaximized() and not self.isFullScreen():
                addr = int(message)
                if addr:
                    from ctypes import wintypes
                    msg = wintypes.MSG.from_address(addr)
                    if msg.message == 0x0084:  # WM_NCHITTEST
                        p = self.mapFromGlobal(QCursor.pos())
                        w, h = self.width(), self.height()
                        if 0 <= p.x() < w and 0 <= p.y() < h:
                            bw = 5
                            left = p.x() < bw
                            right = p.x() >= w - bw
                            top = p.y() < bw
                            bottom = p.y() >= h - bw
                            code = 0
                            if top and left:
                                code = 13      # HTTOPLEFT
                            elif top and right:
                                code = 14      # HTTOPRIGHT
                            elif bottom and left:
                                code = 16      # HTBOTTOMLEFT
                            elif bottom and right:
                                code = 17      # HTBOTTOMRIGHT
                            elif left:
                                code = 10      # HTLEFT
                            elif right:
                                code = 11      # HTRIGHT
                            elif top:
                                code = 12      # HTTOP
                            elif bottom:
                                code = 15      # HTBOTTOM
                            if code:
                                return True, code
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def _toggle_right_panel(self):
        self._set_right_collapsed(not getattr(self, "_right_collapsed", False))

    def _set_right_collapsed(self, collapsed: bool, persist: bool = True):
        """折叠/展开右侧外观栏：折叠后只留 26px 竖条，中间预览区自动变宽。"""
        if not hasattr(self, "right_scroll"):
            return
        collapsed = bool(collapsed)
        sizes = self.splitter.sizes()
        if collapsed:
            if len(sizes) >= 3 and sizes[2] > 40:
                self._right_width_saved = int(sizes[2])
            self.right_scroll.hide()
            self.right_panel_wrap.setFixedWidth(26)
            self.right_rail.set_collapsed(True)
            if len(sizes) >= 3:
                freed = max(0, sizes[2] - 26)
                self.splitter.setSizes([sizes[0], sizes[1] + freed, 26])
        else:
            self.right_panel_wrap.setMinimumWidth(0)
            self.right_panel_wrap.setMaximumWidth(16777215)
            self.right_scroll.show()
            self.right_rail.set_collapsed(False)
            restore = int(getattr(self, "_right_width_saved", 0) or 0)
            if restore < 280:
                restore = int(getattr(self, "_right_panel_width", 352) or 352)
            if len(sizes) >= 3:
                delta = restore - sizes[2]
                self.splitter.setSizes([sizes[0], max(420, sizes[1] - delta), restore])
            else:
                lw = int(getattr(self, "_left_panel_width", 410) or 410)
                self.splitter.setSizes([lw + 6, max(460, 1440 - lw - 6 - restore), restore])
        self._right_collapsed = collapsed
        if persist:
            try:
                self.settings.setValue("view/right_collapsed", collapsed)
            except Exception:
                pass

    # ------------------------------------------------------------------ 左侧
    def _scroll_panel(self, inner: QWidget, width: int) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        # 宽度不足时允许横向滚动兜底，但默认宽度保证所有控件完整显示、不被裁切
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        sc.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(inner)
        sc.setMinimumWidth(width)
        sc.setMaximumWidth(width + 80)
        sc.verticalScrollBar().setSingleStep(28)
        sc.setStyleSheet("QScrollArea{background:transparent;} QScrollArea>QWidget>QWidget{background:transparent;}")
        return sc

    def _sync_left_scroll_height(self):
        """让左侧滚动区内部控件的最小高度跟随当前布局与宽度（音轨数量变化时防止控件重叠）。"""
        inner = getattr(self, "_left_inner", None)
        if inner is None:
            return
        lay = inner.layout()
        if lay is None:
            return
        inner.setMinimumHeight(0)
        lay.activate()
        h = inner.sizeHint().height() if inner.width() > 60 else lay.minimumSize().height()
        inner.setMinimumHeight(max(h, lay.minimumSize().height()))

    def _build_left_panel(self) -> QWidget:
        inner = QWidget()
        inner.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        v = QVBoxLayout(inner)
        v.setContentsMargins(2, 0, 6, 8)
        v.setSpacing(8)
        # 音轨列表高度会随音轨数量动态变化；让滚动区的内部控件最小高度跟随布局，
        # 否则音轨较多时列表会溢出并被后面的提示 / 按钮覆盖。
        v.setSizeConstraint(QLayout.SetMinimumSize)

        # ---- 乐曲信息
        g_info = QGroupBox("乐曲信息")
        fi = QVBoxLayout(g_info)
        fi.setSpacing(7)
        row_t = QHBoxLayout()
        lb_t = QLabel("标题")
        lb_t.setFixedWidth(40)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("乐曲标题")
        self.title_edit.setClearButtonEnabled(True)
        self.title_edit.textEdited.connect(lambda _s: self._meta_timer.start())
        row_t.addWidget(lb_t)
        row_t.addWidget(self.title_edit, 1)
        fi.addLayout(row_t)

        row_sub = QHBoxLayout()
        lb_sub = QLabel("副标题")
        lb_sub.setFixedWidth(40)
        self.subtitle_edit = QLineEdit()
        self.subtitle_edit.setPlaceholderText("如：合唱谱 / 片段 / 轻音乐（可留空）")
        self.subtitle_edit.setClearButtonEnabled(True)
        self.subtitle_edit.textEdited.connect(lambda _s: self._meta_timer.start())
        row_sub.addWidget(lb_sub)
        row_sub.addWidget(self.subtitle_edit, 1)
        fi.addLayout(row_sub)

        row_a = QHBoxLayout()
        lb_a = QLabel("作者")
        lb_a.setFixedWidth(40)
        self.author_edit = QLineEdit()
        self.author_edit.setPlaceholderText("作词 / 作曲 / 民歌来源")
        self.author_edit.setClearButtonEnabled(True)
        self.author_edit.textEdited.connect(lambda _s: self._meta_timer.start())
        row_a.addWidget(lb_a)
        row_a.addWidget(self.author_edit, 1)
        fi.addLayout(row_a)

        row_k = QHBoxLayout()
        lb_k = QLabel("调号")
        lb_k.setFixedWidth(40)
        self.key_combo = QComboBox()
        for lab, _t, _f in KEY_CHOICES:
            self.key_combo.addItem(lab)
        self.key_combo.setToolTip("简谱定调：1 = 哪个音（换调后简谱数字自动重排）")
        self.key_combo.currentIndexChanged.connect(self._on_key_combo_changed)
        row_k.addWidget(lb_k)
        row_k.addWidget(self.key_combo, 1)
        fi.addLayout(row_k)

        row_m = QHBoxLayout()
        lb_m = QLabel("拍号")
        lb_m.setFixedWidth(40)
        self.time_combo = QComboBox()
        self.time_combo.setEditable(True)
        self.time_combo.addItems(TIME_CHOICES)
        self.time_combo.setToolTip("每小节拍数，例如 4/4、3/4、6/8")
        self.time_combo.currentTextChanged.connect(self._on_time_combo_changed)
        row_m.addWidget(lb_m)
        row_m.addWidget(self.time_combo, 1)
        fi.addLayout(row_m)

        row_b = QHBoxLayout()
        lb_b = QLabel("曲速")
        lb_b.setFixedWidth(40)
        self.tempo_combo = QComboBox()
        self.tempo_combo.setEditable(True)
        self.tempo_combo.setInsertPolicy(QComboBox.NoInsert)
        self.tempo_combo.addItems(TEMPO_NUM_CHOICES + TEMPO_TEXT_CHOICES)
        self.tempo_combo.setMaxVisibleItems(20)
        self.tempo_combo.setToolTip("可直接输入数字速度（如 82、♩=82），或从下拉列表选择文字速度描述（如“柔情的”“如歌的慢板”）。\n选择文字描述时，表头只显示文字而不显示“♩=”，播放按对应建议速度进行。")
        if self.tempo_combo.lineEdit() is not None:
            self.tempo_combo.lineEdit().setPlaceholderText("输入 BPM 或选择文字描述")
        self.tempo_combo.currentTextChanged.connect(self._on_tempo_combo_changed)
        row_b.addWidget(lb_b)
        row_b.addWidget(self.tempo_combo, 1)
        fi.addLayout(row_b)

        row_l = QHBoxLayout()
        lb_l = QLabel("歌词")
        lb_l.setFixedWidth(40)
        self.btn_lyrics = QPushButton("输入歌词…")
        self.btn_lyrics.setObjectName("ghost")
        self.btn_lyrics.setToolTip("直接在预览曲谱的音符下方逐音输入歌词（默认编辑第一条勾选音轨；每条音轨左侧的“词”按钮可单独编辑该轨歌词；双击歌词格可一音多字）")
        self.btn_lyrics.clicked.connect(lambda _checked=False: self._edit_lyrics())
        row_l.addWidget(lb_l)
        row_l.addWidget(self.btn_lyrics, 1)
        fi.addLayout(row_l)
        v.addWidget(g_info)

        # ---- 音轨
        g_tr = QGroupBox("参与预览/播放/导出的音轨")
        ft = QVBoxLayout(g_tr)
        ft.setSpacing(6)
        self.track_list = TrackListWidget()
        self.track_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track_list.setMinimumHeight(132)
        self.track_list.setMaximumHeight(360)
        self.track_list.setStyleSheet(
            "QListWidget{background:#1A1A1A;border:1px solid #2E2E2E;border-radius:0px;padding:2px;}")
        self.track_list.track_moved.connect(self._on_track_reordered)
        self.track_list.empty_menu_requested.connect(lambda gp: self._show_track_insert_menu(None, gp))
        ft.addWidget(self.track_list)
        lb_tr_hint = QLabel("点击名称可重命名；拖动 ≡ 调顺序。点击“组别”胶囊可修改/选择组别；同组共用左侧括号，"
                            "“括号”逐组选择（方括号/花括号/不括，默认不括），文字组名写在括号前（纯数字组名不显示）；"
                            "右键音轨或列表空白处可插入新音轨。")
        lb_tr_hint.setWordWrap(True)
        lb_tr_hint.setStyleSheet("color:#8C8C8C;font-size:11px;background:transparent;")
        ft.addWidget(lb_tr_hint)
        row_tb = QHBoxLayout()
        self.btn_all = QPushButton("全选")
        self.btn_all.setObjectName("ghost")
        self.btn_all.clicked.connect(lambda: self._set_all_tracks(True))
        self.btn_none = QPushButton("全不选")
        self.btn_none.setObjectName("ghost")
        self.btn_none.clicked.connect(lambda: self._set_all_tracks(False))
        self.lbl_track_count = QLabel("")
        self.lbl_track_count.setObjectName("hint")
        row_tb.addWidget(self.btn_all)
        row_tb.addWidget(self.btn_none)
        row_tb.addStretch(1)
        row_tb.addWidget(self.lbl_track_count)
        ft.addLayout(row_tb)
        v.addWidget(g_tr)

        # ---- 输出方式
        g_mode = QGroupBox("输出方式（排版 / MIDI）")
        fm = QVBoxLayout(g_mode)
        fm.setSpacing(6)
        self.radio_multi = QRadioButton("多轨分行：每条勾选的音轨各自成谱")
        self.radio_single = QRadioButton("单轨合并：所选音轨合并为一个声部")
        self.radio_choir = QRadioButton("合唱总谱：多声部纵向对齐（自动显隐发声声部）")
        self.radio_choir.setToolTip("合唱/合奏总谱排版：各声部在同一系统内纵向对齐，小节线贯穿对齐；按小节检查是否有发声音符，自动隐藏整小节无音符的声部（齐唱转分轨）；每轨歌词排在该轨音符正下方")
        self.radio_score = QRadioButton("总谱模式：多声部纵向对齐（固定显示全部声部）")
        self.radio_score.setToolTip("普通乐器/合奏总谱排版：与合唱总谱一样多声部纵向对齐，但始终固定显示全部音轨，不启用“按发声自动显隐声部”；适合钢琴伴奏、器乐合奏等总谱")
        self.radio_staff = QRadioButton("五线谱总谱：高/低音谱号 · 大谱表 / 同谱表多声部")
        self.radio_staff.setToolTip("第 5 种输出方式（五线谱）：自动/指定高音或低音谱号、调号与临时升降号、拍号、速度、反复与房子、转调与逐小节变速；\n"
                                    "支持每轨多段歌词、和弦、力度/渐强渐弱/重音/延长/换气/装饰音；可在音轨行“谱”按钮设置同谱表组或钢琴大谱表组。\n"
                                    "不改变原有 4 种简谱输出方式。")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.radio_multi)
        self._mode_group.addButton(self.radio_single)
        self._mode_group.addButton(self.radio_choir)
        self._mode_group.addButton(self.radio_score)
        self._mode_group.addButton(self.radio_staff)
        if self.mode == "single":
            self.radio_single.setChecked(True)
        elif self.mode == "choir":
            self.radio_choir.setChecked(True)
        elif self.mode == "score":
            self.radio_score.setChecked(True)
        elif self.mode == "staff":
            self.radio_staff.setChecked(True)
        else:
            self.radio_multi.setChecked(True)
        self.radio_multi.toggled.connect(self._on_mode_toggled)
        self.radio_single.toggled.connect(self._on_mode_toggled)
        self.radio_choir.toggled.connect(self._on_mode_toggled)
        self.radio_score.toggled.connect(self._on_mode_toggled)
        self.radio_staff.toggled.connect(self._on_mode_toggled)
        fm.addWidget(self.radio_multi)
        fm.addWidget(self.radio_single)
        fm.addWidget(self.radio_choir)
        fm.addWidget(self.radio_score)
        fm.addWidget(self.radio_staff)
        v.addWidget(g_mode)

        # ---- 节奏自动对齐（模糊处理）
        g_fz = QGroupBox("节奏自动对齐（模糊处理）")
        ff = QVBoxLayout(g_fz)
        ff.setSpacing(6)
        self.fuzzy_combo = QComboBox()
        self.fuzzy_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fuzzy_combo.setMinimumContentsLength(10)
        for key, lab in FUZZY_CHOICES:
            self.fuzzy_combo.addItem(lab, key)
        i_fz = self.fuzzy_combo.findData(self._fuzzy_strength)
        self.fuzzy_combo.setCurrentIndex(i_fz if i_fz >= 0 else 0)
        self.fuzzy_combo.setToolTip("导入 MIDI / 文本 / 识谱结果时自动吸附节奏并修正小节内多出或缺少的微小空拍；强度越高可修正的误差越大")
        self.fuzzy_combo.currentIndexChanged.connect(self._on_fuzzy_changed)
        ff.addWidget(self.fuzzy_combo)
        self.btn_fuzzy_apply = QPushButton("立即应用到当前乐谱")
        self.btn_fuzzy_apply.setObjectName("ghost")
        self.btn_fuzzy_apply.clicked.connect(self._on_fuzzy_apply)
        ff.addWidget(self.btn_fuzzy_apply)
        # 过短音符批量改为倚音（分两行排布，避免窄面板中控件被裁切）
        lb_gr = QLabel("过短音符改倚音 ≤（时值阈值）")
        lb_gr.setObjectName("hint")
        ff.addWidget(lb_gr)
        row_gr = QHBoxLayout()
        row_gr.setSpacing(6)
        self.grace_combo = QComboBox()
        self.grace_combo.addItem("六十四分（1/16 拍）", "1/16")
        self.grace_combo.addItem("三十二分（1/8 拍）", "1/8")
        self.grace_combo.addItem("十六分（1/4 拍）", "1/4")
        self.grace_combo.setCurrentIndex(1)
        self.grace_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.grace_combo.setMinimumContentsLength(8)
        self.grace_combo.setToolTip("把所选音轨中时值不超过该阈值、且后面有主音的短音符改为倚音（小音符记在主音左上方）")
        self.btn_batch_grace = QPushButton("批量转换")
        self.btn_batch_grace.setToolTip("把所选音轨中所有“过短音符”批量改为倚音（原拍位并回前音 / 主音，小节时值不变）")
        self.btn_batch_grace.clicked.connect(self._on_batch_grace_clicked)
        row_gr.addWidget(self.grace_combo, 1)
        row_gr.addWidget(self.btn_batch_grace)
        ff.addLayout(row_gr)
        tip_fz = QLabel("自动对齐起音与近似时值，消除细碎空拍/重叠（如 3/8 少 1/32 音符、4/4 多 1/16 音符）；导入时自动生效，强度可调。")
        tip_fz.setObjectName("hint")
        tip_fz.setWordWrap(True)
        ff.addWidget(tip_fz)
        v.addWidget(g_fz)

        # ---- MIDI 键盘输入
        g_mi = QGroupBox("MIDI 键盘输入")
        fmi = QVBoxLayout(g_mi)
        fmi.setSpacing(6)
        row_md = QHBoxLayout()
        self.midi_in_combo = QComboBox()
        self.midi_in_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.midi_in_combo.setMinimumContentsLength(8)
        self.midi_in_combo.setToolTip("选择 MIDI 键盘 / 数字钢琴等输入设备")
        self.btn_midi_refresh = QPushButton("刷新")
        self.btn_midi_refresh.setObjectName("ghost")
        self.btn_midi_refresh.setFixedWidth(48)
        self.btn_midi_refresh.clicked.connect(self._fill_midi_in_devices)
        row_md.addWidget(self.midi_in_combo, 1)
        row_md.addWidget(self.btn_midi_refresh)
        fmi.addLayout(row_md)
        row_mt = QHBoxLayout()
        self.btn_midi_toggle = QPushButton("启用 MIDI 键盘")
        self.btn_midi_toggle.setCheckable(True)
        self.btn_midi_toggle.setToolTip("连接所选 MIDI 输入设备：点选音符后按键即可替换音高；也可用下方“录制”实时弹奏录入")
        self.btn_midi_toggle.toggled.connect(self._on_midi_toggle)
        row_mt.addWidget(self.btn_midi_toggle)
        fmi.addLayout(row_mt)
        row_mr = QHBoxLayout()
        lb_mr = QLabel("录制到")
        lb_mr.setObjectName("hint")
        self.midi_track_combo = QComboBox()
        self.midi_track_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.midi_track_combo.setMinimumContentsLength(6)
        self.midi_track_combo.setToolTip("实时弹奏 MIDI 键盘时，把音符追加到哪条音轨")
        self.btn_midi_rec = QPushButton("● 录制")
        self.btn_midi_rec.setCheckable(True)
        self.btn_midi_rec.setToolTip("从当前播放起点开始实时录制 MIDI 键盘弹奏，停止后自动写入所选音轨并做节奏对齐")
        self.btn_midi_rec.toggled.connect(self._on_midi_record_toggle)
        row_mr.addWidget(lb_mr)
        row_mr.addWidget(self.midi_track_combo, 1)
        row_mr.addWidget(self.btn_midi_rec)
        fmi.addLayout(row_mr)
        tip_mi = QLabel("启用后：点选音符再按 MIDI 键盘按键可替换该音音高；点“录制”可实时弹奏录入（从当前播放起点按 BPM 计时）。")
        tip_mi.setObjectName("hint")
        tip_mi.setWordWrap(True)
        fmi.addWidget(tip_mi)
        v.addWidget(g_mi)

        tip = QLabel("提示：切到中间的“简谱文本”标签页，可直接修改音符、调号、速度等；按 F5 播放，播放时自动高亮当前音符。在“简谱预览”中点击音符可设为播放起点并修改它。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        tip.setStyleSheet("padding:2px 4px;")
        v.addWidget(tip)
        v.addStretch(1)
        self._left_inner = inner
        # 按内容实际所需宽度设置默认宽度：打开即完整显示全部控件，无需手动拉伸左侧栏
        try:
            inner.ensurePolished()
            lay = inner.layout()
            if lay is not None:
                lay.activate()
            need = max(int(inner.sizeHint().width()), int(inner.minimumSizeHint().width()))
            # 预留竖直滚动条与组框内边距
            self._left_panel_width = max(360, min(500, need + 30))
        except Exception:
            self._left_panel_width = 410
        return self._scroll_panel(inner, self._left_panel_width)

    # ------------------------------------------------------------------ 中间
    def _build_center_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # 去掉 Fusion 在标签栏顶部绘制的白色基线（选中标签以外那条亮白横线）
        self.tabs.tabBar().setDrawBase(False)
        v.addWidget(self.tabs, 1)

        # ---------- Tab 1：预览
        tab_prev = QWidget()
        vp = QVBoxLayout(tab_prev)
        vp.setContentsMargins(0, 0, 0, 0)
        vp.setSpacing(6)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.scroll.setStyleSheet("QScrollArea{background:#1B1B1B;border:1px solid #2E2E2E;} QScrollArea>QWidget>QWidget{background:#1B1B1B;}")
        self.canvas = PreviewCanvas()
        self.canvas.symbol_clicked.connect(self._on_symbol_clicked)
        self.canvas.symbol_context_menu.connect(self._on_preview_symbol_context_menu)
        self.canvas.zoom_requested.connect(self._on_canvas_zoom_wheel)
        self.canvas.measure_resized.connect(self._on_measure_resized)
        self.canvas.measure_reset.connect(self._on_measure_reset)
        self.canvas.lyric_edit_committed.connect(self._on_lyrics_committed)
        self.canvas.lyric_edit_cancelled.connect(self._on_lyrics_cancelled)
        self.canvas.lyric_zone_context_menu.connect(self._on_lyric_zone_context_menu)
        self.scroll.setWidget(self.canvas)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.scroll.viewport().installEventFilter(self)
        self.canvas.installEventFilter(self)
        vp.addWidget(self.scroll, 1)

        # ---- 预览底栏（上）：键盘 / MIDI 直接输入简谱
        ebar = QHBoxLayout()
        ebar.setContentsMargins(4, 2, 4, 0)
        ebar.setSpacing(6)
        self.btn_kb_input = QPushButton("⌨ 键盘输入")
        self.btn_kb_input.setCheckable(True)
        self.btn_kb_input.setToolTip(
            "开启后直接在下方简谱预览里用电脑键盘或 MIDI 键盘输入简谱（点击曲谱任意处让画布获得焦点）。\n"
            "数字 1-7 输入四分音符；0 为休止；- 半拍；= 四分之一拍；空格为前音加附点时值；\n"
            "Ctrl+3 / Ctrl+5 / Ctrl+7 包裹最近 3/5/7 个音为连音；' / , 升降八度；# / b 升降号。\n"
            "所有按键均可在“设置 → 简谱输入按键”中自定义并保存。")
        self.btn_kb_input.toggled.connect(self._on_kb_input_toggled)
        ebar.addWidget(self.btn_kb_input)
        lb_it = QLabel("输入到")
        lb_it.setObjectName("hint")
        ebar.addWidget(lb_it)
        self.input_track_combo = QComboBox()
        self.input_track_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.input_track_combo.setMinimumContentsLength(7)
        self.input_track_combo.setMinimumWidth(104)
        self.input_track_combo.setToolTip("选择键盘 / MIDI 键盘输入要写入哪条音轨（新音从该音轨末尾继续追加）")
        self.input_track_combo.currentIndexChanged.connect(self._on_input_track_changed)
        ebar.addWidget(self.input_track_combo)
        self.lbl_entry_state = QLabel("")
        self.lbl_entry_state.setObjectName("hint")
        self.lbl_entry_state.setMinimumWidth(0)
        self.lbl_entry_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_entry_state.setStyleSheet("color:#9AA3B2;font-size:12px;")
        ebar.addWidget(self.lbl_entry_state, 1)
        vp.addLayout(ebar)
        self._sync_entry_track_combo()

        bar = QHBoxLayout()
        bar.setContentsMargins(4, 0, 4, 0)
        bar.setSpacing(8)
        self.lbl_page = QLabel("第 1 / 1 页")
        self.lbl_page.setObjectName("hint")
        bar.addWidget(self.lbl_page)
        bar.addStretch(1)
        lb_z = QLabel("缩放")
        lb_z.setObjectName("hint")
        bar.addWidget(lb_z)
        self.zoom_combo = QComboBox()
        self.zoom_combo.addItems(["适应宽度", "75%", "100%", "125%", "150%", "200%"])
        idx = self.zoom_combo.findText(self._zoom_mode)
        if idx < 0 and self._zoom_mode.endswith("%"):
            self.zoom_combo.addItem(self._zoom_mode)
            idx = self.zoom_combo.count() - 1
        self.zoom_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.zoom_combo.setFixedWidth(108)
        self.zoom_combo.currentTextChanged.connect(self._on_zoom_changed)
        bar.addWidget(self.zoom_combo)
        vp.addLayout(bar)
        self.tabs.addTab(tab_prev, "  简谱预览  ")

        # ---------- Tab 2：简谱文本
        tab_txt = QWidget()
        vt = QVBoxLayout(tab_txt)
        vt.setContentsMargins(0, 0, 0, 0)
        vt.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_apply_text = QPushButton("应用到乐谱（Ctrl+Enter）")
        self.btn_apply_text.setObjectName("primary")
        self.btn_apply_text.clicked.connect(lambda: self._apply_text_silent(from_button=True))
        self.btn_regen_text = QPushButton("从当前乐谱重新生成")
        self.btn_regen_text.clicked.connect(self._on_regen_text)
        row.addWidget(self.btn_apply_text)
        row.addWidget(self.btn_regen_text)
        row.addStretch(1)
        lb_syn = QLabel("编辑后会自动解析并刷新预览；语法见“帮助 → 使用说明”")
        lb_syn.setObjectName("hint")
        row.addWidget(lb_syn)
        vt.addLayout(row)
        vt.addWidget(self._build_symbol_palette())
        self.text_edit = QPlainTextEdit()
        f = QFont("Microsoft YaHei UI")
        f.setPointSizeF(10.5)
        self.text_edit.setFont(f)
        self.text_edit.setTabStopDistance(QFontMetrics(f).horizontalAdvance(" ") * 4)
        self.text_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text_edit.setPlaceholderText("在这里输入或修改简谱文本…")
        self.text_edit.textChanged.connect(self._on_text_changed)
        vt.addWidget(self.text_edit, 1)
        self.lbl_text_status = QLabel("")
        self.lbl_text_status.setObjectName("hint")
        self.lbl_text_status.setWordWrap(True)
        vt.addWidget(self.lbl_text_status)
        self.tabs.addTab(tab_txt, "  简谱文本  ")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # ---------- 点选音符编辑条（点击预览中的音符后出现）
        self.edit_bar = QFrame()
        self.edit_bar.setObjectName("editBar")
        self.edit_bar.setStyleSheet(
            "QFrame#editBar{background:#24211B;border:1px solid #6B5322;border-radius:0px;}"
            "QFrame#editBar QLabel{background:transparent;}")
        ve = QVBoxLayout(self.edit_bar)
        ve.setContentsMargins(10, 6, 10, 6)
        ve.setSpacing(4)
        he = QHBoxLayout()
        he.setSpacing(6)
        self.lbl_sel = QLabel("未选中")
        self.lbl_sel.setStyleSheet("font-size:12px;font-weight:600;color:#F0B35A;")
        self.lbl_sel.setMinimumWidth(166)
        he.addWidget(self.lbl_sel, 1)
        lb_p = QLabel("音高")
        lb_p.setStyleSheet("font-size:12px;")
        he.addWidget(lb_p)
        self.edit_pitch = QLineEdit()
        self.edit_pitch.setFixedWidth(96)
        self.edit_pitch.setPlaceholderText("如 5 / b7, / 1 3 5")
        self.edit_pitch.setToolTip("简谱音高：1-7，可加 # / b 升降号与 ' / , 高低八度；和弦按从低到高用空格分隔，如 1 3 5")
        self.edit_pitch.returnPressed.connect(self._on_edit_apply_clicked)
        he.addWidget(self.edit_pitch)
        lb_d = QLabel("时值")
        lb_d.setStyleSheet("font-size:12px;")
        he.addWidget(lb_d)
        self.edit_dur = QComboBox()
        self.edit_dur.setFixedWidth(92)
        for frac_s, lab in [("4", "4 拍"), ("3", "3 拍"), ("5/2", "2.5 拍"), ("2", "2 拍"),
                            ("3/2", "1.5 拍"), ("1", "1 拍"), ("3/4", "3/4 拍"), ("1/2", "1/2 拍"),
                            ("3/8", "3/8 拍"), ("1/4", "1/4 拍"), ("3/16", "3/16 拍"),
                            ("1/8", "1/8 拍"), ("1/16", "1/16 拍")]:
            self.edit_dur.addItem(lab, frac_s)
        he.addWidget(self.edit_dur)
        lb_t = QLabel("MIDI 改")
        lb_t.setStyleSheet("font-size:12px;")
        he.addWidget(lb_t)
        self.edit_tone_combo = QComboBox()
        self.edit_tone_combo.setFixedWidth(84)
        self.edit_tone_combo.setToolTip("和弦有多个音时，选择 MIDI 键盘按键要替换哪一个音")
        self.edit_tone_combo.currentIndexChanged.connect(self._on_edit_tone_changed)
        he.addWidget(self.edit_tone_combo)
        self.btn_edit_apply = QPushButton("应用修改")
        self.btn_edit_apply.setObjectName("primary")
        self.btn_edit_apply.clicked.connect(self._on_edit_apply_clicked)
        he.addWidget(self.btn_edit_apply)
        self.btn_edit_play = QPushButton("▶ 从此处播放")
        self.btn_edit_play.setToolTip("从选中音符所在位置开始播放")
        self.btn_edit_play.clicked.connect(self._on_play_from_selected)
        he.addWidget(self.btn_edit_play)
        self.btn_edit_grace = QPushButton("改为倚音")
        self.btn_edit_grace.setToolTip("把所选音改为倚音（小音符记在下一主音左上方；适合过短的装饰音、快速经过音）")
        self.btn_edit_grace.clicked.connect(self._on_make_grace_clicked)
        he.addWidget(self.btn_edit_grace)
        self.btn_edit_close = QPushButton("关闭")
        self.btn_edit_close.setFixedWidth(52)
        self.btn_edit_close.setToolTip("取消选择，关闭编辑条")
        self.btn_edit_close.clicked.connect(lambda: self._clear_selection(clear_beat=False))
        he.addWidget(self.btn_edit_close)
        ve.addLayout(he)
        self.lbl_edit_hint = QLabel("单击音符即可设为播放起点并在此修改（写回乐谱并重新排版）；启用左侧 MIDI 键盘后，按键可直接替换所选音的音高。")
        self.lbl_edit_hint.setObjectName("hint")
        self.lbl_edit_hint.setStyleSheet("font-size:11px;")
        self.lbl_edit_hint.setWordWrap(True)
        ve.addWidget(self.lbl_edit_hint)
        self.edit_bar.setVisible(False)
        v.addWidget(self.edit_bar)

        # ---------- 底部播放控制条
        tr = QFrame()
        tr.setObjectName("transport")
        ht = QHBoxLayout(tr)
        ht.setContentsMargins(14, 8, 14, 8)
        ht.setSpacing(10)
        self.btn_play = QPushButton("▶ 播放")
        self.btn_play.setObjectName("playBtn")
        self.btn_play.setToolTip("播放 / 暂停（F5）")
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.setToolTip("停止并回到开头（Esc）")
        self.btn_stop.clicked.connect(self._stop_playback)
        self.btn_rewind = QPushButton("⏮")
        self.btn_rewind.setToolTip("回到开头")
        self.btn_rewind.setFixedWidth(40)
        self.btn_rewind.clicked.connect(self._rewind)
        ht.addWidget(self.btn_play)
        ht.addWidget(self.btn_stop)
        ht.addWidget(self.btn_rewind)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(0)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self.slider.sliderMoved.connect(self._on_slider_moved)
        ht.addWidget(self.slider, 1)

        self.lbl_time = QLabel("00:00 / 00:00")
        self.lbl_time.setFont(QFont("Consolas", 11))
        self.lbl_time.setMinimumWidth(112)
        self.lbl_time.setAlignment(Qt.AlignCenter)
        ht.addWidget(self.lbl_time)

        lb_dev = QLabel("音源")
        lb_dev.setObjectName("hint")
        ht.addWidget(lb_dev)
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(170)
        self.device_combo.setMaximumWidth(260)
        self.device_combo.setToolTip("MIDI 输出设备：默认使用 Windows 内置的 Microsoft GS Wavetable Synth")
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        ht.addWidget(self.device_combo)
        v.addWidget(tr)
        return w

    # ------------------------------------------------------------------ 右侧（外观）
    def _build_symbol_palette(self) -> QWidget:
        """简谱文本页的“辅助记号一览”：按装饰音 / 奏法变音时值 / 结构括号分组，点击插入或套用到当前音符。"""
        panel = QFrame()
        panel.setObjectName("palettePanel")
        panel.setStyleSheet(
            "QFrame#palettePanel{background:#1B1D24;border:1px solid #2E2E2E;}"
            "QFrame#palettePanel QLabel{background:transparent;color:#B8C0D8;font-size:12px;}")
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(8, 5, 8, 6)
        pv.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        lb_title = QLabel("辅助记号一览")
        lb_title.setStyleSheet("font-weight:600;color:#C7D2FE;font-size:12px;background:transparent;")
        lb_hint = QLabel("光标停在音符上或选中音符后点击即可插入/套用；支持 Ctrl+Z 撤销")
        lb_hint.setObjectName("hint")
        lb_hint.setStyleSheet("color:#8E96AA;font-size:11px;background:transparent;")
        head.addWidget(lb_title)
        head.addWidget(lb_hint, 1)
        pv.addLayout(head)
        # 四组记号全部平铺展示，无需切换下拉：与 MuseScore / Sibelius 的符号面板一样一眼可见、一键插入
        self.palette_scroll = QScrollArea()
        self.palette_scroll.setWidgetResizable(True)
        self.palette_scroll.setFrameShape(QFrame.NoFrame)
        self.palette_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.palette_scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollArea>QWidget>QWidget{background:transparent;}")
        body = QWidget()
        body.setStyleSheet("background:transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 2, 0)
        bl.setSpacing(5)
        btn_qss = ("QToolButton{background:#232631;border:1px solid #34384A;color:#DDE2F2;"
                   "font-size:11px;padding:0px;border-radius:0px;}"
                   "QToolButton:hover{background:#2C3556;border-color:#4F46E5;color:#FFFFFF;}"
                   "QToolButton:pressed{background:#4F46E5;border-color:#4F46E5;color:#FFFFFF;}")
        n_cols = 9
        self.palette_buttons: list[QToolButton] = []
        for cname, items in PALETTE_GROUPS:
            sec = QLabel(f"{cname}（{len(items)}）")
            sec.setStyleSheet("color:#A5B4FC;font-size:11px;font-weight:600;background:transparent;"
                              "border-bottom:1px solid #34384A;padding:1px 0 2px 0;")
            bl.addWidget(sec)
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(3)
            for idx, (act, sym, label, tip) in enumerate(items):
                b = QToolButton()
                b.setText(f"{sym}\n{label}")
                b.setToolTip(f"{label} — {tip}\n点击插到简谱文本光标处，或套用到光标所在/选中的音符")
                b.setFixedSize(52, 38)
                b.setStyleSheet(btn_qss)
                b.clicked.connect(lambda _checked=False, a=act: self._palette_apply(a))
                grid.addWidget(b, idx // n_cols, idx % n_cols)
                self.palette_buttons.append(b)
            grid.setColumnStretch(n_cols, 1)
            bl.addLayout(grid)
        self.palette_scroll.setWidget(body)
        try:
            self.palette_scroll.setFixedHeight(int(body.sizeHint().height()) + 2)
        except Exception:
            self.palette_scroll.setFixedHeight(392)
        pv.addWidget(self.palette_scroll)
        return panel

    def _build_right_panel(self) -> QWidget:
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(8, 0, 2, 8)
        v.setSpacing(10)

        # ---- 预设
        g_pre = QGroupBox("外观预设")
        gp = QVBoxLayout(g_pre)
        gp.setSpacing(6)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.preset_buttons: dict[str, QPushButton] = {}
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        for i, name in enumerate(PRESET_ORDER):
            b = QPushButton(name)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"套用「{name}」预设（之后仍可继续微调）")
            b.clicked.connect(lambda _c=False, n=name: self._on_preset_clicked(n))
            grid.addWidget(b, i // 3, i % 3)
            self.preset_buttons[name] = b
            self._preset_group.addButton(b)
        gp.addLayout(grid)
        v.addWidget(g_pre)

        # ---- 字体
        g_font = QGroupBox("字体与字号")
        gf = QVBoxLayout(g_font)
        gf.setSpacing(7)
        r1 = QHBoxLayout()
        lb = QLabel("字体")
        lb.setFixedWidth(56)
        self.font_combo = QFontComboBox()
        self.font_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.font_combo.setMinimumContentsLength(5)
        self.font_combo.setMinimumWidth(120)
        self.font_combo.setCurrentFont(QFont(self.opts.font_family))
        self.font_combo.setToolTip("简谱数字与文字使用的字体")
        self.font_combo.currentFontChanged.connect(self._on_font_changed)
        r1.addWidget(lb)
        r1.addWidget(self.font_combo, 1)
        gf.addLayout(r1)
        r2 = QHBoxLayout()
        lb2 = QLabel("字号")
        lb2.setFixedWidth(56)
        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(9.0, 36.0)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.setDecimals(1)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setValue(float(self.opts.font_size))
        self.size_spin.setKeyboardTracking(False)
        self.size_spin.valueChanged.connect(lambda val: self._set_opt("font_size", float(val)))
        r2.addWidget(lb2)
        r2.addWidget(self.size_spin, 1)
        gf.addLayout(r2)
        v.addWidget(g_font)

        # ---- 颜色
        g_col = QGroupBox("颜色")
        fc = QGridLayout(g_col)
        fc.setHorizontalSpacing(8)
        fc.setVerticalSpacing(7)
        self.btn_color_note = ColorButton(self.opts.note_color)
        self.btn_color_note.clicked.connect(lambda: self._pick_color("note_color", self.btn_color_note))
        self.btn_color_accent = ColorButton(self.opts.accent_color)
        self.btn_color_accent.clicked.connect(lambda: self._pick_color("accent_color", self.btn_color_accent))
        self.btn_color_bg = ColorButton(self.opts.page_bg)
        self.btn_color_bg.clicked.connect(lambda: self._pick_color("page_bg", self.btn_color_bg))
        fc.addWidget(QLabel("音符 / 文字"), 0, 0)
        fc.addWidget(self.btn_color_note, 0, 1)
        fc.addWidget(QLabel("小节线 / 强调"), 1, 0)
        fc.addWidget(self.btn_color_accent, 1, 1)
        fc.addWidget(QLabel("纸张背景"), 2, 0)
        fc.addWidget(self.btn_color_bg, 2, 1)
        fc.setColumnStretch(1, 1)
        v.addWidget(g_col)

        # ---- 排版规则（所有影响排版的选项集中在这一处：可自由开启，拖动 ≡ 排序，按顺序优先计算）
        g_rule = QGroupBox("排版规则（拖动 ≡ 排序，越靠上优先级越高）")
        gr = QVBoxLayout(g_rule)
        gr.setContentsMargins(6, 8, 6, 8)
        gr.setSpacing(4)
        self.rule_panel = _RuleList()
        self.rule_panel.orderChanged.connect(self._on_rule_order_changed)
        self._rule_rows: dict[str, _RuleRow] = {}
        self._build_rule_rows()
        gr.addWidget(self.rule_panel)
        tip_r = QLabel("勾选即启用该规则；生成简谱时按从上到下的顺序依次计算，排序、开关与参数均自动记忆。")
        tip_r.setObjectName("hint")
        tip_r.setWordWrap(True)
        gr.addWidget(tip_r)
        v.addWidget(g_rule)

        self.btn_reset_opts = QPushButton("恢复默认外观")
        self.btn_reset_opts.setToolTip("恢复为「经典」预设的默认外观（规则排序与开关一并恢复默认）")
        self.btn_reset_opts.clicked.connect(self._on_reset_opts)
        v.addWidget(self.btn_reset_opts)
        v.addStretch(1)

        self._sync_opts_widgets()
        # 默认宽度按内容实测计算：内部控件完整显示，无需手动向右拉伸；右侧另留 26px 折叠条
        inner.ensurePolished()
        try:
            v.activate()
            need = max(inner.sizeHint().width(), inner.minimumSizeHint().width(), v.minimumSize().width())
        except Exception:
            need = 304
        self._right_scroll_width = max(320, int(need) + 28)   # + 滚动条 12 + 内边距/余量
        self._right_panel_width = self._right_scroll_width + 26
        self._right_width_saved = self._right_panel_width
        self.right_scroll = self._scroll_panel(inner, self._right_scroll_width)
        self.right_inner = inner
        wrap = QWidget()
        wrap.setObjectName("rightDock")
        hl = QHBoxLayout(wrap)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        self.right_rail = _SideCollapseRail(wrap)
        self.right_rail.toggled.connect(self._toggle_right_panel)
        hl.addWidget(self.right_rail)
        hl.addWidget(self.right_scroll, 1)
        self.right_panel_wrap = wrap
        return wrap

    def _slider_row(self, title: str, lo: int, hi: int, val: int, unit: str,
                    key: str = "", percent: bool = False):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lb = QLabel(title)
        lb.setFixedWidth(76)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(max(lo, min(hi, val)))
        vl = QLabel("")
        vl.setObjectName("hint")
        vl.setFixedWidth(42)
        vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        vl.setText(f"{val}{unit}" if percent else f"{val / 100.0:.2f}{unit}")
        opt_key = key or ("note_spacing" if title == "音符间距" else "line_spacing")

        def on_change(v, _vl=vl, _unit=unit, _k=opt_key, _pct=percent):
            _vl.setText(f"{v}{_unit}" if _pct else f"{v / 100.0:.2f}{_unit}")
            self._set_opt(_k, round(v / 100.0, 3))

        sl.valueChanged.connect(on_change)
        h.addWidget(lb)
        h.addWidget(sl, 1)
        h.addWidget(vl)
        return w, sl, vl

    RULE_INFO = {
        "pad_last": ("曲尾补 0", "曲尾最后一小节时值不足时，用休止符 0 补足为完整小节"),
        "spacing": ("音符间距", "音符间距系数（0.80×~4.20×）：1.62× 为参考简谱标准——每小节默认约占版心宽度 1/3"),
        "duration": ("时值间距", "只作用于非标准音符（4/4 拍为四分以外的音符，x/8 拍为八分以外的音符）：100% 严格按拍成比例，0% 与标准拍等宽，调高按幂次压缩短音符间距；附点音符在其基础间距后再追加一半间距，标准拍音符间距始终不变"),
        "spacing_model": ("间距模型", "参考谱·近似均匀：数字间视觉间距大体均匀，仅按相邻较短时值略作区分，附点音与补足拍子的短音紧接（默认）；按拍比例·最小字距：时值越长周期越大但保留舒适最小字距，小节自动加宽统一"),
        "fix_measure": ("固定小节长度", "开启后所有小节统一为指定长度；单位为字号 S 的倍数（1 S ≈ 一个数字字高），例如 10.5 表示每小节宽 10.5 个字高"),
        "balance": ("小节均衡", "各小节统一到同一宽度，尽量保证全曲小节长度均一；固定小节长度 / 每行小节数开启时以它们的目标宽度为准"),
        "manual_stretch": ("手动小节拉伸", "在“简谱预览”中拖动任意小节右端的小节线，可单独拉长/压短该小节；双击小节线清除该小节，或点右侧“清除”清除全部手动拉伸"),
        "sym_edges": ("首尾留白对称", "每个小节第一个音到左小节线的距离，与最后一个音到右小节线（终止线左细线）的距离保持相等；余量/不足只分摊到音符之间的间距"),
        "fit": ("越界收紧", "音符过多或间距过大时按比例收紧行内音符间距，绝不越出页面右边界"),
        "orphan": ("孤行调济", "自动换行时避免末行只剩孤零零一个小节"),
        "mpl": ("每行小节数", "开启后每行固定排右侧设定数量的小节（整行按比例收紧/放宽适配页宽）；关闭则自动换行（约每行 3 小节）"),
        "justify": ("两端对齐", "把整行多余宽度平均摊到行内每个音符的间距上，使行尾（含终止线）紧贴右侧页边"),
        "line_spacing": ("行距", "相邻两行简谱之间的垂直距离"),
        "rest_other": ("其他轨填充", "多轨分行时把所有音轨补到相同总时长；某音轨不发声、其他音轨在发声的位置，可选择标 0 或留空白"),
        "margin": ("页边距", "页面四周留白（6~40 mm）：左右、上、下页边距可分别调节"),
        "ul_thick": ("减时线粗细", "八分/十六分等减时线的线条粗细"),
        "dot_size": ("附点大小", "附点与高低八度点的圆点大小"),
        "show_title": ("标题区", "显示标题与作者"),
        "show_meta": ("曲目信息", "显示调号 / 拍号 / 速度"),
        "show_track": ("音轨名称", "多音轨时显示每条音轨的名称"),
        "show_mno": ("小节号", "每行行首显示小节编号"),
        "show_page": ("页码", "页脚显示“第 X 页 · 共 Y 页”"),
    }

    def _row_enabled(self, rid: str) -> bool:
        o = self.opts
        return bool({
            "pad_last": o.pad_last_measure,
            "spacing": o.note_spacing_on,
            "duration": o.duration_spacing,
            "spacing_model": o.spacing_model_on,
            "fix_measure": o.fix_measure_on,
            "balance": o.balance_measures,
            "manual_stretch": o.manual_stretch_on,
            "sym_edges": o.symmetric_edges,
            "fit": o.auto_fit,
            "orphan": o.orphan_adjust,
            "mpl": int(o.measures_per_line or 0) > 0,
            "justify": o.justify,
            "line_spacing": o.line_spacing_on,
            "rest_other": o.pad_other_tracks,
            "margin": o.page_margin_on,
            "ul_thick": o.underline_on,
            "dot_size": o.dot_on,
            "show_title": o.show_title_block,
            "show_meta": o.show_meta,
            "show_track": o.show_track_names,
            "show_mno": o.show_measure_numbers,
            "show_page": o.show_page_numbers,
        }.get(rid, True))

    def _build_rule_rows(self):
        prev = self._loading_opts
        self._loading_opts = True
        try:
            self.rule_panel.clear_rows()
            self._rule_rows = {}
            for rid in self.opts.rule_order():
                row = self._make_rule_row(rid)
                self._rule_rows[rid] = row
                self.rule_panel.add_row(row)
        finally:
            self._loading_opts = prev

    def _make_rule_row(self, rid: str) -> "_RuleRow":
        o = self.opts
        title, tip = self.RULE_INFO.get(rid, (rid, ""))
        ctrl: QWidget | None = None
        h = QHBoxLayout
        box = QWidget()
        hl = h(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(2)
        if rid in ("spacing", "duration", "line_spacing"):
            sl = QSlider(Qt.Horizontal)
            sl.setFixedWidth(72)
            vl = QLabel("")
            vl.setObjectName("hint")
            vl.setFixedWidth(36)
            vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            hl.addWidget(sl)
            hl.addWidget(vl)
            ctrl = box
            if rid == "spacing":
                sl.setRange(80, 420)
                sl.setValue(int(round(o.note_spacing * 100)))
                vl.setText(f"{o.note_spacing:.2f}×")
                sl.valueChanged.connect(lambda v, _vl=vl: (_vl.setText(f"{v / 100.0:.2f}×"),
                                                           self._set_opt("note_spacing", round(v / 100.0, 3))))
                self.sl_spacing, self.lbl_spacing = sl, vl
            elif rid == "duration":
                sl.setRange(0, 900)
                sl.setValue(int(round(o.duration_strength * 100)))
                vl.setText(f"{int(round(o.duration_strength * 100))}%")
                sl.valueChanged.connect(lambda v, _vl=vl: (_vl.setText(f"{v}%"),
                                                           self._set_opt("duration_strength", round(v / 100.0, 3))))
                self.sl_dur, self.lbl_dur = sl, vl
            else:
                sl.setRange(80, 190)
                sl.setValue(int(round(o.line_spacing * 100)))
                vl.setText(f"{o.line_spacing:.2f}×")
                sl.valueChanged.connect(lambda v, _vl=vl: (_vl.setText(f"{v / 100.0:.2f}×"),
                                                           self._set_opt("line_spacing", round(v / 100.0, 3))))
                self.sl_linesp, self.lbl_linesp = sl, vl
        elif rid == "spacing_model":
            cbx = QComboBox()
            cbx.addItem("参考谱·近似均匀", "reference")
            cbx.addItem("按拍比例·最小字距", "beat")
            cbx.setFixedWidth(150)
            cbx.setCurrentIndex(1 if str(o.spacing_model) == "beat" else 0)
            cbx.setToolTip("参考谱·近似均匀：数字间视觉间距大体均匀（推荐）；按拍比例·最小字距：严格按拍比例同时保证最小字距、小节自动加宽")
            cbx.currentIndexChanged.connect(lambda idx, _c=cbx: self._set_opt("spacing_model", _c.itemData(idx) or "reference"))
            hl.addWidget(cbx)
            ctrl = box
            self.spacing_model_combo = cbx
        elif rid == "fix_measure":
            inner_fm = QWidget()
            hfm = QHBoxLayout(inner_fm)
            hfm.setContentsMargins(0, 0, 0, 0)
            hfm.setSpacing(3)
            sp = QDoubleSpinBox()
            sp.setRange(4.0, 40.0)
            sp.setDecimals(1)
            sp.setSingleStep(0.5)
            sp.setFixedWidth(84)
            sp.setValue(float(o.fix_measure_s))
            sp.setKeyboardTracking(False)
            sp.setEnabled(bool(o.fix_measure_on))
            sp.setToolTip("固定小节长度（× 字号 S）：所有小节统一为该宽度")
            sp.valueChanged.connect(lambda val: self._set_opt("fix_measure_s", float(val)))
            lbu = QLabel("× S")
            lbu.setObjectName("hint")
            hfm.addWidget(sp)
            hfm.addWidget(lbu)
            hl.addWidget(inner_fm)
            ctrl = box
            self.fix_measure_spin = sp
        elif rid == "manual_stretch":
            btn = QPushButton("清除")
            btn.setObjectName("ghost")
            btn.setFixedWidth(48)
            btn.setToolTip("清除全部手动拉伸的小节宽度（也可在预览中双击某个小节的右端小节线，只清除该小节）")
            btn.setEnabled(bool(o.manual_measure_w and o.manual_stretch_on))
            btn.clicked.connect(self._clear_all_manual_stretch)
            hl.addWidget(btn)
            ctrl = box
            self.btn_clear_stretch = btn
        elif rid == "mpl":
            sp = QSpinBox()
            sp.setRange(1, 16)
            sp.setFixedWidth(74)
            v = int(o.measures_per_line or 0)
            sp.setValue(v if v > 0 else 3)
            sp.setEnabled(v > 0)
            sp.valueChanged.connect(lambda val: self._set_opt("measures_per_line", int(val))
                                    if int(self.opts.measures_per_line or 0) > 0 else None)
            hl.addWidget(sp)
            ctrl = box
            self.mpl_spin = sp
        elif rid == "rest_other":
            cbx = QComboBox()
            cbx.addItems(["标 0", "空白"])
            cbx.setFixedWidth(74)
            cbx.setCurrentIndex(1 if o.other_track_rest == "blank" else 0)
            cbx.currentIndexChanged.connect(lambda idx: self._set_opt("other_track_rest", "blank" if idx == 1 else "zero"))
            hl.addWidget(cbx)
            ctrl = box
            self.rest_combo = cbx
        elif rid == "margin":
            # 左右 / 上 / 下页边距分别调节（mm）
            inner = QWidget()
            vb = QVBoxLayout(inner)
            vb.setContentsMargins(0, 0, 0, 0)
            vb.setSpacing(2)

            def mk_spin(key: str, val: float, tip: str) -> QDoubleSpinBox:
                s = QDoubleSpinBox()
                s.setRange(6.0, 40.0)
                s.setDecimals(0)
                s.setSingleStep(1.0)
                s.setFixedWidth(54)
                s.setValue(float(val))
                s.setKeyboardTracking(False)
                s.setToolTip(tip)
                s.valueChanged.connect(lambda v, _k=key: self._set_opt(_k, float(v)))
                return s

            r1 = QHBoxLayout()
            r1.setContentsMargins(0, 0, 0, 0)
            r1.setSpacing(3)
            l1 = QLabel("左右")
            l1.setStyleSheet("font-size:11px;")
            self.margin_spin = mk_spin("page_margin_mm", o.page_margin_mm, "左右页边距（mm）")
            l2 = QLabel("上")
            l2.setStyleSheet("font-size:11px;")
            self.margin_top_spin = mk_spin("page_margin_top_mm", o.page_margin_top_mm, "上页边距（mm）")
            r1.addWidget(l1)
            r1.addWidget(self.margin_spin)
            r1.addWidget(l2)
            r1.addWidget(self.margin_top_spin)
            r2 = QHBoxLayout()
            r2.setContentsMargins(0, 0, 0, 0)
            r2.setSpacing(3)
            l3 = QLabel("下")
            l3.setStyleSheet("font-size:11px;")
            self.margin_bottom_spin = mk_spin("page_margin_bottom_mm", o.page_margin_bottom_mm, "下页边距（mm）")
            l4 = QLabel("mm")
            l4.setObjectName("hint")
            l4.setStyleSheet("font-size:11px;")
            r2.addWidget(l3)
            r2.addWidget(self.margin_bottom_spin)
            r2.addWidget(l4)
            r2.addStretch(1)
            vb.addLayout(r1)
            vb.addLayout(r2)
            hl.addWidget(inner)
            ctrl = box
        elif rid == "ul_thick":
            sp = QDoubleSpinBox()
            sp.setRange(0.040, 0.150)
            sp.setSingleStep(0.005)
            sp.setDecimals(3)
            sp.setFixedWidth(76)
            sp.setValue(float(o.underline_thickness))
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(lambda val: self._set_opt("underline_thickness", float(val)))
            hl.addWidget(sp)
            ctrl = box
            self.ul_spin = sp
        elif rid == "dot_size":
            sp = QDoubleSpinBox()
            sp.setRange(0.60, 1.60)
            sp.setSingleStep(0.05)
            sp.setDecimals(2)
            sp.setFixedWidth(70)
            sp.setValue(float(o.dot_size))
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(lambda val: self._set_opt("dot_size", float(val)))
            hl.addWidget(sp)
            ctrl = box
            self.dot_spin = sp

        row = _RuleRow(rid, title, tip, ctrl)
        row.cb.setChecked(self._row_enabled(rid))
        row.cb.toggled.connect(lambda on, r=rid: self._on_rule_toggled(r, on))
        # 兼容旧代码 / 测试中按属性名访问的复选框
        alias = {"duration": "cb_dur", "balance": "cb_balance", "justify": "cb_justify",
                 "show_title": "cb_title_block", "show_meta": "cb_meta", "show_track": "cb_track_names",
                 "show_mno": "cb_measure_no", "show_page": "cb_page_no"}
        if rid in alias:
            setattr(self, alias[rid], row.cb)
        return row

    def _on_rule_toggled(self, rid: str, on: bool):
        if self._loading_opts:
            return
        o = self.opts
        on = bool(on)
        self._loading_opts = True
        try:
            if rid == "pad_last":
                o.pad_last_measure = on
            elif rid == "spacing":
                o.note_spacing_on = on
            elif rid == "duration":
                o.duration_spacing = on
                self.sl_dur.setEnabled(on)
            elif rid == "spacing_model":
                o.spacing_model_on = on
                if hasattr(self, "spacing_model_combo"):
                    self.spacing_model_combo.setEnabled(on)
            elif rid == "fix_measure":
                o.fix_measure_on = on
                if hasattr(self, "fix_measure_spin"):
                    self.fix_measure_spin.setEnabled(on)
            elif rid == "balance":
                o.balance_measures = on
            elif rid == "manual_stretch":
                o.manual_stretch_on = on
                if hasattr(self, "btn_clear_stretch"):
                    self.btn_clear_stretch.setEnabled(bool(on and o.manual_measure_w))
            elif rid == "sym_edges":
                o.symmetric_edges = on
            elif rid == "fit":
                o.auto_fit = on
            elif rid == "orphan":
                o.orphan_adjust = on
            elif rid == "mpl":
                if on:
                    v = int(self.mpl_spin.value()) or 3
                    self.mpl_spin.setValue(v)
                    o.measures_per_line = v
                else:
                    o.measures_per_line = 0
                self.mpl_spin.setEnabled(on)
            elif rid == "justify":
                o.justify = on
            elif rid == "line_spacing":
                o.line_spacing_on = on
            elif rid == "rest_other":
                o.pad_other_tracks = on
            elif rid == "margin":
                o.page_margin_on = on
            elif rid == "ul_thick":
                o.underline_on = on
            elif rid == "dot_size":
                o.dot_on = on
            elif rid == "show_title":
                o.show_title_block = on
            elif rid == "show_meta":
                o.show_meta = on
            elif rid == "show_track":
                o.show_track_names = on
            elif rid == "show_mno":
                o.show_measure_numbers = on
            elif rid == "show_page":
                o.show_page_numbers = on
        finally:
            self._loading_opts = False
        self._schedule_relayout()

    def _on_rule_order_changed(self):
        if self._loading_opts:
            return
        self.opts.layout_order = self.rule_panel.ids()
        self._save_opts()
        self._schedule_relayout(40)
        names = [self.RULE_INFO.get(r, (r, ""))[0] for r in self.opts.layout_order[:6]]
        self.status.showMessage("排版规则优先级：" + " → ".join(names) + " → …", 3000)

    def _sync_opts_widgets(self):
        """把 self.opts 的值同步到右侧控件（不触发重排）。"""
        self._loading_opts = True
        try:
            for name, b in self.preset_buttons.items():
                b.setChecked(name == self.opts.preset)
            self.font_combo.setCurrentFont(QFont(self.opts.font_family))
            self.size_spin.setValue(float(self.opts.font_size))
            self.sl_spacing.setValue(int(round(self.opts.note_spacing * 100)))
            self.lbl_spacing.setText(f"{self.opts.note_spacing:.2f}×")
            self.sl_dur.setValue(int(round(self.opts.duration_strength * 100)))
            self.lbl_dur.setText(f"{int(round(self.opts.duration_strength * 100))}%")
            self.sl_linesp.setValue(int(round(self.opts.line_spacing * 100)))
            self.lbl_linesp.setText(f"{self.opts.line_spacing:.2f}×")
            self.mpl_spin.setValue(int(self.opts.measures_per_line) if int(self.opts.measures_per_line or 0) > 0 else 3)
            if hasattr(self, "spacing_model_combo"):
                self.spacing_model_combo.setCurrentIndex(1 if str(self.opts.spacing_model) == "beat" else 0)
                self.spacing_model_combo.setEnabled(bool(self.opts.spacing_model_on))
            if hasattr(self, "fix_measure_spin"):
                self.fix_measure_spin.setValue(float(self.opts.fix_measure_s))
                self.fix_measure_spin.setEnabled(bool(self.opts.fix_measure_on))
            if hasattr(self, "btn_clear_stretch"):
                self.btn_clear_stretch.setEnabled(bool(self.opts.manual_stretch_on and self.opts.manual_measure_w))
            self.ul_spin.setValue(float(self.opts.underline_thickness))
            self.dot_spin.setValue(float(self.opts.dot_size))
            self.margin_spin.setValue(float(self.opts.page_margin_mm))
            self.margin_top_spin.setValue(float(self.opts.page_margin_top_mm))
            self.margin_bottom_spin.setValue(float(self.opts.page_margin_bottom_mm))
            self.fuzzy_combo.setCurrentIndex(max(0, self.fuzzy_combo.findData(self._fuzzy_strength)))
            self.rest_combo.setCurrentIndex(1 if self.opts.other_track_rest == "blank" else 0)
            self.btn_color_note.set_color(self.opts.note_color)
            self.btn_color_accent.set_color(self.opts.accent_color)
            self.btn_color_bg.set_color(self.opts.page_bg)
            # 规则行勾选状态
            for rid, row in self._rule_rows.items():
                row.cb.setChecked(self._row_enabled(rid))
            self.sl_dur.setEnabled(bool(self.opts.duration_spacing))
            self.mpl_spin.setEnabled(int(self.opts.measures_per_line or 0) > 0)
        finally:
            self._loading_opts = False

    # ------------------------------------------------------------------ 动作 / 菜单 / 工具栏
    def _build_actions(self):
        self.act_new_blank = QAction("新建简谱", self)
        self.act_new_blank.setShortcut(QKeySequence("Ctrl+N"))
        self.act_new_blank.setToolTip("新建空白简谱（Ctrl+N）：1 条“旋律”音轨、1=C、4/4、速度 90，预置 4 个空白小节并开启键盘 / MIDI 直接输入")
        self.act_new_blank.triggered.connect(self.new_blank_score)

        self.act_open_midi = QAction("打开 MIDI", self)
        self.act_open_midi.setShortcut(QKeySequence("Ctrl+O"))
        self.act_open_midi.setToolTip("打开 MIDI 文件并转换为简谱（Ctrl+O）")
        self.act_open_midi.triggered.connect(lambda: self.open_midi_dialog())

        self.act_open_text = QAction("打开简谱文本", self)
        self.act_open_text.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_open_text.setToolTip("打开 .txt / .jianpu 简谱文本文件")
        self.act_open_text.triggered.connect(lambda: self.open_text_dialog())

        self.act_recognize = QAction("识别图片", self)
        self.act_recognize.setShortcut(QKeySequence("Ctrl+I"))
        self.act_recognize.setToolTip("从简谱图片识别出简谱（本地模型 / 外接视觉模型）（Ctrl+I）")
        self.act_recognize.triggered.connect(lambda: self.recognize_dialog())

        self.act_export_png = QAction("导出简谱图片 (PNG)…", self)
        self.act_export_png.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export_png.triggered.connect(self.export_png_dialog)
        self.act_export_pdf = QAction("导出简谱 PDF…", self)
        self.act_export_pdf.triggered.connect(self.export_pdf_dialog)
        self.act_export_svg = QAction("导出矢量图 (SVG)…", self)
        self.act_export_svg.triggered.connect(self.export_svg_dialog)
        self.act_export_midi = QAction("导出 MIDI 文件 (.mid)…", self)
        self.act_export_midi.triggered.connect(self.export_midi_dialog)
        self.act_export_text = QAction("导出简谱文本 (.txt)…", self)
        self.act_export_text.triggered.connect(self.export_text_dialog)

        self.act_settings = QAction("设置…", self)
        self.act_settings.setShortcut(QKeySequence("Ctrl+,"))
        self.act_settings.triggered.connect(self.open_settings)

        self.act_help = QAction("使用说明", self)
        self.act_help.setShortcut(QKeySequence("F1"))
        self.act_help.triggered.connect(self.open_help)
        self.act_about = QAction("关于", self)
        self.act_about.triggered.connect(self.open_about)
        self.act_quit = QAction("退出", self)
        self.act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        self.act_quit.triggered.connect(self.close)

        self.act_apply_text = QAction("应用简谱文本", self)
        self.act_apply_text.setShortcut(QKeySequence("Ctrl+Return"))
        self.act_apply_text.setShortcutContext(Qt.ApplicationShortcut)
        self.act_apply_text.triggered.connect(lambda: self._apply_text_silent(from_button=True))
        self.addAction(self.act_apply_text)

        self.act_play = QAction("播放 / 暂停", self)
        self.act_play.setShortcut(QKeySequence("F5"))
        self.act_play.triggered.connect(self._toggle_play)
        self.addAction(self.act_play)
        self.act_stop = QAction("停止", self)
        self.act_stop.setShortcut(QKeySequence("Esc"))
        self.act_stop.triggered.connect(self._on_esc_pressed)
        self.addAction(self.act_stop)

        # ---------- 标题栏内菜单
        mb = self.title_menu_bar
        m_file = mb.addMenu("文件")
        m_file.addAction(self.act_new_blank)
        m_file.addSeparator()
        m_file.addAction(self.act_open_midi)
        m_file.addAction(self.act_open_text)
        m_file.addAction(self.act_recognize)
        m_demo = m_file.addMenu("示例乐曲")
        for i, (label, _dsl, preset) in enumerate(DEMOS):
            a = QAction(label, self)
            a.triggered.connect(lambda _c=False, idx=i: self._load_demo(idx))
            m_demo.addAction(a)
        m_file.addSeparator()
        m_export = m_file.addMenu("导出")
        for a in (self.act_export_png, self.act_export_pdf, self.act_export_svg, self.act_export_midi, self.act_export_text):
            m_export.addAction(a)
        m_file.addSeparator()
        m_file.addAction(self.act_quit)

        m_edit = mb.addMenu("编辑")
        m_edit.addAction(self.act_apply_text)
        a_regen = QAction("从当前乐谱重新生成简谱文本", self)
        a_regen.triggered.connect(self._on_regen_text)
        m_edit.addAction(a_regen)
        m_edit.addSeparator()
        m_edit.addAction(self.act_settings)

        m_play = mb.addMenu("播放")
        m_play.addAction(self.act_play)
        m_play.addAction(self.act_stop)
        a_rew = QAction("回到开头", self)
        a_rew.triggered.connect(self._rewind)
        m_play.addAction(a_rew)

        m_view = mb.addMenu("视图")
        for z in ("适应宽度", "100%", "125%", "150%"):
            a = QAction(f"缩放 {z}", self)
            a.triggered.connect(lambda _c=False, zz=z: self.zoom_combo.setCurrentText(zz))
            m_view.addAction(a)
        a_prev = QAction("切换到简谱预览", self)
        a_prev.triggered.connect(lambda: self.tabs.setCurrentIndex(0))
        m_view.addAction(a_prev)
        a_txt = QAction("切换到简谱文本", self)
        a_txt.triggered.connect(lambda: self.tabs.setCurrentIndex(1))
        m_view.addAction(a_txt)
        m_view.addSeparator()
        self.act_toggle_right = QAction("折叠 / 展开右侧外观栏", self)
        self.act_toggle_right.triggered.connect(self._toggle_right_panel)
        m_view.addAction(self.act_toggle_right)

        m_help = mb.addMenu("帮助")
        m_help.addAction(self.act_help)
        m_help.addAction(self.act_about)

        # ---------- 标题栏下方的独立功能工具栏（v2.7.1：放回原位置）
        tb = self.main_toolbar
        tb.clear()
        tb.setContextMenuPolicy(Qt.PreventContextMenu)
        tb.addAction(self.act_new_blank)
        tb.addSeparator()
        tb.addAction(self.act_open_midi)
        tb.addAction(self.act_open_text)
        tb.addAction(self.act_recognize)
        tb.addSeparator()
        btn_exp = QToolButton()
        btn_exp.setObjectName("titleExportBtn")
        btn_exp.setText("导出 ▾")
        btn_exp.setToolTip("导出简谱图片、PDF、SVG、MIDI 或文本")
        btn_exp.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn_exp.setPopupMode(QToolButton.InstantPopup)
        btn_exp.setFocusPolicy(Qt.NoFocus)
        menu_exp = QMenu(btn_exp)
        for a in (self.act_export_png, self.act_export_pdf, self.act_export_svg, self.act_export_midi, self.act_export_text):
            menu_exp.addAction(a)
        btn_exp.setMenu(menu_exp)
        self.btn_title_export = btn_exp
        tb.addWidget(btn_exp)
        tb.addSeparator()
        tb.addAction(self.act_settings)
        tb.addAction(self.act_help)

    # ================================================================== 事件过滤（缩放 / 居中）
    def eventFilter(self, obj, event):
        try:
            if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
                if self.zoom_combo.currentText() == "适应宽度":
                    QTimer.singleShot(0, self._apply_zoom)
            elif obj is self.scroll.viewport() and event.type() == QEvent.MouseButtonDblClick:
                pass
            elif obj is getattr(self, "canvas", None) and event.type() == QEvent.KeyPress:
                if self._input_mode and self._handle_entry_key(event):
                    return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    # ================================================================== 元信息
    def _sync_info_fields(self):
        self._loading_info = True
        try:
            self.title_edit.setText(self.score.title or "")
            self.subtitle_edit.setText(getattr(self.score, "subtitle", "") or "")
            self.author_edit.setText(self.score.author or "")
            # 长标题 / 副标题横向显示开头而非末尾（QLineEdit 设置文本后光标默认在末尾会滚动到尾部）
            for _ed in (self.title_edit, self.subtitle_edit, self.author_edit):
                _ed.setCursorPosition(0)
            idx = 0
            for i, (_lab, t, f) in enumerate(KEY_CHOICES):
                if t == self.score.tonic % 12 and bool(f) == bool(self.score.use_flats):
                    idx = i
                    break
            self.key_combo.setCurrentIndex(idx)
            ts = f"{self.score.time_num}/{self.score.time_den}"
            j = self.time_combo.findText(ts)
            if j < 0:
                self.time_combo.addItem(ts)
                j = self.time_combo.findText(ts)
            self.time_combo.setCurrentIndex(j)
            tempo_txt = (getattr(self.score, "tempo_text", "") or "").strip()
            bpm_val = max(20.0, min(320.0, float(self.score.bpm or 96)))
            self.tempo_combo.setCurrentText(tempo_txt if tempo_txt else f"♩={bpm_val:g}")
        finally:
            self._loading_info = False

    def _on_tempo_combo_changed(self, _text: str):
        if self._loading_info:
            return
        self._meta_timer.start()

    def _on_key_combo_changed(self, idx: int):
        if self._loading_info or self._loading_opts or idx < 0 or idx >= len(KEY_CHOICES):
            return
        self._apply_meta_from_widgets()

    def _on_time_combo_changed(self, text: str):
        if self._loading_info:
            return
        self._meta_timer.start()

    def _apply_meta_from_widgets(self):
        if self._loading_info:
            return
        self._meta_timer.stop()
        sc = self.score
        title = self.title_edit.text().strip() or "未命名乐曲"
        subtitle = self.subtitle_edit.text().strip()
        author = self.author_edit.text().strip()
        idx = self.key_combo.currentIndex()
        tonic, use_flats = sc.tonic, sc.use_flats
        if 0 <= idx < len(KEY_CHOICES):
            _lab, t, f = KEY_CHOICES[idx]
            tonic, use_flats = t, f
        m = re.search(r"(\d+)\s*/\s*(\d+)", self.time_combo.currentText())
        tn, td = sc.time_num, sc.time_den
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 1 <= a <= 16 and b in (1, 2, 4, 8, 16):
                tn, td = a, b
        bpm, tempo_text = _parse_tempo_input(self.tempo_combo.currentText(), sc.bpm)
        if (title == sc.title and subtitle == getattr(sc, "subtitle", "") and author == sc.author
                and tonic == sc.tonic and use_flats == sc.use_flats
                and tn == sc.time_num and td == sc.time_den
                and abs(bpm - float(sc.bpm)) < 1e-6
                and tempo_text == (getattr(sc, "tempo_text", "") or "")):
            return
        if self.player.playing:
            self._stop_playback()
        sc.title, sc.author, sc.subtitle = title, author, subtitle
        sc.tonic, sc.use_flats = tonic, use_flats
        sc.time_num, sc.time_den = tn, td
        sc.bpm = bpm
        sc.tempo_text = tempo_text
        self._apply_opts_and_relayout(rebuild_text=True)
        self._update_transport_idle()

    # ================================================================== 音轨列表
    def _rebuild_track_list(self):
        self._track_rebuilding = True
        self._track_info_labels = []
        self._track_name_edits = []
        self._track_group_buttons = []
        self._track_instrument_combos = []
        try:
            self.track_list.clear()
            row_btn_qss = ("QPushButton{background:#242424;border:1px solid #454545;color:#C8C8C8;"
                           "border-radius:3px;font-size:12px;font-weight:600;padding:0px;}"
                           "QPushButton:hover{border-color:#818CF8;color:#FFFFFF;}"
                           "QPushButton:pressed{background:#4F46E5;color:#FFFFFF;}")
            combo_qss = ("QComboBox{background:#222222;border:1px solid #3D3D3D;border-radius:3px;"
                         "color:#D6D6D6;font-size:11px;padding:1px 4px;min-height:20px;}"
                         "QComboBox:hover{border-color:#818CF8;}"
                         "QComboBox::drop-down{border:none;width:16px;}")
            # 组别候选项：数字 1-4 + 谱面中已有的文字组名（保持出现顺序）
            cand_groups: list[str] = [str(k) for k in range(1, 5)]
            for t in self.score.tracks:
                g = normalize_group_name(getattr(t, "group", "1"))
                if g not in cand_groups:
                    cand_groups.append(g)
            for i, t in enumerate(self.score.tracks):
                item = QListWidgetItem()
                item.setSizeHint(QSize(0, 96))
                self.track_list.addItem(item)
                row = QWidget()
                from PySide6.QtWidgets import QSizePolicy
                vr = QVBoxLayout(row)
                vr.setContentsMargins(2, 4, 4, 4)
                vr.setSpacing(3)
                h = QHBoxLayout()
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(4)
                handle = _TrackDragHandle(i)
                cb = QCheckBox()
                cb.setChecked(bool(t.selected))
                cb.setToolTip("勾选后参与预览、播放与导出")
                cb.stateChanged.connect(lambda st, idx=i: self._on_track_check(idx, st))
                # 音轨名：可直接点击编辑（回车 / 失焦提交，留空恢复默认名）
                ed_name = QLineEdit(t.name or f"音轨 {i + 1}")
                ed_name.setFrame(False)
                ed_name.setMinimumWidth(60)
                ed_name.setMaxLength(40)
                ed_name.setStyleSheet(
                    "QLineEdit{background:transparent;border:1px solid transparent;border-radius:2px;"
                    "color:#E6E6E6;font-size:13px;font-weight:600;padding:1px 3px;}"
                    "QLineEdit:hover{border-color:#3A3A3A;background:#1F1F1F;}"
                    "QLineEdit:focus{border-color:#818CF8;background:#202020;}")
                ed_name.setToolTip("点击修改音轨名称，回车确认；留空恢复默认名")
                ed_name.editingFinished.connect(lambda idx=i, ed=ed_name: self._on_track_name_edited(idx, ed))
                self._track_name_edits.append((i, ed_name))
                btn_staff = QPushButton("谱")
                btn_staff.setFixedSize(28, 28)
                btn_staff.setCursor(Qt.PointingHandCursor)
                btn_staff.setStyleSheet(row_btn_qss)
                _scfg = self._staff_cfg_summary(t)
                btn_staff.setToolTip("五线谱设置（谱号 / 同谱表组 / 大谱表组）\n当前：" + _scfg +
                                     "\n仅影响“五线谱总谱”输出方式，不改变简谱与音轨数据")
                btn_staff.clicked.connect(lambda _c=False, idx=i: self._open_staff_track_dialog(idx))
                btn_lyr = QPushButton("词")
                btn_lyr.setFixedSize(28, 28)
                btn_lyr.setCursor(Qt.PointingHandCursor)
                btn_lyr.setStyleSheet(row_btn_qss)
                btn_lyr.setToolTip("左键：行内编辑第 1 段歌词（逐音输入，Tab 留空）\n右键：编辑已有各段歌词 / 新增歌词通道 / 清空本轨歌词\n也可在预览中音符下方右键 →“插入歌词”新增下一段歌词通道")
                btn_lyr.clicked.connect(lambda _c=False, idx=i: self._edit_lyrics(idx, 0))
                btn_lyr.setContextMenuPolicy(Qt.CustomContextMenu)
                btn_lyr.customContextMenuRequested.connect(
                    lambda pos, idx=i, b=btn_lyr: self._show_lyric_verse_menu(idx, b.mapToGlobal(pos)))
                btn_prev = QPushButton("▶")
                btn_prev.setFixedSize(28, 28)
                btn_prev.setCursor(Qt.PointingHandCursor)
                btn_prev.setStyleSheet(row_btn_qss)
                btn_prev.setToolTip("试听该音轨的音色")
                btn_prev.clicked.connect(lambda _c=False, idx=i: self._preview_track(idx))
                h.addWidget(handle)
                h.addWidget(cb)
                h.addWidget(ed_name, 1)
                h.addWidget(btn_staff)
                h.addWidget(btn_lyr)
                h.addWidget(btn_prev)
                vr.addLayout(h)
                # 第二行：组别胶囊标签（点击弹出选择/编辑）+ 括号（方括号 / 花括号 / 不括，默认不括）
                h2 = QHBoxLayout()
                h2.setContentsMargins(21, 0, 0, 0)
                h2.setSpacing(6)
                lb_g = QLabel("组别")
                lb_g.setStyleSheet("color:#8C8C8C;font-size:11px;background:transparent;")
                gval = normalize_group_name(getattr(t, "group", "1"))
                gbtn = _GroupTagButton(gval)
                gbtn.clicked.connect(lambda _c=False, idx=i, b=gbtn: self._show_group_picker(idx, b))
                self._track_group_buttons.append((i, gbtn))
                lb_b = QLabel("括号")
                lb_b.setStyleSheet("color:#8C8C8C;font-size:11px;background:transparent;")
                bcombo = QComboBox()
                bcombo.addItem("方括号", "square")
                bcombo.addItem("花括号", "brace")
                bcombo.addItem("不括", "none")
                bcombo.setStyleSheet(combo_qss)
                bcombo.setFixedWidth(86)
                bcombo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                _eff_st = str(getattr(t, "bracket_style", "") or "none")
                if _eff_st not in ("square", "brace", "none"):
                    _eff_st = "none"
                _bi = bcombo.findData(_eff_st)
                bcombo.setCurrentIndex(_bi if _bi >= 0 else bcombo.findData("none"))
                bcombo.setToolTip("该组在合唱总谱左侧的系统括号样式：不括（默认）/ 方括号 / 花括号。\n同一组内所有音轨自动同步为同一种括号；不再有全局默认括号")
                bcombo.activated.connect(lambda _ix, idx=i, cb=bcombo: self._on_track_bracket_style_combo(idx, cb))
                h2.addWidget(lb_g)
                h2.addWidget(gbtn)
                h2.addStretch(1)
                h2.addWidget(lb_b)
                h2.addWidget(bcombo)
                vr.addLayout(h2)
                row.setStyleSheet("background:transparent;")
                row.setContextMenuPolicy(Qt.CustomContextMenu)
                row.customContextMenuRequested.connect(
                    lambda pos, idx=i, w=row: self._show_track_insert_menu(idx, w.mapToGlobal(pos)))
                self.track_list.setItemWidget(item, row)
                beats = float(t.end)
                # 第三行：MIDI 音色选择（默认跟随音源；也可选内置 GM 128 音色/自定义音色库）+ 音符/拍数信息
                h3 = QHBoxLayout()
                h3.setContentsMargins(21, 0, 0, 0)
                h3.setSpacing(5)
                icombo = QComboBox()
                icombo.setStyleSheet(combo_qss)
                icombo.setFixedHeight(22)
                icombo.setMinimumWidth(86)
                icombo.setMaximumWidth(142)
                icombo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                if t.is_drum:
                    icombo.addItem("打击乐鼓组", "drum")
                    icombo.setEnabled(False)
                    icombo.setToolTip("打击乐轨固定使用第 10 通道（MIDI 打击乐）")
                else:
                    icombo.addItem("跟随音源（默认）", "auto")
                    for ent in self.custom_instruments:
                        nm_c = str(ent.get("name", "") or "").strip()
                        if nm_c:
                            icombo.addItem(f"自定义 · {nm_c}", "custom:" + nm_c)
                    icombo.insertSeparator(icombo.count())
                    for pi, nmsg in enumerate(GM_NAMES_ZH):
                        icombo.addItem(f"GM {pi:03d} {nmsg}", f"gm:{pi}")
                    mode_i = str(getattr(t, "instrument_mode", "auto") or "auto")
                    if mode_i == "gm":
                        ii = icombo.findData(f"gm:{int(getattr(t, 'program', 0) or 0)}")
                    elif mode_i == "custom":
                        cnm = str(getattr(t, "instrument_custom", "") or "").strip()
                        ii = icombo.findData("custom:" + cnm)
                        if ii < 0 and cnm:
                            icombo.addItem(f"自定义 · {cnm}（未在音色库）", "custom:" + cnm)
                            ii = icombo.count() - 1
                    else:
                        ii = 0
                    icombo.setCurrentIndex(ii if ii >= 0 else 0)
                    icombo.setToolTip("该音轨播放/试听的 MIDI 音色：\n"
                                      "· 跟随音源（默认）：不发送 Program Change，由当前音源/宿主决定音色\n"
                                      "· 内置 GM 128 音色：播放时发送 Program Change\n"
                                      "· 自定义音色库：发送可选 Bank Select + Program Change（在“设置 → MIDI 音色”维护）")
                    icombo.activated.connect(lambda _ix, idx=i, cb=icombo: self._on_track_instrument_combo(idx, cb))
                self._track_instrument_combos.append((i, icombo))
                lb_info = QLabel(f"{len(t.notes)} 个音符 · {beats:g} 拍")
                lb_info.setObjectName("hint")
                lb_info.setStyleSheet("color:#9A9A9A;font-size:11px;background:transparent;")
                lb_info.setToolTip(f"{t.instrument_name} · {len(t.notes)} 个音符 · {beats:g} 拍 · 五线谱：{_scfg}")
                h3.addWidget(icombo, 1)
                h3.addWidget(lb_info, 0)
                vr.addLayout(h3)
                self._track_info_labels.append((i, lb_info))
        finally:
            self._track_rebuilding = False
        # 列表高度随音轨数量自适应（不留下大片空白，四轨可完整显示）
        n = len(self.score.tracks)
        h = max(100, min(430, n * 97 + 10))
        self.track_list.setMinimumHeight(h)
        self.track_list.setMaximumHeight(h)
        self._sync_left_scroll_height()
        QTimer.singleShot(0, self._sync_left_scroll_height)
        self._update_track_count_label()
        if hasattr(self, "midi_track_combo"):
            self._sync_midi_track_combo()
        self._sync_entry_track_combo()
        self._update_entry_bar_state()

    def _refresh_track_info_labels(self):
        """只刷新音轨行信息文本（输入音符时避免重建整个列表导致焦点/编辑状态丢失）。"""
        for i, lb in self._track_info_labels:
            if 0 <= i < len(self.score.tracks):
                t = self.score.tracks[i]
                try:
                    txt = f"{len(t.notes)} 个音符 · {float(t.end):g} 拍"
                    lb.setText(txt)
                    lb.setToolTip(f"{t.instrument_name} · {len(t.notes)} 个音符 · {float(t.end):g} 拍 · 五线谱：{self._staff_cfg_summary(t)}")
                except Exception:
                    pass

    def _on_track_instrument_combo(self, idx: int, combo: QComboBox):
        """音轨行音色下拉切换：跟随音源 / 内置 GM 音色 / 自定义音色库条目。"""
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[idx]
        data = str(combo.currentData() or "auto")
        if data == "auto":
            tr.instrument_mode = "auto"
            tr.instrument_custom = ""
        elif data.startswith("gm:"):
            try:
                p = max(0, min(127, int(data.split(":", 1)[1])))
            except Exception:
                p = 0
            tr.instrument_mode = "gm"
            tr.program = p
            tr.instrument_custom = ""
        elif data.startswith("custom:"):
            tr.instrument_mode = "custom"
            tr.instrument_custom = data.split(":", 1)[1]
        self._refresh_track_info_labels()
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"音轨「{tr.name}」音色：{tr.instrument_label}", 3500)

    def _track_for_preview_box(self, box) -> int:
        """预览音符盒子 → 预览中该音符归属的音轨（优先用于所在排版组）。"""
        lay = getattr(self, "_last_layout", None)
        gi = int(getattr(box, "group", -1) or -1)
        srcs: list[int] = []
        if lay is not None and 0 <= gi < len(getattr(lay, "groups", [])):
            try:
                srcs = [int(x) for x in (lay.groups[gi].sources or [])]
            except Exception:
                srcs = []
        if len(srcs) == 1 and 0 <= srcs[0] < len(self.score.tracks):
            return srcs[0]
        # 单轨合并模式下多个音轨叠写到同一谱表：优先找与该音符同起音的来源音轨
        sym = getattr(box, "sym", None)
        st = getattr(sym, "start", None)
        if sym is not None and st is not None:
            for per_tone in (getattr(sym, "tone_src", None) or []):
                for gidx, nidx in (per_tone or []):
                    if 0 <= gidx < len(self.score.tracks):
                        tr_g = self.score.tracks[gidx]
                        if 0 <= nidx < len(tr_g.notes):
                            nt = tr_g.notes[nidx]
                            if nt.start == st and not getattr(nt, "grace", False):
                                return gidx
        for s in srcs:
            if 0 <= s < len(self.score.tracks):
                return s
        return -1

    def _fill_lyric_channel_menu(self, menu: QMenu, track_idx: int):
        """向菜单填入音轨歌词通道操作：插入歌词（新增通道）、逐段行内编辑、删除末段、清空。"""
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        cnt = tr.lyric_verse_count() if hasattr(tr, "lyric_verse_count") else 1
        hdr = menu.addAction(f"歌词通道 · 音轨「{tr.name}」（已有 {cnt} 段）")
        hdr.setEnabled(False)
        menu.addSeparator()
        act_ins = menu.addAction(f"插入歌词（新增第 {cnt + 1} 段歌词通道）")
        act_ins.triggered.connect(lambda _c=False, idx=track_idx: self._insert_lyric_channel(idx))
        menu.addSeparator()
        for v in range(cnt):
            act = menu.addAction(f"编辑第 {v + 1} 段歌词" + ("（主歌词）" if v == 0 else ""))
            act.triggered.connect(lambda _c=False, idx=track_idx, vv=v: self._edit_lyrics(idx, vv))
        if cnt > 1:
            menu.addSeparator()
            act_del = menu.addAction(f"删除第 {cnt} 段歌词通道")
            act_del.triggered.connect(lambda _c=False, idx=track_idx: self._remove_last_lyric_channel(idx))
        menu.addSeparator()
        act_clr = menu.addAction("清空本轨全部歌词")
        act_clr.triggered.connect(lambda _c=False, idx=track_idx: self._clear_track_lyrics(idx))

    def _insert_lyric_channel(self, track_idx: int):
        """为指定音轨插入一条新的歌词通道，并立即像编辑第 1 段一样进入行内逐音编辑。"""
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        if not tr.notes:
            self.status.showMessage("该音轨没有音符，无法插入歌词通道", 3000)
            return
        try:
            if hasattr(self.canvas, "lyric_editing") and self.canvas.lyric_editing():
                self.canvas.finish_lyric_edit(commit=True)
        except Exception:
            pass
        cur = tr.lyric_verse_count() if hasattr(tr, "lyric_verse_count") else 1
        new_verse = max(1, cur)
        tr.lyric_channels = new_verse + 1
        changed_sel = False
        if not tr.selected:
            tr.selected = True
            changed_sel = True
        if changed_sel:
            self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=True)
        self._edit_lyrics(track_idx, new_verse)
        self.status.showMessage(
            f"已为音轨「{tr.name}」插入歌词通道：第 {new_verse + 1} 段（共 {tr.lyric_channels} 段），"
            f"请像第 1 段一样逐音输入；Enter 完成", 7000)

    def _remove_last_lyric_channel(self, track_idx: int):
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        cnt = tr.lyric_verse_count() if hasattr(tr, "lyric_verse_count") else 1
        if cnt <= 1:
            self.status.showMessage("该音轨只有第 1 段歌词通道，不能继续删除", 3000)
            return
        try:
            if hasattr(self.canvas, "lyric_editing") and self.canvas.lyric_editing():
                self.canvas.finish_lyric_edit(commit=True)
        except Exception:
            pass
        last = cnt - 1
        keep = max(0, last - 1)
        for nt in tr.notes:
            if len(nt.verse_lyrics) > keep:
                nt.verse_lyrics = nt.verse_lyrics[:keep]
        tr.lyric_channels = cnt - 1
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"已删除音轨「{tr.name}」第 {cnt} 段歌词通道（剩余 {cnt - 1} 段）", 3500)

    def _on_lyric_zone_context_menu(self, box, global_pos):
        """右键音符下方歌词区：为该音符所属音轨插入新歌词通道或编辑已有通道。"""
        ti = self._track_for_preview_box(box)
        if not (0 <= ti < len(self.score.tracks)):
            return
        tr = self.score.tracks[ti]
        menu = QMenu(self)
        cnt = tr.lyric_verse_count() if hasattr(tr, "lyric_verse_count") else 1
        act_ins = menu.addAction(f"插入歌词（为音轨「{tr.name}」新增第 {cnt + 1} 段通道）")
        act_ins.triggered.connect(lambda _c=False, idx=ti: self._insert_lyric_channel(idx))
        menu.addSeparator()
        for v in range(cnt):
            act = menu.addAction(f"编辑第 {v + 1} 段歌词" + ("（主歌词）" if v == 0 else ""))
            act.triggered.connect(lambda _c=False, idx=ti, vv=v: self._edit_lyrics(idx, vv))
        if cnt > 1:
            menu.addSeparator()
            act_del = menu.addAction(f"删除第 {cnt} 段歌词通道")
            act_del.triggered.connect(lambda _c=False, idx=ti: self._remove_last_lyric_channel(idx))
        menu.addSeparator()
        act_clr = menu.addAction("清空本轨全部歌词")
        act_clr.triggered.connect(lambda _c=False, idx=ti: self._clear_track_lyrics(idx))
        menu.exec(global_pos)

    def _on_track_name_edited(self, idx: int, edit: QLineEdit):
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[idx]
        new = (edit.text() or "").strip() or f"音轨 {idx + 1}"
        edit.setText(new)
        if new == tr.name:
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        tr.name = new
        self._sync_entry_track_combo()
        if hasattr(self, "midi_track_combo"):
            self._sync_midi_track_combo()
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"音轨已重命名为「{new}」", 2500)

    def _show_group_picker(self, idx: int, btn: _GroupTagButton):
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        if self._group_popup is not None:
            try:
                self._group_popup.close()
            except Exception:
                pass
            self._group_popup = None
        cur = normalize_group_name(getattr(self.score.tracks[idx], "group", "1"))
        cands: list[str] = [str(k) for k in range(1, 5)]
        for t in self.score.tracks:
            g = normalize_group_name(getattr(t, "group", "1"))
            if g not in cands:
                cands.append(g)
        if cur not in cands:
            cands.append(cur)
        popup = _GroupPickerPopup(cur, cands, btn)
        popup.chosen.connect(lambda g, i=idx: self._set_track_group(i, g))
        popup.closed.connect(self._on_group_popup_closed)
        self._group_popup = popup
        popup.show_at_anchor()

    def _on_group_popup_closed(self):
        self._group_popup = None

    def _on_track_group_committed(self, idx: int, combo: QComboBox):
        """兼容旧测试/旧调用：把可编辑下拉框的文本交给组别胶囊的提交逻辑。"""
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        new = normalize_group_name(combo.currentText()) or "1"
        try:
            combo.blockSignals(True)
            combo.setCurrentText(new)
        finally:
            combo.blockSignals(False)
        self._set_track_group(idx, new)

    def _set_track_group(self, idx: int, text: str):
        """修改音轨组别：加入已有组则继承该组括号样式；新组默认不括。"""
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[idx]
        new = normalize_group_name(text) or "1"
        old = normalize_group_name(getattr(tr, "group", "1"))
        if new == old:
            for j, b in self._track_group_buttons:
                if j == idx:
                    b.set_group(new)
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        siblings = [t for j, t in enumerate(self.score.tracks)
                    if j != idx and normalize_group_name(getattr(t, "group", "1")) == new]
        if siblings:
            # 加入已有组：继承该组当前括号样式（没有显式样式则视为不括）
            explicit = next((str(t.bracket_style) for t in siblings
                             if str(getattr(t, "bracket_style", "") or "none") in ("square", "brace", "none")), "none")
            for t in siblings:
                t.bracket_style = explicit
            tr.bracket_style = explicit
        else:
            # 新组默认不括
            tr.bracket_style = "none"
        tr.group = new
        self._apply_opts_and_relayout(rebuild_text=True)
        # 候选列表与同组其他行的括号显示需刷新（延迟到信号返回后重建，避免销毁发送者）
        QTimer.singleShot(0, self._rebuild_track_list)
        g_label = new if group_is_text(new) else f"组 {new}（纯数字组名不在谱面显示）"
        self.status.showMessage(f"音轨「{tr.name}」归入组别：{g_label}", 3000)

    def _on_track_bracket_style_combo(self, idx: int, combo: QComboBox):
        if self._track_rebuilding or not (0 <= idx < len(self.score.tracks)):
            return
        style = str(combo.currentData() or "none")
        if style not in ("square", "brace", "none"):
            return
        tr = self.score.tracks[idx]
        g = normalize_group_name(getattr(tr, "group", "1"))
        members = [t for t in self.score.tracks if normalize_group_name(getattr(t, "group", "1")) == g]
        changed = False
        for t in members:
            if str(getattr(t, "bracket_style", "") or "none") != style:
                t.bracket_style = style
                changed = True
        if not changed:
            return
        self._apply_opts_and_relayout(rebuild_text=True)
        QTimer.singleShot(0, self._rebuild_track_list)
        cn = {"square": "方括号", "brace": "花括号", "none": "不括"}[style]
        self.status.showMessage(
            f"组别「{g if group_is_text(g) else g}」：括号样式已同步为“{cn}”（{len(members)} 条音轨）", 3000)

    def _unique_track_name(self) -> str:
        existing = {(t.name or "").strip() for t in self.score.tracks}
        k = len(self.score.tracks) + 1
        while f"音轨 {k}" in existing:
            k += 1
        return f"音轨 {k}"

    def _next_new_group_name(self) -> str:
        used = {normalize_group_name(getattr(t, "group", "1")) for t in self.score.tracks}
        k = 1
        while str(k) in used:
            k += 1
        return str(k)

    def _show_track_insert_menu(self, idx: int | None, global_pos):
        menu = QMenu(self)
        act_above = act_below = None
        if idx is not None and 0 <= idx < len(self.score.tracks):
            act_above = menu.addAction("在上方插入新音轨（同组）")
            act_below = menu.addAction("在下方插入新音轨（同组）")
            menu.addSeparator()
        act_end = menu.addAction("在末尾插入新音轨（新组）")
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen is act_above and idx is not None:
            self._insert_new_track("above", ref_idx=idx, new_group=False)
        elif chosen is act_below and idx is not None:
            self._insert_new_track("below", ref_idx=idx, new_group=False)
        elif chosen is act_end:
            self._insert_new_track("end", ref_idx=None, new_group=True)

    def _insert_new_track(self, where: str = "end", ref_idx: int | None = None, new_group: bool = True):
        """在指定位置插入一条空白新音轨：可同组插入（沿用组别与括号样式）或在末尾新建一个组。"""
        if self.player.playing or self._was_playing:
            self._stop_playback()
        if new_group or ref_idx is None or not (0 <= ref_idx < len(self.score.tracks)):
            pos = len(self.score.tracks)
            g = self._next_new_group_name()
            style = "none"
        else:
            pos = ref_idx if where == "above" else ref_idx + 1
            ref = self.score.tracks[ref_idx]
            g = normalize_group_name(getattr(ref, "group", "1"))
            style = str(getattr(ref, "bracket_style", "") or "none")
            if style not in ("square", "brace", "none"):
                style = "none"
        tr = Track(name=self._unique_track_name(), program=0, notes=[], selected=True,
                   group=g, bracket_style=style)
        self._clear_selection(clear_beat=False)
        self.score.tracks.insert(pos, tr)
        self._entry_track_idx = pos
        if self._input_mode:
            self._reset_entry_session()
        self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=True)
        self._update_entry_bar_state()
        if self._input_mode:
            QTimer.singleShot(0, lambda: self.canvas.setFocus(Qt.OtherFocusReason))
        self.status.showMessage(
            f"已插入新音轨「{tr.name}」（第 {pos + 1} 位，组别 {g}）"
            + ("，可继续输入简谱" if self._input_mode else ""), 3500)

    def _update_track_count_label(self):
        n = len(self.score.tracks)
        k = sum(1 for t in self.score.tracks if getattr(t, "selected", False))
        self.lbl_track_count.setText(f"已选 {k} / {n}")

    def _on_track_check(self, idx: int, state: int):
        if self._track_rebuilding:
            return
        if 0 <= idx < len(self.score.tracks):
            checked = (state == Qt.Checked.value if hasattr(Qt.Checked, "value") else int(state) == 2)
            self.score.tracks[idx].selected = bool(checked)
            self._on_tracks_changed()

    def _on_track_bracket_toggle(self, idx: int, checked: bool):
        if self._track_rebuilding:
            return
        if 0 <= idx < len(self.score.tracks):
            self.score.tracks[idx].bracket = bool(checked)
            if self.player.playing or self._was_playing:
                self._stop_playback()
            self._apply_opts_and_relayout(rebuild_text=False)
            self.status.showMessage(
                f"音轨「{self.score.tracks[idx].name}」：{'已括入合唱总谱系统括号' if checked else '不括入系统括号'}",
                2500)

    def _on_track_reordered(self, src: int, insert_at: int):
        n = len(self.score.tracks)
        if src < 0 or src >= n or n <= 1:
            return
        dst = insert_at - 1 if src < insert_at else insert_at
        dst = max(0, min(n - 1, dst))
        if dst == src:
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        self._clear_selection(clear_beat=False)
        tr = self.score.tracks.pop(src)
        self.score.tracks.insert(dst, tr)
        self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"已调整音轨顺序：「{tr.name}」移到第 {dst + 1} 位", 3000)

    def _set_all_tracks(self, on: bool):
        if not self.score.tracks:
            return
        self._track_rebuilding = True
        try:
            for i, t in enumerate(self.score.tracks):
                t.selected = on
                item = self.track_list.item(i)
                if item is not None:
                    w = self.track_list.itemWidget(item)
                    if w is not None:
                        cb = w.findChild(QCheckBox)
                        if cb is not None:
                            cb.setChecked(on)
        finally:
            self._track_rebuilding = False
        self._on_tracks_changed()

    def _on_tracks_changed(self):
        if self.player.playing or self._was_playing:
            self._stop_playback()
        self._clear_selection(clear_beat=False)
        self._update_track_count_label()
        self._apply_opts_and_relayout(rebuild_text=True)
        self._update_transport_idle()

    def _preview_kwargs(self, tr: Track | None) -> dict:
        """根据音轨 v2.7.4 音色/端口/通道设置生成试听/实时发声参数。"""
        if tr is None:
            return {"program": 0, "send_program": True, "bank_msb": -1, "bank_lsb": -1,
                    "port": "", "channel": None}
        res = resolve_instrument(tr, self.custom_instruments)
        ch = int(getattr(tr, "midi_channel", -1) or -1)
        return {
            "program": int(res.get("program", 0) or 0),
            "send_program": bool(res.get("send_program", False)) and not tr.is_drum,
            "bank_msb": int(res.get("bank_msb", -1)),
            "bank_lsb": int(res.get("bank_lsb", -1)),
            "port": str(getattr(tr, "midi_port", "") or ""),
            "channel": ch if 0 <= ch <= 15 else None,
        }

    def _preview_track(self, idx: int):
        if not (0 <= idx < len(self.score.tracks)):
            return
        t = self.score.tracks[idx]
        kw = self._preview_kwargs(t)
        if t.is_drum:
            self.player.preview_note(0, 38, is_drum=True, port=kw["port"], channel=kw["channel"])
        else:
            pitch = tonic_base_midi(self.score.tonic) + 12
            self.player.preview_note(kw["program"], min(127, pitch), velocity=100,
                                     send_program=kw["send_program"], bank_msb=kw["bank_msb"],
                                     bank_lsb=kw["bank_lsb"], port=kw["port"], channel=kw["channel"])
        self.status.showMessage(f"试听音轨「{t.name}」：{t.instrument_label}", 3000)

    # ================================================================== 输出模式
    def _on_mode_toggled(self, checked: bool):
        if self._loading_opts:
            return
        if self.radio_staff.isChecked():
            new_mode = "staff"
        elif self.radio_score.isChecked():
            new_mode = "score"
        elif self.radio_choir.isChecked():
            new_mode = "choir"
        elif self.radio_multi.isChecked():
            new_mode = "multi"
        else:
            new_mode = "single"
        if new_mode == self.mode:
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        self._clear_selection(clear_beat=False)
        self.mode = new_mode
        self.settings.setValue("output/mode", self.mode)
        self._apply_opts_and_relayout(rebuild_text=True)
        _mode_name = {"multi": "多轨分行", "single": "单轨合并", "choir": "合唱总谱（自动显隐声部）",
                      "score": "总谱模式（固定显示全部声部）",
                      "staff": "五线谱总谱（音轨行“谱”可设谱号/同谱表/大谱表）"}.get(self.mode, self.mode)
        self.status.showMessage("输出方式：" + _mode_name, 3000 if self.mode != "staff" else 6000)

    # ================================================================== 外观设置槽
    def _set_opt(self, key: str, value):
        if self._loading_opts:
            return
        if getattr(self.opts, key, None) == value:
            return
        setattr(self.opts, key, value)
        self._schedule_relayout()

    def _schedule_relayout(self, delay: int = 130):
        self._relayout_timer.start(delay)

    def _on_preset_clicked(self, name: str):
        if self._loading_opts:
            return
        self.opts = options_from_preset(name, base=self.opts)
        self._sync_opts_widgets()
        self._schedule_relayout(40)

    def _on_reset_opts(self):
        self.opts = options_from_preset("经典")
        self._loading_opts = True
        try:
            self._build_rule_rows()
        finally:
            self._loading_opts = False
        self._sync_opts_widgets()
        self._save_opts()
        self._schedule_relayout(40)
        self.status.showMessage("已恢复默认外观（经典）", 2500)

    def _on_font_changed(self, f: QFont):
        if self._loading_opts:
            return
        self._set_opt("font_family", f.family())

    def _pick_color(self, key: str, btn: ColorButton):
        if btn.pick(self):
            self._set_opt(key, btn.color())

    # ================================================================== 排版 / 刷新
    def _apply_opts_and_relayout(self, rebuild_text: bool = False):
        self._relayout_timer.stop()
        self._save_opts()
        if rebuild_text:
            self._regenerate_text()
        self._relayout_now()
        self._update_window_title()
        self._update_transport_idle()

    def _relayout_now(self):
        self._relayout_timer.stop()
        self._save_opts()
        try:
            t0 = time.perf_counter()
            layout = layout_score(self.score, self.opts, self.mode)
            self._last_layout = layout
            self._page_count = max(1, len(layout.pages))
        except Exception as e:
            traceback.print_exc()
            self.status.showMessage(f"排版失败：{e}", 6000)
            return
        self._last_scroll_target = None
        self.canvas.set_layout(self._last_layout, self.opts)
        self._reselect_after_relayout()
        self._apply_zoom()
        pg, total = self.canvas.page_at_y(self.scroll.verticalScrollBar().value() + 30), self._page_count
        self.lbl_page.setText(f"第 {min(pg, total - 1) + 1} / {total} 页")
        self._update_counts()
        # 如果正在播放，下一 tick 会重新设置高亮

    def _update_counts(self):
        sel = [t for t in self.score.tracks if t.selected and t.notes]
        n_notes = sum(len(t.notes) for t in sel)
        self.lbl_counts.setText(f"{len(sel)} 条音轨 · {n_notes} 个音符 · {self._page_count} 页　")

    def _update_window_title(self):
        # 单行标题栏只保留程序名；乐曲标题/调号/速度等信息不写入窗口标题（任务栏也只显示“简谱工坊”）
        self.setWindowTitle(APP_NAME)

    # ------------------------------------------------------------------ 缩放 / 滚动
    def _on_zoom_changed(self, text: str):
        self._zoom_mode = text
        self.settings.setValue("view/zoom_mode", text)
        self._apply_zoom()

    def _on_canvas_zoom_wheel(self, zoom: float):
        """在简谱预览中按住 Ctrl 滚动鼠标滚轮缩放页面（10% 步进，保持当前滚动位置比例）。"""
        if not hasattr(self, "zoom_combo"):
            return
        z = max(0.25, min(4.0, float(zoom)))
        pct = int(round(z * 100))
        text = f"{pct}%"
        sb = self.scroll.verticalScrollBar()
        frac = (sb.value() / sb.maximum()) if sb.maximum() > 0 else 0.0
        idx = self.zoom_combo.findText(text)
        if idx < 0:
            self.zoom_combo.addItem(text)
            idx = self.zoom_combo.count() - 1
        self.zoom_combo.setCurrentIndex(idx)
        QTimer.singleShot(0, lambda: sb.setValue(int(frac * max(1, sb.maximum()))))
        self.status.showMessage(f"缩放：{pct}%（按住 Ctrl + 鼠标滚轮继续缩放）", 1800)

    # ------------------------------------------------------------------ 歌词 / 手动拉伸
    def _show_lyric_verse_menu(self, track_idx: int, global_pos):
        """音轨“词”按钮右键菜单：插入新歌词通道、编辑已有各段歌词或清空本轨歌词。"""
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        menu = QMenu(self)
        self._fill_lyric_channel_menu(menu, track_idx)
        menu.exec(global_pos)

    @staticmethod
    def _staff_cfg_summary(t: Track) -> str:
        clef = {"auto": "谱号自动", "treble": "高音谱号", "bass": "低音谱号", "alto": "中音谱号"}.get(
            str(getattr(t, "staff_clef", "auto") or "auto"), "谱号自动")
        parts = [clef]
        sp = str(getattr(t, "staff_part", "") or "").strip()
        gp = str(getattr(t, "grand_part", "") or "").strip()
        if sp:
            parts.append(f"同谱表 {sp}")
        if gp:
            parts.append(f"大谱表 {gp}")
        return " · ".join(parts)

    def _open_staff_track_dialog(self, idx: int):
        if not (0 <= idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[idx]
        staff_parts = [str(getattr(t, "staff_part", "") or "").strip() for t in self.score.tracks]
        grand_parts = [str(getattr(t, "grand_part", "") or "").strip() for t in self.score.tracks]
        dlg = StaffTrackDialog(self, tr, staff_parts=staff_parts, grand_parts=grand_parts)
        if dlg.exec() != QDialog.Accepted:
            return
        clef, s_part, g_part = dlg.values()
        if (clef == getattr(tr, "staff_clef", "auto") and s_part == getattr(tr, "staff_part", "")
                and g_part == getattr(tr, "grand_part", "")):
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        tr.staff_clef = clef
        tr.staff_part = s_part
        tr.grand_part = g_part
        self._clear_selection(clear_beat=False)
        self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=True)
        cfg = self._staff_cfg_summary(tr)
        if self.mode == "staff":
            self.status.showMessage(f"五线谱设置已更新：{tr.name} → {cfg}", 4500)
        else:
            self.status.showMessage(
                f"五线谱设置已保存：{tr.name} → {cfg}。切换到“五线谱总谱”输出方式即可查看（当前简谱输出不受影响）", 6000)

    def _clear_track_lyrics(self, track_idx: int):
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        for nt in tr.notes:
            nt.lyric = ""
            nt.verse_lyrics = []
        tr.lyric_channels = 1
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"已清空音轨「{tr.name}」的全部歌词", 3000)

    def _edit_lyrics(self, track_idx: int | None = None, verse: int = 0):
        """进入行内歌词编辑：在预览曲谱中该音轨的音符正下方逐音输入。
        track_idx 指定要编辑的音轨（每条音轨列表行上的“词”按钮传入）；默认取第一条勾选的有音符音轨。
        verse：歌词段号（0=第 1 段主歌词，1=第 2 段，……），同一音轨多段词纵向排在该轨下方。"""
        try:
            verse = max(0, int(verse))
        except Exception:
            verse = 0
        if track_idx is None:
            cands = [i for i, tr in enumerate(self.score.tracks) if tr.notes and tr.selected]
            ti = cands[0] if cands else next((i for i, tr in enumerate(self.score.tracks) if tr.notes), -1)
        else:
            try:
                ti = int(track_idx)
            except Exception:
                ti = -1
        if not (0 <= ti < len(self.score.tracks)):
            self.status.showMessage("当前乐谱没有可添加歌词的音符", 3000)
            return
        tr = self.score.tracks[ti]
        if not tr.notes:
            self.status.showMessage("该音轨没有音符，无法添加歌词", 3000)
            return
        if not tr.selected:
            # 未勾选的音轨不在预览中：自动勾选并重排后再进入该轨歌词编辑
            tr.selected = True
            self._rebuild_track_list()
            self._apply_opts_and_relayout(rebuild_text=False)
        groups: dict = {}
        for nt in tr.notes:
            if getattr(nt, "grace", False) or nt.dur <= 0:
                continue
            groups.setdefault(nt.start, []).append(nt)
        onsets = sorted(groups)
        if not onsets:
            self.status.showMessage("当前音轨没有可添加歌词的音符", 3000)
            return
        lay = getattr(self, "_last_layout", None)
        onset_to_box: dict = {}
        if lay is not None:
            for box in lay.symbols:
                if box.kind != "note" or box.sym is None:
                    continue
                st = box.sym.start
                if st not in groups or st in onset_to_box:
                    continue
                belongs = False
                for srcs in (getattr(box.sym, "tone_src", None) or []):
                    for gidx, nidx in (srcs or []):
                        if gidx == ti and 0 <= nidx < len(tr.notes):
                            nt = tr.notes[nidx]
                            if nt.start == st and not getattr(nt, "grace", False):
                                belongs = True
                                break
                    if belongs:
                        break
                if belongs:
                    onset_to_box[st] = box
        entries = []
        for onset in onsets:
            box = onset_to_box.get(onset)
            if box is None:
                continue
            # 单轨合并模式下多轨歌词各占一行：定位到当前音轨对应的歌词行；该轨尚无歌词时按音轨顺序插到对应行
            ly_map = {int(k): float(v) for k, v in (getattr(box, "lyric_y_map", None) or {}).items()}
            row_step = float(getattr(box, "lyric_row_step", 0.0) or 0.0)
            if ti in ly_map:
                ly_y = ly_map[ti]
            elif row_step > 0.0 and self.mode == "single":
                # 单轨合并时同一谱表上多轨歌词依次向下排：该轨尚无歌词时，
                # 按排在它前面的各轨（已显示歌词的）所占歌词行数向下顺延，避免压住前轨歌词。
                row = 0
                for j in range(ti):
                    tr2 = self.score.tracks[j]
                    if not tr2.selected or not tr2.notes:
                        continue
                    nv = tr2.lyric_verse_count() if hasattr(tr2, "lyric_verse_count") else max(
                        (len(nt.all_lyrics()) if hasattr(nt, "all_lyrics") else 1
                         for nt in tr2.notes if not getattr(nt, "grace", False) and nt.dur > 0), default=1)
                    if nv > 0 and any((nt.all_lyrics()[0] if hasattr(nt, "all_lyrics") else getattr(nt, "lyric", "")) or
                                      len(nt.all_lyrics()) > 1 for nt in tr2.notes
                                      if not getattr(nt, "grace", False) and nt.dur > 0):
                        row += max(1, nv)
                ly_y = float(getattr(box, "lyric_y", box.y + box.h)) + row * row_step
            else:
                ly_y = float(getattr(box, "lyric_y", box.y + box.h))
            # 同一音轨多段歌词：第 verse 段排在该轨第 1 段下方 verse 个歌词行距处
            ly_y = ly_y + verse * row_step
            nt_first = groups[onset][0]
            entries.append({
                "sym": box.sym, "box": box, "onset": onset, "ly_y": ly_y,
                "text": nt_first.lyric_for_verse(verse) if hasattr(nt_first, "lyric_for_verse") else (getattr(nt_first, "lyric", "") or ""),
            })
        if not entries:
            self.status.showMessage("当前音轨的音符未显示在预览中，请先在左侧勾选该音轨并确认输出方式", 4000)
            return
        self._lyric_edit_verse = verse
        self.canvas.start_lyric_edit(ti, entries, verse=verse)
        verse_txt = f"第 {verse + 1} 段"
        self.status.showMessage(
            f"正在编辑音轨「{tr.name}」{verse_txt}歌词：打字自动跳下一音；Tab 留空占位；Shift+Tab 回上一音；"
            "双击某个歌词格进入「一音多字」模式（该格不再自动换格）；Enter 完成，Esc 取消", 10000)

    def _on_lyrics_committed(self, payload):
        """行内歌词编辑完成：把逐音歌词写回对应音轨的音符并刷新曲谱。"""
        try:
            ti = int(payload.get("track", -1))
            verse = max(0, int(payload.get("verse", 0) or 0))
            items = list(payload.get("items") or [])
        except Exception:
            return
        if not (0 <= ti < len(self.score.tracks)):
            return
        tr = self.score.tracks[ti]
        try:
            tr.lyric_channels = max(int(getattr(tr, "lyric_channels", 1) or 1), verse + 1)
        except Exception:
            tr.lyric_channels = verse + 1
        groups: dict = {}
        for nt in tr.notes:
            if getattr(nt, "grace", False) or nt.dur <= 0:
                continue
            groups.setdefault(nt.start, []).append(nt)
        n_words = 0
        for onset, txt in items:
            word = (txt or "").strip()
            if word in ("_", "＿"):
                word = ""
            grp = groups.get(onset)
            if grp:
                for nt in grp:
                    if hasattr(nt, "set_lyric_for_verse"):
                        nt.set_lyric_for_verse(verse, word)
                    elif verse == 0:
                        nt.lyric = word
                if word:
                    n_words += 1
        self._apply_opts_and_relayout(rebuild_text=True)
        self.status.showMessage(f"第 {verse + 1} 段歌词已更新：{n_words} 个词条/字（音轨「{tr.name}」）", 4000)

    def _on_lyrics_cancelled(self):
        self.status.showMessage("已取消歌词输入", 2500)

    def _on_measure_resized(self, measure_no: int, new_w: float):
        """预览中拖动小节线结束：记录该小节的手动拉伸宽度并重排。"""
        try:
            measure_no = int(measure_no)
            new_w = float(new_w)
        except Exception:
            return
        if measure_no <= 0 or new_w <= 0:
            return
        if not self.opts.manual_stretch_on:
            self.opts.manual_stretch_on = True
            row = self._rule_rows.get("manual_stretch") if hasattr(self, "_rule_rows") else None
            if row is not None:
                self._loading_opts = True
                try:
                    row.cb.setChecked(True)
                finally:
                    self._loading_opts = False
        wmap = dict(self.opts.manual_measure_w or {})
        wmap[measure_no] = new_w
        self.opts.manual_measure_w = wmap
        if hasattr(self, "btn_clear_stretch"):
            self.btn_clear_stretch.setEnabled(True)
        self._apply_opts_and_relayout(rebuild_text=False)
        self.status.showMessage(
            f"小节 {measure_no} 已手动拉伸为 {new_w:.0f}px（双击小节线清除该小节；右侧“手动小节拉伸”可全部清除）", 4000)

    def _on_measure_reset(self, measure_no: int):
        """双击小节线：清除该小节的手动拉伸宽度。"""
        try:
            measure_no = int(measure_no)
        except Exception:
            return
        wmap = dict(self.opts.manual_measure_w or {})
        if measure_no in wmap:
            wmap.pop(measure_no, None)
            self.opts.manual_measure_w = wmap
            if hasattr(self, "btn_clear_stretch"):
                self.btn_clear_stretch.setEnabled(bool(self.opts.manual_stretch_on and wmap))
            self._apply_opts_and_relayout(rebuild_text=False)
            self.status.showMessage(f"已清除小节 {measure_no} 的手动拉伸", 3000)
        else:
            self.status.showMessage(f"小节 {measure_no} 没有手动拉伸", 2000)

    def _clear_all_manual_stretch(self):
        if not (self.opts.manual_measure_w or {}):
            self.status.showMessage("当前没有手动拉伸的小节", 2000)
            return
        self.opts.manual_measure_w = {}
        if hasattr(self, "btn_clear_stretch"):
            self.btn_clear_stretch.setEnabled(False)
        self._apply_opts_and_relayout(rebuild_text=False)
        self.status.showMessage("已清除全部手动拉伸的小节宽度", 3000)

    def _apply_zoom(self):
        if not hasattr(self, "canvas"):
            return
        text = self.zoom_combo.currentText()
        if text == "适应宽度":
            avail = max(200, self.scroll.viewport().width() - 2 * PreviewCanvas.MARGIN - 6)
            z = avail / float(self.canvas._page_w())
            self.canvas.set_zoom(max(0.35, min(2.2, z)))
        else:
            try:
                pct = float(text.rstrip("%")) / 100.0
            except Exception:
                pct = 1.0
            self.canvas.set_zoom(pct)
        self._on_scroll(self.scroll.verticalScrollBar().value())

    def _on_scroll(self, value: int):
        try:
            self.canvas.notify_scroll(float(value) + 30.0)
        except Exception:
            pass

    # ================================================================== 简谱文本
    def _regenerate_text(self):
        try:
            text = score_to_text(self.score, self.mode)
        except Exception as e:
            self._set_text_status(f"无法生成简谱文本：{e}", error=True)
            return
        self._updating_text = True
        try:
            self.text_edit.setPlainText(text)
            self._clear_text_error()
        finally:
            self._updating_text = False

    def _on_regen_text(self):
        self._regenerate_text()
        n = len(self.score.tracks)
        self._set_text_status(f"已根据当前乐谱重新生成简谱文本（{n} 个音轨）。")

    def _on_text_changed(self):
        if self._updating_text:
            return
        self._text_timer.start()

    def _on_tab_changed(self, idx: int):
        if idx == 0 and self._text_timer.isActive():
            self._text_timer.stop()
            self._apply_text_silent()
        if idx == 1:
            self._text_timer.stop()

    def _clear_text_error(self):
        self.text_edit.setExtraSelections([])

    def _set_text_error(self, err: Exception | None):
        if err is None:
            self._clear_text_error()
            return
        line = int(getattr(err, "line", 0) or 0)
        if line > 0:
            block = self.text_edit.document().findBlockByNumber(line - 1)
            if block.isValid():
                sel = QTextEdit.ExtraSelection()
                fmt = QTextCharFormat()
                fmt.setBackground(QColor("#FDE2E0"))
                fmt.setProperty(QTextFormat.FullWidthSelection, True)
                sel.format = fmt
                sel.cursor = QTextCursor(block)
                self.text_edit.setExtraSelections([sel])
                self.text_edit.setTextCursor(QTextCursor(block))

    def _set_text_status(self, msg: str, error: bool = False):
        self.lbl_text_status.setText(msg)
        self.lbl_text_status.setStyleSheet("color:#DC2626;font-size:12px;" if error else "color:#0E9F6E;font-size:12px;")

    # ------------------------------------------------------------------ 辅助记号一览：插入 / 套用
    @staticmethod
    def _palette_is_note_token(tok: str) -> bool:
        t = (tok or "").strip()
        if not t or len(t) > 160:
            return False
        if ":" in t or "：" in t or t.startswith("@") or t in ("|", "||:", ":||", "(", ")", "-", "—", "–"):
            return False
        if " " in t:
            if not (t.startswith("[") and t.endswith("]")):
                return False
        if not re.search(r"[1-7]", t):
            return False
        return bool(re.fullmatch(r"[\^#b0-7\[\]\s,.'_~*.!>\-↑↓↗↘wWxXtTuU/\\lL]+", t))

    @staticmethod
    def _palette_split_note(tok: str):
        """把音符记号拆为 (前倚音前缀^l?, 主体, 后续记号)。"""
        t = (tok or "").strip()
        m = re.match(r"^(\^[lL]?)?(\[[^\]]+\]|[#b]?[0-7][',]*)(.*)$", t)
        if not m:
            return "", t, ""
        return m.group(1) or "", m.group(2), m.group(3) or ""

    def _palette_status(self, label: str):
        self._set_text_status(f"已插入/套用：{label}（可直接修改数字；Ctrl+Z 撤销）")

    def _palette_apply(self, action: str):
        """辅助记号面板点击入口：按文本光标所在/选中的音符智能套用，或在光标处插入模板。"""
        te = self.text_edit
        text = te.toPlainText()
        cur = te.textCursor()
        has_sel = cur.hasSelection()
        if has_sel:
            t_start, t_end = cur.selectionStart(), cur.selectionEnd()
            tok_raw = text[t_start:t_end]
        else:
            pos = cur.position()
            blk = cur.block()
            blk_start = blk.position()
            btxt = blk.text()
            col = max(0, min(len(btxt), pos - blk_start))
            l = col
            r = col
            while l > 0 and not btxt[l - 1].isspace():
                l -= 1
            while r < len(btxt) and not btxt[r].isspace():
                r += 1
            if l == r:
                tok_raw = ""
                t_start = t_end = pos
            else:
                tok_raw = btxt[l:r]
                t_start = blk_start + l
                t_end = blk_start + r
        tok = tok_raw.strip()
        note_ok = self._palette_is_note_token(tok)

        def replace_range(a: int, b: int, new_text: str, sel_rel=None, sel_len: int = 0):
            c = te.textCursor()
            c.setPosition(a)
            c.setPosition(b, QTextCursor.KeepAnchor)
            c.insertText(new_text)
            if sel_rel is not None:
                sa = a + sel_rel
                c.setPosition(sa)
                c.setPosition(sa + sel_len, QTextCursor.KeepAnchor)
            te.setTextCursor(c)
            te.setFocus()

        def insert_smart(ins: str, sel_rel_in_tpl=None, sel_len: int = 0):
            base_pos = cur.position()
            if has_sel or note_ok:
                base_pos = t_end
            doc = te.toPlainText()
            before = doc[:base_pos]
            after = doc[base_pos:]
            lead = "" if (not before or before[-1].isspace()) else " "
            trail = "" if (not after or after[0].isspace()) else " "
            full = lead + ins + trail
            c = te.textCursor()
            c.setPosition(base_pos)
            c.insertText(full)
            if sel_rel_in_tpl is not None:
                sa = base_pos + len(lead) + sel_rel_in_tpl
                c.setPosition(sa)
                c.setPosition(sa + sel_len, QTextCursor.KeepAnchor)
            te.setTextCursor(c)
            te.setFocus()

        label = action
        for _gname, items in PALETTE_GROUPS:
            for a_, _sym, lab_, _tip in items:
                if a_ == action:
                    label = lab_
                    break

        # ---- 前倚音 / 长前倚音
        if action in ("grace_pre", "grace_pre_long"):
            long = action.endswith("_long")
            gpre = "^l" if long else "^"
            if note_ok:
                pre, base, marks = self._palette_split_note(tok)
                main_tok = (base + marks) if pre else tok
                new = f"{gpre}{base} {main_tok}"
                replace_range(t_start, t_end, new, len(gpre), len(base))
            else:
                insert_smart(f"{gpre}5 1", len(gpre), 1)
            self._palette_status(label)
            return

        # ---- 后倚音 / 长后倚音
        if action in ("grace_post", "grace_post_long"):
            long = action.endswith("_long")
            gpre = "^l" if long else "^"
            if note_ok:
                pre, base, marks = self._palette_split_note(tok)
                new = tok + gpre + base
                replace_range(t_start, t_end, new, len(tok) + len(gpre), len(base))
            else:
                insert_smart(f"1{gpre}2", 1 + len(gpre), 1)
            self._palette_status(label)
            return

        # ---- 装饰音（滑音 / 波音 / 颤音 / 回音）：替换已有装饰音后缀
        if action in ORN_ACTION_CODES:
            code = ORN_ACTION_CODES[action]
            if note_ok:
                pre, base, marks = self._palette_split_note(tok)
                marks2 = re.sub(r"tr|[↑↓↗↘wWxXtTuU/\\]", "", marks)
                new = (pre or "") + base + marks2 + code
                replace_range(t_start, t_end, new)
            else:
                insert_smart("1" + code, 0, 1)
            self._palette_status(label)
            return

        # ---- 升降号：专业浮标（不占间距）
        if action.startswith("acc:"):
            acc = action.split(":", 1)[1]
            if note_ok:
                pre, base, marks = self._palette_split_note(tok)
                if base.startswith("[") and base.endswith("]"):
                    inner = base[1:-1].strip()
                    parts = [x for x in re.split(r"\s+", inner) if x]
                    if parts:
                        parts[0] = acc + re.sub(r"^[#b]+", "", parts[0])
                    nb = "[" + " ".join(parts) + "]"
                else:
                    nb = acc + re.sub(r"^[#b]+", "", base)
                new = (pre or "") + nb + marks
                replace_range(t_start, t_end, new)
            else:
                insert_smart(acc + "1", len(acc), 1)
            self._palette_status(label)
            return

        # ---- 奏法 / 附点 / 减时线 / 连音线
        if action.startswith("mark:"):
            kind = action.split(":", 1)[1]
            mark_ch = {"accent": ">", "fermata": "*", "breath": "!", "dot": ".",
                       "underline": "_", "tie": "~"}.get(kind, "")
            if not mark_ch:
                return
            if note_ok:
                pre, base, marks = self._palette_split_note(tok)
                if mark_ch == "_":
                    m2 = marks + "_"
                elif mark_ch not in marks:
                    m2 = marks + mark_ch
                else:
                    m2 = marks
                new = (pre or "") + base + m2
                replace_range(t_start, t_end, new)
            else:
                insert_smart("1" + mark_ch, 0, 1)
            self._palette_status(label)
            return

        # ---- 和弦 / 连音组：选中音符后包裹
        if action in ("wrap:chord", "wrap:tuplet"):
            is_chord = (action == "wrap:chord")
            sel_tokens = tok.split() if tok else []
            if has_sel and len(sel_tokens) >= 2:
                if is_chord and all(re.fullmatch(r"[#b]?[0-7][',]*", x) for x in sel_tokens):
                    replace_range(t_start, t_end, "[ " + " ".join(sel_tokens) + " ]")
                    self._palette_status(label)
                    return
                if not is_chord:
                    replace_range(t_start, t_end, "( " + " ".join(sel_tokens) + " )")
                    self._palette_status(label)
                    return
            if is_chord and note_ok:
                pre, base, marks = self._palette_split_note(tok)
                if base.startswith("[") and base.endswith("]"):
                    self._palette_status(label)
                    return
                new = (pre or "") + "[ " + base + " ]" + marks
                replace_range(t_start, t_end, new)
                self._palette_status(label)
                return
            tpl = "[1 3 5]" if is_chord else "( 5_ 6_ 7_ )"
            inner = "1 3 5" if is_chord else "5_ 6_ 7_"
            insert_smart(tpl, tpl.index(inner), len(inner))
            self._palette_status(label)
            return

        # ---- 结构 / 小节 / 表情术语：在光标处（或当前音符后）按整词插入
        if action.startswith("insert:"):
            ins = action.split(":", 1)[1]
            insert_smart(ins)
            self._palette_status(label)
            return

    def _apply_text_silent(self, from_button: bool = False) -> bool:
        self._text_timer.stop()
        text = self.text_edit.toPlainText()
        if not text.strip():
            self._set_text_status("简谱文本为空。", error=True)
            return False
        try:
            new_score = parse_jianpu_text(text)
        except JianpuParseError as e:
            self._set_text_error(e)
            self._set_text_status(str(e), error=True)
            return False
        except Exception as e:
            self._set_text_status(f"解析失败：{e}", error=True)
            return False
        # 保留同名音轨的勾选状态（组别与括号样式以文本解析结果为准，不再按名字回写旧逐轨括号）
        old_sel = {t.name: t.selected for t in self.score.tracks}
        for t in new_score.tracks:
            if t.name in old_sel:
                t.selected = old_sel[t.name]
        if self.player.playing or self._was_playing:
            self._stop_playback()
        self._clear_selection(clear_beat=False)
        self.score = new_score
        if self._input_mode:
            self._entry_track_idx = min(self._entry_track_idx, max(0, len(self.score.tracks) - 1))
            self._reset_entry_session()
        n_fuzzy = self._apply_fuzzy_auto(self.score)
        self._set_text_error(None)
        self._sync_info_fields()
        self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=False)
        n_tracks = len(self.score.tracks)
        n_notes = sum(len(t.notes) for t in self.score.tracks)
        extra = f"已应用模糊处理（{self._fuzzy_label()}，修正 {n_fuzzy} 处）。" if n_fuzzy else ""
        self._set_text_status(f"已应用到乐谱：{n_tracks} 个音轨，{n_notes} 个音符。{extra}")
        self.status.showMessage("简谱文本已应用" + ("（已自动对齐节奏）" if n_fuzzy else ""), 2500)
        return True

    # ================================================================== 加载文件 / 示例
    def _set_score(self, score: Score, message: str = "", switch_preview: bool = True):
        if self.player.playing or self._was_playing:
            self._stop_playback()
        if getattr(self, "_input_mode", False):
            self._set_input_mode(False)
        self._entry_track_idx = 0
        self._reset_entry_session()
        self._clear_selection(clear_beat=True)
        self.score = score
        for t in self.score.tracks:
            t.selected = True
        n_fuzzy = self._apply_fuzzy_auto(self.score)
        if n_fuzzy:
            self._update_window_title()
            if message:
                message = message + f"；已自动对齐节奏（{self._fuzzy_label()}，修正 {n_fuzzy} 处）"
        self._resume_beat = 0.0
        self._play_pos_sec = 0.0
        self._sync_info_fields()
        self._rebuild_track_list()
        self._apply_opts_and_relayout(rebuild_text=True)
        self.scroll.verticalScrollBar().setValue(0)
        self._last_scroll_target = None
        if switch_preview:
            self.tabs.setCurrentIndex(0)
        self._update_transport_idle()
        if message:
            self.status.showMessage(message, 6000)

    def _load_demo(self, idx: int = 0, silent: bool = False):
        label, dsl, preset = DEMOS[idx % len(DEMOS)]
        try:
            score = parse_jianpu_text(dsl)
        except Exception as e:
            self.status.showMessage(f"示例加载失败：{e}", 5000)
            return
        # 示例自带分组括号（如四声部密集示例）：自动切到合唱总谱模式以展示按组系统括号
        if "分组:" in dsl and self.mode not in ("choir", "score", "staff"):
            self.mode = "choir"
            all_radios = (self.radio_multi, self.radio_single, self.radio_choir, self.radio_score, self.radio_staff)
            for r in all_radios:
                r.blockSignals(True)
            try:
                self.radio_choir.setChecked(True)
            finally:
                for r in all_radios:
                    r.blockSignals(False)
            self.settings.setValue("output/mode", self.mode)
        self.score = score
        for t in self.score.tracks:
            t.selected = True
        if silent:
            self._sync_info_fields()
            self._rebuild_track_list()
            self._apply_opts_and_relayout(rebuild_text=True)
            self._update_transport_idle()
        else:
            self._set_score(score, f"已载入示例：{label}")

    def open_midi_dialog(self, path: str | None = None):
        if not path:
            start = str(self.settings.value("last_dir/midi", "") or os.path.expanduser("~"))
            path, _ = QFileDialog.getOpenFileName(self, "打开 MIDI 文件", start, MIDI_FILTER)
            if not path:
                return
            self.settings.setValue("last_dir/midi", os.path.dirname(path))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            score = load_midi(path)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            traceback.print_exc()
            QMessageBox.warning(self, "打开 MIDI 失败", f"无法读取该 MIDI 文件：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self._current_path = path
        name = os.path.basename(path)
        self._set_score(score, f"已打开 MIDI：{name}（{len(score.tracks)} 个音轨）")

    def open_text_dialog(self, path: str | None = None):
        if not path:
            start = str(self.settings.value("last_dir/text", "") or os.path.expanduser("~"))
            path, _ = QFileDialog.getOpenFileName(self, "打开简谱文本", start, TEXT_FILTER)
            if not path:
                return
            self.settings.setValue("last_dir/text", os.path.dirname(path))
        try:
            raw = open(path, "rb").read()
            text = None
            for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
                try:
                    text = raw.decode(enc)
                    break
                except Exception:
                    continue
            if text is None:
                text = raw.decode("utf-8", errors="replace")
            score = parse_jianpu_text(text)
        except JianpuParseError as e:
            QMessageBox.warning(self, "打开简谱文本失败", str(e))
            return
        except Exception as e:
            QMessageBox.warning(self, "打开简谱文本失败", f"无法读取文件：\n{e}")
            return
        self._current_path = path
        self._set_score(score, f"已打开简谱文本：{os.path.basename(path)}")

    def recognize_dialog(self, image_path: str | None = None):
        if not image_path:
            start = str(self.settings.value("last_dir/image", "") or os.path.expanduser("~"))
            image_path, _ = QFileDialog.getOpenFileName(self, "选择简谱图片", start, IMG_FILTER)
            if not image_path:
                return
            self.settings.setValue("last_dir/image", os.path.dirname(image_path))
        dlg = RecognizeDialog(self, image_path, self.settings)
        self._rec_dialog = dlg
        if dlg.exec() == QDialog.Accepted and dlg.final_score is not None:
            res = dlg.result
            engine = "外接视觉模型" if (res is not None and getattr(res, "engine", "") == "api") else "本地模型"
            self._set_score(dlg.final_score, "")
            n_notes = sum(len(t.notes) for t in self.score.tracks)
            self.status.showMessage(
                f"已应用{engine}识别结果：{len(self.score.tracks)} 个音轨，{n_notes} 个音符。请在“简谱文本”中核对减时线、八度点与附点。", 8000)

    # ================================================================== 设置 / 帮助
    def open_settings(self):
        try:
            devs = self.player.midi.list_devices()
        except Exception:
            devs = []
        dlg = SettingsDialog(self, self.settings, tracks=self.score.tracks, devices=devs)
        if dlg.exec() == QDialog.Accepted:
            vals = dlg.save()
            self._play_highlight = bool(vals.get("play/highlight", True))
            self._play_autoscroll = bool(vals.get("play/autoscroll", True))
            try:
                self._export_scale = float(vals.get(EXPORT_SCALE_KEY, 3.0))
            except Exception:
                self._export_scale = 3.0
            self.entry_keys = load_entry_keys(self.settings)
            # v2.7.4：自定义音色库、每轨端口/通道已写回 Track / QSettings
            self.custom_instruments = load_custom_instruments(self.settings)
            self.player.custom_instruments = self.custom_instruments
            try:
                configure_local_ocr(str(vals.get(OCR_DET_KEY, "") or ""),
                                    str(vals.get(OCR_REC_KEY, "") or ""),
                                    str(vals.get(OCR_CLS_KEY, "") or ""))
            except ValueError as e:
                # 路径在保存前被改动/删除：回退内置模型，不阻断其它设置保存
                configure_local_ocr("", "", "")
                QMessageBox.warning(self, "本地 OCR 模型加载失败",
                                    f"{e}\n已临时回退到内置模型，请到“设置 → 本地 OCR”重新选择模型文件。")
            self._rebuild_track_list()
            self._apply_opts_and_relayout(rebuild_text=True)
            if self._input_mode:
                self._update_entry_bar_state()
            self.status.showMessage("设置已保存", 3000)

    def open_help(self):
        HelpDialog(self).exec()

    def open_about(self):
        QMessageBox.about(
            self, f"关于 {APP_NAME}",
            f"<h3 style='color:#4F46E5;'>{APP_NAME} <span style='font-size:12px;color:#7A8194;'>v{__version__}</span></h3>"
            f"<p>{APP_EN_NAME} · MIDI 与简谱双向转换工具</p>"
            "<ul>"
            "<li>MIDI → 精致简谱：多轨/单轨输出、音轨自选、调号/拍号/速度/标题/作者可改</li>"
            "<li>简谱文本 ↔ MIDI 双向转换，实时预览</li>"
            "<li>图片识谱：内置 RapidOCR / PP-OCRv3 离线模型（Apache-2.0）+ 外接 OpenAI 兼容视觉 API</li>"
            "<li>5 套外观预设与丰富排版设置、PNG / PDF / SVG 导出</li>"
            "<li>调用系统内置音源（Microsoft GS Wavetable Synth）预览播放，逐音符高亮</li>"
            "<li>点选音符修改与设定播放起点 · MIDI 键盘按键替换音高 / 实时录制 · 节奏模糊自动对齐</li>"
            "</ul>"
            "<p style='color:#7A8194;font-size:12px;'>简谱排版引擎 · 本地 OCR：RapidOCR（rapidocr-onnxruntime 1.2.3）与 PaddleOCR PP-OCRv3 模型，Apache-2.0<br>"
            "模型权重版权归百度及/或 PaddleOCR 权利方所有；第三方许可见随附 THIRD_PARTY_NOTICES.md 与 licenses/</p>"
            "<p style='color:#4F46E5;font-size:13px;font-weight:600;'>作者：hmchen</p>")

    # ================================================================== 导出
    def _default_export_path(self, ext: str) -> str:
        d = str(self.settings.value("last_dir/export", "") or os.path.expanduser("~"))
        name = _safe_name(self.score.title or "简谱")
        return os.path.join(d, f"{name}.{ext}")

    def _remember_export(self, path: str):
        self.settings.setValue("last_dir/export", os.path.dirname(path))

    def _ensure_layout(self):
        if not hasattr(self, "_last_layout") or self._last_layout is None:
            self._relayout_now()
        return self._last_layout

    def export_png_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出简谱图片", self._default_export_path("png"), "PNG 图片 (*.png)")
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        self._remember_export(path)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            layout = self._ensure_layout()
            files = export_png(layout, self.opts, path, scale=float(self._export_scale or 3.0))
        except Exception as e:
            QApplication.restoreOverrideCursor()
            traceback.print_exc()
            QMessageBox.warning(self, "导出失败", f"导出 PNG 失败：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        if len(files) == 1:
            self.status.showMessage(f"已导出图片：{files[0]}", 6000)
            QMessageBox.information(self, "导出成功", f"已导出简谱图片（{self._export_scale:g}× 清晰度）：\n{files[0]}")
        else:
            self.status.showMessage(f"已导出 {len(files)} 页图片：{os.path.dirname(files[0])}", 6000)
            QMessageBox.information(self, "导出成功", f"共 {len(files)} 页，已保存为：\n" + "\n".join(files[:10])
                                    + ("\n…" if len(files) > 10 else ""))

    def export_pdf_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出简谱 PDF", self._default_export_path("pdf"), "PDF 文档 (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        self._remember_export(path)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            layout = self._ensure_layout()
            export_pdf(layout, self.opts, path)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            traceback.print_exc()
            QMessageBox.warning(self, "导出失败", f"导出 PDF 失败：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.status.showMessage(f"已导出 PDF：{path}", 6000)
        QMessageBox.information(self, "导出成功", f"已导出 A4 矢量 PDF（{self._page_count} 页）：\n{path}")

    def export_svg_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出矢量图 SVG", self._default_export_path("svg"), "SVG 矢量图 (*.svg)")
        if not path:
            return
        if not path.lower().endswith(".svg"):
            path += ".svg"
        self._remember_export(path)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            layout = self._ensure_layout()
            files = export_svg(layout, self.opts, path)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            traceback.print_exc()
            QMessageBox.warning(self, "导出失败", f"导出 SVG 失败：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.status.showMessage(f"已导出 {len(files)} 个 SVG 文件：{os.path.dirname(files[0])}", 6000)
        QMessageBox.information(self, "导出成功", "已导出 SVG：\n" + "\n".join(files[:10]) + ("\n…" if len(files) > 10 else ""))

    def export_midi_dialog(self):
        sel = [t for t in self.score.tracks if t.selected and t.notes]
        if not sel:
            QMessageBox.information(self, "导出 MIDI", "没有可导出的音轨，请先在左侧勾选至少一条音轨。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 MIDI 文件", self._default_export_path("mid"), "MIDI 文件 (*.mid)")
        if not path:
            return
        if not path.lower().endswith((".mid", ".midi")):
            path += ".mid"
        self._remember_export(path)
        try:
            export_midi(self.score, path, mode=self.mode, selected_only=True,
                        custom_library=self.custom_instruments)
        except Exception as e:
            traceback.print_exc()
            QMessageBox.warning(self, "导出失败", f"导出 MIDI 失败：\n{e}")
            return
        mode_txt = {"multi": "多轨（每条音轨一个 MIDI 轨）",
                    "choir": "合唱总谱（按音轨分轨导出）",
                    "score": "总谱模式（按音轨分轨导出）",
                    "staff": "五线谱总谱（按音轨分轨导出）"}.get(self.mode, "单轨（合并所选音轨）")
        self.status.showMessage(f"已导出 MIDI：{path}（已展开反复/房子，含变速、力度与全部歌词通道）", 6000)
        QMessageBox.information(self, "导出成功",
                                f"已导出 MIDI（{mode_txt}，{len(sel)} 条音轨参与；反复/房子已按实际演奏展开，"
                                f"包含歌词 meta 事件与变速/转调）：\n{path}")

    def export_text_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出简谱文本", self._default_export_path("txt"), "文本文件 (*.txt)")
        if not path:
            return
        if not path.lower().endswith(".txt"):
            path += ".txt"
        self._remember_export(path)
        try:
            text = score_to_text(self.score, self.mode)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:
            QMessageBox.warning(self, "导出失败", f"导出简谱文本失败：\n{e}")
            return
        self.status.showMessage(f"已导出简谱文本：{path}", 6000)

    # ================================================================== 点选编辑 / MIDI 键盘 / 模糊处理
    @staticmethod
    def _fmt_jp(jp) -> str:
        marks = "'" * jp.octave if jp.octave > 0 else "," * (-jp.octave)
        return f"{jp.acc}{jp.digit}{marks}"

    def _fuzzy_label(self) -> str:
        for k, lab in FUZZY_CHOICES:
            if k == self._fuzzy_strength:
                return lab
        return "关闭"

    def _apply_fuzzy_auto(self, score: Score) -> int:
        if self._fuzzy_strength not in ("light", "normal", "strong"):
            return 0
        try:
            return int(fuzzy_correct(score, self._fuzzy_strength))
        except Exception:
            traceback.print_exc()
            return 0

    def _on_fuzzy_changed(self, idx: int):
        key = self.fuzzy_combo.itemData(idx)
        if key not in FUZZY_KEYS:
            return
        self._fuzzy_strength = str(key)
        self.settings.setValue("edit/fuzzy", self._fuzzy_strength)
        self.status.showMessage(
            f"模糊处理强度：{self._fuzzy_label()}（导入 MIDI / 文本 / 识谱时自动生效；也可点“立即应用到当前乐谱”）", 3500)

    def _on_fuzzy_apply(self):
        if self._fuzzy_strength == "off":
            QMessageBox.information(self, "模糊处理", "当前模糊处理为“关闭”。请先在下拉框中选择强度（轻度 / 标准 / 强力）。")
            return
        if self.player.playing or self._was_playing:
            self._stop_playback()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = fuzzy_correct(self.score, self._fuzzy_strength)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            traceback.print_exc()
            QMessageBox.warning(self, "模糊处理失败", f"自动对齐时出错：\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self._clear_selection(clear_beat=False)
        self._rebuild_track_list()
        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        self.status.showMessage(f"已应用模糊处理（{self._fuzzy_label()}）：修正 {n} 处音符 / 节奏", 5000)

    # ------------------------------------------------------------------ 点选音符
    def _clear_selection(self, clear_beat: bool = False):
        self._sel_box = None
        if hasattr(self, "canvas"):
            try:
                self.canvas.set_selected(None)
                if clear_beat:
                    self.canvas.clear_beat()
            except Exception:
                pass
        if hasattr(self, "edit_bar"):
            self.edit_bar.setVisible(False)

    def _reselect_after_relayout(self):
        if self._sel_box is None or not hasattr(self, "canvas"):
            return
        old = self._sel_box
        lay = getattr(self, "_last_layout", None)
        found = None
        if lay is not None:
            for b in lay.symbols:
                if b.group == old.group and b.beat_start == old.beat_start and b.kind == old.kind:
                    found = b
                    break
        if found is None:
            self._clear_selection(clear_beat=False)
            return
        self._sel_box = found
        try:
            self.canvas.set_selected(found)
        except Exception:
            pass
        self._populate_edit_bar(found)

    def _populate_edit_bar(self, sb):
        sym = getattr(sb, "sym", None)
        sources = []
        gi = getattr(sb, "group", -1)
        lay = getattr(self, "_last_layout", None)
        if lay is not None and 0 <= gi < len(lay.groups):
            sources = list(lay.groups[gi].sources)
        names = [self.score.tracks[i].name for i in sources
                 if 0 <= i < len(self.score.tracks) and self.score.tracks[i].name]
        who = " + ".join(names) if names else "乐谱"
        mlen = self.score.measure_len
        mnum = int(sb.beat_start // mlen) + 1 if mlen > 0 else 1
        local = sb.beat_start - (mnum - 1) * mlen if mlen > 0 else Fraction(0)
        self.lbl_sel.setText(f"{who} · 第 {mnum} 小节 · 第 {float(local) + 1:g} 拍")
        self.edit_bar.setVisible(True)
        if sb.kind == "note" and sym is not None and getattr(sym, "pitches", None):
            self.edit_pitch.setText(" ".join(self._fmt_jp(p) for p in sym.pitches))
            self.edit_pitch.setEnabled(True)
            self._set_dur_combo(sym.dur)
            self.edit_dur.setEnabled(True)
            self.edit_tone_combo.blockSignals(True)
            self.edit_tone_combo.clear()
            for i, p in enumerate(sym.pitches):
                self.edit_tone_combo.addItem(f"第{i + 1}音 {self._fmt_jp(p)}", i)
            idx = self._sel_tone_idx
            if idx < 0 or idx >= len(sym.pitches):
                idx = len(sym.pitches) - 1
            self.edit_tone_combo.setCurrentIndex(idx)
            self._sel_tone_idx = idx
            self.edit_tone_combo.blockSignals(False)
            self.edit_tone_combo.setEnabled(True)
            self.btn_edit_apply.setEnabled(True)
            self.btn_edit_apply.setToolTip("把上方音高与时值写回乐谱并重新排版")
            self.btn_edit_grace.setEnabled(True)
            self.btn_edit_grace.setToolTip("把所选音改为倚音（小音符记在下一主音左上方；适合过短的装饰音、快速经过音）")
        else:
            self.edit_pitch.setText("0" if sb.kind == "rest" else "-")
            self.edit_pitch.setEnabled(False)
            if sym is not None and getattr(sym, "dur", None) is not None:
                self._set_dur_combo(sym.dur)
            elif sb.kind == "dash":
                self._set_dur_combo(Fraction(1))
            self.edit_dur.setEnabled(False)
            self.edit_tone_combo.blockSignals(True)
            self.edit_tone_combo.clear()
            self.edit_tone_combo.blockSignals(False)
            self.edit_tone_combo.setEnabled(False)
            self.btn_edit_apply.setEnabled(False)
            self.btn_edit_apply.setToolTip("休止符 / 延长线只能设为播放起点，不能改音高")
            self.btn_edit_grace.setEnabled(False)

    def _set_dur_combo(self, dur: Fraction):
        try:
            d = Fraction(dur)
        except Exception:
            return
        best_i = 0
        best_diff = None
        for i in range(self.edit_dur.count()):
            try:
                v = Fraction(self.edit_dur.itemData(i))
            except Exception:
                continue
            diff = abs(v - d)
            if best_diff is None or diff < best_diff:
                best_i, best_diff = i, diff
        self.edit_dur.setCurrentIndex(best_i)

    def _read_dur_combo(self) -> Fraction:
        try:
            return Fraction(str(self.edit_dur.currentData()))
        except Exception:
            return Fraction(1)

    def _on_edit_tone_changed(self, idx: int):
        data = self.edit_tone_combo.itemData(idx)
        if data is not None:
            try:
                self._sel_tone_idx = int(data)
            except Exception:
                pass

    def _on_symbol_clicked(self, sb):
        if sb is None or getattr(sb, "kind", "") == "blank":
            return
        if self._midi_recording:
            self.status.showMessage("正在录制 MIDI 键盘：请先停止录制再点选编辑", 2500)
        self._sel_box = sb
        self._sel_tone_idx = 0
        try:
            self.canvas.set_selected(sb)
        except Exception:
            pass
        beat = float(sb.beat_start)
        self._set_play_position(beat, seek=True)
        self._populate_edit_bar(sb)
        mlen = self.score.measure_len
        mnum = int(sb.beat_start // mlen) + 1 if mlen > 0 else 1
        self.status.showMessage(f"播放起点：第 {mnum} 小节（第 {beat + 1:g} 拍）", 2500)

    # ------------------------------------------------------------------ 预览中右键插入辅助记号
    def _preview_target_for_symbol(self, sb):
        """把预览中选中的音符映射到简谱文本里的音符记号区间（含所属分节与分节记号表）。"""
        lay = getattr(self, "_last_layout", None)
        gi = getattr(sb, "group", -1)
        sym = getattr(sb, "sym", None)
        if lay is None or sym is None or not (0 <= gi < len(lay.groups)):
            return None
        if self._text_timer.isActive():
            self._text_timer.stop()
            self._apply_text_silent()
        text = self.text_edit.toPlainText()
        try:
            tmp = parse_jianpu_text(text)
            sections = scan_text_tokens(text)
        except Exception:
            return None
        # 当前乐谱音轨号 -> 文本中分节号（与 score_to_text 一致：勾选的音轨全部输出，包括暂时空白的音轨；全未勾选时输出全部）
        emitted = [i for i, t in enumerate(self.score.tracks) if getattr(t, "selected", False)]
        if not emitted:
            emitted = list(range(len(self.score.tracks)))
        pairs: list[tuple[int, int]] = []
        for per_tone in (getattr(sym, "tone_src", None) or []):
            for pair in (per_tone or []):
                if isinstance(pair, (tuple, list)) and len(pair) == 2:
                    try:
                        pairs.append((int(pair[0]), int(pair[1])))
                    except Exception:
                        pass
        if not pairs:
            for gidx in (lay.groups[gi].sources or []):
                for ni, nt in enumerate(self.score.tracks[gidx].notes if 0 <= gidx < len(self.score.tracks) else []):
                    if not getattr(nt, "grace", False) and nt.start == sym.start:
                        pairs.append((gidx, ni))
                        break
        seen = set()
        for orig_ti, ni in pairs:
            if (orig_ti, ni) in seen:
                continue
            seen.add((orig_ti, ni))
            if orig_ti not in emitted:
                continue
            text_ti = emitted.index(orig_ti)
            if not (0 <= text_ti < len(tmp.tracks) and 0 <= text_ti < len(sections)):
                continue
            tnotes = tmp.tracks[text_ti].notes
            orig_note = None
            if 0 <= orig_ti < len(self.score.tracks):
                src_notes = self.score.tracks[orig_ti].notes
                if 0 <= ni < len(src_notes):
                    orig_note = src_notes[ni]
            seq = -1
            # 首选同下标音符，但校验音高/起点一致（谱面若经 MIDI / 节奏对齐重建，下标可能已变）
            if 0 <= ni < len(tnotes):
                cand = tnotes[ni]
                if (orig_note is None or
                        (not getattr(cand, "grace", False) and not getattr(orig_note, "grace", False)
                         and int(cand.pitch) == int(orig_note.pitch)
                         and cand.start == orig_note.start)):
                    seq = getattr(cand, "_tok_seq", -1)
            # 按“同音高 + 覆盖起音位置”回查（兼容连音线合并 / 跨小节延音合并后的音符）
            if seq < 0 and orig_note is not None and not getattr(orig_note, "grace", False):
                for cand in tnotes:
                    if getattr(cand, "grace", False) or int(cand.pitch) != int(orig_note.pitch):
                        continue
                    if cand.start <= orig_note.start < cand.start + cand.dur:
                        seq = getattr(cand, "_tok_seq", -1)
                        break
            sec = sections[text_ti]
            if seq in sec["note_spans"]:
                a, b, tok = sec["note_spans"][seq]
                return {"track": text_ti, "orig_track": orig_ti, "seq": seq, "tok": tok,
                        "span": (a, b), "tokens": sec["tokens"], "sections": sections,
                        "text": text}
        return None

    def _preview_transform_note_token(self, action: str, tok: str) -> str | None:
        """预览右键：对单个音符记号套用辅助记号（与文本页“辅助记号一览”相同的 DSL 规则）。"""
        if not self._palette_is_note_token(tok):
            return None
        pre, base, marks = self._palette_split_note(tok)
        if action in ("grace_pre", "grace_pre_long"):
            long = action.endswith("_long")
            gpre = "^l" if long else "^"
            main_tok = (base + marks) if pre else tok
            return f"{gpre}{base} {main_tok}"
        if action in ("grace_post", "grace_post_long"):
            long = action.endswith("_long")
            gpre = "^l" if long else "^"
            return tok + gpre + base
        if action in ORN_ACTION_CODES:
            code = ORN_ACTION_CODES[action]
            marks2 = re.sub(r"tr|[↑↓↗↘wWxXtTuU/\\]", "", marks)
            return (pre or "") + base + marks2 + code
        if action.startswith("acc:"):
            what = action.split(":", 1)[1]
            acc = what if what in ("#", "b") else ""
            if base.startswith("[") and base.endswith("]"):
                inner = base[1:-1].strip()
                parts = [x for x in re.split(r"\s+", inner) if x]
                if parts:
                    parts[0] = acc + re.sub(r"^[#b]+", "", parts[0])
                nb = "[" + " ".join(parts) + "]"
            else:
                nb = acc + re.sub(r"^[#b]+", "", base)
            return (pre or "") + nb + marks
        if action.startswith("mark:"):
            kind = action.split(":", 1)[1]
            mark_ch = {"accent": ">", "fermata": "*", "breath": "!", "dot": ".",
                       "underline": "_", "tie": "~"}.get(kind, "")
            if not mark_ch:
                return None
            if mark_ch == "_":
                m2 = marks + "_"
            elif mark_ch not in marks:
                m2 = marks + mark_ch
            else:
                m2 = marks
            return (pre or "") + base + m2
        if action == "clear_marks":
            m2 = re.sub(r"tr|[↑↓↗↘wWxXtTuU/\\]", "", marks)
            m2 = m2.replace(">", "").replace("*", "").replace("!", "")
            return (pre or "") + base + m2
        return None

    def _preview_apply_action(self, action: str, sb, label: str = ""):
        """在预览中右键套用记号：改写简谱文本对应记号/小节后立即重新应用并排版。"""
        tgt = self._preview_target_for_symbol(sb)
        if tgt is None:
            self.status.showMessage("无法定位该音符在简谱文本中的位置，请切到“简谱文本”页手动插入", 4000)
            return
        text = tgt["text"]
        if action.startswith(("mdyn:", "mhair:", "mvolta:", "mclear:")):
            seg = measure_segment(tgt["tokens"], tgt["span"][0])
            if seg is None:
                self.status.showMessage("无法定位所在小节", 3000)
                return
            kind, val = action.split(":", 1)
            if kind == "mdyn":
                remove_kinds = {"dyn"}
                new_mark = "@" + val
            elif kind == "mhair":
                remove_kinds = {"hair"}
                new_mark = "@cresc" if val == "cresc" else "@dim"
            elif kind == "mvolta":
                remove_kinds = {"volta"}
                new_mark = "@" + val
            else:
                remove_kinds = {"dyn", "hair", "volta"} if val == "all" else {"dyn", "hair"}
                new_mark = None
            kept = [tk["tok"] for tk in seg["tokens"] if tk.get("mark_kind") not in remove_kinds]
            toks = ([new_mark] if new_mark else []) + kept
            new_str = " ".join(toks)
            a, b = seg["start"], seg["end"]
        else:
            new_str = self._preview_transform_note_token(action, tgt["tok"])
            if new_str is None:
                self.status.showMessage("该位置不是可套用记号的音符", 3000)
                return
            if new_str == tgt["tok"]:
                self.status.showMessage(f"该音已是所选记号（{label or action}）", 2500)
                return
            a, b = tgt["span"]

        c = self.text_edit.textCursor()
        c.setPosition(a)
        c.setPosition(b, QTextCursor.KeepAnchor)
        c.insertText(new_str)
        self._meta_timer.stop()
        ok = self._apply_text_silent()
        if not ok:
            # 解析失败时回滚，避免留下损坏文本
            self._updating_text = True
            try:
                self.text_edit.setPlainText(text)
            finally:
                self._updating_text = False
            self._apply_text_silent()
            self.status.showMessage("插入失败，已还原文本；请检查该音符写法", 4000)
            return
        self._palette_status(label or action)

    def _on_preview_symbol_context_menu(self, sb, global_pos):
        """在简谱预览中右键音符：弹出分组辅助记号菜单，可视化插入到对应音轨/小节。"""
        if sb is None or getattr(sb, "kind", "") != "note":
            return
        # 让当前右键音符处于选中状态（便于观察与继续编辑），但不改变播放起点
        self._sel_box = sb
        self._sel_tone_idx = 0
        try:
            self.canvas.set_selected(sb)
        except Exception:
            pass
        self._populate_edit_bar(sb)
        mlen = self.score.measure_len
        mnum = int(sb.beat_start // mlen) + 1 if mlen > 0 else 1

        menu = QMenu(self)
        hdr = menu.addAction(f"第 {mnum} 小节 · 预览中插入辅助记号")
        hdr.setEnabled(False)
        menu.addSeparator()
        note_menus = [
            ("装饰音", [
                ("上滑音  ↗", "orn_slide_up"), ("下滑音  ↘", "orn_slide_down"),
                ("波音  〰", "orn_mordent"), ("下波音  〰↓", "orn_mordent_lower"),
                ("复波音  〰〰", "orn_mordent_double"), ("短颤音  tr", "orn_trill"),
                ("长颤音  tr~~~", "orn_trill_long"), ("顺回音  ∿", "orn_turn"),
                ("逆回音  ∿↓", "orn_turn_inv"),
            ]),
            ("倚音", [
                ("前倚音（短，带斜线）", "grace_pre"), ("长前倚音（不带斜线）", "grace_pre_long"),
                ("后倚音（短，带斜线）", "grace_post"), ("长后倚音（不带斜线）", "grace_post_long"),
            ]),
            ("变音记号", [
                ("升号  ♯", "acc:#"), ("降号  ♭", "acc:b"), ("还原（去掉升降号）", "acc:nat"),
            ]),
            ("奏法记号", [
                ("重音  >", "mark:accent"), ("延长记号  ⌒•", "mark:fermata"),
                ("换气记号  ❜", "mark:breath"), ("附点  ·", "mark:dot"),
                ("加一条减时线  _", "mark:underline"), ("连音线  ~", "mark:tie"),
            ]),
        ]
        for title, items in note_menus:
            sub = menu.addMenu(title)
            for lab, act_id in items:
                act = sub.addAction(lab)
                act.setData(("note", act_id, lab))
            if title == "奏法记号":
                sub.addSeparator()
                act = sub.addAction("清除本音装饰与奏法（保留节奏）")
                act.setData(("note", "clear_marks", "清除装饰与奏法"))
        menu.addSeparator()
        dyn_sub = menu.addMenu("本小节力度（属于本音轨）")
        for lab, val in [("弱  p", "p"), ("很弱  pp", "pp"), ("极弱  ppp", "ppp"),
                         ("中弱  mp", "mp"), ("中强  mf", "mf"), ("强  f", "f"),
                         ("很强  ff", "ff"), ("极强  fff", "fff"),
                         ("突强  sfz", "sfz"), ("强后弱  fp", "fp")]:
            act = dyn_sub.addAction(lab)
            act.setData(("measure", f"mdyn:{val}", f"力度 {val}"))
        hair_sub = menu.addMenu("本小节渐强 / 渐弱")
        act = hair_sub.addAction("渐强  ＜")
        act.setData(("measure", "mhair:cresc", "渐强"))
        act = hair_sub.addAction("渐弱  ＞")
        act.setData(("measure", "mhair:dim", "渐弱"))
        struct_sub = menu.addMenu("小节结构")
        act = struct_sub.addAction("第一房子  1.")
        act.setData(("measure", "mvolta:1.", "第一房子"))
        act = struct_sub.addAction("第二房子  2.")
        act.setData(("measure", "mvolta:2.", "第二房子"))
        struct_sub.addSeparator()
        act = struct_sub.addAction("清除本小节力度 / 渐强渐弱")
        act.setData(("measure", "mclear:dynhair", "清除本小节力度与渐强渐弱"))
        # v2.7.4：前奏/片段无含义括号（纯视觉标记，不影响时值、播放与 MIDI 事件）
        ti_paren = -1
        for per_tone in (getattr(sb.sym, "tone_src", None) or []):
            for gidx, _nidx in (per_tone or []):
                if 0 <= int(gidx) < len(self.score.tracks):
                    ti_paren = int(gidx)
                    break
            if ti_paren >= 0:
                break
        if ti_paren >= 0:
            p_sub = menu.addMenu(f"前奏括号（无含义 · 音轨「{self.score.tracks[ti_paren].name}」）")
            if self._paren_pending is not None and self._paren_pending[0] == ti_paren:
                p_hdr = p_sub.addAction(f"已设起点：{float(self._paren_pending[1]):g} 拍（请到结束音选“到本音结束”）")
                p_hdr.setEnabled(False)
                p_sub.addSeparator()
            for lab, cmd in [("从本音开始（设为起点）", "start"),
                             ("到本音结束（设为终点）", "end"),
                             ("用括号包住本小节", "measure")]:
                act = p_sub.addAction(lab)
                act.setData(("paren", cmd, lab))
            p_sub.addSeparator()
            act = p_sub.addAction("清除本轨全部前奏括号")
            act.setData(("paren", "clear", "清除前奏括号"))
        # v2.7.5：右键音符也可插入歌词通道 / 编辑已有各段歌词（与右键音符下方歌词区一致）
        ti_lyr = self._track_for_preview_box(sb)
        if ti_lyr >= 0:
            l_sub = menu.addMenu(f"歌词通道（音轨「{self.score.tracks[ti_lyr].name}」）")
            self._fill_lyric_channel_menu(l_sub, ti_lyr)
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        data = chosen.data()
        if (isinstance(data, tuple) and len(data) >= 2 and data[0] == "paren"):
            self._apply_paren_action(str(data[1]), ti_paren, Fraction(sb.sym.start),
                                     Fraction(sb.sym.dur or 0))
            return
        if isinstance(data, tuple) and len(data) == 3:
            self._preview_apply_action(data[1], sb, data[2])

    def _add_paren_range(self, tr: Track, start: Fraction, end: Fraction):
        """向音轨追加/合并一个无含义括号范围 [start, end)（拍）。"""
        s, e = Fraction(start), Fraction(end)
        if e <= s:
            return False
        cur = []
        for rng in (getattr(tr, "paren_ranges", None) or []):
            try:
                rs, re = Fraction(rng[0]), Fraction(rng[1])
            except Exception:
                continue
            if re > rs:
                cur.append([rs, re])
        merged = []
        ns, ne = s, e
        for rs, re in sorted(cur, key=lambda x: x[0]):
            if re < ns or rs > ne:
                merged.append([rs, re])
            else:
                ns = min(ns, rs)
                ne = max(ne, re)
        merged.append([ns, ne])
        merged.sort(key=lambda x: x[0])
        tr.paren_ranges = [(a, b) for a, b in merged]
        return True

    def _apply_paren_action(self, cmd: str, ti: int, start: Fraction, dur: Fraction):
        if not (0 <= ti < len(self.score.tracks)):
            return
        tr = self.score.tracks[ti]
        st = Fraction(start)
        en = st + Fraction(dur or 0)
        if cmd == "start":
            self._paren_pending = (ti, st)
            self.status.showMessage(
                f"前奏括号起点已设：音轨「{tr.name}」{float(st):g} 拍；请右键要结束的音符，选“到本音结束（设为终点）”", 6000)
            return
        if cmd == "end":
            if self._paren_pending is None or self._paren_pending[0] != ti:
                self.status.showMessage("请先在同一条音轨的起始音符上右键，选择“从本音开始（设为起点）”", 4000)
                return
            s0 = Fraction(self._paren_pending[1])
            e0 = max(en, st + Fraction(dur or 0))
            if e0 <= s0:
                # 结束音在起点之前：自动按两音先后交换，让括号覆盖两者之间
                s0, e0 = e0, s0
            if e0 <= s0:
                self.status.showMessage("起点与终点重合，无法形成括号范围", 3000)
                return
            self._add_paren_range(tr, s0, e0)
            self._paren_pending = None
            self._apply_opts_and_relayout(rebuild_text=True)
            self.status.showMessage(
                f"已在音轨「{tr.name}」添加前奏括号：{float(s0):g} – {float(e0):g} 拍（纯视觉标记，不改变时值与播放）", 4500)
            return
        if cmd == "measure":
            mlen = self.score.measure_len
            if mlen <= 0:
                return
            mi = int(st // mlen)
            ms = Fraction(mi) * mlen
            me = ms + mlen
            self._add_paren_range(tr, ms, me)
            self._apply_opts_and_relayout(rebuild_text=True)
            self.status.showMessage(
                f"已在音轨「{tr.name}」第 {mi + 1} 小节添加前奏括号（纯视觉标记）", 3500)
            return
        if cmd == "clear":
            tr.paren_ranges = []
            if self._paren_pending is not None and self._paren_pending[0] == ti:
                self._paren_pending = None
            self._apply_opts_and_relayout(rebuild_text=True)
            self.status.showMessage(f"已清除音轨「{tr.name}」的全部前奏括号", 3000)

    def _build_transport_plan(self):
        """按当前勾选音轨构建演奏时间线（含反复展开、变速、延长记号等）。"""
        from .performance import build_performance
        tracks = [t for t in self.score.tracks if t.selected and not t.muted and t.notes]
        return build_performance(self.score, tracks)

    def _set_play_position(self, beat: float, seek: bool = True):
        try:
            total = max(float(self.score.total_beats), 1e-6)
        except Exception:
            total = 1.0
        b = max(0.0, min(float(beat), total))
        self._resume_beat = b
        self._total_beats = total
        try:
            plan = self._build_transport_plan()
            total_sec = float(plan.total_sec)
            target_sec = float(plan.first_time_for_beat(b)) if plan.measures else 0.0
        except Exception:
            total_sec = total * 60.0 / max(20.0, float(self.score.bpm or 96.0))
            target_sec = b * 60.0 / max(20.0, float(self.score.bpm or 96.0))
        self._total_sec = total_sec
        self._play_pos_sec = max(0.0, min(target_sec, total_sec))
        self._last_scroll_target = None
        self._setting_slider = True
        try:
            self.slider.setValue(int(min(1.0, self._play_pos_sec / max(total_sec, 1e-6)) * 1000))
        finally:
            self._setting_slider = False
        self.lbl_time.setText(f"{_fmt_time(self._play_pos_sec)} / {_fmt_time(total_sec)}")
        if seek and (self.player.playing or self._was_playing):
            self._was_playing = True
            try:
                if not self.player.play(self.score, from_sec=self._play_pos_sec):
                    self._finish_playback()
            except Exception:
                self._finish_playback()
            self._set_play_button(bool(self.player.playing))
            if self.player.playing and not self._tick_timer.isActive():
                self._tick_timer.start(40)
        try:
            self.canvas.set_beat(b, self._active_sources())
        except Exception:
            pass

    def _on_play_from_selected(self):
        if self._sel_box is None:
            return
        beat = float(self._sel_box.beat_start)
        self._resume_beat = beat
        self._set_play_position(beat, seek=False)
        if self.player.playing:
            self._set_play_position(beat, seek=True)
        else:
            self._toggle_play()

    def _parse_pitch_text(self, text: str) -> list[int]:
        s = (text or "").replace("，", " ").replace("、", " ").replace("；", " ").replace(";", " ")
        s = s.replace("[", " ").replace("]", " ").replace("　", " ")
        toks = [t for t in re.split(r"\s+", s.strip()) if t]
        if not toks:
            raise ValueError("请输入音高：1-7，# / b 为升降号，' / , 为八度，和弦用空格分隔（如 1 3 5）。")
        out: list[int] = []
        for tok in toks:
            m = re.match(r"^([#b]?)([1-7])([',]*)$", tok)
            if not m:
                raise ValueError(f"无法识别的音高“{tok}”。请用 1-7，# / b 升降号与 ' / , 八度；和弦用空格分隔，如：1 3 5")
            octs = m.group(3)
            octv = octs.count("'") - octs.count(",")
            pitch = jianpu_to_pitch(m.group(1), int(m.group(2)), octv, self.score.tonic)
            if pitch < 0 or pitch > 127:
                raise ValueError(f"音高“{tok}”超出 MIDI 范围（0-127）。")
            out.append(pitch)
        return sorted(set(out))

    def _on_make_grace_clicked(self):
        """把当前选中的音改为倚音（挂到后面第一个主音左上方，原拍位并回前音 / 主音）。"""
        sb = self._sel_box
        if sb is None or getattr(sb, "kind", "") != "note":
            return
        sym = getattr(sb, "sym", None)
        if sym is None or not getattr(sym, "tone_src", None):
            return
        ti = self._sel_tone_idx
        if ti < 0 or ti >= len(sym.tone_src):
            ti = 0
        src = sym.tone_src[ti] if ti < len(sym.tone_src) else []
        by_track: dict[int, list[Note]] = {}
        for gidx, nidx in src:
            if 0 <= gidx < len(self.score.tracks) and 0 <= nidx < len(self.score.tracks[gidx].notes):
                n = self.score.tracks[gidx].notes[nidx]
                if getattr(n, "grace", False):
                    continue
                lst = by_track.setdefault(gidx, [])
                if not any(x is n for x in lst):
                    lst.append(n)
        if not by_track:
            return
        total = 0
        skipped = 0
        for gidx, notes in by_track.items():
            c = convert_notes_to_grace(self.score.tracks[gidx], notes)
            total += c
            skipped += len(notes) - c
        if total == 0:
            QMessageBox.information(self, "改为倚音", "所选音符后面找不到主音，无法改为倚音（乐谱最后一个音不能作为倚音）。")
            return
        self._clear_selection(clear_beat=False)
        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        extra = f"（{skipped} 个后面没有主音，未转换）" if skipped else ""
        self.status.showMessage(f"已改为倚音：{total} 个音（记在下一主音左上方，不占独立拍位）{extra}", 4500)

    def _on_batch_grace_clicked(self):
        """把所选音轨中所有过短（时值 ≤ 阈值）且后面有主音的音符批量改为倚音。"""
        try:
            th = Fraction(str(self.grace_combo.currentData() or "1/8"))
        except Exception:
            th = Fraction(1, 8)
        targets_tracks = [t for t in self.score.tracks if t.selected and t.notes]
        if not targets_tracks:
            targets_tracks = [t for t in self.score.tracks if t.notes]
        total = 0
        skipped = 0
        for tr in targets_tracks:
            targets = [n for n in tr.notes
                       if (not getattr(n, "grace", False)) and n.dur > 0 and n.dur <= th]
            if not targets:
                continue
            c = convert_notes_to_grace(tr, targets)
            total += c
            skipped += len(targets) - c
        if total == 0:
            QMessageBox.information(
                self, "过短音符改倚音",
                f"所选音轨中没有可转换的过短音符（时值 ≤ {float(th):g} 拍，且后面必须有主音）。")
            return
        self._clear_selection(clear_beat=False)
        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        extra = f"；{skipped} 个后面没有主音已跳过" if skipped else ""
        self.status.showMessage(
            f"已将 {total} 个过短音符（≤ {float(th):g} 拍）改为倚音，原拍位已并回前音 / 主音{extra}", 5500)

    def _on_edit_apply_clicked(self):
        if self._sel_box is None or self._sel_box.kind != "note":
            return
        try:
            pitches = self._parse_pitch_text(self.edit_pitch.text())
        except ValueError as e:
            QMessageBox.warning(self, "音高格式", str(e))
            return
        dur = self._read_dur_combo()
        try:
            self._apply_note_edit(pitches, dur)
        except ValueError as e:
            QMessageBox.warning(self, "修改失败", str(e))

    def _apply_note_edit(self, new_pitches=None, new_dur=None) -> bool:
        sb = self._sel_box
        if sb is None or sb.kind != "note":
            return False
        sym = getattr(sb, "sym", None)
        if sym is None or not getattr(sym, "pitches", None):
            return False
        old_pitches = [p.midi for p in sym.pitches]
        if new_pitches is None:
            new_pitches = list(old_pitches)
        new_pitches = sorted({int(p) for p in new_pitches})
        if not new_pitches:
            raise ValueError("至少需要一个音。")
        if any(p < 0 or p > 127 for p in new_pitches):
            raise ValueError("音高超出 MIDI 范围（0-127）。")
        if new_dur is None:
            new_dur = sym.dur
        new_dur = Fraction(new_dur)
        if new_dur <= 0:
            raise ValueError("时值必须大于 0。")
        tone_srcs = getattr(sym, "tone_src", None) or []
        if len(tone_srcs) != len(old_pitches):
            tone_srcs = [[] for _ in old_pitches]

        def _valid(src):
            out = []
            for gidx, nidx in src:
                if 0 <= gidx < len(self.score.tracks) and 0 <= nidx < len(self.score.tracks[gidx].notes):
                    out.append((gidx, nidx))
            return out

        pitch_changed = (new_pitches != old_pitches)
        dur_changed = (new_dur != sym.dur)
        if not pitch_changed and not dur_changed:
            self.status.showMessage("音符没有变化", 2000)
            return False

        if len(new_pitches) != len(old_pitches):
            # 音数变化：仅支持单条音轨上的事件（合并显示的多轨和弦保持音数不变逐个改音）
            touched: list[Note] = []
            gset: set[int] = set()
            for src in tone_srcs:
                for gidx, nidx in _valid(src):
                    n = self.score.tracks[gidx].notes[nidx]
                    if not any(n is x for x in touched):
                        touched.append(n)
                        gset.add(gidx)
            if len(gset) != 1:
                raise ValueError("该和弦来自多条音轨（单轨合并显示），不能增删音的数量；请保持音数不变逐个改音，或切到“多轨分行”再修改。")
            gidx = next(iter(gset))
            tr = self.score.tracks[gidx]
            event_start = min(n.start for n in touched) if touched else sb.beat_start
            vel0 = touched[0].velocity if touched else 80
            dur0 = new_dur if dur_changed else (max((n.dur for n in touched), default=new_dur))
            for n in touched:
                try:
                    tr.notes.remove(n)
                except ValueError:
                    pass
            for p in new_pitches:
                tr.notes.append(Note(p, Fraction(event_start), dur0, vel0))
            tr.notes.sort(key=lambda n: (n.start, n.pitch))
        else:
            touched_set: list[Note] = []
            for ti, (src, newp) in enumerate(zip(tone_srcs, new_pitches)):
                for gidx, nidx in _valid(src):
                    n = self.score.tracks[gidx].notes[nidx]
                    if newp != n.pitch:
                        n.pitch = newp
                    if not any(n is x for x in touched_set):
                        touched_set.append(n)
                if ti < len(sym.pitches):
                    acc, digit, octv = pitch_to_jianpu(newp, self.score.tonic, self.score.use_flats)
                    jp = sym.pitches[ti]
                    jp.acc, jp.digit, jp.octave, jp.midi = acc, digit, octv, newp
            if dur_changed:
                for n in touched_set:
                    n.dur = new_dur
            for tr in self.score.tracks:
                tr.notes.sort(key=lambda n: (n.start, n.pitch))

        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        self.status.showMessage(
            f"已修改音符：{' '.join(self._fmt_pitch_midi(p) for p in new_pitches)} · {float(new_dur):g} 拍", 3500)
        return True

    def _fmt_pitch_midi(self, midi: int) -> str:
        acc, digit, octv = pitch_to_jianpu(int(midi), self.score.tonic, self.score.use_flats)
        marks = "'" * octv if octv > 0 else "," * (-octv)
        return f"{acc}{digit}{marks}"

    def _midi_replace_selected_pitch(self, pitch: int, vel: int = 100) -> bool:
        sb = self._sel_box
        if sb is None or getattr(sb, "kind", "") != "note":
            return False
        sym = getattr(sb, "sym", None)
        if sym is None or not getattr(sym, "pitches", None):
            return False
        ti = self._sel_tone_idx
        if ti < 0 or ti >= len(sym.pitches):
            ti = len(sym.pitches) - 1
        tone_srcs = getattr(sym, "tone_src", None) or []
        src = tone_srcs[ti] if ti < len(tone_srcs) else []
        changed = False
        for gidx, nidx in src:
            if 0 <= gidx < len(self.score.tracks) and 0 <= nidx < len(self.score.tracks[gidx].notes):
                self.score.tracks[gidx].notes[nidx].pitch = int(pitch)
                changed = True
        if not changed:
            return False
        acc, digit, octv = pitch_to_jianpu(int(pitch), self.score.tonic, self.score.use_flats)
        jp = sym.pitches[ti]
        jp.acc, jp.digit, jp.octave, jp.midi = acc, digit, octv, int(pitch)
        for tr in self.score.tracks:
            tr.notes.sort(key=lambda n: (n.start, n.pitch))
        self._regenerate_text()
        self.edit_pitch.setText(" ".join(self._fmt_jp(p) for p in sym.pitches))
        self.edit_tone_combo.blockSignals(True)
        if ti < self.edit_tone_combo.count():
            self.edit_tone_combo.setItemText(ti, f"第{ti + 1}音 {self._fmt_jp(jp)}")
        self.edit_tone_combo.blockSignals(False)
        self._schedule_relayout(50)
        self.status.showMessage(f"MIDI 键盘已将所选音改为 {self._fmt_jp(jp)}（MIDI {pitch}）", 2500)
        return True

    # ================================================================== 新建空白简谱 + 预览键盘 / MIDI 直接输入简谱
    def new_blank_score(self):
        """新建空白简谱：1 条“旋律”音轨、1=C、4/4、速度 90，预置 4 个空白小节并开启键盘 / MIDI 直接输入。"""
        if self.player.playing or self._was_playing:
            self._stop_playback()
        sc = make_blank_score()
        # 切到合唱总谱模式：后续插入多轨时默认纵向对齐，按组显示系统括号（单轨时同样正常显示）
        # 若当前/上次已经是五线谱总谱，则保持五线谱方式，新建空白后也按五线谱预览
        new_mode = "staff" if self.mode == "staff" else "choir"
        self.mode = new_mode
        all_radios = (self.radio_multi, self.radio_single, self.radio_choir, self.radio_score, self.radio_staff)
        for r in all_radios:
            r.blockSignals(True)
        try:
            (self.radio_staff if new_mode == "staff" else self.radio_choir).setChecked(True)
        finally:
            for r in all_radios:
                r.blockSignals(False)
        self.settings.setValue("output/mode", self.mode)
        self._set_score(sc, "")
        self._entry_track_idx = 0
        self._set_input_mode(True)
        self.status.showMessage(
            "已新建空白简谱：1 条“旋律”音轨 · 1=C · 4/4 · 速度 90 · 4 个空白小节。"
            "键盘输入已开启：点击预览曲谱后按 1-7 输入；右键左侧音轨或空白处可插入新音轨", 7000)

    def _sync_entry_track_combo(self):
        if not hasattr(self, "input_track_combo"):
            return
        combo = self.input_track_combo
        combo.blockSignals(True)
        try:
            combo.clear()
            for i, t in enumerate(self.score.tracks):
                combo.addItem(t.name or f"音轨 {i + 1}", i)
            if self.score.tracks:
                if not (0 <= int(self._entry_track_idx) < len(self.score.tracks)):
                    self._entry_track_idx = 0
                j = combo.findData(int(self._entry_track_idx))
                combo.setCurrentIndex(j if j >= 0 else 0)
        finally:
            combo.blockSignals(False)

    def _update_entry_bar_state(self):
        if not hasattr(self, "btn_kb_input"):
            return
        has_tr = bool(self.score.tracks)
        try:
            self.input_track_combo.setEnabled(has_tr)
            self.btn_kb_input.setEnabled(has_tr)
            if not has_tr and self._input_mode:
                self._set_input_mode(False)
        except Exception:
            pass
        self._update_entry_state_label()

    def _entry_key_help_lines(self) -> list[str]:
        ks = self.entry_keys or {}
        return [
            "数字 1-7：四分音符；0：休止（固定键）",
            f"{pretty_key(ks.get('half', '-'))}：半拍（八分音符，先按此键再按数字）",
            f"{pretty_key(ks.get('quarter', '='))}：四分之一拍（十六分音符，先按此键再按数字）",
            f"{pretty_key(ks.get('dot', 'Space'))}：每次给前一个音增加一个附点的时值（基础时值的一半）",
            f"{pretty_key(ks.get('triplet', 'Ctrl+3'))} / {pretty_key(ks.get('quintuplet', 'Ctrl+5'))} / "
            f"{pretty_key(ks.get('septuplet', 'Ctrl+7'))}：包裹最近 3 / 5 / 7 个音为连音",
            f"{pretty_key(ks.get('octave_up', chr(39)))} / {pretty_key(ks.get('octave_down', ','))}：前音升高 / 降低八度",
            f"{pretty_key(ks.get('sharp', '#'))} / {pretty_key(ks.get('flat', 'b'))}：升号 / 降号前缀（再按数字）",
            f"{pretty_key(ks.get('undo', 'Backspace'))}：撤销上一步；Esc：退出输入",
        ]

    def _update_entry_state_label(self):
        if not hasattr(self, "lbl_entry_state"):
            return
        tip = "键盘输入简谱（先在预览画布上点击一下让曲谱获得焦点）：\n" + "\n".join(self._entry_key_help_lines())
        self.lbl_entry_state.setToolTip(tip)
        if not self._input_mode:
            if hasattr(self, "btn_kb_input"):
                self.btn_kb_input.setToolTip(tip)
            self.lbl_entry_state.setText("点击“⌨ 键盘输入”开启：可直接用电脑键盘 / MIDI 键盘输入简谱")
            return
        tr, _idx = self._current_entry_track()
        if tr is None:
            self.lbl_entry_state.setText("当前没有音轨：请先右键音轨列表空白处插入新音轨")
            return
        dur_txt = {0: "四分", 1: "半拍", 2: "1/4拍"}.get(int(self._entry_underlines), "四分")
        pending = [dur_txt]
        if self._entry_acc == "#":
            pending.append("♯")
        elif self._entry_acc == "b":
            pending.append("♭")
        mlen = self.score.measure_len or Fraction(1)
        cur = max(Fraction(0), self._entry_cursor)
        mnum = int(cur // mlen) + 1
        beat = float(cur - (mnum - 1) * mlen) + 1.0
        self.lbl_entry_state.setText(
            f"输入中 → {tr.name} ｜ 下一个：{' '.join(pending)} ｜ {mnum}小节·{beat:g}拍")

    def _on_kb_input_toggled(self, on: bool):
        if bool(on) == bool(self._input_mode):
            return
        self._set_input_mode(bool(on))

    def _set_input_mode(self, on: bool):
        on = bool(on)
        had = bool(getattr(self, "_input_mode", False))
        if on:
            if not self.score.tracks:
                if hasattr(self, "btn_kb_input"):
                    self.btn_kb_input.blockSignals(True)
                    self.btn_kb_input.setChecked(False)
                    self.btn_kb_input.blockSignals(False)
                QMessageBox.information(self, "键盘输入简谱", "当前乐谱没有音轨。\n请先新建简谱（Ctrl+N），或在左侧音轨列表空白处右键插入新音轨。")
                return
            if self.player.playing or self._was_playing:
                self._stop_playback()
            if hasattr(self, "tabs") and self.tabs.currentIndex() != 0:
                self.tabs.setCurrentIndex(0)
        self._input_mode = on
        if hasattr(self, "btn_kb_input"):
            btn = self.btn_kb_input
            btn.blockSignals(True)
            btn.setChecked(on)
            btn.blockSignals(False)
            btn.setText("⌨ 键盘输入（开）" if on else "⌨ 键盘输入")
            btn.setStyleSheet(
                "QPushButton{background:#4F46E5;border:1px solid #6366F1;color:#FFFFFF;font-weight:600;"
                "padding:4px 10px;border-radius:4px;}"
                "QPushButton:hover{background:#4338CA;}" if on else "")
        if on:
            self._reset_entry_session()
            self._update_entry_bar_state()
            QTimer.singleShot(0, lambda: self.canvas.setFocus(Qt.OtherFocusReason))
            self.status.showMessage("键盘输入已开启：点击预览曲谱任意位置后按数字 1-7 输入；Esc 退出", 5000)
        else:
            self._entry_underlines = 0
            self._entry_acc = ""
            self._update_entry_bar_state()
            if had:
                self.status.showMessage("键盘输入已关闭", 2000)

    def _on_input_track_changed(self, index: int):
        if index < 0 or not (0 <= index < len(self.score.tracks)):
            return
        if index == int(self._entry_track_idx) and self._entry_last_note is not None:
            # 仍重新定位到新选音轨末尾（例如同一音轨再次选择时也回到末尾）
            pass
        self._entry_track_idx = int(index)
        if self._input_mode:
            self._reset_entry_session()
            QTimer.singleShot(0, lambda: self.canvas.setFocus(Qt.OtherFocusReason))
            self.status.showMessage(f"键盘输入目标音轨：{self.score.tracks[index].name}", 2500)

    def _current_entry_track(self):
        if not self.score.tracks:
            return None, -1
        try:
            ti = int(self._entry_track_idx)
        except Exception:
            ti = 0
        if not (0 <= ti < len(self.score.tracks)):
            ti = 0
        self._entry_track_idx = ti
        return self.score.tracks[ti], ti

    def _reset_entry_session(self):
        self._entry_undo = []
        self._entry_underlines = 0
        self._entry_acc = ""
        tr, _idx = self._current_entry_track()
        if tr is None:
            self._entry_cursor = Fraction(0)
            self._entry_last_note = None
        else:
            mains = [(i, n) for i, n in enumerate(tr.notes)
                     if n.dur > 0 and not getattr(n, "grace", False)]
            if mains:
                li, last = max(mains, key=lambda x: (x[1].end, x[1].start))
                self._entry_last_note = int(li)
                self._entry_cursor = Fraction(last.end)
            else:
                self._entry_last_note = None
                self._entry_cursor = Fraction(0)
        self._update_entry_state_label()

    def _entry_push_undo(self):
        tr, idx = self._current_entry_track()
        if tr is None:
            return
        self._entry_undo.append({
            "idx": int(idx),
            "notes": copy.deepcopy(tr.notes),
            "cursor": Fraction(self._entry_cursor),
            "last": self._entry_last_note,
            "underlines": int(self._entry_underlines),
            "acc": str(self._entry_acc),
        })
        if len(self._entry_undo) > 200:
            del self._entry_undo[:-200]

    def _entry_undo_last(self):
        if not self._entry_undo:
            self.status.showMessage("没有可撤销的输入", 2000)
            return False
        snap = self._entry_undo.pop()
        idx = int(snap.get("idx", -1))
        if not (0 <= idx < len(self.score.tracks)):
            return False
        self._entry_track_idx = idx
        tr = self.score.tracks[idx]
        tr.notes = snap["notes"]
        self._entry_cursor = snap["cursor"]
        self._entry_last_note = snap["last"]
        self._entry_underlines = int(snap.get("underlines", 0))
        self._entry_acc = str(snap.get("acc", ""))
        self._sync_entry_track_combo()
        self._after_entry_change("已撤销上一步输入")
        return True

    @staticmethod
    def _entry_infer_base_dur(dur: Fraction) -> Fraction:
        """没有记录基础时值时，从当前时值推断“加一个附点”所对应的基础时值。"""
        d = Fraction(dur)
        cands = [Fraction(4), Fraction(3), Fraction(2), Fraction(3, 2), Fraction(1), Fraction(3, 4),
                 Fraction(1, 2), Fraction(3, 8), Fraction(1, 4), Fraction(3, 16), Fraction(1, 8), Fraction(1, 16)]
        for b in cands:
            if d > b:
                k = (d / b - 1) * 2
                if k.denominator == 1 and k >= 1:
                    return b
        return d

    def _entry_dur_base(self) -> Fraction:
        u = max(0, min(2, int(self._entry_underlines)))
        return Fraction(1, 1 << u)

    def _entry_insert_digit(self, digit: int, is_rest: bool = False) -> bool:
        tr, _idx = self._current_entry_track()
        if tr is None:
            return False
        if self.player.playing or self._was_playing:
            self._stop_playback()
        dur = self._entry_dur_base()
        acc = self._entry_acc if digit > 0 else ""
        self._entry_push_undo()
        if is_rest or digit <= 0:
            self._entry_cursor = Fraction(self._entry_cursor) + dur
            self._entry_last_note = None
            self._entry_underlines = 0
            self._entry_acc = ""
            self._after_entry_change(f"已输入休止（{float(dur):g} 拍）")
            return True
        try:
            pitch = int(jianpu_to_pitch(acc, int(digit), 0, self.score.tonic))
        except Exception:
            self._entry_undo.pop() if self._entry_undo else None
            return False
        pitch = max(0, min(127, pitch))
        note = Note(pitch, Fraction(self._entry_cursor), dur, 84)
        try:
            note._entry_base_dur = dur
        except Exception:
            pass
        tr.notes.append(note)
        self._entry_last_note = len(tr.notes) - 1
        self._entry_cursor = Fraction(self._entry_cursor) + dur
        self._entry_underlines = 0
        self._entry_acc = ""
        try:
            kw = self._preview_kwargs(tr)
            self.player.preview_note(kw["program"], pitch, velocity=84, is_drum=bool(tr.is_drum),
                                     send_program=kw["send_program"], bank_msb=kw["bank_msb"],
                                     bank_lsb=kw["bank_lsb"], port=kw["port"], channel=kw["channel"])
        except Exception:
            pass
        mark = {"#": "♯", "b": "♭"}.get(acc, "")
        self._after_entry_change(f"已输入 {mark}{digit}（{float(dur):g} 拍）→ {tr.name}")
        return True

    def _entry_apply_dot(self) -> bool:
        tr, _idx = self._current_entry_track()
        if tr is None:
            return False
        li = self._entry_last_note
        if li is None or not (0 <= li < len(tr.notes)):
            self.status.showMessage("附点：请先输入一个音符，再按空格给它增加附点时值", 2500)
            return False
        n = tr.notes[li]
        if n.dur <= 0 or getattr(n, "grace", False):
            return False
        self._entry_push_undo()
        base = getattr(n, "_entry_base_dur", None)
        if not isinstance(base, Fraction) or base <= 0:
            base = self._entry_infer_base_dur(n.dur)
        try:
            n._entry_base_dur = base
        except Exception:
            pass
        n.dur = Fraction(n.dur) + base / 2
        if n.end >= self._entry_cursor:
            self._entry_cursor = Fraction(n.end)
        self._after_entry_change(f"已为前音增加附点时值 → 当前 {float(n.dur):g} 拍")
        return True

    def _entry_shift_octave(self, step: int) -> bool:
        tr, _idx = self._current_entry_track()
        if tr is None:
            return False
        li = self._entry_last_note
        if li is None or not (0 <= li < len(tr.notes)):
            self.status.showMessage("八度：请先输入一个音符，再用 ' / , 升高或降低八度", 2500)
            return False
        n = tr.notes[li]
        new_p = max(0, min(127, int(n.pitch) + 12 * int(step)))
        if new_p == int(n.pitch):
            return True
        self._entry_push_undo()
        n.pitch = new_p
        try:
            kw = self._preview_kwargs(tr)
            self.player.preview_note(kw["program"], new_p, velocity=84, is_drum=bool(tr.is_drum),
                                     send_program=kw["send_program"], bank_msb=kw["bank_msb"],
                                     bank_lsb=kw["bank_lsb"], port=kw["port"], channel=kw["channel"])
        except Exception:
            pass
        self._after_entry_change(f"前音八度{'升高' if step > 0 else '降低'} → {self._fmt_pitch_midi(new_p)}（MIDI {new_p}）")
        return True

    def _entry_set_underlines(self, u: int) -> bool:
        u = int(u)
        if u not in (1, 2):
            return False
        self._entry_underlines = 0 if self._entry_underlines == u else u
        self._update_entry_state_label()
        if self._entry_underlines == 1:
            self.status.showMessage("待输入：半拍（八分音符）— 请按数字 1-7 或 0", 2000)
        elif self._entry_underlines == 2:
            self.status.showMessage("待输入：四分之一拍（十六分音符）— 请按数字 1-7 或 0", 2000)
        else:
            self.status.showMessage("待输入：四分音符", 2000)
        return True

    def _entry_set_accidental(self, acc: str) -> bool:
        acc = str(acc or "")
        if acc not in ("#", "b"):
            return False
        self._entry_acc = "" if self._entry_acc == acc else acc
        self._update_entry_state_label()
        self.status.showMessage(
            "待输入：升号 ♯ — 请按数字 1-7" if self._entry_acc == "#" else
            ("待输入：降号 ♭ — 请按数字 1-7" if self._entry_acc == "b" else "已取消升降号前缀"), 2000)
        return True

    def _entry_wrap_tuplet(self, n: int) -> bool:
        tr, _idx = self._current_entry_track()
        if tr is None:
            return False
        n = int(n)
        m_map = {3: 2, 5: 4, 7: 4}
        if n not in m_map:
            return False
        mains = sorted([nt for nt in tr.notes if nt.dur > 0 and not getattr(nt, "grace", False)],
                       key=lambda nt: (nt.start, nt.pitch))
        if len(mains) < n:
            self.status.showMessage(f"{n}连音：音轨里不足 {n} 个音符", 2500)
            return False
        group = mains[-n:]
        starts = [nt.start for nt in group]
        contiguous = (len(set(starts)) == n and
                      all(group[k].start == group[k - 1].end for k in range(1, n)))
        if not contiguous:
            self.status.showMessage(f"{n}连音：最近 {n} 个音不是连续输入的音符（中间有休止或重叠），无法包裹", 3000)
            return False
        m = m_map[n]
        ratio = Fraction(m, n)
        self._entry_push_undo()
        pos = Fraction(group[0].start)
        for nt in group:
            nd = Fraction(nt.dur) * ratio
            nt.dur = nd
            nt.start = pos
            pos += nd
            try:
                nt._entry_base_dur = nd
            except Exception:
                pass
        self._entry_cursor = pos
        last_obj = group[-1]
        self._entry_last_note = next((i for i, x in enumerate(tr.notes) if x is last_obj), None)
        self._entry_underlines = 0
        self._entry_acc = ""
        names = {3: "三连音", 5: "五连音", 7: "七连音"}
        self._after_entry_change(f"已将最近 {n} 个音包裹为{names.get(n, f'{n}连音')}")
        return True

    def _entry_insert_midi(self, pitch: int, vel: int = 84) -> bool:
        tr, _idx = self._current_entry_track()
        if tr is None:
            return False
        if self.player.playing or self._was_playing:
            self._stop_playback()
        dur = self._entry_dur_base()
        self._entry_push_undo()
        note = Note(max(0, min(127, int(pitch))), Fraction(self._entry_cursor), dur,
                    max(1, min(127, int(vel or 84))))
        try:
            note._entry_base_dur = dur
        except Exception:
            pass
        tr.notes.append(note)
        self._entry_last_note = len(tr.notes) - 1
        self._entry_cursor = Fraction(self._entry_cursor) + dur
        self._entry_underlines = 0
        self._entry_acc = ""
        self._after_entry_change(
            f"MIDI 输入 {self._fmt_pitch_midi(int(note.pitch))}（MIDI {int(note.pitch)}，{float(dur):g} 拍）→ {tr.name}")
        return True

    def _handle_entry_key(self, event) -> bool:
        """处理预览画布上的键盘输入。返回 True 表示该按键已被输入引擎消费。"""
        try:
            tok = key_event_token(event)
        except Exception:
            tok = ""
        if not tok:
            return False
        if tok == "Esc":
            self._set_input_mode(False)
            return True
        if len(tok) == 1 and tok in "1234567":
            self._entry_insert_digit(int(tok), False)
            return True
        if tok == "0":
            self._entry_insert_digit(0, True)
            return True
        keys = self.entry_keys or {}

        def _match(action: str) -> bool:
            v = normalize_key_token(str(keys.get(action, "") or ""))
            return bool(v) and tok.lower() == v.lower()

        if _match("half"):
            self._entry_set_underlines(1)
            return True
        if _match("quarter"):
            self._entry_set_underlines(2)
            return True
        if _match("dot"):
            self._entry_apply_dot()
            return True
        if _match("triplet"):
            self._entry_wrap_tuplet(3)
            return True
        if _match("quintuplet"):
            self._entry_wrap_tuplet(5)
            return True
        if _match("septuplet"):
            self._entry_wrap_tuplet(7)
            return True
        if _match("octave_up"):
            self._entry_shift_octave(1)
            return True
        if _match("octave_down"):
            self._entry_shift_octave(-1)
            return True
        if _match("sharp"):
            self._entry_set_accidental("#")
            return True
        if _match("flat"):
            self._entry_set_accidental("b")
            return True
        if _match("undo"):
            self._entry_undo_last()
            return True
        return False

    def _after_entry_change(self, status_msg: str = ""):
        if not (self._input_mode and self.score.tracks):
            return
        self._refresh_track_info_labels()
        self._update_track_count_label()
        self._sync_entry_track_combo()
        self._entry_underlines = int(self._entry_underlines) if 0 <= int(self._entry_underlines) <= 2 else 0
        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        self._update_entry_state_label()
        self.canvas.setFocus(Qt.OtherFocusReason)
        QTimer.singleShot(0, self._ensure_entry_cursor_visible)
        if status_msg:
            self.status.showMessage(status_msg, 2500)

    def _ensure_entry_cursor_visible(self):
        """输入新音后把预览滚动到光标（最近音符）所在位置，保证输入点始终可见。"""
        try:
            lay = getattr(self, "_last_layout", None)
            if lay is None or not getattr(lay, "symbols", None):
                return
            tr, idx = self._current_entry_track()
            if tr is None:
                return
            boxes = [b for b in lay.symbols if getattr(b, "kind", "") == "note"]
            if not boxes:
                return
            cur = Fraction(self._entry_cursor)
            if self._entry_last_note is not None and 0 <= self._entry_last_note < len(tr.notes):
                cur = Fraction(tr.notes[self._entry_last_note].start)
            targets = [b for b in boxes if b.beat_start <= cur]
            if not targets:
                targets = boxes
            maxb = max(b.beat_start for b in targets)
            cands = [b for b in targets if b.beat_start == maxb]
            gids = []
            for gi, g in enumerate(getattr(lay, "groups", []) or []):
                if idx in (getattr(g, "sources", []) or []):
                    gids.append(gi)
            if gids:
                fc = [b for b in cands if int(getattr(b, "group", -1)) in gids]
                if fc:
                    cands = fc
            box = cands[-1]
            zoom = float(getattr(self.canvas, "zoom", 1.0) or 1.0)
            y_canvas = float(self.canvas.page_top(int(box.page))) + (float(box.y) + float(box.h) / 2.0) * zoom
            sb = self.scroll.verticalScrollBar()
            vh = max(80, int(self.scroll.viewport().height()))
            cur_top = int(sb.value())
            if y_canvas < cur_top + 50 or y_canvas > cur_top + vh - 70:
                target = int(y_canvas - vh * 0.62)
                sb.setValue(max(0, min(int(sb.maximum()), target)))
        except Exception:
            pass

    def _on_esc_pressed(self):
        was_playing = bool(self.player.playing or self._was_playing)
        if was_playing:
            self._stop_playback()
        if self._input_mode:
            self._set_input_mode(False)
        elif not was_playing:
            self._stop_playback()

    # ------------------------------------------------------------------ MIDI 键盘设备与录制
    def _fill_midi_in_devices(self):
        if not hasattr(self, "midi_in_combo"):
            return
        cur = self.midi_in_combo.currentData() if self.midi_in_combo.count() else None
        self.midi_in_combo.blockSignals(True)
        try:
            self.midi_in_combo.clear()
            try:
                devs = self.midi_in.list_devices()
            except Exception:
                devs = []
            for did, name in devs:
                self.midi_in_combo.addItem(name, did)
            if not devs:
                self.midi_in_combo.addItem("（未检测到 MIDI 输入设备）", None)
                self.btn_midi_toggle.setEnabled(False)
            else:
                self.btn_midi_toggle.setEnabled(True)
                if cur is not None:
                    j = self.midi_in_combo.findData(cur)
                    if j >= 0:
                        self.midi_in_combo.setCurrentIndex(j)
        finally:
            self.midi_in_combo.blockSignals(False)

    def _sync_midi_track_combo(self):
        if not hasattr(self, "midi_track_combo"):
            return
        cur = self.midi_track_combo.currentData() if self.midi_track_combo.count() else None
        self.midi_track_combo.blockSignals(True)
        try:
            self.midi_track_combo.clear()
            for i, t in enumerate(self.score.tracks):
                self.midi_track_combo.addItem(t.name or f"音轨 {i + 1}", i)
            self.midi_track_combo.addItem("＋ 新建音轨", -1)
            if cur is not None:
                j = self.midi_track_combo.findData(cur)
                if j >= 0:
                    self.midi_track_combo.setCurrentIndex(j)
            if self.midi_track_combo.currentIndex() < 0 and self.midi_track_combo.count():
                self.midi_track_combo.setCurrentIndex(0)
        finally:
            self.midi_track_combo.blockSignals(False)

    def _on_midi_toggle(self, on: bool):
        on = bool(on)
        if on:
            dev = self.midi_in_combo.currentData() if self.midi_in_combo.count() else None
            if dev is None:
                self.btn_midi_toggle.blockSignals(True)
                self.btn_midi_toggle.setChecked(False)
                self.btn_midi_toggle.blockSignals(False)
                QMessageBox.information(self, "MIDI 键盘", "未检测到 MIDI 输入设备。\n请连接 MIDI 键盘后点击“刷新”。")
                return
            ok = self.midi_in.open(int(dev))
            if not ok:
                self.btn_midi_toggle.blockSignals(True)
                self.btn_midi_toggle.setChecked(False)
                self.btn_midi_toggle.blockSignals(False)
                QMessageBox.warning(self, "MIDI 键盘", "无法打开所选 MIDI 输入设备。\n请确认设备连接正常，且没有被其他程序独占。")
                return
            self._midi_enabled = True
            self.btn_midi_toggle.setText("停用 MIDI 键盘")
            self._midi_timer.start(25)
            self.status.showMessage(f"MIDI 键盘已连接：{self.midi_in_combo.currentText()}", 3000)
        else:
            if self.btn_midi_rec.isChecked():
                self.btn_midi_rec.setChecked(False)
            self._midi_timer.stop()
            self._midi_enabled = False
            self.midi_in.close()
            self.btn_midi_toggle.setText("启用 MIDI 键盘")
            self.status.showMessage("MIDI 键盘已停用", 2000)

    def _midi_rec_beat_now(self) -> Fraction:
        bpm = max(20.0, float(self.score.bpm or 96))
        el = max(0.0, time.perf_counter() - self._midi_rec_t0)
        b = self._midi_rec_start_beat + el * bpm / 60.0
        try:
            return Fraction(b).limit_denominator(960)
        except Exception:
            return Fraction(round(b * 960), 960)

    def _on_midi_record_toggle(self, on: bool):
        on = bool(on)
        if on:
            if not self._midi_enabled:
                self.btn_midi_rec.blockSignals(True)
                self.btn_midi_rec.setChecked(False)
                self.btn_midi_rec.blockSignals(False)
                QMessageBox.information(self, "MIDI 录制", "请先启用 MIDI 键盘（并确认已连接 MIDI 输入设备）。")
                return
            if self.player.playing or self._was_playing:
                self._stop_playback()
            if self._sel_box is not None:
                self._clear_selection(clear_beat=False)
            idx = self.midi_track_combo.currentData() if self.midi_track_combo.count() else 0
            try:
                idx = int(idx)
            except Exception:
                idx = -1
            if idx < 0 or idx >= len(self.score.tracks):
                tr = Track(name="MIDI 键盘", program=0, notes=[], selected=True)
                self.score.tracks.append(tr)
                idx = len(self.score.tracks) - 1
                self._rebuild_track_list()
                self.midi_track_combo.blockSignals(True)
                j = self.midi_track_combo.findData(idx)
                if j >= 0:
                    self.midi_track_combo.setCurrentIndex(j)
                self.midi_track_combo.blockSignals(False)
            self._midi_rec_target = idx
            self._midi_rec = []
            self._midi_active = {}
            self._midi_rec_start_beat = float(self._resume_beat)
            self._midi_rec_t0 = time.perf_counter()
            self._midi_recording = True
            self.btn_midi_rec.setText("■ 停止录制")
            self.status.showMessage(
                f"MIDI 录制中：从第 {self._midi_rec_start_beat + 1:g} 拍开始录入到「{self.score.tracks[idx].name}」——请用 MIDI 键盘弹奏，完成后点“停止录制”", 6000)
        else:
            if self._midi_recording:
                self._finish_midi_recording()

    def _finish_midi_recording(self):
        self._midi_recording = False
        self.btn_midi_rec.blockSignals(True)
        self.btn_midi_rec.setChecked(False)
        self.btn_midi_rec.blockSignals(False)
        self.btn_midi_rec.setText("● 录制")
        now_beat = self._midi_rec_beat_now()
        for pitch, (onset, vel) in list(self._midi_active.items()):
            dur = max(now_beat - onset, Fraction(1, 8))
            self._midi_rec.append(Note(int(pitch), onset, dur, int(vel)))
            self.player.live_note_off(int(pitch))
        self._midi_active = {}
        recorded = list(self._midi_rec)
        self._midi_rec = []
        idx = getattr(self, "_midi_rec_target", -1)
        if not recorded or not (0 <= idx < len(self.score.tracks)):
            self.status.showMessage("MIDI 录制结束：没有录到音符", 3000)
            return
        tr = self.score.tracks[idx]
        tr.notes.extend(recorded)
        tr.notes.sort(key=lambda n: (n.start, n.pitch))
        n = len(recorded)
        n_fz = self._apply_fuzzy_auto(self.score)
        self._rebuild_track_list()
        self._regenerate_text()
        self._apply_opts_and_relayout(rebuild_text=False)
        extra = f"；已自动对齐节奏（{self._fuzzy_label()}，修正 {n_fz} 处）" if n_fz else ""
        self.status.showMessage(f"MIDI 录制完成：写入「{tr.name}」{n} 个音符{extra}", 6000)

    def _poll_midi_in(self):
        if not self._midi_enabled:
            return
        try:
            events = self.midi_in.poll()
        except Exception:
            return
        if not events:
            return
        bpm = max(20.0, float(self.score.bpm or 96))
        tr_live = None
        if self._midi_recording and 0 <= getattr(self, "_midi_rec_target", -1) < len(self.score.tracks):
            tr_live = self.score.tracks[self._midi_rec_target]
        elif self._input_mode:
            tr_in, _ti = self._current_entry_track()
            if tr_in is not None:
                tr_live = tr_in
        kw = self._preview_kwargs(tr_live)
        for kind, pitch, vel, _ch, ts in events:
            pitch = int(pitch)
            if kind == "note_on":
                self.player.live_note_on(pitch, int(vel), program=kw["program"],
                                         send_program=kw["send_program"], bank_msb=kw["bank_msb"],
                                         bank_lsb=kw["bank_lsb"], port=kw["port"], channel=kw["channel"])
                if self._midi_recording:
                    b = self._midi_rec_start_beat + max(0.0, ts - self._midi_rec_t0) * bpm / 60.0
                    try:
                        onset = Fraction(b).limit_denominator(960)
                    except Exception:
                        onset = Fraction(round(b * 960), 960)
                    self._midi_active[pitch] = (onset, int(vel))
                elif self._input_mode:
                    # 键盘输入模式下：MIDI 按键直接按当前待输入时值把音高追加到目标音轨
                    self._entry_insert_midi(pitch, max(1, int(vel)))
                elif self._sel_box is not None and getattr(self._sel_box, "kind", "") == "note":
                    self._midi_replace_selected_pitch(pitch, int(vel))
                else:
                    self.status.showMessage(f"MIDI 输入：MIDI {pitch}（先点选一个音符，即可用键盘按键替换其音高）", 2500)
            elif kind == "note_off":
                self.player.live_note_off(pitch)
                if self._midi_recording and pitch in self._midi_active:
                    onset, vel0 = self._midi_active.pop(pitch)
                    b = self._midi_rec_start_beat + max(0.0, ts - self._midi_rec_t0) * bpm / 60.0
                    try:
                        bf = Fraction(b).limit_denominator(960)
                    except Exception:
                        bf = Fraction(round(b * 960), 960)
                    dur = bf - onset
                    if dur <= 0:
                        dur = Fraction(1, 8)
                    self._midi_rec.append(Note(pitch, onset, dur, vel0))
            elif kind == "all_off":
                for p, (onset, vel0) in list(self._midi_active.items()):
                    self.player.live_note_off(int(p))
                    if self._midi_recording:
                        dur = max(self._midi_rec_beat_now() - onset, Fraction(1, 8))
                        self._midi_rec.append(Note(int(p), onset, dur, vel0))
                self._midi_active = {}

    # ================================================================== 播放
    def _fill_devices(self):
        self.device_combo.blockSignals(True)
        try:
            self.device_combo.clear()
            try:
                devs = self.player.midi.list_devices()
            except Exception:
                devs = [(-1, "系统默认（Microsoft GS Wavetable Synth）")]
            if not any(d[0] == -1 for d in devs):
                devs = [(-1, "系统默认（Microsoft GS Wavetable Synth）")] + list(devs)
            for dev_id, name in devs:
                self.device_combo.addItem(name, dev_id)
            want = self.player.device_id
            if not getattr(self, "_device_saved", True):
                # 首次使用：优先选 Windows 内置的 Microsoft GS Wavetable Synth
                for dev_id, name in devs:
                    if "gs wavetable" in str(name).lower():
                        want = int(dev_id)
                        self.settings.setValue("play/device", want)
                        break
            idx = self.device_combo.findData(want)
            if idx < 0:
                idx = 0
                want = int(self.device_combo.itemData(0))
            self.player.device_id = int(want)
            self.device_combo.setCurrentIndex(idx)
        finally:
            self.device_combo.blockSignals(False)

    def _on_device_changed(self, idx: int):
        dev = self.device_combo.itemData(idx)
        if dev is None:
            return
        dev = int(dev)
        if dev == self.player.device_id:
            return
        was_playing = self.player.playing
        if was_playing or self._was_playing:
            self._stop_playback()
        try:
            self.player.midi.close()
        except Exception:
            pass
        self.player.device_id = dev
        self.settings.setValue("play/device", dev)
        self.status.showMessage(f"已切换 MIDI 输出设备：{self.device_combo.currentText()}", 3000)

    def _active_sources(self) -> set[int]:
        return {i for i, t in enumerate(self.score.tracks) if t.selected and t.notes}

    def _set_play_button(self, playing: bool):
        self.btn_play.setText("⏸ 暂停" if playing else "▶ 播放")
        self.btn_play.setProperty("playing", "true" if playing else "false")
        self.btn_play.style().unpolish(self.btn_play)
        self.btn_play.style().polish(self.btn_play)
        self.btn_play.update()

    def _total_seconds(self) -> float:
        try:
            if self._total_sec > 0:
                return float(self._total_sec)
        except Exception:
            pass
        try:
            return float(self._build_transport_plan().total_sec)
        except Exception:
            return float(self._total_beats) * 60.0 / max(20.0, float(self.score.bpm or 96.0))

    def _update_transport_idle(self):
        if self.player.playing or self._was_playing:
            return
        try:
            self._total_beats = float(self.score.total_beats)
        except Exception:
            self._total_beats = 0.0
        try:
            plan = self._build_transport_plan()
            self._total_sec = float(plan.total_sec)
        except Exception:
            self._total_sec = self._total_beats * 60.0 / max(20.0, float(self.score.bpm or 96.0))
        if self._resume_beat > self._total_beats:
            self._resume_beat = 0.0
        if self._play_pos_sec > self._total_sec + 1e-6 or self._play_pos_sec < 0:
            self._play_pos_sec = 0.0
        if self._total_sec <= 0:
            self._play_pos_sec = 0.0
        self._setting_slider = True
        try:
            self.slider.setValue(int(self._play_pos_sec / max(self._total_sec, 1e-6) * 1000))
        finally:
            self._setting_slider = False
        self.lbl_time.setText(f"{_fmt_time(self._play_pos_sec)} / {_fmt_time(self._total_sec)}")

    def _toggle_play(self):
        if self.player.playing:
            el = self.player.current_elapsed()
            beat = self.player.current_beat()
            if el is not None:
                self._play_pos_sec = float(el)
            if beat is not None:
                self._resume_beat = float(beat)
            self._was_playing = False
            self.player.stop()
            self._tick_timer.stop()
            self._set_play_button(False)
            self.canvas.clear_beat()
            self._last_scroll_target = None
            self.status.showMessage(f"已暂停于 {_fmt_time(self._play_pos_sec)}", 2500)
            return
        ok_tracks = [t for t in self.score.tracks if t.selected and not t.muted and t.notes]
        if not ok_tracks:
            QMessageBox.information(self, "播放", "没有可播放的音轨。请先在左侧勾选至少一条音轨。")
            return
        total = float(self.score.total_beats)
        if total <= 0:
            QMessageBox.information(self, "播放", "乐谱里没有音符。")
            return
        try:
            plan = self._build_transport_plan()
            total_sec = float(plan.total_sec)
        except Exception:
            total_sec = total * 60.0 / max(20.0, float(self.score.bpm or 96.0))
        if total_sec <= 1e-6:
            QMessageBox.information(self, "播放", "乐谱里没有音符。")
            return
        if self._play_pos_sec >= total_sec - 1e-6 or self._play_pos_sec < 0:
            self._play_pos_sec = 0.0
            self._resume_beat = 0.0
        try:
            ok = self.player.play(self.score, from_sec=self._play_pos_sec)
        except Exception as e:
            QMessageBox.warning(self, "播放失败", f"无法打开系统 MIDI 音源：\n{e}\n\n请在播放栏右侧尝试切换“音源”，或确认系统已启用 Microsoft GS Wavetable Synth。")
            return
        if not ok:
            QMessageBox.information(self, "播放", "没有可播放的音符。")
            return
        self._total_beats = total
        self._total_sec = total_sec
        self._was_playing = True
        self._set_play_button(True)
        self._last_scroll_target = None
        self._tick_timer.start(40)
        if self.tabs.currentIndex() != 0:
            self.tabs.setCurrentIndex(0)

    def _stop_playback(self):
        self._was_playing = False
        self._tick_timer.stop()
        try:
            self.player.stop()
        except Exception:
            pass
        self._resume_beat = 0.0
        self._play_pos_sec = 0.0
        self._last_scroll_target = None
        self._set_play_button(False)
        self.canvas.clear_beat()
        self._update_transport_idle()
        self.status.showMessage("已停止", 2000)

    def _rewind(self):
        if self.player.playing:
            self._total_beats = float(self.score.total_beats)
            self._resume_beat = 0.0
            self._play_pos_sec = 0.0
            self._last_scroll_target = None
            try:
                if not self.player.play(self.score, from_sec=0.0):
                    self._finish_playback()
            except Exception:
                self._finish_playback()
            self._show_beat(0.0)
            return
        self._resume_beat = 0.0
        self._play_pos_sec = 0.0
        self._last_scroll_target = None
        self.canvas.clear_beat()
        self.scroll.verticalScrollBar().setValue(0)
        self._update_transport_idle()

    def _finish_playback(self):
        self._tick_timer.stop()
        self._was_playing = False
        self._resume_beat = 0.0
        self._play_pos_sec = 0.0
        self._last_scroll_target = None
        self._set_play_button(False)
        self.canvas.clear_beat()
        self._update_transport_idle()
        self.status.showMessage("播放完毕", 3000)

    def _on_tick(self):
        if self._was_playing and not self.player.playing:
            self._finish_playback()
            return
        el = self.player.current_elapsed()
        beat = self.player.current_beat()
        if el is None or beat is None:
            return
        total_sec = max(self._total_sec, 1e-6)
        el = max(0.0, min(float(el), total_sec))
        if self._play_highlight:
            self._show_beat(float(beat))
        elif self._play_autoscroll:
            self._auto_scroll(float(beat))
        if not self._seeking:
            self._setting_slider = True
            try:
                self.slider.setValue(int(min(1.0, el / total_sec) * 1000))
            finally:
                self._setting_slider = False
        self.lbl_time.setText(f"{_fmt_time(el)} / {_fmt_time(total_sec)}")

    def _show_beat(self, beat: float, scroll: bool = True):
        try:
            self.canvas.set_beat(beat, self._active_sources())
        except Exception:
            pass
        if scroll and self._play_autoscroll:
            self._auto_scroll(beat)

    def _auto_scroll(self, beat: float):
        try:
            target = self.canvas.scroll_target_for_beat(beat)
        except Exception:
            target = None
        if target is None:
            return
        if self._last_scroll_target is not None and abs(target - self._last_scroll_target) < 4:
            return
        self._last_scroll_target = target
        sb = self.scroll.verticalScrollBar()
        vp_h = self.scroll.viewport().height()
        val = int(max(sb.minimum(), min(sb.maximum(), target - vp_h * 0.42)))
        if abs(val - sb.value()) <= 10:
            return
        if not hasattr(self, "_scroll_anim"):
            self._scroll_anim = QPropertyAnimation(self.scroll.verticalScrollBar(), b"value", self)
            self._scroll_anim.setDuration(200)
            self._scroll_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._scroll_anim.stop()
        self._scroll_anim.setStartValue(sb.value())
        self._scroll_anim.setEndValue(val)
        self._scroll_anim.start()

    def _on_slider_pressed(self):
        self._seeking = True

    def _on_slider_moved(self, v: int):
        total_sec = max(float(getattr(self, "_total_sec", 0.0) or 0.0), 1e-6)
        el = max(0.0, min(1.0, v / 1000.0)) * total_sec
        self.lbl_time.setText(f"{_fmt_time(el)} / {_fmt_time(total_sec)}")

    def _on_slider_released(self):
        self._seeking = False
        v = self.slider.value()
        total_sec = max(float(getattr(self, "_total_sec", 0.0) or 0.0), 1e-6)
        target_sec = max(0.0, min(1.0, v / 1000.0)) * total_sec
        self._play_pos_sec = target_sec
        try:
            plan = self._build_transport_plan()
            beat = float(plan.beat_at_time(target_sec)) if plan.measures else 0.0
        except Exception:
            beat = target_sec * max(20.0, float(self.score.bpm or 96.0)) / 60.0
        self._resume_beat = beat
        if self.player.playing or self._was_playing:
            self._last_scroll_target = None
            try:
                if not self.player.play(self.score, from_sec=target_sec):
                    self._finish_playback()
            except Exception:
                self._finish_playback()
            self._show_beat(beat)
        else:
            if self._play_highlight:
                try:
                    self.canvas.set_beat(beat, self._active_sources())
                except Exception:
                    pass
            self._on_slider_moved(v)

    # ================================================================== 拖放
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                p = url.toLocalFile().lower()
                if p.rsplit(".", 1)[-1] in ("mid", "midi", "txt", "jianpu", "jp", "png", "jpg", "jpeg", "bmp", "webp", "tif", "tiff"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not urls:
            return
        path = urls[0]
        ext = path.lower().rsplit(".", 1)[-1] if "." in path else ""
        if ext in ("mid", "midi"):
            self.open_midi_dialog(path)
        elif ext in ("txt", "jianpu", "jp"):
            self.open_text_dialog(path)
        elif ext in ("png", "jpg", "jpeg", "bmp", "webp", "tif", "tiff"):
            self.recognize_dialog(path)

    # ================================================================== 关闭
    def closeEvent(self, event):
        try:
            self._save_opts()
            self.settings.setValue("window/geometry", self.saveGeometry())
        except Exception:
            pass
        try:
            self._tick_timer.stop()
            self.player.close()
        except Exception:
            pass
        super().closeEvent(event)