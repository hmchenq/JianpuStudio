# -*- coding: utf-8 -*-
"""对话框：图片识谱、设置、使用说明。"""
from __future__ import annotations

import os
import tempfile
import threading

from PySide6.QtCore import Qt, QSettings, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QScrollArea,
                               QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QSpinBox, QTabWidget,
                               QTextBrowser, QVBoxLayout, QWidget)

from . import APP_EN_NAME, APP_NAME, __version__, create_qsettings
from .entry_keys import (DEFAULT_ENTRY_KEYS, ENTRY_ACTION_HINTS, ENTRY_ACTION_LABELS, ENTRY_ACTION_ORDER,
                         key_event_token, load_entry_keys, pretty_key, save_entry_keys)
from .jianpu_text import JianpuParseError, parse_jianpu_text
from .model import (CUSTOM_INSTRUMENTS_KEY, format_custom_instruments, load_custom_instruments,
                    parse_custom_instruments)
from .ocr_api import check_connection, recognize_api
from .ocr_common import RecognizeResult
from .ocr_local import (OCR_CLS_KEY, OCR_DET_KEY, OCR_REC_KEY, RecognizeError, describe_local_ocr_config,
                        recognize_local, test_local_ocr_engine, validate_local_ocr_paths)

API_BASE_KEY = "api/base_url"
API_KEY_KEY = "api/api_key"
API_MODEL_KEY = "api/model"
API_TIMEOUT_KEY = "api/timeout"
EXPORT_SCALE_KEY = "export/png_scale"

_IMG_FILTER = "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)"


