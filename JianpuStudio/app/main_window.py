# -*- coding: utf-8 -*-
"""简谱工坊主窗口。"""
from __future__ import annotations

import json
import os
import re
import time
import traceback
from fractions import Fraction

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence,
                           QPainter, QShortcut, QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QDoubleSpinBox, QFileDialog, QFontComboBox, QFrame, QGridLayout, QInputDialog, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
                               QSplitter, QStatusBar, QTabWidget, QTextEdit, QToolBar, QToolButton, QVBoxLayout,
                               QWidget)

from . import APP_EN_NAME, APP_NAME, __version__, create_qsettings
from .demo import DEMOS
from .dialogs import (API_BASE_KEY, API_KEY_KEY, API_MODEL_KEY, EXPORT_SCALE_KEY, HelpDialog, RecognizeDialog,
                      SettingsDialog)
from .fuzzy import FUZZY_CHOICES, FUZZY_DEFAULT, FUZZY_KEYS, fuzzy_correct
from .jianpu_line import convert_notes_to_grace
from .jianpu_text import JianpuParseError, parse_jianpu_text, score_to_text
from .layout import PRESETS, RenderOptions, layout_score, options_from_preset
from .midi_io import export_midi, load_midi
from .model import Note, Score, Track
from .paths import asset_path
from .player import MidiIn, PlaybackEngine
from .preview import PreviewCanvas
from .renderer import export_pdf, export_png, export_svg
from .theme import ACCENT
from .theory import KEY_CHOICES, jianpu_to_pitch, key_label, pitch_to_jianpu, tonic_base_midi

PRESET_ORDER = ["经典", "雅致", "现代", "简约", "夜色"]
TIME_CHOICES = ["4/4", "3/4", "2/4", "6/8", "3/8", "2/2", "4/8", "9/8", "12/8"]
MIDI_FILTER = "MIDI 文件 (*.mid *.midi);;所有文件 (*.*)"
TEXT_FILTER = "简谱文本 (*.txt *.jianpu *.jp);;所有文件 (*.*)"
IMG_FILTER = "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)"