class RecognizeDialog(QDialog):
    """图片识谱对话框：本地离线模型 / 外接 OpenAI 兼容视觉模型。"""

    sig_progress = Signal(str)
    sig_done = Signal(object)
    sig_fail = Signal(str)

    def __init__(self, parent=None, image_path: str | None = None, settings: QSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle("识别图片简谱")
        self.setModal(True)
        self.resize(920, 860)
        self.setMinimumWidth(880)
        self.settings = settings or create_qsettings()
        self.image_path: str | None = None
        self.result: RecognizeResult | None = None
        self.final_score = None
        self._running = False
        self._closed = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # ---------------- ① 选择图片
        g1 = QGroupBox("① 选择简谱图片")
        l1 = QVBoxLayout(g1)
        l1.setSpacing(8)
        row = QHBoxLayout()
        self.btn_pick = QPushButton("选择图片…")
        self.btn_pick.clicked.connect(self._pick_image)
        self.btn_paste = QPushButton("粘贴剪贴板图片")
        self.btn_paste.clicked.connect(self._paste_image)
        self.lbl_path = QLabel("尚未选择图片")
        self.lbl_path.setObjectName("hint")
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.btn_pick)
        row.addWidget(self.btn_paste)
        row.addWidget(self.lbl_path, 1)
        l1.addLayout(row)

        mid = QHBoxLayout()
        mid.setSpacing(12)
        self.lbl_img = QLabel("图片预览")
        self.lbl_img.setAlignment(Qt.AlignCenter)
        self.lbl_img.setFixedSize(310, 236)
        self.lbl_img.setStyleSheet("background:#1A1A1A;border:1px solid #333333;border-radius:0px;color:#8A8A8A;")
        mid.addWidget(self.lbl_img, 0, Qt.AlignTop)

        right = QVBoxLayout()
        right.setSpacing(8)
        eng_title = QLabel("② 选择识别引擎")
        eng_title.setObjectName("sectionTitle")
        right.addWidget(eng_title)
        self.radio_local = QRadioButton("本地模型（离线，内置或自定义本地 OCR 小模型）")
        self.radio_api = QRadioButton("外接视觉模型（OpenAI 兼容 API）")
        self.radio_local.setChecked(True)
        self._eng_group = QButtonGroup(self)
        self._eng_group.addButton(self.radio_local)
        self._eng_group.addButton(self.radio_api)
        right.addWidget(self.radio_local)
        self.lbl_local_hint = QLabel("适合清晰的印刷/电子版简谱（白底或深底均可）：识别标题、作者、调号、拍号、速度与单声部旋律，"
                                     "支持减时线、附点、八度点、和弦；上下叠写的多声部行会被跳过。照片、手写谱建议用外接模型。\n"
                                     + describe_local_ocr_config()
                                     + "\n可在“设置 → 本地 OCR 模型”中按路径切换为其它 RapidOCR 兼容的本地 ONNX 小模型。\n"
                                     "本地 OCR：RapidOCR（PP-OCRv3，Apache-2.0）；模型权重版权归百度及/或 PaddleOCR 权利方所有。")
        self.lbl_local_hint.setWordWrap(True)
        self.lbl_local_hint.setObjectName("hint")
        right.addWidget(self.lbl_local_hint)
        right.addWidget(self.radio_api)

        self.api_box = QWidget()
        fl = QFormLayout(self.api_box)
        fl.setContentsMargins(0, 2, 0, 0)
        fl.setSpacing(6)
        self.ed_base = QLineEdit()
        self.ed_base.setPlaceholderText("例如 https://api.openai.com/v1")
        self.ed_base.setText(str(self.settings.value(API_BASE_KEY, "") or ""))
        self.ed_key = QLineEdit()
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText("sk-…（本地推理服务可留空）")
        self.ed_key.setText(str(self.settings.value(API_KEY_KEY, "") or ""))
        self.ed_model = QLineEdit()
        self.ed_model.setPlaceholderText("需支持图片输入，例如 gpt-4o、qwen-vl-max、glm-4v-plus")
        self.ed_model.setText(str(self.settings.value(API_MODEL_KEY, "") or ""))
        fl.addRow("Base URL", self.ed_base)
        fl.addRow("API Key", self.ed_key)
        fl.addRow("模型名", self.ed_model)
        rowt = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self._test_api)
        self.lbl_test = QLabel("")
        self.lbl_test.setObjectName("hint")
        self.lbl_test.setWordWrap(True)
        rowt.addWidget(self.btn_test)
        rowt.addWidget(self.lbl_test, 1)
        fl.addRow("", rowt)
        right.addWidget(self.api_box)
        right.addWidget(self._api_hint_label())
        right.addStretch(1)

        mid.addLayout(right, 1)
        l1.addLayout(mid)
        root.addWidget(g1)

        # ---------------- ③ 结果
        g2 = QGroupBox("③ 识别结果（可直接在此修正，再应用到乐谱）")
        l2 = QVBoxLayout(g2)
        l2.setSpacing(6)
        self.ed_result = QPlainTextEdit()
        self.ed_result.setPlaceholderText("点击“开始识别”后，这里会显示转写出的简谱文本（标题 / 作者 / 调号 / 拍号 / 速度 + 各行简谱）。")
        f = QFont("Microsoft YaHei UI")
        f.setPointSize(10)
        self.ed_result.setFont(f)
        self.ed_result.setMinimumHeight(120)
        self.ed_result.textChanged.connect(self._on_result_edited)
        l2.addWidget(self.ed_result, 1)
        self.lbl_log = QLabel("　")
        self.lbl_log.setObjectName("hint")
        self.lbl_log.setWordWrap(True)
        l2.addWidget(self.lbl_log)
        root.addWidget(g2, 1)

        # ---------------- 底部
        bottom = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(120)
        self.progress.hide()
        self.lbl_status = QLabel("请选择一张简谱图片")
        self.lbl_status.setObjectName("hint")
        bottom.addWidget(self.progress)
        bottom.addWidget(self.lbl_status, 1)
        self.btn_start = QPushButton("开始识别")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self._start)
        bottom.addWidget(self.btn_start)
        self.btn_apply = QPushButton("应用到乐谱")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._apply)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.reject)
        bottom.addWidget(self.btn_apply)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self.sig_progress.connect(self._on_progress)
        self.sig_done.connect(self._on_done)
        self.sig_fail.connect(self._on_fail)
        self.radio_api.toggled.connect(self._update_engine_ui)
        self._update_engine_ui()
        if image_path:
            self.set_image(image_path)

    def _api_hint_label(self) -> QLabel:
        lb = QLabel("示例：OpenAI  api.openai.com/v1 · gpt-4o ｜ 通义千问  dashscope.aliyuncs.com/compatible-mode/v1 · qwen-vl-max ｜ "
                    "智谱  open.bigmodel.cn/api/paas/v4 · glm-4v-plus ｜ 硅基流动  api.siliconflow.cn/v1 · Qwen2.5-VL-72B-Instruct ｜ "
                    "也可填本地 Ollama / vLLM 地址。以上参数可在“设置”中预先保存。")
        lb.setWordWrap(True)
        lb.setObjectName("hint")
        return lb

    # ------------------------------------------------------------------ 引擎切换
    def _update_engine_ui(self, *_):
        api = self.radio_api.isChecked()
        self.api_box.setEnabled(api)
        self.btn_test.setEnabled(api)

    # ------------------------------------------------------------------ 图片
    def _pick_image(self):
        start_dir = str(self.settings.value("last_dir/image", "") or os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "选择简谱图片", start_dir, _IMG_FILTER)
        if path:
            self.settings.setValue("last_dir/image", os.path.dirname(path))
            self.set_image(path)

    def _paste_image(self):
        cb = QApplication.clipboard()
        img = cb.image() if cb is not None else None
        if img is None or img.isNull():
            QMessageBox.information(self, "粘贴剪贴板图片", "剪贴板里没有图片。请先截图或复制一张简谱图片。")
            return
        d = os.path.join(tempfile.gettempdir(), "JianpuStudio_ui")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "clipboard.png")
        if not img.save(p, "PNG"):
            QMessageBox.warning(self, "粘贴剪贴板图片", "无法保存剪贴板图片。")
            return
        self.set_image(p)

    def set_image(self, path: str):
        if not os.path.exists(path):
            return
        self.image_path = path
        self.lbl_path.setText(path)
        self.lbl_path.setToolTip(path)
        pix = QPixmap(path)
        if pix.isNull():
            self.lbl_img.setPixmap(QPixmap())
            self.lbl_img.setText("无法预览此图片")
        else:
            self.lbl_img.setText("")
            shown = pix.scaled(self.lbl_img.size() - self.lbl_img.size() * 0.04,
                               Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.lbl_img.setPixmap(shown)
        self.lbl_status.setText("图片已就绪，点击底部“开始识别”。")
        self.lbl_status.setStyleSheet("")

    # ------------------------------------------------------------------ 识别
    def _test_api(self):
        self.lbl_test.setStyleSheet("color:#7A8194;")
        self.lbl_test.setText("正在测试连接…")
        QApplication.processEvents()
        ok, msg = check_connection(self.ed_base.text(), self.ed_key.text(), timeout=12.0)
        self.lbl_test.setStyleSheet("color:#0E9F6E;" if ok else "color:#DC2626;")
        self.lbl_test.setText(msg)

    def _start(self):
        if self._running:
            return
        if not self.image_path or not os.path.exists(self.image_path):
            QMessageBox.information(self, "识别图片简谱", "请先选择一张简谱图片。")
            return
        use_api = self.radio_api.isChecked()
        base = self.ed_base.text().strip()
        key = self.ed_key.text().strip()
        model = self.ed_model.text().strip()
        try:
            timeout = float(self.settings.value(API_TIMEOUT_KEY, 120) or 120)
        except Exception:
            timeout = 120.0
        if use_api:
            if not base or not model:
                QMessageBox.information(self, "外接视觉模型", "请填写 Base URL 与模型名（可在主界面“设置”里预先保存）。")
                return
            # 记住本次填写
            self.settings.setValue(API_BASE_KEY, base)
            self.settings.setValue(API_KEY_KEY, key)
            self.settings.setValue(API_MODEL_KEY, model)
        self._running = True
        self._set_busy(True)
        path = self.image_path

        def work():
            try:
                cb = lambda m: self.sig_progress.emit(str(m))
                if use_api:
                    r = recognize_api(path, base, key, model, timeout=timeout, progress=cb)
                else:
                    r = recognize_local(path, progress=cb)
                if not self._closed:
                    self.sig_done.emit(r)
            except RecognizeError as e:
                if not self._closed:
                    self.sig_fail.emit(str(e))
            except Exception as e:  # 未预料的错误也友好提示
                if not self._closed:
                    self.sig_fail.emit(f"识别过程中出错：{type(e).__name__}: {e}")

        threading.Thread(target=work, daemon=True, name="ocr-worker").start()

    def _set_busy(self, busy: bool):
        self._running = busy
        self.progress.setVisible(busy)
        for w in (self.btn_pick, self.btn_paste, self.radio_local, self.radio_api, self.btn_test, self.btn_start):
            w.setEnabled(not busy)
        self.btn_start.setText("识别中…" if busy else "开始识别")
        if busy:
            self.ed_result.setReadOnly(True)
            self.lbl_status.setStyleSheet("color:#4F46E5;")
            self.btn_apply.setEnabled(False)

    def _on_progress(self, msg: str):
        self.lbl_status.setText(msg)

    def _on_done(self, res: RecognizeResult):
        self._running = False
        self._set_busy(False)
        self.ed_result.setReadOnly(False)
        self.result = res
        self.ed_result.setPlainText(res.to_dsl())
        self.lbl_log.setText("　".join(res.log))
        self.lbl_log.setStyleSheet("")
        self.lbl_status.setStyleSheet("color:#0E9F6E;")
        self.lbl_status.setText("识别完成，请核对下方文本，可手动修改后点击“应用到乐谱”。")
        self.btn_apply.setEnabled(bool(self.ed_result.toPlainText().strip()))

    def _on_fail(self, msg: str):
        self._running = False
        self._set_busy(False)
        self.ed_result.setReadOnly(False)
        self.lbl_status.setStyleSheet("color:#DC2626;")
        self.lbl_status.setText("识别失败")
        self.lbl_log.setStyleSheet("color:#DC2626;")
        self.lbl_log.setText(msg)

    def _on_result_edited(self):
        if not self._running:
            self.btn_apply.setEnabled(bool(self.ed_result.toPlainText().strip()))

    def _apply(self):
        text = self.ed_result.toPlainText().strip()
        if not text:
            return
        try:
            score = parse_jianpu_text(text)
        except JianpuParseError as e:
            self.lbl_status.setStyleSheet("color:#DC2626;")
            self.lbl_status.setText(f"简谱文本有误，无法应用：{e}")
            return
        except Exception as e:
            self.lbl_status.setStyleSheet("color:#DC2626;")
            self.lbl_status.setText(f"简谱文本无法解析：{e}")
            return
        self.final_score = score
        self.accept()

    def reject(self):
        if self._running:
            ret = QMessageBox.question(self, "正在识别", "识别仍在进行，确定要放弃并关闭吗？",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ret != QMessageBox.Yes:
                return
            self._closed = True
            self._running = False
        super().reject()


class KeyRecordButton(QPushButton):
    """按键录制按钮：点击后进入录制状态，按下任意键即可捕获为按键字符串（Esc 取消）。"""

    captured = Signal(str)

    def __init__(self, token: str, parent=None):
        super().__init__(parent)
        self._token = str(token or "")
        self.setCheckable(True)
        self.setMinimumWidth(118)
        self.setToolTip("点击后按下想要的按键（可带 Ctrl / Alt）；按 Esc 取消录制")
        self._refresh_text()
        self.clicked.connect(self._on_clicked)
        self.toggled.connect(self._on_toggled)

    def token(self) -> str:
        return self._token

    def set_token(self, token: str):
        self._token = str(token or "")
        if not self.isChecked():
            self._refresh_text()

    def _refresh_text(self):
        self.setText(pretty_key(self._token) or "未设置")

    def _on_clicked(self, checked: bool):
        if checked:
            self.setText("请按键…（Esc 取消）")
            self.setFocus(Qt.OtherFocusReason)
            self.grabKeyboard()

    def _on_toggled(self, checked: bool):
        if not checked:
            self.releaseKeyboard()
            if self.text().startswith("请按键"):
                self._refresh_text()

    def keyPressEvent(self, event):
        if not self.isChecked():
            super().keyPressEvent(event)
            return
        if event.isAutoRepeat():
            event.accept()
            return
        tok = key_event_token(event)
        event.accept()
        if tok == "Esc" or not tok:
            self.setChecked(False)
            self.captured.emit("")
            return
        old = self._token
        self._token = tok
        self.setChecked(False)
        self._refresh_text()
        self.captured.emit(tok)

    def focusOutEvent(self, event):
        if self.isChecked():
            self.setChecked(False)
        super().focusOutEvent(event)


class StaffTrackDialog(QDialog):
    """单条音轨的五线谱设置：谱号（自动/高音/低音/中音）、同谱表组、大谱表组。"""

    def __init__(self, parent=None, track=None, staff_parts: list[str] | None = None,
                 grand_parts: list[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("五线谱设置 · " + (getattr(track, "name", "") or "音轨"))
        self.setModal(True)
        self.setMinimumWidth(460)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        tip = QLabel("这些设置只影响“五线谱总谱”输出方式，不改变简谱、音轨数据、播放与 MIDI 导出。\n"
                     "同谱表/大谱表通过“组名”关联：相邻音轨填写相同组名才会合并。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        root.addWidget(tip)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        self.cb_clef = QComboBox()
        self.cb_clef.addItem("自动（按音域选择高音 / 低音谱号）", "auto")
        self.cb_clef.addItem("高音谱号（G 谱号）", "treble")
        self.cb_clef.addItem("低音谱号（F 谱号）", "bass")
        self.cb_clef.addItem("中音谱号（C 谱号）", "alto")
        cur_clef = str(getattr(track, "staff_clef", "auto") or "auto")
        idx = self.cb_clef.findData(cur_clef)
        self.cb_clef.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow("谱号", self.cb_clef)
        self.cb_staff_part = QComboBox()
        self.cb_staff_part.setEditable(True)
        self.cb_staff_part.addItem("")
        for p in sorted(set(x for x in (staff_parts or []) if x)):
            if self.cb_staff_part.findText(p) < 0:
                self.cb_staff_part.addItem(p)
        self.cb_staff_part.setCurrentText(str(getattr(track, "staff_part", "") or ""))
        self.cb_staff_part.lineEdit().setPlaceholderText("留空 = 独立谱表；如 S1 / 弦乐组")
        form.addRow("同谱表组", self.cb_staff_part)
        self.cb_grand_part = QComboBox()
        self.cb_grand_part.setEditable(True)
        self.cb_grand_part.addItem("")
        for p in sorted(set(x for x in (grand_parts or []) if x)):
            if self.cb_grand_part.findText(p) < 0:
                self.cb_grand_part.addItem(p)
        self.cb_grand_part.setCurrentText(str(getattr(track, "grand_part", "") or ""))
        self.cb_grand_part.lineEdit().setPlaceholderText("留空 = 不用大谱表；如 P1（钢琴右手+左手）")
        form.addRow("大谱表组", self.cb_grand_part)
        root.addLayout(form)
        hint = QLabel("· 谱号：可选自动 / 高音 / 低音 / 中音谱号；中音谱号（C 谱号）以第三线为中央 C。\n"
                      "· 同谱表：相邻且同组的音轨合并到同一张五线谱，多个声部用符干上/下区分，歌词按轨分行。\n"
                      "· 大谱表：相邻且同组的谱表默认用左侧花括号连接并共用贯穿小节线（如钢琴右手高音谱表 + 左手低音谱表）；"
                      "若在音轨行“括号”下拉中显式选择方括号 / 花括号，则按所选样式绘制。\n"
                      "· 括号样式复用简谱版（方括号 / 花括号 / 不括），仅至少两张谱表的组才画系统括号。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        root.addWidget(hint)
        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确定")
        btn_ok.setObjectName("primary")
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        root.addLayout(btns)

    def values(self) -> tuple[str, str, str]:
        clef = str(self.cb_clef.currentData() or "auto")
        if clef not in ("auto", "treble", "bass", "alto"):
            clef = "auto"
        return (clef,
                (self.cb_staff_part.currentText() or "").strip(),
                (self.cb_grand_part.currentText() or "").strip())


class SettingsDialog(QDialog):
    """设置：常规（外接视觉模型接口 / 导出 / 播放）+ 简谱输入按键 + MIDI 音色 + 本地 OCR。"""

    def __init__(self, parent=None, settings: QSettings | None = None,
                 tracks: list | None = None, devices: list | None = None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setModal(True)
        self.resize(760, 720)
        self.setMinimumWidth(640)
        self.settings = settings or create_qsettings()
        self._keys = load_entry_keys(self.settings)
        self._key_btns: dict[str, KeyRecordButton] = {}
        self._tracks = list(tracks or [])
        self._devices = list(devices or [])
        self._track_port_combos: list[QComboBox] = []
        self._track_chan_combos: list[QComboBox] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # ================= 页签 1：常规（可滚动，容纳识别模型/本地 OCR/导出/播放）
        tab_gen = QWidget()
        lg_outer = QVBoxLayout(tab_gen)
        lg_outer.setContentsMargins(0, 0, 0, 0)
        lg_outer.setSpacing(0)
        _gen_scroll = QScrollArea()
        _gen_scroll.setWidgetResizable(True)
        _gen_scroll.setFrameShape(QFrame.NoFrame)
        _gen_holder = QWidget()
        lg = QVBoxLayout(_gen_holder)
        lg.setContentsMargins(10, 10, 10, 10)
        lg.setSpacing(10)
        _gen_scroll.setWidget(_gen_holder)
        lg_outer.addWidget(_gen_scroll)
        g_api = QGroupBox("图片识别 · 外接视觉模型（OpenAI 兼容接口）")
        lv = QVBoxLayout(g_api)
        lv.setSpacing(8)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        self.ed_base = QLineEdit(str(self.settings.value(API_BASE_KEY, "") or ""))
        self.ed_base.setPlaceholderText("https://api.openai.com/v1")
        self.ed_key = QLineEdit(str(self.settings.value(API_KEY_KEY, "") or ""))
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText("sk-…（本地推理服务可留空）")
        self._key_row = QWidget()
        kr = QHBoxLayout(self._key_row)
        kr.setContentsMargins(0, 0, 0, 0)
        kr.setSpacing(6)
        kr.addWidget(self.ed_key, 1)
        self.cb_show_key = QCheckBox("显示")
        self.cb_show_key.toggled.connect(lambda on: self.ed_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        kr.addWidget(self.cb_show_key)
        self.ed_model = QLineEdit(str(self.settings.value(API_MODEL_KEY, "") or ""))
        self.ed_model.setPlaceholderText("gpt-4o / qwen-vl-max / glm-4v-plus …")
        self.sp_timeout = QSpinBox()
        self.sp_timeout.setRange(15, 600)
        self.sp_timeout.setSuffix(" 秒")
        try:
            self.sp_timeout.setValue(int(self.settings.value(API_TIMEOUT_KEY, 120) or 120))
        except Exception:
            self.sp_timeout.setValue(120)
        form.addRow("Base URL", self.ed_base)
        form.addRow("API Key", self._key_row)
        form.addRow("模型名", self.ed_model)
        form.addRow("超时时间", self.sp_timeout)
        lv.addLayout(form)
        rowt = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self._test)
        self.lbl_test = QLabel("")
        self.lbl_test.setWordWrap(True)
        self.lbl_test.setObjectName("hint")
        rowt.addWidget(self.btn_test)
        rowt.addWidget(self.lbl_test, 1)
        lv.addLayout(rowt)
        hint = QLabel("填写后点击“保存”。之后在“识别图片”中选“外接视觉模型”即可使用。\n"
                      "常用示例：OpenAI  https://api.openai.com/v1 · gpt-4o ｜ 通义千问  https://dashscope.aliyuncs.com/compatible-mode/v1 · qwen-vl-max ｜ "
                      "智谱  https://open.bigmodel.cn/api/paas/v4 · glm-4v-plus ｜ 硅基流动  https://api.siliconflow.cn/v1 · Qwen/Qwen2.5-VL-72B-Instruct ｜ "
                      "字节方舟  https://ark.cn-beijing.volces.com/api/v3 · 你开通的视觉模型接入点 ID。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lv.addWidget(hint)
        lg.addWidget(g_api)

        g_exp = QGroupBox("导出")
        fe = QFormLayout(g_exp)
        self.cb_scale = QComboBox()
        self.cb_scale.addItem("2×（约 190 dpi，文件较小）", 2.0)
        self.cb_scale.addItem("3×（约 290 dpi，推荐）", 3.0)
        self.cb_scale.addItem("4×（约 380 dpi，超清）", 4.0)
        try:
            cur = float(self.settings.value(EXPORT_SCALE_KEY, 3.0) or 3.0)
        except Exception:
            cur = 3.0
        for i in range(self.cb_scale.count()):
            if abs(float(self.cb_scale.itemData(i)) - cur) < 0.01:
                self.cb_scale.setCurrentIndex(i)
        fe.addRow("PNG 图片清晰度", self.cb_scale)
        lg.addWidget(g_exp)

        g_play = QGroupBox("播放")
        fp = QFormLayout(g_play)
        self.cb_hl = QCheckBox("播放时高亮当前音符/和弦")
        self.cb_hl.setChecked(bool(self.settings.value("play/highlight", True, type=bool)))
        self.cb_scroll = QCheckBox("播放时自动翻页跟随")
        self.cb_scroll.setChecked(bool(self.settings.value("play/autoscroll", True, type=bool)))
        fp.addRow(self.cb_hl)
        fp.addRow(self.cb_scroll)
        lg.addWidget(g_play)
        lg.addStretch(1)
        self.tabs.addTab(tab_gen, "  常规  ")

        # ================= 页签 2：简谱输入按键
        tab_keys = QWidget()
        lk = QVBoxLayout(tab_keys)
        lk.setContentsMargins(10, 10, 10, 10)
        lk.setSpacing(8)
        tip = QLabel("在“简谱预览”开启键盘输入后使用。数字 1-7 直接输入四分音符、0 为休止（固定键，不可改）；"
                     "其余动作可点击右侧按钮后按下想要的按键（可带 Ctrl / Alt，Esc 取消）。"
                     "同一按键冲突时会自动与占用它的动作互换。")
        tip.setWordWrap(True)
        tip.setObjectName("hint")
        lk.addWidget(tip)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        holder = QWidget()
        fh = QFormLayout(holder)
        fh.setContentsMargins(4, 4, 8, 4)
        fh.setHorizontalSpacing(12)
        fh.setVerticalSpacing(8)
        for act in ENTRY_ACTION_ORDER:
            row_w = QWidget()
            # 行高至少容纳“动作名称 + 两行说明”，避免自动换行的说明文字被下一行截断
            row_w.setMinimumHeight(54)
            rv = QVBoxLayout(row_w)
            rv.setContentsMargins(0, 2, 0, 2)
            rv.setSpacing(2)
            lab = QLabel(ENTRY_ACTION_LABELS.get(act, act))
            lab.setStyleSheet("font-weight:600;")
            hnt = QLabel(ENTRY_ACTION_HINTS.get(act, ""))
            hnt.setObjectName("hint")
            hnt.setStyleSheet("font-size:11px;")
            hnt.setWordWrap(True)
            rv.addWidget(lab)
            rv.addWidget(hnt)
            btn = KeyRecordButton(self._keys.get(act, ""))
            btn.setMinimumHeight(38)
            btn.captured.connect(lambda tok, a=act: self._on_key_captured(a, tok))
            self._key_btns[act] = btn
            fh.addRow(row_w, btn)
        sc.setWidget(holder)
        lk.addWidget(sc, 1)
        row_k = QHBoxLayout()
        self.lbl_key_msg = QLabel("")
        self.lbl_key_msg.setObjectName("hint")
        self.lbl_key_msg.setWordWrap(True)
        self.btn_key_default = QPushButton("恢复默认按键")
        self.btn_key_default.clicked.connect(self._reset_keys)
        row_k.addWidget(self.lbl_key_msg, 1)
        row_k.addWidget(self.btn_key_default)
        lk.addLayout(row_k)
        self.tabs.addTab(tab_keys, "  简谱输入按键  ")

        # ================= 页签 3：MIDI 音色（自定义音色库 + 每轨端口/通道）
        tab_midi = QWidget()
        lm = QVBoxLayout(tab_midi)
        lm.setContentsMargins(10, 10, 10, 10)
        lm.setSpacing(10)
        g_tr = QGroupBox("每轨 MIDI 输出端口与通道（默认自动，一般无需修改）")
        ltr = QVBoxLayout(g_tr)
        ltr.setSpacing(6)
        if not self._tracks:
            lab_no_tr = QLabel("当前乐谱没有音轨。")
            lab_no_tr.setObjectName("hint")
            ltr.addWidget(lab_no_tr)
        else:
            form_tr = QFormLayout()
            form_tr.setHorizontalSpacing(12)
            form_tr.setVerticalSpacing(6)
            dev_names = [name for _did, name in self._devices]
            for tr in self._tracks:
                cb_port = QComboBox()
                cb_port.addItem("跟随全局播放设备（默认）", "")
                seen_names = set()
                for nm in dev_names:
                    if nm and nm not in seen_names:
                        cb_port.addItem(nm, nm)
                        seen_names.add(nm)
                cur_port = str(getattr(tr, "midi_port", "") or "").strip()
                if cur_port and cur_port not in seen_names:
                    cb_port.addItem(cur_port, cur_port)
                if cur_port:
                    idx = cb_port.findData(cur_port)
                    if idx >= 0:
                        cb_port.setCurrentIndex(idx)
                cb_ch = QComboBox()
                cb_ch.addItem("自动分配", -1)
                for ch in range(16):
                    cb_ch.addItem(f"通道 {ch + 1}" + ("（GM 打击乐）" if ch == 9 else ""), ch)
                cur_ch = int(getattr(tr, "midi_channel", -1) or -1)
                idxc = cb_ch.findData(cur_ch)
                cb_ch.setCurrentIndex(idxc if idxc >= 0 else 0)
                self._track_port_combos.append(cb_port)
                self._track_chan_combos.append(cb_ch)
                row_w = QWidget()
                row_l = QHBoxLayout(row_w)
                row_l.setContentsMargins(0, 0, 0, 0)
                row_l.setSpacing(6)
                row_l.addWidget(cb_port, 1)
                row_l.addWidget(cb_ch, 0)
                form_tr.addRow(tr.name, row_w)
            ltr.addLayout(form_tr)
        hint_tr = QLabel("端口可把某条音轨单独送到外接 MIDI 设备/虚拟乐器（如 Kontakt 等宿主端口）；"
                         "通道留“自动分配”时会在同一端口内自动避开冲突。")
        hint_tr.setObjectName("hint")
        hint_tr.setWordWrap(True)
        ltr.addWidget(hint_tr)
        lm.addWidget(g_tr)

        g_lib = QGroupBox("自定义音色库（供音轨音色下拉选择，可写 Kontakt / 外部音源音色）")
        ll = QVBoxLayout(g_lib)
        ll.setSpacing(6)
        self.ed_custom = QPlainTextEdit()
        self.ed_custom.setPlaceholderText("每行一个：名称 = 音色号（0-127）\n"
                                          "或：名称 = BankMSB:Program\n"
                                          "或：名称 = BankMSB:BankLSB:Program\n"
                                          "例：交响弦乐 = 0:48\n"
                                          "例：Kontakt 长笛 = 0:0:73")
        self.ed_custom.setPlainText(format_custom_instruments(load_custom_instruments(self.settings)))
        self.ed_custom.setMinimumHeight(150)
        ll.addWidget(self.ed_custom, 1)
        hint_lib = QLabel("编号为 MIDI 标准 0 基：Program 0-127（即 GM 音色号 = 显示编号 − 1）；"
                          "带 Bank 时会先发送 CC0/CC32（Bank Select）再发送 Program Change，"
                          "适合外部音源 / 采样器里按音色库切换的音色。以 # 开头的行为注释。")
        hint_lib.setObjectName("hint")
        hint_lib.setWordWrap(True)
        ll.addWidget(hint_lib)
        lm.addWidget(g_lib, 1)
        self.tabs.addTab(tab_midi, "  MIDI 音色  ")

        # ================= 本地 OCR 小模型（按路径切换）——并入“常规”页签，保持原有 3 个页签结构
        g_ocr = QGroupBox("本地 OCR 模型文件（RapidOCR 兼容 ONNX）")
        fo = QVBoxLayout(g_ocr)
        fo.setSpacing(8)
        self.ed_ocr_det = QLineEdit(str(self.settings.value(OCR_DET_KEY, "") or ""))
        self.ed_ocr_det.setPlaceholderText("留空 = 内置 PP-OCRv3 文字检测模型（*.onnx 路径）")
        self.ed_ocr_rec = QLineEdit(str(self.settings.value(OCR_REC_KEY, "") or ""))
        self.ed_ocr_rec.setPlaceholderText("留空 = 内置 PP-OCRv3 文字识别模型（*.onnx 路径）")
        self.ed_ocr_cls = QLineEdit(str(self.settings.value(OCR_CLS_KEY, "") or ""))
        self.ed_ocr_cls.setPlaceholderText("留空 = 内置方向分类模型（*.onnx 路径，可留空）")

        def _ocr_path_row(edit: QLineEdit) -> QWidget:
            w = QWidget()
            hb = QHBoxLayout(w)
            hb.setContentsMargins(0, 0, 0, 0)
            hb.setSpacing(6)
            hb.addWidget(edit, 1)
            btn = QPushButton("浏览…")
            btn.clicked.connect(lambda _c=False, e=edit: self._browse_ocr_model(e))
            hb.addWidget(btn)
            btn_clr = QPushButton("清除")
            btn_clr.clicked.connect(lambda _c=False, e=edit: e.clear())
            hb.addWidget(btn_clr)
            return w

        form_ocr = QFormLayout()
        form_ocr.setHorizontalSpacing(12)
        form_ocr.setVerticalSpacing(8)
        form_ocr.addRow("检测模型 det", _ocr_path_row(self.ed_ocr_det))
        form_ocr.addRow("识别模型 rec", _ocr_path_row(self.ed_ocr_rec))
        form_ocr.addRow("方向分类 cls", _ocr_path_row(self.ed_ocr_cls))
        fo.addLayout(form_ocr)
        row_ot = QHBoxLayout()
        self.btn_ocr_test = QPushButton("测试加载")
        self.btn_ocr_test.clicked.connect(self._test_local_ocr)
        self.btn_ocr_reset = QPushButton("恢复内置模型")
        self.btn_ocr_reset.clicked.connect(self._reset_local_ocr)
        self.lbl_ocr_test = QLabel("")
        self.lbl_ocr_test.setObjectName("hint")
        self.lbl_ocr_test.setWordWrap(True)
        row_ot.addWidget(self.btn_ocr_test)
        row_ot.addWidget(self.btn_ocr_reset)
        row_ot.addWidget(self.lbl_ocr_test, 1)
        fo.addLayout(row_ot)
        hint_ocr = QLabel("· 留空表示使用软件内置的 PP-OCRv3 轻量模型；填写后按路径加载你提供的本地其它 OCR 小模型。\n"
                          "· 检测 / 识别 / 方向分类可只替换其中一项或多项，未填写的项继续使用内置模型。\n"
                          "· 需要 RapidOCR 兼容的 ONNX 模型（通常为 PP-OCRv3 / PP-OCRv4 的 det、rec、cls 模型）；"
                          "识别模型需带配套字符字典元数据，否则可能输出乱码或加载失败。\n"
                          "· 点击“测试加载”会马上尝试构建引擎；点击“保存”后生效，可在“识别图片 → 本地模型”中看到当前使用的模型。\n"
                          "· 自定义模型的来源与授权由提供方负责；简谱工坊不随包分发你自定义的模型文件。")
        hint_ocr.setObjectName("hint")
        hint_ocr.setWordWrap(True)
        fo.addWidget(hint_ocr)
        lg.insertWidget(1, g_ocr)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_ok = QPushButton("保存")
        btn_ok.setObjectName("primary")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        root.addLayout(btns)

    def _sync_key_buttons(self):
        for a, b in self._key_btns.items():
            if not b.isChecked():
                b.set_token(self._keys.get(a, ""))

    def _on_key_captured(self, action: str, tok: str):
        if not tok:
            self.lbl_key_msg.setText("已取消录制。")
            return
        if len(tok) == 1 and tok in "01234567":
            self.lbl_key_msg.setText("数字 0-7 为固定输入键（四分音符 / 休止），不能改作其他动作；请换一个按键。")
            if action in self._key_btns:
                self._key_btns[action].set_token(self._keys.get(action, ""))
            return
        other = None
        for a in ENTRY_ACTION_ORDER:
            if a != action and str(self._keys.get(a, "")).lower() == tok.lower():
                other = a
                break
        old = self._keys.get(action, "")
        self._keys[action] = tok
        if other is not None:
            self._keys[other] = old
            self.lbl_key_msg.setText(
                f"「{ENTRY_ACTION_LABELS.get(action, action)}」设为 {pretty_key(tok)}，"
                f"与「{ENTRY_ACTION_LABELS.get(other, other)}」互换为 {pretty_key(old)}。")
        else:
            self.lbl_key_msg.setText(
                f"「{ENTRY_ACTION_LABELS.get(action, action)}」设为 {pretty_key(tok)}。")
        self._sync_key_buttons()

    def _reset_keys(self):
        self._keys = dict(DEFAULT_ENTRY_KEYS)
        self._sync_key_buttons()
        self.lbl_key_msg.setText("已恢复默认按键（点击“保存”后生效）。")

    def _browse_ocr_model(self, edit: QLineEdit):
        cur = (edit.text() or "").strip()
        start = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else str(
            self.settings.value("last_dir/ocr_model", "") or os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 ONNX 模型文件", start,
            "ONNX 模型 (*.onnx);;所有文件 (*.*)")
        if path:
            edit.setText(path)
            self.settings.setValue("last_dir/ocr_model", os.path.dirname(path))

    def _test_local_ocr(self):
        self.lbl_ocr_test.setStyleSheet("color:#7A8194;")
        self.lbl_ocr_test.setText("正在测试加载本地 OCR 模型…")
        QApplication.processEvents()
        ok, msg = test_local_ocr_engine(self.ed_ocr_det.text().strip(),
                                        self.ed_ocr_rec.text().strip(),
                                        self.ed_ocr_cls.text().strip())
        self.lbl_ocr_test.setStyleSheet("color:#0E9F6E;" if ok else "color:#DC2626;")
        self.lbl_ocr_test.setText(msg)

    def _reset_local_ocr(self):
        self.ed_ocr_det.clear()
        self.ed_ocr_rec.clear()
        self.ed_ocr_cls.clear()
        self.lbl_ocr_test.setStyleSheet("color:#7A8194;")
        self.lbl_ocr_test.setText("已恢复为内置模型（点击“保存”后生效）。")

    def _test(self):
        self.lbl_test.setStyleSheet("color:#7A8194;")
        self.lbl_test.setText("正在测试连接…")
        QApplication.processEvents()
        ok, msg = check_connection(self.ed_base.text(), self.ed_key.text(), timeout=12.0)
        self.lbl_test.setStyleSheet("color:#0E9F6E;" if ok else "color:#DC2626;")
        self.lbl_test.setText(msg)

    def accept(self):
        try:
            parse_custom_instruments(self.ed_custom.toPlainText())
        except ValueError as e:
            QMessageBox.warning(self, "自定义音色库格式有误", str(e))
            self.tabs.setCurrentIndex(2)
            return
        try:
            validate_local_ocr_paths(self.ed_ocr_det.text().strip(),
                                     self.ed_ocr_rec.text().strip(),
                                     self.ed_ocr_cls.text().strip())
        except ValueError as e:
            QMessageBox.warning(self, "本地 OCR 模型路径有误", str(e))
            self.tabs.setCurrentIndex(0)
            return
        super().accept()

    def save(self) -> dict:
        vals = {
            API_BASE_KEY: self.ed_base.text().strip(),
            API_KEY_KEY: self.ed_key.text().strip(),
            API_MODEL_KEY: self.ed_model.text().strip(),
            API_TIMEOUT_KEY: int(self.sp_timeout.value()),
            EXPORT_SCALE_KEY: float(self.cb_scale.currentData()),
            "play/highlight": bool(self.cb_hl.isChecked()),
            "play/autoscroll": bool(self.cb_scroll.isChecked()),
            OCR_DET_KEY: self.ed_ocr_det.text().strip(),
            OCR_REC_KEY: self.ed_ocr_rec.text().strip(),
            OCR_CLS_KEY: self.ed_ocr_cls.text().strip(),
        }
        for k, v in vals.items():
            self.settings.setValue(k, v)
        saved_keys = save_entry_keys(self.settings, self._keys)
        self._keys = saved_keys
        vals["entry/keys"] = saved_keys
        # v2.7.4：自定义音色库（保存为可读文本，load_custom_instruments 兼容 JSON/文本）
        try:
            entries = parse_custom_instruments(self.ed_custom.toPlainText())
        except Exception:
            entries = load_custom_instruments(self.settings)
        self.settings.setValue(CUSTOM_INSTRUMENTS_KEY, format_custom_instruments(entries))
        vals["midi/custom_library"] = entries
        # 每轨端口/通道写回 Track，并同步保存（按音轨序号）
        track_settings = []
        for i, tr in enumerate(self._tracks):
            port = ""
            ch = -1
            if i < len(self._track_port_combos):
                port = str(self._track_port_combos[i].currentData() or "")
                try:
                    ch = int(self._track_chan_combos[i].currentData())
                except Exception:
                    ch = -1
                tr.midi_port = port
                tr.midi_channel = ch
            track_settings.append({"name": tr.name, "port": port, "channel": ch})
        vals["midi/track_settings"] = track_settings
        self.settings.setValue("midi/track_settings", track_settings)
        return vals


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} 使用说明")
        self.resize(760, 680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(False)
        tb.setHtml(help_html())
        tb.setStyleSheet("QTextBrowser{background:#1A1A1A;border:1px solid #2E2E2E;border-radius:0px;padding:8px;color:#DCDCDC;} QTextBrowser a{color:#4DA3FF;}")
        lay.addWidget(tb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("知道了")
        btn.setObjectName("primary")
        btn.clicked.connect(self.accept)
        row.addWidget(btn)
        lay.addLayout(row)


def help_html() -> str:
    return f"""
    <html><body style="font-family:'Microsoft YaHei UI','Microsoft YaHei',sans-serif; font-size:13px; color:#DCDCDC; line-height:1.55;">
    <h2 style="color:#4DA3FF; margin-bottom:4px;">{APP_NAME} 使用说明</h2>
    <p style="color:#9A9A9A; margin-top:0;">MIDI 与简谱双向转换 · 图片识谱 · 精美排版 · 系统音源播放</p>

    <p><b>一、打开与导入</b></p>
    <ul>
      <li><b>打开 MIDI</b>：工具栏“打开 MIDI”支持 .mid / .midi，自动读取曲名、调号、拍号、速度、音轨与音色；中文字符（GBK/UTF-8）会自动处理。</li>
      <li><b>识别图片</b>：把简谱图片（PNG/JPG 等）拖进窗口，或点击“识别图片”，可选<b>本地离线模型</b>或<b>外接视觉模型</b>；识别结果可手动修正后再“应用到乐谱”。<b>切换本地 OCR 模型（v2.8）</b>：在“设置 → 常规 → 本地 OCR 模型文件”可分别填写 RapidOCR 兼容的本地检测 / 识别 / 方向分类 ONNX 模型路径（仅填需要的项，留空沿用内置 PP-OCRv3 模型），可直接“浏览…”选择文件并“测试模型”确认可加载；保存后下次识别立即生效。</li>
      <li><b>拖拽</b>：可直接把 MIDI、简谱文本(.txt)、图片拖入主窗口。</li>
    </ul>

    <p><b>二、简谱文本语法（“简谱文本”标签页）</b></p>
    <pre style="background:#262626; color:#E6E6E6; padding:10px; border-radius:0px; font-family:Consolas,'Microsoft YaHei',monospace;">标题: 茉莉花（片段）
作者: 江苏民歌
调号: 1=bE
拍号: 4/4
速度: 82

[音轨] 旋律
| 3 3 5_ 6_ 1' | 1' 6 5 5 | 6. 5_ 3 2_ 1_ | 1' - - - |
[音轨] 和弦伴奏
| [1 3 5] - - - | [1 3 5]_ [1 3 5]_ [4 6 1'] [5 7 2'] |</pre>
    <ul>
      <li>数字 1–7 为音符，0 为休止符；默认一拍。</li>
      <li><code>'</code> 高八度、<code>,</code> 低八度（可叠加两个）；<code>#1</code> <code>b7</code> 为升降音。v2.4 起升降号渲染为专业 <code>♯</code> / <code>♭</code> 字形，缩小写在音符<b>左上角</b>作浮标，<b>不占用间距和音符空间</b>（如 <code>♯4</code>、<code>♭7</code>）；调号同理写成 <code>1=♭B</code>。</li>
      <li><code>_</code> 减时线：<code>5_</code> 八分、<code>6__</code> 十六分、<code>6___</code> 三十二分；附点写在减时线前：<code>6.</code>、<code>5._</code>。</li>
      <li><code>-</code> 延长一拍（增时线）；<code>~</code> 连音线（前后同音合并时值）。</li>
      <li><code>[1 3 5]_</code> 和弦（同时发声）；<code>[音轨] 名称</code> 开始一个声部。<b>分组与括号（v2.7）</b>：头部可写 <code>分组: 高声部=方括号; 低声部=花括号; 3=不括</code>，每个 <code>[音轨]</code> 内可写 <code>组别: 高声部</code> 与 <code>括号: 方括号 / 花括号 / 不括</code>（省略括号样式时默认<b>不括</b>）；同一组连续音轨共用一个括号，纯数字组名（如 <code>1</code>）只在内部使用、不显示在谱面，文字组名写在对应括号左侧。同一首谱可有多个组，各组可分别使用方括号、花括号或不括；旧写法 <code>括号: 1 3</code> / <code>括号: 无</code> 仍兼容。</li>
      <li><b>连音符（三连音 / 五连音 / 六连音 / 七连音…）</b>：用圆括号括起 N 个音符或休止符，N 即连音数；N 个合占 M 个同类音符的时值（M 为小于 N 的最大 2 的幂）：三连音 3 占 2、五/六/七连音 5/6/7 占 4。例如 <code>(5_ 6_ 7_)</code> 三个八分三连音占 1 拍，<code>(1_ 2_ 3_ 4_ 5_)</code> 五个八分五连音占 2 拍，<code>(1__ 2__ 3__ 4__ 5__)</code> 五个十六分五连音占 1 拍，<code>(1_ 2_ 3_ 4_ 5_ 6_ 7_)</code> 七个八分七连音占 2 拍。渲染时组上方画弧度较大的圆滑连音弧，连音数（3/5/7）居中写在弧线上，弧线在数字处留空断开（不使用中括号）。</li>
      <li><b>歌词（每轨独立 · 一音一字 · 一音多字 · 多段歌词）</b>：简谱文本中加一行 <code>歌词: 好 一 朵 美 丽 的 茉 莉 花</code>（写在 <code>[音轨] 名称</code> 之后则归属该音轨；每个音符事件按时间顺序对应一个词，和弦算一个事件，用 <code>_</code> 占位表示该音无词，用 <code>[多字词]</code> 表示一个音对应多个字）。同一音轨要写<b>多段歌词</b>时，在 <code>[音轨]</code> 后连续写多行 <code>歌词:</code>（第 1 行主歌词、第 2 行第二段……），渲染时各段上下排列在该轨音符正下方，并在每段开头显示“1. / 2.”段号。<b>歌词通道（v2.7.5 新版）</b>：左键点音轨行右侧 <b>词</b> 按钮或直接编辑第 1 段；在预览里<b>右键音符正下方的歌词区 → “插入歌词”</b>，每点一次就为该音轨新增一条歌词通道，并立刻像第 1 段一样进入行内逐音编辑（输入一个字自动跳到下一音，<b>Tab</b> 留空占位、Shift+Tab 回上一音，Enter 或点击别处完成，Esc 取消；也可整句粘贴自动逐音分配；<b>双击某个歌词格</b>切换“一音多字”模式）。右键菜单还可“编辑第 N 段歌词”“删除最后一段歌词通道”“清空本轨全部歌词”；右键音符本身也有同样的“歌词通道”子菜单。第 2 段起同样支持行内编辑、预览显示段号、文本往返（多行 <code>歌词:</code>，空通道也保留占位）与 PNG / PDF / SVG 导出；<b>导出 MIDI 时每轨的全部歌词通道都会以标准 MIDI Lyric 歌词事件写入</b>。v2.7.4 的多段歌词统一编辑对话框已取消。</li>
      <li><b>倚音（v2.4 升级）</b>：前倚音写 <code>^5</code>（如 <code>^5 3</code>、<code>^[1 3] 5</code>），前<b>长</b>倚音写 <code>^l5</code>；后倚音写主音后 <code>1^2</code>，后长倚音 <code>1^l2</code>。短倚音带专业斜线、长倚音不带斜线；前倚音记在主音左上方，后倚音记在主音右上方，均不占独立拍位。也可直接点击“简谱文本”页的<b>辅助记号一览</b>自动套用到当前音符。</li>
      <li><b>装饰音与换气（v2.4 新增，专业矢量绘制）</b>：在音符后加代码即可，全部随简谱文本往返：
        <ul>
          <li><b>滑音</b>：<code>1↑</code> 上滑音（↗）、<code>1↓</code> 下滑音（↘）（也兼容 <code>↗</code> <code>↘</code> <code>/</code> <code>&#92;</code> 写法）。</li>
          <li><b>波音</b>：<code>1w</code> 波音（上波音）、<code>1W</code> 下波音（带下垂竖线）、<code>1x</code> 复波音（加长锯齿）。</li>
          <li><b>颤音</b>：<code>1t</code> 短颤音（斜体 tr，也兼容 <code>tr</code>）、<code>1T</code> 长颤音（tr 加波浪线）。</li>
          <li><b>回音</b>：<code>1u</code> 顺回音、<code>1U</code> 逆回音（曲线造型互为镜像）。</li>
          <li><b>换气</b>：<code>1!</code> 专业换气记号（音符右上方逗号状实心矢量记号）。</li>
        </ul>
      </li>
      <li><b>专业谱面记号（v2.3）</b>：与上述音符语法配合使用，全部随简谱文本往返：
        <ul>
          <li><b>副标题</b>：头部字段 <code>副标题: 合唱谱</code>（显示在标题下方）。</li>
          <li><b>反复记号</b>：小节前加 <code>||:</code> 表示反复开始；小节末加 <code>:||</code> 表示反复结束（可写 <code>:||x3</code> 指定次数）。</li>
          <li><b>房子记号（第一 / 第二 / 第三结尾）</b>：小节前加 <code>@1.</code>、<code>@2.</code>、<code>@3.</code>（可写到 <code>@9.</code>），渲染为带编号的横括线，并在播放 / MIDI 导出中按遍次生效。</li>
          <li><b>力度与表情（v2.5 补全，按音轨归属）</b>：小节前（小节线后、音符前）加 <code>@p</code>（弱）、<code>@pp</code>（很弱）、<code>@ppp</code>（极弱）、<code>@mp</code>（中弱）、<code>@mf</code>（中强）、<code>@f</code>（强）、<code>@ff</code>（很强）、<code>@fff</code>（极强）、<code>@sfz</code>（突强）、<code>@fp</code>（强后弱）；加 <code>@cresc</code> / <code>@渐强</code> 渐强、<code>@dim</code> / <code>@渐弱</code> 渐弱，在该小节上方画渐强 / 渐弱发夹线；与力度同小节时自动并排避让。<b>每个音轨的力度与渐强/渐弱只画在该音轨对应的谱行上</b>：多轨分行时写在哪条音轨的小节里就画在哪条音轨那一行，合唱总谱时写在哪一声部的小节里就画在该声部上方，不再跑到第一音轨上方或在每个声部重复出现（反复、房子、转调、变速等结构记号仍统一标在系统首声部上方）。</li>
          <li><b>曲中转调</b>：小节前加 <code>@转1=G(前7=后2)</code>（括号内说明可省略，如 <code>@转1=bE</code>），之后各小节按新调换算简谱数字并显示转调文字。</li>
          <li><b>变速</b>：小节前加 <code>@♩=96</code> 或 <code>@速度=96</code>，在该小节上方显示新的曲速。</li>
          <li><b>曲速文字描述（v2.4）</b>：头部 <code>速度:</code> 可填纯数字（如 <code>速度: 82</code>，显示 <code>♩=82</code>），也可填文字描述（如 <code>速度: 柔情的</code>、<code>速度: 如歌的慢板</code>、<code>速度: 庄严的慢板</code>、<code>速度: 小快板</code>、<code>速度: 急板</code> 等）；文字描述时谱头与窗口标题<b>只显示文字，不显示“♩=”</b>，播放自动取该术语的建议速度（可在左侧“曲速”下拉框中直接选择或改写）。</li>
          <li><b>音上记号</b>：音符后加 <code>&gt;</code> 重音、<code>*</code> 延长记号（弧线加圆点）、<code>!</code> 呼吸记号（逗号状，写在音符右上方）。</li>
        </ul>
      </li>
      <li><b>辅助记号一览（v2.5）</b>：“简谱文本”页工具栏下方提供独立符号面板，四组 <b>43 个记号全部平铺展示、无需切换</b>：<b>装饰音（13 项）</b>、<b>奏法 / 变音 / 时值（9 项）</b>、<b>力度 / 表情（12 项：p、pp、ppp、mp、mf、f、ff、fff、sfz、fp、渐强、渐弱）</b>、<b>结构 / 括号 / 小节（9 项）</b>。把光标停在音符上或选中音符后点击按钮，即把记号套用到该音符（如给 <code>5</code> 套升号得 <code>#5</code>、再套上滑音得 <code>#5↑</code>、套前倚音自动生成 <code>^#5 #5↑</code> 并选中占位小音符，直接输入数字即可改写）；未停在音符上时插入带占位的合法模板并自动选中占位内容。结构记号（小节线、反复、房子、力度、渐强/渐弱、转调、变速等）按整词智能插入并自动补空格；支持 <code>Ctrl+Z</code> 撤销，所有按钮悬停均有语法提示。和弦/连音组按钮可先框选多个音符再点击包裹。</li>
      <li><b>在简谱预览中右键插入辅助记号（v2.5）</b>：无需切到文本页——在“简谱预览”的任意<b>音符上点右键</b>，弹出分组菜单，选中即写入当前音轨对应音符或小节并立即重新排版：<b>装饰音</b>（上/下滑音、波音、下波音、复波音、短/长颤音、顺/逆回音）、<b>倚音</b>（短/长前倚音、短/长后倚音）、<b>变音记号</b>（升号 ♯、降号 ♭、还原）、<b>奏法记号</b>（重音 &gt;、延长、换气、附点、加一条减时线、连音线、清除本音装饰与奏法）、<b>本小节力度</b>（p ~ fff、sfz、fp，作用于右键所在音轨的这个小节）、<b>本小节渐强 / 渐弱</b>、<b>小节结构</b>（第一/第二房子、清除本小节力度与渐强渐弱）。未改动的节奏与其它音轨记号不受影响；解析失败会自动还原原文。</li>
      <li><b>每轨 MIDI 乐器选择（v2.7.4）</b>：每条音轨行第三行新增<b>音色</b>下拉，可选“跟随音源（默认，不发送 Program Change）”、“GM 000–127”标准音色（带中文名）或“自定义音色库”条目；打击乐轨固定为“打击乐鼓组”。左键点“▶”试听、播放与 MIDI 导出都会使用该轨音色。复杂设置集中在菜单“设置 → MIDI 音色”页签：可为每条音轨选择独立输出端口（外接 MIDI 设备/虚拟乐器，如 Kontakt 宿主端口）与通道（自动或 1–16），并可编辑<b>自定义音色库</b>：每行 <code>名称 = 音色号</code>、<code>名称 = BankMSB:Program</code> 或 <code>名称 = BankMSB:BankLSB:Program</code>（0–127，# 开头为注释），保存后音轨音色下拉立即出现对应条目；导出 MIDI 时按端口/通道规划并写入 CC0/CC32（Bank Select）与 Program Change。简谱文本支持 <code>音色:</code>（如 <code>音色: 跟随音源</code> / <code>音色: 小提琴</code> / <code>音色: @自定义名</code>）、<code>端口:</code>、<code>通道:</code> 字段往返。</li>
      <li><b>合唱转分轨 · 按发声自动显隐声部（v2.7.4）</b>：合唱总谱模式下排版按小节检查每条音轨是否有发声音符——某轨在某小节没有音符时，该小节不显示这条轨（不改动音轨数据，也不需要复制或拆分音轨）；只有一条声部发声的齐唱/独唱小节直接按普通单行满宽显示，不画声部标签和系统括号；声部集合发生变化处自动换行，多声部系统只为当前发声的声部显示标签、括号和一条贯穿系统细竖线。例：前 4 小节只有齐唱轨、后 4 小节是男高 I / 男高 II / 男低，则第一行单轨满宽，第二行三轨总谱。</li>
      <li><b>总谱模式（v2.7.5 新增）</b>：在“输出方式”里选择<b>总谱模式</b>，即可写普通乐器 / 合奏总谱（如长笛 + 钢琴、弦乐四重奏等）。它和合唱总谱一样把所选音轨放在同一系统内自上而下纵向对齐、共用小节线与小节宽度、按组画括号和声部标签，但<b>不会启用“按发声自动显隐声部”</b>：不管某条音轨在当前小节是否发声、是否全是休止符，始终固定显示全部声部（适合钢琴左右手、乐器伴奏等需要一直保留谱表的场合）。合唱总谱模式（v2.7.4）的“齐唱转分轨 / 按小节自动显隐声部”仍保留并只作用于合唱总谱模式。</li>
      <li><b>辅助记号真正参与演奏与 MIDI 导出（v2.7.5）</b>：反复记号（<code>||: :||</code>、<code>:||xN</code>）与第一 / 第二 / 第三房子（<code>@1. @2. @3.</code>）现在会在<b>播放与 MIDI 导出中按实际演奏顺序展开</b>（例如 <code>||: A | @1. B :|| @2. C</code> → A B A C；<code>:||x3</code> 演奏三遍；房子也可写在 <code>:||</code> 之后，三遍反复会分别选第 1/2/3 房子）；<code>@♩=…</code> 小节变速会按小节真正改变速度；<code>@转1=…</code> 转调写入 MIDI 调号 meta；力度 <code>@p…@fff</code>、<code>@sfz/@fp</code>、渐强 / 渐弱 <code>@cresc/@dim</code>（小节内线性过渡）、重音 <code>&gt;</code>（+力度）、延长记号 <code>*</code>（实际延长发声并顺延后续音）、换气 <code>!</code>（略微缩短该音时值）、倚音与颤音 / 波音 / 回音 / 滑音等装饰音（按真实音序展开）都会真实作用于播放与导出的 MIDI；装饰音、倚音与歌词在反复时也会按每次演奏重复生成。逐音轨的音色 / 自定义音色库 / 端口 / 通道设置同样生效。</li>
      <li><b>前奏无含义括号（v2.7.4，v2.7.5 避让修正）</b>：用 <code>(( ... ))</code> 包住任意旋律片段即可画一对纯视觉的大圆括号（不改变时值、音高与播放/导出事件）；支持跨小节、跨行自动续接，单括号 <code>( ... )</code> 在不是合法连音时也按前奏括号处理，序列化统一输出 <code>((</code> / <code>))</code>。也可在简谱预览里<b>右键音符 → 前奏括号（无含义）</b>选择“设为起点 / 设为终点 / 包住本小节 / 清除本轨全部”，起点与终点会自动合并成一个连续范围。v2.7.5 起排版会为括号起点 / 终点所在小节自动预留留白，并在绘制时按小节线类型避让：括号不再压住或穿过普通小节线、反复记号双线与圆点、终止线，括号与小节线之间保持清晰的呼吸空隙。</li>
      <li><b>歌词通道（v2.7.5 新版）</b>：每轨可有任意多段歌词，各段在音符下方按较大字号分层排列并带“1. / 2. / 3.”段号；在预览里<b>右键音符正下方的歌词区</b>选“插入歌词”，每点一次新增一条歌词通道并立即像第 1 段一样行内逐音编辑，第 2 段起同样能改、能删、能随文本往返，并会在导出 MIDI 时作为标准 Lyric 歌词事件包含进去。简谱文本在同一 <code>[音轨]</code> 后连续写多行 <code>歌词:</code> 即多个歌词通道。旧的“多段歌词统一编辑对话框”已取消。</li>
      <li>修改文本后会自动解析刷新预览；也可以用 <b>F5 / “应用简谱文本”</b> 立即应用；解析出错时会提示行号。</li>
    </ul>

    <p><b>三、音轨与单轨/多轨输出</b></p>
    <ul>
      <li>左侧“音轨”列表可逐条勾选参与<b>预览、播放、导出</b>的音轨。</li>
      <li>“输出方式”可选五种：<b>多轨分行</b>（每条音轨各自成谱，依次换行）、<b>单轨合并</b>（所选音轨合成一个声部，适合只看旋律或和弦；同一列里持续和弦音与重新起音的旋律同音相遇时，新起音的旋律音不再误加延音线，而持续和弦仍按原规则延续；v2.7.6–v2.7.7 修正：单轨合并的时值间距按合并时间网格的真实拍长计算，与多轨分行 / 合唱总谱 / 总谱模式的时值比例一致；每条所选音轨按顺序固定占自己的声部行（四声部合唱即第 1/2/3/4 轨固定在第 0/1/2/3 行；复音轨的和弦音占本轨自己的行段、按音高从高到低排列），同拍同音高的不同音轨各自保留，每一轨的数字、减时线、附点、增时线与时值都和该轨在多轨分行 / 合唱总谱 / 总谱模式中完全一致，不再按音高混排各轨）、<b>合唱总谱</b>（所选音轨在同一系统内自上而下纵向对齐：左侧绘制连括号与声部标签，女高 / 女低 / 男高 / 男低自动缩写为 S. / A. / T. / B.，其余音轨显示原名；各声部小节线与音符纵向对齐，每条音轨的歌词排在该轨音符正下方，多段歌词在该轨下方上下排列；反复、房子、转调、变速等结构记号统一标在首声部上方，力度 / 渐强渐弱则分别画在各自声部上方；v2.7.4 起启用“齐唱转分轨 / 按发声自动显隐声部”）、<b>总谱模式</b>（v2.7.5 新增：同样的多声部纵向对齐总谱，但固定显示全部所选声部，不自动隐藏无发声音符的声部，适合普通乐器 / 合奏总谱）。<b>系统括号与分组（v2.7 新版）</b>：已移除左侧“默认括号”控件，新组和未设置括号的音轨<b>默认不括</b>；每条音轨行第二行是圆角<b>组别胶囊</b>与<b>括号下拉</b>——组别胶囊默认显示“组 1 ▾”（纯数字组名只在内部使用、<b>不显示在谱面上</b>），点击胶囊才弹出编辑 / 选择面板，可直接输入文字组名（如“高声部”“低声部”，文字会写在对应括号左侧）或点选已有组；括号下拉可选<b>方括号</b>、<b>花括号</b>、<b>不括</b>。<b>同组自动同步</b>：同一谱可有多个组，每组各自使用一个括号，同组所有音轨的括号样式自动保持一致，并随音轨上下顺序连续合并绘制；不同组可以使用不同括号（例如高声部用方括号、低声部用花括号），把某轨设成“不括”则该组不画括号。v2.7.3 起按专业总谱样张重绘：方括号竖脊紧贴系统竖线，上下长燕尾越过竖线收成细尖；花括号更修长饱满，尖端搭在系统竖线上、竖脊与方括号上下对齐，中部尖角略向左探出；均按整组高度矢量绘制。每行（系统）头部有一条<b>贯穿整行的连续细竖线</b>，从首声部顶部连通到末声部底部，括号统一锚定在这条竖线旁，组别文字写在括号左侧并留出呼吸间距。简谱文本头部对应 <code>分组:</code> 与各音轨的 <code>组别:</code> / <code>括号:</code> 字段（详见第二节），旧写法 <code>括号: 1 3</code> / <code>括号: 无</code> 仍兼容。<b>调整音轨顺序</b>：按住每条音轨行左侧的 <b>≡</b> 拖动手柄上下拖动即可改变音轨顺序，合唱总谱与多轨分行都按音轨列表的新顺序排列，组别、括号、力度、歌词设置跟随原音轨移动。</li>
      <li><b>五线谱总谱（v2.8 新增 · 第 5 种输出方式）</b>：左侧“输出方式”选“五线谱总谱”，把所选音轨排成标准五线谱总谱，不改动任何音轨 / 音符 / 时值数据（只读渲染）。
        <ul>
          <li><b>谱号与调号/拍号/速度</b>：默认按每轨实际音域自动选高音或低音谱号，也可在音轨行点<b>“谱”</b>按钮指定<b>高音 / 低音 / 中音（C 谱号）</b>谱号；三种谱号均按标准音乐符号字形绘制（高音 𝄞、低音 𝄢、中音 𝄡，使用 Windows 自带 Segoe UI Symbol），中音谱号以第三线为中央 C（C4），调号与临时升降号按各谱号音级自动定位。支持 14 种调号（含升降号数量）与转调 <code>@转1=G</code>、分数拍号、逐小节速度 <code>@♩=120</code>、临时升降号、附点、休止符、整小节休止、和弦叠写、连音组（三/五/六/七连音括号与连音数）、前 / 后倚音、跨小节与跨行延音线。</li>
          <li><b>歌词、和弦与表情记号</b>：每轨多段歌词按音符逐字排在谱表下方并显示“1. / 2.”段号（含 <code>[多字词]</code>、英文按空格分节），同谱表多声部时自动避让下方声部的向下符干；力度 <code>@mf</code>、<code>@f</code> 等与渐强 / 渐弱发夹线 <code>@cresc</code> / <code>@dim</code> 绘制在<b>所应用音轨的谱表上方</b>（顶 / 中 / 底谱表各自归属，不再落到谱表下方或首谱表）；支持重音 <code>&gt;</code>、延长记号 <code>*</code>（实际延长时值）、换气 <code>!</code> 及波音 / 颤音 <code>tr</code>（Times New Roman 粗斜体）/ 回音 / 滑音等装饰音。同谱表多声部时上方声部重音在符头上方、下方声部重音与延长记号在符头 / 谱表下方，避免互相遮挡。</li>
          <li><b>反复、房子与演奏一致性</b>：反复线 <code>||:</code> <code>:||</code>、第一 / 第二房子 <code>@1.</code> <code>@2.</code> 在五线谱上正确绘制；播放与 MIDI 导出与简谱模式共用同一“演奏计划”，按实际演奏顺序展开反复和房子、写入速度与转调 meta，并保留每轨全部歌词通道。</li>
          <li><b>大谱表、同谱表多声部与括号</b>：按音轨行<b>“谱”</b>按钮设置——<code>谱号</code>（自动 / 高音 / 低音 / 中音）、<code>同谱表</code> 组名（相邻同组音轨合并到同一张五线谱，多声部用符干上 / 下区分、歌词按轨分行）、<code>大谱表</code> 组名（相邻同组谱表以左侧括号连接并共用贯穿小节线，如钢琴右手高音谱号 + 左手低音谱号）。<b>系统括号样式复用简谱版</b>（方括号 / 花括号 / 不括，矢量路径与简谱总谱一致）：同组名且同括号样式的相邻谱表按所选样式绘制，组别文字写在括号左侧；大谱表默认使用花括号，若在音轨行“括号”下拉显式选择方括号 / 花括号则按所选样式覆盖；单张谱表的组不画系统括号。简谱文本中对应音轨字段 <code>谱号:</code>（可写 <code>高音 / 低音 / 中音</code>，也接受 <code>alto / c谱号</code>）、<code>同谱表:</code>、<code>大谱表:</code>，导出简谱文本时自动保留。</li>
          <li><b>v2.8.1 排版修复</b>：符尾相连的符杠组统一符干方向并只画一条符干 / 符杠（修复同组内一上一下与双符干、多余符尾）；固定“每行小节数”时严格按设定数分行，不再因估算宽度把长谱表额外拆成 4+3+1 孤行；前倚音自动将首音右移以避开小节线（不再压小节线 / 房子括线），后倚音短倚音补上斜线；呼吸记号与延长记号统一上移到谱表上沿附近，不贴在低音符头旁；中音谱号四升号 / 四降号调号间距加宽，消除符号互相粘连；颤音 <code>tr</code> 改为 Times New Roman 粗斜体。</li>
        </ul>
      </li>
      <li><b>音轨行操作（v2.7）</b>：每条音轨行显示两行——第一行是拖动柄、选择框、可直接点击修改的<b>音轨名</b>（回车或失焦保存，留空自动恢复“音轨 N”）、<b>词</b> 歌词按钮、<b>谱</b> 五线谱设置按钮（谱号 / 同谱表组 / 大谱表组，v2.8）与 <b>▶</b> 试听；第二行是<b>组别胶囊</b>（点击弹出编辑 / 选择面板）与<b>括号</b>下拉，下面一行小字显示音色、音符数与拍数（键盘输入时会实时刷新）。<b>工具栏“新建简谱”（Ctrl+N）</b>可一键从空白开始：默认创建 1 条“旋律”轨、<code>1=C</code>、<code>4/4</code>、速度 90、预置 4 个带全小节休止符 <code>0 - - -</code> 的空白小节，并自动开启键盘输入模式；<b>在左侧任意音轨行或列表空白处点右键</b>可“在上方 / 下方插入新音轨（同组）”或“在末尾插入新音轨（新组）”，新轨自动命名“音轨 N”并支持立即改名、改组别或括号。左侧栏默认宽度已按内容自动计算，打开即可完整显示音轨行控件，无需手动拉伸。</li>
      <li><b>音轨排序与括选提示</b>：音轨较多时列表自动出现滚动条；拖动手柄悬停显示提示，拖动时在插入位置显示蓝色横线。</li>
      <li>点击音轨右侧的 ▶ 可试听该音轨音色。</li>
    </ul>

    <p><b>四、乐曲信息</b></p>
    <p>标题、<b>副标题</b>、作者、调号、拍号、<b>曲速</b>均可直接在左侧修改；“简谱文本”头部字段与左侧信息实时同步（副标题显示在标题正下方）。曲速输入框为可编辑下拉框：既可选择 <code>♩=60 / 72 / 82 / 96 …</code> 或直接输入 <code>82</code>、<code>♩=82</code>、<code>82 BPM</code>，也可下拉选择或输入文字描述（<code>柔情的</code>、<code>如歌的慢板</code>、<code>抒情的慢板</code>、<code>庄严的慢板</code>、<code>慢板</code>、<code>柔板</code>、<code>行板</code>、<code>如歌的中板</code>、<code>小行板</code>、<code>中板</code>、<code>小快板</code>、<code>快板</code>、<code>活泼的快板</code>、<code>急板</code>、<code>自由的散板</code>）；文字描述时谱头不显示“♩=”，播放按内置建议速度（如“柔情的”约 72 BPM、“如歌的慢板”约 60 BPM）。换调号后简谱数字会按新调自动重排。</p>

    <p><b>五、排版规则与外观（右侧面板）</b></p>
    <p>右侧外观栏（v2.7）默认宽度按内容自动计算，无需手动拉伸即可完整显示；点击右侧边缘的竖向折叠条（箭头 + “外观”）可折叠 / 展开，折叠状态自动记忆，也可在菜单“视图 → 折叠 / 展开右侧外观栏”切换。顶部为单行深色标题栏：左侧是纯文字程序名“简谱工坊”和菜单（与菜单同字体同色、垂直居中），菜单右侧为普通短竖分隔线（20px，不贯穿整行），右侧为最小化 / 最大化 / 关闭按钮；功能按钮（新建简谱 / 打开 MIDI / 打开简谱文本 / 识别图片 / 导出 / 设置 / 使用说明）位于标题栏下方的独立工具栏行，标题栏不再显示乐曲文件信息。内置 5 套外观预设（经典 / 雅致 / 现代 / 简约 / 夜色），并可继续微调字体、字号、颜色与纸张背景。</p>
    <p><b>所有影响排版的选项集中在“排版规则”一处：</b>每一行都可以勾选开启 / 关闭，按住行首的 ≡ 上下拖动即可调整顺序——越靠上优先级越高，生成简谱时按从上到下的顺序依次计算；开关、参数与排序结果都会自动记忆（下次启动仍保持）。规则包括：</p>
    <ul>
      <li><b>曲尾补 0</b>：终止线前最后一小节时值不足时，用休止符 0 补足为完整小节。</li>
      <li><b>音符间距</b>：0.80× ~ 4.20×，1.62× 为参考简谱《红豆词》标准（每小节默认约占版心宽度 1/3）。</li>
      <li><b>间距模型</b>（两种可切换）：<br>
        · <b>参考谱·近似均匀</b>（默认）：数字之间视觉间距大体均匀，仅按相邻较短时值略作区分；附点音与补足半拍 / 一拍 / 两拍的短音视为同一排版单位紧接在一起，不再把附点音居中放进大槽里造成前后空档；<br>
        · <b>按拍比例·最小字距</b>：以一拍为基本单位，时值越长周期越大，同时给每个音符保留舒适的最小字距；排不下时自动加宽所有小节到统一宽度，不再硬压短音符。</li>
      <li><b>手动小节拉伸</b>：在“简谱预览”中，把鼠标移到任意小节右端的小节线（光标变为左右拉伸箭头）按住左右拖动，即可单独拉长 / 压短该小节；双击该小节线清除该小节的手动宽度，或在“排版规则 → 手动小节拉伸”点“清除”一次清空全部。手动宽度优先于均衡 / 固定长度，同行超出页宽时优先压缩其他非手动小节（固定每行小节数时仍保证不换行、不溢出）。<b>合唱总谱模式同样支持</b>：拖动首声部上方的小节线后所有声部按同一新宽度重新对齐。</li>
      <li><b>首尾留白对称</b>：小节第一个音到左小节线的距离与最后一个音到右小节线（终止线左细线）的距离保持相等；余量或不足只分摊到音符之间的间距，不移动首尾留白。</li>
      <li><b>终止线</b>：左细线约 1.6px、右粗线约 2.8px、两线之间白色间隙约 1.6px；附点下移到数字右下角贴近基线（类似句号“。”相对文字的位置）。</li>
      <li><b>固定小节长度</b>：开启后所有小节统一为指定长度，数值单位为字号 S 的倍数（1 S ≈ 一个数字字高，默认 10.5 S）。</li>
      <li><b>时值间距</b>：只作用于非标准音符——4/4 拍中只影响四分音符以外的音符（3/8 拍中只影响八分以外的音符，以此类推），标准拍音符的间距保持不变。100% 时严格按拍成比例（四分 = 两个八分之和 = 四个十六分之和）；0% 时非标准音符与标准拍等宽；调高则按幂次压缩短音符间距（最高 900%）。<b>附点</b>音符在基础间距之后再追加“前面音符间距的一半”。</li>
      <li><b>升降号浮标（v2.4 固定规则）</b>：简谱中的 <code>#</code> <code>b</code> 始终渲染为专业 <code>♯</code> / <code>♭</code> 字形，缩小写在音符左上方；<b>完全不占间距和音符空间</b>（不再作为可关闭选项出现，旧版“升降号浮标”规则项已移除）。</li>
      <li><b>小节均衡</b>：默认开启——所有小节统一到同一宽度，尽量保证全曲小节长度均一；余量或不足平均分摊到相邻音符间距上（数字本身不被挤压）。</li>
      <li><b>越界收紧</b>：音符过多或间距过大时按比例收紧行内音符间距，绝不越出页面右边界。</li>
      <li><b>孤行调济</b>：自动换行时避免末行只剩孤零零一个小节。</li>
      <li><b>每行小节数</b>：开启后每行固定排设定数量的小节（整行按比例收紧 / 放宽到页宽，不提前换行）；关闭则自动换行（约每行 3 小节）。</li>
      <li><b>两端对齐</b>：把整行多余宽度平均摊到行内每个音符的间距上，使行尾小节线 / 终止线紧贴右侧页边；<b>乐谱最后一行不做两端对齐拉伸，只保持左对齐</b>（末行过宽时仍会按越界收紧压回页宽）。</li>
      <li><b>行内同值同距</b>：无论间距如何拉伸或压缩，同一行内相同记谱形态与时值的音符间距严格一致（八分与八分、四分与四分、十六分与十六分各自相同，且四分 = 两个八分 = 四个十六分）。</li>
      <li><b>减时线按拍分组</b>：减时线（下划线）每满足一拍就断开分组，组与组之间保留明显间隙，不再跨拍连成一条；附点造成的“1.5 拍 + 0.5 拍”按 2 拍合为一组，不与后方的音符连写；三连音组内保持连写。</li>
      <li><b>和弦增时线 / 连音线</b>：多音和弦后的每一条增时线（—）都在每个音所在行分别绘制；跨小节或跨行的连音线（~）逐音独立绘制，每一轨、每一行都单独标注。</li>
      <li><b>终止线</b>：参考简谱的双线比例——左细线比普通小节线略厚，右粗线约为左线的 1.5 倍（不再过粗）。</li>
      <li><b>行距、其他轨填充、页边距、减时线粗细、附点大小、标题区、曲目信息、音轨名称、小节号、页码</b>：<br>
        “其他轨填充”用于多轨分行：把所有音轨补到相同总时长，某音轨不发声而其他音轨在发声的位置可选<b>标 0</b>或<b>留空白</b>；“页边距”可分别调节<b>左右、上、下</b>（6~40 mm）。</li>
    </ul>

    <p><b>六、点选音符编辑与 MIDI 键盘输入</b></p>
    <ul>
      <li><b>在简谱预览中直接键盘 / MIDI 输入（v2.6）</b>：点击“新建简谱”（Ctrl+N）或预览下方的 <b>⌨ 键盘输入</b> 按钮即可开启输入模式，选好“输入到”的目标音轨后，直接在预览区用电脑键盘或已启用的 MIDI 键盘输入简谱，输入结果实时写入当前音轨并重排（播放控制条上方会显示“输入中 → 轨名｜下一个：…”状态）：默认 <b>1–7</b> 输入四分音符、<b>0</b> 休止并留出拍位；<b>- 加数字</b> 为半拍（八分音符，如先按 <code>-</code> 再按 <code>5</code> 得 <code>5_</code>）；<b>= 加数字</b> 为四分之一拍（十六分音符）；<b>空格</b> 每按一次为前一个音增加一个附点的时值（即增加该音基础时值的一半，四分音符连按依次变为 1.5、2.0、2.5、3.0 拍）；<b># / b</b> 为下一个音加升 / 降号；<b>' / ,</b> 把前一个音升 / 降八度；<b>Backspace</b> 撤销上一步输入；<b>Ctrl+3 / Ctrl+5 / Ctrl+7</b> 把最近输入的 3 / 5 / 7 个音包裹为对应连音（三连音 3 占 2、五连音 5 占 4 个同类时值）；<b>Esc</b> 或再次点击按钮退出输入模式。所有输入按键均可在“设置 → 简谱输入按键”页签中点击录制修改、与其他动作交换或恢复默认，并随设置永久保存（数字 1–7 与 0 为固定键）。MIDI 键盘输入沿用当前待输入时值（按上方半拍 / 四分之一拍前缀决定），输入时优先写入输入会话而不触发选中音符替换。编辑状态条实时显示下一个待输入音符的时值与升降号状态。</li>
      <li><b>点选音符</b>：在“简谱预览”中单击任意音符，即可把它所在位置设为<b>播放起点</b>（进度条与时间同步；正在播放时会从该处继续播放），并在预览下方弹出编辑条：可直接修改<b>音高</b>（如 <code>5</code>、<code>b7,</code>、和弦写 <code>1 3 5</code>）与<b>时值</b>，点“应用修改”写回乐谱并重新排版；点“▶ 从此处播放”可从选中位置开始播放。</li>
      <li><b>MIDI 键盘</b>：在左侧“MIDI 键盘输入”中选择设备并点“启用 MIDI 键盘”。之后选中某个音符，直接按 MIDI 键盘按键即可<b>替换该音的音高</b>（和弦可在编辑条“MIDI 改”里选择替换第几个音）；也可选择“录制到”的目标音轨并点“● 录制”，从当前播放起点开始实时弹奏录入（录制结束后自动做节奏对齐）。无设备时可点“刷新”。</li>
      <li><b>过短音符改为倚音</b>：编辑条“改为倚音”可把当前选中音改为倚音；左侧“节奏自动对齐”中“过短音符改倚音 ≤”可选阈值（六十四分 / 三十二分 / 十六分音符）并点“批量转换”，把所选音轨中所有过短且后面有主音的音符改为倚音，原拍位并回前音 / 主音，小节时值保持不变。</li>
      <li><b>缩放</b>：在简谱预览中按住 <b>Ctrl 并滚动鼠标滚轮</b> 即可缩放页面（10% 步进，25%~400%），也可用预览下方的缩放下拉框；普通滚轮上下滚动页面。</li>
    </ul>

    <p><b>七、节奏自动对齐（模糊处理）</b></p>
    <p>左侧“节奏自动对齐（模糊处理）”用于处理不规范的输入与 MIDI 文件：自动把起音吸附到节拍网格、把近似时值吸附为常用音符时值，并修正小节里多出或缺少的微小空拍/重叠（例如 3/8 拍里少或多 1/32 音符（1/8 拍）的休止、4/4 拍里少或多 1/16 音符（1/4 拍）的休止）。强度可选：<b>关闭 / 轻度（≤ 三十二分音符，约 1/8 拍）/ 标准（≤ 十六分音符，约 1/4 拍）/ 强力（≤ 八分音符，约 1/2 拍）</b>；导入 MIDI、简谱文本、识谱结果与 MIDI 键盘录制时会按所选强度自动应用，也可以点“立即应用到当前乐谱”随时重算。三连音与本来就有的密集短音符会被保护。</p>

    <p><b>八、播放</b></p>
    <p>播放按钮（F5）调用 Windows 内置音源 Microsoft GS Wavetable Synth（也可在播放栏切换其他 MIDI 输出设备）。支持拖动进度、停止（Esc）、回到开头、点选音符设定播放起点；播放时高亮当前音符并自动翻页（可在“设置”中开关）。v2.7.5 起播放按“实际演奏时间线”运行：反复记号与第一 / 第二房子自动展开、逐小节变速真实改变速度、力度与渐强渐弱 / 重音 / 延长记号 / 换气 / 倚音 / 装饰音全部作用于发声；进度条与时间显示的是<b>实际演奏秒数</b>（含反复与延长后的总时长），暂停续播、拖动进度与高亮光标都会自动对应到反复后的正确小节。多轨模式下，每条音轨的连音线、休止符 0 均各自独立绘制与标注；和弦中每个音各自拥有一条连音线。</p>

    <p><b>九、导出</b></p>
    <p>“导出”菜单可输出：简谱图片 PNG（按设置的清晰度，多页自动编号）、PDF（A4 矢量）、SVG、MIDI 文件（按当前单轨合并 / 多轨分行 / 合唱总谱 / 总谱模式与所选音轨导出）以及简谱文本 .txt。v2.7.5 起导出的 MIDI 与播放共用同一份“演奏计划”：反复与房子已按实际演奏顺序展开（不再只保留记号标记）；逐小节变速写入 set_tempo、转调写入 key_signature；力度 / 渐强渐弱 / 重音 / 延长 / 换气 / 倚音 / 装饰音体现在实际音符的力度、时值与展开音序中；每轨全部歌词通道以标准 MIDI Lyric 歌词事件（GBK 中文编码）写入对应音轨，随反复一起重复。</p>

    <p><b>十、图片识谱提示</b></p>
    <ul>
      <li>本地模型完全离线，适合清晰的电子版/印刷版单旋律简谱；能识别标题、作者、调号、拍号、速度、减时线、附点、八度点与和弦记号，上下叠写的多声部行会被跳过（日志会提示）。连音线弧线不会被本地模型识别（时值可能略短），请核对后手动修正。</li>
      <li>照片、手写谱或复杂谱面，建议在“设置”里填好外接视觉模型的 Base URL、API Key、模型名，再在“识别图片”中选择“外接视觉模型”。外接模型还能识别多声部并输出 <code>[音轨] 名称</code> 分段。</li>
      <li><b>本地 OCR 的许可与署名</b>：使用 <b>RapidOCR</b>（<code>rapidocr-onnxruntime</code> 1.2.3，Apache-2.0，Copyright (c) 2021 RapidOCR Authors）及 <b>PaddleOCR</b> 的 PP-OCRv3 文本检测/识别、PP-OCRv2 方向分类 ONNX 模型（Apache-2.0，模型权重版权归百度及/或 PaddleOCR 权利方所有，Copyright (c) 2016 PaddlePaddle Authors，由 RapidOCR 转换为 ONNX 分发）。简谱版面几何分析、模板匹配与 DSL 生成由简谱工坊自行实现；简谱工坊自身采用 GPL-3.0。完整第三方清单与许可原文见随附 <code>THIRD_PARTY_NOTICES.md</code> 与 <code>licenses/</code> 目录（<code>Apache-2.0.txt</code>、<code>RapidOCR-LICENSE.txt</code>、<code>PaddleOCR-LICENSE.txt</code>）。</li>
    </ul>

    <p><b>十一、快捷键</b></p>
    <p>F5 播放/暂停　·　Esc 停止播放 / 退出键盘输入　·　Ctrl+N 新建空白简谱　·　Ctrl+O 打开 MIDI　·　Ctrl+I 识别图片　·　Ctrl+E 导出 PNG　·　Ctrl+, 设置　·　Ctrl+Enter（简谱文本页）应用</p>
    <p style="color:#9A9A9A; margin-top:14px;">作者：hmchen　·　{APP_EN_NAME} v{__version__}</p>
    </body></html>"""