def _safe_name(s: str, default: str = "简谱") -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (s or "").strip()).strip(". ")
    return s or default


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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = create_qsettings()
        self.mode = str(self.settings.value("output/mode", "multi") or "multi")
        if self.mode not in ("multi", "single", "choir"):
            self.mode = "multi"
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

        self._loading_opts = False
        self._loading_info = False
        self._track_rebuilding = False
        self._updating_text = False
        self._setting_slider = False
        self._seeking = False
        self._was_playing = False
        self._resume_beat = 0.0
        self._total_beats = 0.0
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

        self.setWindowTitle(APP_NAME)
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
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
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
        self.splitter.setSizes([340, 746, 318])

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.lbl_counts = QLabel("")
        self.lbl_counts.setObjectName("hint")
        self.status.addPermanentWidget(self.lbl_counts)
        self.status.showMessage("就绪")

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
        sc.setMaximumWidth(width + 50)
        sc.verticalScrollBar().setSingleStep(28)
        sc.setStyleSheet("QScrollArea{background:transparent;} QScrollArea>QWidget>QWidget{background:transparent;}")
        return sc

    def _build_left_panel(self) -> QWidget:
        inner = QWidget()
        inner.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        v = QVBoxLayout(inner)
        v.setContentsMargins(2, 0, 6, 8)
        v.setSpacing(8)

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
        lb_b = QLabel("速度")
        lb_b.setFixedWidth(40)
        self.bpm_spin = QDoubleSpinBox()
        self.bpm_spin.setRange(20, 320)
        self.bpm_spin.setDecimals(0)
        self.bpm_spin.setSingleStep(1)
        self.bpm_spin.setSuffix(" BPM")
        self.bpm_spin.setKeyboardTracking(False)
        self.bpm_spin.valueChanged.connect(lambda _v: self._meta_timer.start())
        row_b.addWidget(lb_b)
        row_b.addWidget(self.bpm_spin, 1)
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
        self.track_list = QListWidget()
        self.track_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track_list.setMinimumHeight(132)
        self.track_list.setMaximumHeight(232)
        self.track_list.setStyleSheet(
            "QListWidget{background:#1A1A1A;border:1px solid #2E2E2E;border-radius:0px;padding:2px;}")
        ft.addWidget(self.track_list)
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
        self.radio_choir = QRadioButton("合唱总谱：多声部纵向对齐（含声部标签与每轨歌词）")
        self.radio_choir.setToolTip("合唱/合奏总谱排版：各声部在同一系统内纵向对齐，小节线贯穿对齐；每轨歌词排在该轨音符正下方，支持同一音轨多段歌词（音轨行“词”按钮右键切换段落）")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.radio_multi)
        self._mode_group.addButton(self.radio_single)
        self._mode_group.addButton(self.radio_choir)
        if self.mode == "single":
            self.radio_single.setChecked(True)
        elif self.mode == "choir":
            self.radio_choir.setChecked(True)
        else:
            self.radio_multi.setChecked(True)
        self.radio_multi.toggled.connect(self._on_mode_toggled)
        self.radio_single.toggled.connect(self._on_mode_toggled)
        self.radio_choir.toggled.connect(self._on_mode_toggled)
        fm.addWidget(self.radio_multi)
        fm.addWidget(self.radio_single)
        fm.addWidget(self.radio_choir)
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
        return self._scroll_panel(inner, 330)

    # ------------------------------------------------------------------ 中间
    def _build_center_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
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
        self.canvas.zoom_requested.connect(self._on_canvas_zoom_wheel)
        self.canvas.measure_resized.connect(self._on_measure_resized)
        self.canvas.measure_reset.connect(self._on_measure_reset)
        self.canvas.lyric_edit_committed.connect(self._on_lyrics_committed)
        self.canvas.lyric_edit_cancelled.connect(self._on_lyrics_cancelled)
        self.scroll.setWidget(self.canvas)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.scroll.viewport().installEventFilter(self)
        vp.addWidget(self.scroll, 1)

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
        return self._scroll_panel(inner, 300)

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
        "acc_float": ("升降号浮标", "与调号格式一致：升降号缩小字号写在音符左上方，落在音符间距中，不占用音符长度（取消勾选则按普通字号写在音符左侧并占据长度）"),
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
            "acc_float": o.accidental_float,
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
            cbx.setFixedWidth(132)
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
            sp.setFixedWidth(58)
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
            sp.setFixedWidth(52)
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
            cbx.setFixedWidth(62)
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
                s.setFixedWidth(46)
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
            sp.setFixedWidth(66)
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
            sp.setFixedWidth(60)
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
            elif rid == "acc_float":
                o.accidental_float = on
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
        self.act_stop.triggered.connect(self._stop_playback)
        self.addAction(self.act_stop)

        # ---------- 菜单栏
        mb = self.menuBar()
        m_file = mb.addMenu("文件(&F)")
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

        m_edit = mb.addMenu("编辑(&E)")
        m_edit.addAction(self.act_apply_text)
        a_regen = QAction("从当前乐谱重新生成简谱文本", self)
        a_regen.triggered.connect(self._on_regen_text)
        m_edit.addAction(a_regen)
        m_edit.addSeparator()
        m_edit.addAction(self.act_settings)

        m_play = mb.addMenu("播放(&P)")
        m_play.addAction(self.act_play)
        m_play.addAction(self.act_stop)
        a_rew = QAction("回到开头", self)
        a_rew.triggered.connect(self._rewind)
        m_play.addAction(a_rew)

        m_view = mb.addMenu("视图(&V)")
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

        m_help = mb.addMenu("帮助(&H)")
        m_help.addAction(self.act_help)
        m_help.addAction(self.act_about)

        # ---------- 工具栏
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        tb.setContextMenuPolicy(Qt.PreventContextMenu)
        self.addToolBar(Qt.TopToolBarArea, tb)
        brand = QLabel("  ♪ 简谱工坊 ")
        brand.setStyleSheet(f"font-size:15px;font-weight:700;color:{ACCENT};padding:0 10px 0 4px;")
        tb.addWidget(brand)
        tb.addSeparator()
        tb.addAction(self.act_open_midi)
        tb.addAction(self.act_open_text)
        tb.addAction(self.act_recognize)
        tb.addSeparator()
        btn_exp = QToolButton()
        btn_exp.setText("导出 ▾")
        btn_exp.setToolTip("导出简谱图片、PDF、SVG、MIDI 或文本")
        btn_exp.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn_exp.setPopupMode(QToolButton.InstantPopup)
        menu_exp = QMenu(btn_exp)
        for a in (self.act_export_png, self.act_export_pdf, self.act_export_svg, self.act_export_midi, self.act_export_text):
            menu_exp.addAction(a)
        btn_exp.setMenu(menu_exp)
        tb.addWidget(btn_exp)
        tb.addSeparator()
        tb.addAction(self.act_settings)
        tb.addAction(self.act_help)
        spacer = QWidget()
        from PySide6.QtWidgets import QSizePolicy
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

    # ================================================================== 事件过滤（缩放 / 居中）
    def eventFilter(self, obj, event):
        try:
            if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
                if self.zoom_combo.currentText() == "适应宽度":
                    QTimer.singleShot(0, self._apply_zoom)
            elif obj is self.scroll.viewport() and event.type() == QEvent.MouseButtonDblClick:
                pass
        except Exception:
            pass
        return super().eventFilter(obj, event)

    # ================================================================== 元信息
    def _sync_info_fields(self):
        self._loading_info = True
        try:
            self.title_edit.setText(self.score.title or "")
            self.author_edit.setText(self.score.author or "")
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
            self.bpm_spin.setValue(max(20.0, min(320.0, float(self.score.bpm or 96))))
        finally:
            self._loading_info = False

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
        bpm = float(self.bpm_spin.value())
        if (title == sc.title and author == sc.author and tonic == sc.tonic and use_flats == sc.use_flats
                and tn == sc.time_num and td == sc.time_den and abs(bpm - float(sc.bpm)) < 1e-6):
            return
        if self.player.playing:
            self._stop_playback()
        sc.title, sc.author = title, author
        sc.tonic, sc.use_flats = tonic, use_flats
        sc.time_num, sc.time_den = tn, td
        sc.bpm = bpm
        self._apply_opts_and_relayout(rebuild_text=True)
        self._update_transport_idle()

    # ================================================================== 音轨列表
    def _rebuild_track_list(self):
        self._track_rebuilding = True
        try:
            self.track_list.clear()
            for i, t in enumerate(self.score.tracks):
                item = QListWidgetItem()
                item.setSizeHint(QSize(0, 54))
                self.track_list.addItem(item)
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(6, 4, 4, 4)
                h.setSpacing(8)
                cb = QCheckBox()
                cb.setChecked(bool(t.selected))
                cb.setToolTip("勾选后参与预览、播放与导出")
                cb.stateChanged.connect(lambda st, idx=i: self._on_track_check(idx, st))
                vb = QVBoxLayout()
                vb.setSpacing(0)
                vb.setContentsMargins(0, 0, 0, 0)
                lb_name = QLabel(t.name or f"音轨 {i + 1}")
                lb_name.setStyleSheet("font-weight:600;color:#E6E6E6;font-size:13px;background:transparent;")
                beats = float(t.end)
                lb_info = QLabel(f"{t.instrument_name} · {len(t.notes)} 个音符 · {beats:g} 拍")
                lb_info.setObjectName("hint")
                lb_info.setStyleSheet("color:#9A9A9A;font-size:11px;background:transparent;")
                vb.addWidget(lb_name)
                vb.addWidget(lb_info)
                btn_lyr = QPushButton("词")
                btn_lyr.setObjectName("ghost")
                btn_lyr.setFixedSize(28, 28)
                btn_lyr.setToolTip("左键：单独编辑该音轨第 1 段歌词（在预览曲谱中该轨音符正下方逐音输入；双击歌词格可一音多字）\n右键：选择第 2/3 段歌词（同一音轨多段词上下排列）或清空本轨歌词")
                btn_lyr.clicked.connect(lambda _c=False, idx=i: self._edit_lyrics(idx, 0))
                btn_lyr.setContextMenuPolicy(Qt.CustomContextMenu)
                btn_lyr.customContextMenuRequested.connect(
                    lambda pos, idx=i, b=btn_lyr: self._show_lyric_verse_menu(idx, b.mapToGlobal(pos)))
                btn_prev = QPushButton("▶")
                btn_prev.setObjectName("ghost")
                btn_prev.setFixedSize(28, 28)
                btn_prev.setToolTip("试听该音轨的音色")
                btn_prev.clicked.connect(lambda _c=False, idx=i: self._preview_track(idx))
                h.addWidget(cb)
                h.addLayout(vb, 1)
                h.addWidget(btn_lyr)
                h.addWidget(btn_prev)
                row.setStyleSheet("background:transparent;")
                self.track_list.setItemWidget(item, row)
        finally:
            self._track_rebuilding = False
        # 列表高度随音轨数量自适应（不留下大片空白）
        n = len(self.score.tracks)
        h = max(64, min(244, n * 58 + 10))
        self.track_list.setMinimumHeight(h)
        self.track_list.setMaximumHeight(h)
        self._update_track_count_label()
        if hasattr(self, "midi_track_combo"):
            self._sync_midi_track_combo()

    def _update_track_count_label(self):
        n = len(self.score.tracks)
        k = sum(1 for t in self.score.tracks if t.selected and t.notes)
        self.lbl_track_count.setText(f"已选 {k} / {n}")

    def _on_track_check(self, idx: int, state: int):
        if self._track_rebuilding:
            return
        if 0 <= idx < len(self.score.tracks):
            checked = (state == Qt.Checked.value if hasattr(Qt.Checked, "value") else int(state) == 2)
            self.score.tracks[idx].selected = bool(checked)
            self._on_tracks_changed()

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

    def _preview_track(self, idx: int):
        if not (0 <= idx < len(self.score.tracks)):
            return
        t = self.score.tracks[idx]
        if t.is_drum:
            self.player.preview_note(0, 38, is_drum=True)
        else:
            pitch = tonic_base_midi(self.score.tonic) + 12
            self.player.preview_note(t.program, min(127, pitch), velocity=100)
        self.status.showMessage(f"试听音轨「{t.name}」：{t.instrument_name}", 3000)

    # ================================================================== 输出模式
    def _on_mode_toggled(self, checked: bool):
        if self._loading_opts:
            return
        if self.radio_choir.isChecked():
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
        _mode_name = {"multi": "多轨分行", "single": "单轨合并", "choir": "合唱总谱"}.get(self.mode, self.mode)
        self.status.showMessage("输出方式：" + _mode_name, 3000)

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
        title = self.score.title or "未命名乐曲"
        kl = key_label(self.score.tonic, self.score.use_flats)
        self.setWindowTitle(f"{APP_NAME} — {title}（{kl} · {self.score.time_num}/{self.score.time_den} · ♩={self.score.bpm:g}）")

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
        """音轨“词”按钮右键菜单：选择编辑第 N 段歌词或清空本轨全部歌词。"""
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        max_v = 1
        for nt in tr.notes:
            try:
                max_v = max(max_v, len(nt.all_lyrics()))
            except Exception:
                pass
        menu = QMenu(self)
        for v in range(max(3, max_v + 1)):
            act = menu.addAction(f"编辑第 {v + 1} 段歌词" + ("（主歌词）" if v == 0 else ""))
            act.triggered.connect(lambda _c=False, idx=track_idx, vv=v: self._edit_lyrics(idx, vv))
        menu.addSeparator()
        act_clr = menu.addAction("清空本轨全部歌词")
        act_clr.triggered.connect(lambda _c=False, idx=track_idx: self._clear_track_lyrics(idx))
        menu.exec(global_pos)

    def _clear_track_lyrics(self, track_idx: int):
        if not (0 <= track_idx < len(self.score.tracks)):
            return
        tr = self.score.tracks[track_idx]
        for nt in tr.notes:
            nt.lyric = ""
            nt.verse_lyrics = []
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
                    nv = max((len(nt.all_lyrics()) if hasattr(nt, "all_lyrics") else 1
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
        # 保留同名音轨的勾选状态
        old_sel = {t.name: t.selected for t in self.score.tracks}
        for t in new_score.tracks:
            if t.name in old_sel:
                t.selected = old_sel[t.name]
        if self.player.playing or self._was_playing:
            self._stop_playback()
        self._clear_selection(clear_beat=False)
        self.score = new_score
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
        dlg = SettingsDialog(self, self.settings)
        if dlg.exec() == QDialog.Accepted:
            vals = dlg.save()
            self._play_highlight = bool(vals.get("play/highlight", True))
            self._play_autoscroll = bool(vals.get("play/autoscroll", True))
            try:
                self._export_scale = float(vals.get(EXPORT_SCALE_KEY, 3.0))
            except Exception:
                self._export_scale = 3.0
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
            "<li>图片识谱：内置离线轻量模型 + 外接 OpenAI 兼容视觉 API</li>"
            "<li>5 套外观预设与丰富排版设置、PNG / PDF / SVG 导出</li>"
            "<li>调用系统内置音源（Microsoft GS Wavetable Synth）预览播放，逐音符高亮</li>"
            "<li>点选音符修改与设定播放起点 · MIDI 键盘按键替换音高 / 实时录制 · 节奏模糊自动对齐</li>"
            "</ul>"
            "<p style='color:#7A8194;font-size:12px;'>简谱排版引擎 · 本地 OCR：RapidOCR(PP-OCRv3) + 几何分析</p>"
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
            export_midi(self.score, path, mode=self.mode, selected_only=True)
        except Exception as e:
            traceback.print_exc()
            QMessageBox.warning(self, "导出失败", f"导出 MIDI 失败：\n{e}")
            return
        mode_txt = {"multi": "多轨（每条音轨一个 MIDI 轨）", "choir": "合唱总谱（按音轨分轨导出）"}.get(self.mode, "单轨（合并所选音轨）")
        self.status.showMessage(f"已导出 MIDI：{path}", 6000)
        QMessageBox.information(self, "导出成功", f"已导出 MIDI（{mode_txt}，{len(sel)} 条音轨参与）：\n{path}")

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

    def _set_play_position(self, beat: float, seek: bool = True):
        try:
            total = max(float(self.score.total_beats), 1e-6)
        except Exception:
            total = 1.0
        b = max(0.0, min(float(beat), total))
        self._resume_beat = b
        self._total_beats = total
        self._last_scroll_target = None
        self._setting_slider = True
        try:
            self.slider.setValue(int(min(1.0, b / total) * 1000))
        finally:
            self._setting_slider = False
        fps = max(20.0, float(self.score.bpm or 96))
        self.lbl_time.setText(f"{_fmt_time(b * 60.0 / fps)} / {_fmt_time(total * 60.0 / fps)}")
        if seek and (self.player.playing or self._was_playing):
            self._was_playing = True
            try:
                if not self.player.play(self.score, b):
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
        self._resume_beat = float(self._sel_box.beat_start)
        if self.player.playing:
            self._set_play_position(self._resume_beat, seek=True)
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
        prog = 0
        if self._midi_recording and 0 <= getattr(self, "_midi_rec_target", -1) < len(self.score.tracks):
            prog = int(self.score.tracks[self._midi_rec_target].program or 0)
        for kind, pitch, vel, _ch, ts in events:
            pitch = int(pitch)
            if kind == "note_on":
                self.player.live_note_on(pitch, int(vel), program=prog)
                if self._midi_recording:
                    b = self._midi_rec_start_beat + max(0.0, ts - self._midi_rec_t0) * bpm / 60.0
                    try:
                        onset = Fraction(b).limit_denominator(960)
                    except Exception:
                        onset = Fraction(round(b * 960), 960)
                    self._midi_active[pitch] = (onset, int(vel))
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
        return float(self._total_beats) * 60.0 / max(20.0, float(self.score.bpm or 96.0))

    def _update_transport_idle(self):
        if self.player.playing or self._was_playing:
            return
        try:
            self._total_beats = float(self.score.total_beats)
        except Exception:
            self._total_beats = 0.0
        if self._resume_beat > self._total_beats:
            self._resume_beat = 0.0
        self._setting_slider = True
        try:
            beat = 0.0 if self._resume_beat <= 0 else self._resume_beat
            self.slider.setValue(int(beat / max(self._total_beats, 1e-6) * 1000))
        finally:
            self._setting_slider = False
        total = self._total_beats * 60.0 / max(20.0, float(self.score.bpm or 96.0))
        cur = self._resume_beat * 60.0 / max(20.0, float(self.score.bpm or 96.0))
        self.lbl_time.setText(f"{_fmt_time(cur)} / {_fmt_time(total)}")

    def _toggle_play(self):
        if self.player.playing:
            beat = self.player.current_beat()
            if beat is not None:
                self._resume_beat = float(beat)
            self._was_playing = False
            self.player.stop()
            self._tick_timer.stop()
            self._set_play_button(False)
            self.canvas.clear_beat()
            self._last_scroll_target = None
            self.status.showMessage(f"已暂停于 {_fmt_time(self._resume_beat * 60.0 / max(20.0, float(self.score.bpm or 96.0)))}", 2500)
            return
        ok_tracks = [t for t in self.score.tracks if t.selected and t.notes]
        if not ok_tracks:
            QMessageBox.information(self, "播放", "没有可播放的音轨。请先在左侧勾选至少一条音轨。")
            return
        total = float(self.score.total_beats)
        if total <= 0:
            QMessageBox.information(self, "播放", "乐谱里没有音符。")
            return
        if self._resume_beat >= total - 1e-6 or self._resume_beat < 0:
            self._resume_beat = 0.0
        try:
            ok = self.player.play(self.score, self._resume_beat)
        except Exception as e:
            QMessageBox.warning(self, "播放失败", f"无法打开系统 MIDI 音源：\n{e}\n\n请在播放栏右侧尝试切换“音源”，或确认系统已启用 Microsoft GS Wavetable Synth。")
            return
        if not ok:
            QMessageBox.information(self, "播放", "没有可播放的音符。")
            return
        self._total_beats = total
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
        self._last_scroll_target = None
        self._set_play_button(False)
        self.canvas.clear_beat()
        self._update_transport_idle()
        self.status.showMessage("已停止", 2000)

    def _rewind(self):
        if self.player.playing:
            self._total_beats = float(self.score.total_beats)
            self._resume_beat = 0.0
            self._last_scroll_target = None
            try:
                if not self.player.play(self.score, 0.0):
                    self._finish_playback()
            except Exception:
                self._finish_playback()
            self._show_beat(0.0)
            return
        self._resume_beat = 0.0
        self._last_scroll_target = None
        self.canvas.clear_beat()
        self.scroll.verticalScrollBar().setValue(0)
        self._update_transport_idle()

    def _finish_playback(self):
        self._tick_timer.stop()
        self._was_playing = False
        self._resume_beat = 0.0
        self._last_scroll_target = None
        self._set_play_button(False)
        self.canvas.clear_beat()
        self._update_transport_idle()
        self.status.showMessage("播放完毕", 3000)

    def _on_tick(self):
        if self._was_playing and not self.player.playing:
            self._finish_playback()
            return
        beat = self.player.current_beat()
        if beat is None:
            return
        total = max(self._total_beats, 1e-6)
        if beat >= total:
            beat = total
        if self._play_highlight:
            self._show_beat(beat)
        elif self._play_autoscroll:
            self._auto_scroll(beat)
        if not self._seeking:
            self._setting_slider = True
            try:
                self.slider.setValue(int(min(1.0, beat / total) * 1000))
            finally:
                self._setting_slider = False
        fps = max(20.0, float(self.score.bpm or 96.0))
        self.lbl_time.setText(f"{_fmt_time(beat * 60.0 / fps)} / {_fmt_time(total * 60.0 / fps)}")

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
        total = max(self._total_beats, 1e-6)
        fps = max(20.0, float(self.score.bpm or 96.0))
        beat = v / 1000.0 * total
        self.lbl_time.setText(f"{_fmt_time(beat * 60.0 / fps)} / {_fmt_time(total * 60.0 / fps)}")

    def _on_slider_released(self):
        self._seeking = False
        v = self.slider.value()
        total = max(self._total_beats, 1e-6)
        beat = v / 1000.0 * total
        if self.player.playing or self._was_playing:
            self._resume_beat = beat
            self._last_scroll_target = None
            try:
                if not self.player.play(self.score, beat):
                    self._finish_playback()
            except Exception:
                self._finish_playback()
            self._show_beat(beat)
        else:
            self._resume_beat = beat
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