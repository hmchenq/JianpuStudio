# -*- coding: utf-8 -*-
"""对话框：图片识谱、设置、使用说明。"""
from __future__ import annotations

import os
import tempfile
import threading

from PySide6.QtCore import Qt, QSettings, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QSpinBox, QTextBrowser,
                               QVBoxLayout, QWidget)

from . import APP_EN_NAME, APP_NAME, __version__, create_qsettings
from .jianpu_text import JianpuParseError, parse_jianpu_text
from .ocr_api import check_connection, recognize_api
from .ocr_common import RecognizeResult
from .ocr_local import RecognizeError, recognize_local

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
        self.radio_local = QRadioButton("本地模型（离线，内置轻量 OCR）")
        self.radio_api = QRadioButton("外接视觉模型（OpenAI 兼容 API）")
        self.radio_local.setChecked(True)
        self._eng_group = QButtonGroup(self)
        self._eng_group.addButton(self.radio_local)
        self._eng_group.addButton(self.radio_api)
        right.addWidget(self.radio_local)
        self.lbl_local_hint = QLabel("适合清晰的印刷/电子版简谱（白底或深底均可）：识别标题、作者、调号、拍号、速度与单声部旋律，"
                                     "支持减时线、附点、八度点、和弦；上下叠写的多声部行会被跳过。照片、手写谱建议用外接模型。")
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


class SettingsDialog(QDialog):
    """设置：外接视觉模型接口 + 导出分辨率。"""

    def __init__(self, parent=None, settings: QSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setModal(True)
        self.resize(600, 520)
        self.settings = settings or create_qsettings()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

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
        root.addWidget(g_api)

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
        root.addWidget(g_exp)

        g_play = QGroupBox("播放")
        fp = QFormLayout(g_play)
        self.cb_hl = QCheckBox("播放时高亮当前音符/和弦")
        self.cb_hl.setChecked(bool(self.settings.value("play/highlight", True, type=bool)))
        self.cb_scroll = QCheckBox("播放时自动翻页跟随")
        self.cb_scroll.setChecked(bool(self.settings.value("play/autoscroll", True, type=bool)))
        fp.addRow(self.cb_hl)
        fp.addRow(self.cb_scroll)
        root.addWidget(g_play)
        root.addStretch(1)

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

    def _test(self):
        self.lbl_test.setStyleSheet("color:#7A8194;")
        self.lbl_test.setText("正在测试连接…")
        QApplication.processEvents()
        ok, msg = check_connection(self.ed_base.text(), self.ed_key.text(), timeout=12.0)
        self.lbl_test.setStyleSheet("color:#0E9F6E;" if ok else "color:#DC2626;")
        self.lbl_test.setText(msg)

    def save(self) -> dict:
        vals = {
            API_BASE_KEY: self.ed_base.text().strip(),
            API_KEY_KEY: self.ed_key.text().strip(),
            API_MODEL_KEY: self.ed_model.text().strip(),
            API_TIMEOUT_KEY: int(self.sp_timeout.value()),
            EXPORT_SCALE_KEY: float(self.cb_scale.currentData()),
            "play/highlight": bool(self.cb_hl.isChecked()),
            "play/autoscroll": bool(self.cb_scroll.isChecked()),
        }
        for k, v in vals.items():
            self.settings.setValue(k, v)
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
      <li><b>识别图片</b>：把简谱图片（PNG/JPG 等）拖进窗口，或点击“识别图片”，可选<b>本地离线模型</b>或<b>外接视觉模型</b>；识别结果可手动修正后再“应用到乐谱”。</li>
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
      <li><code>'</code> 高八度、<code>,</code> 低八度（可叠加两个）；<code>#1</code> <code>b7</code> 为升降音。</li>
      <li><code>_</code> 减时线：<code>5_</code> 八分、<code>6__</code> 十六分、<code>6___</code> 三十二分；附点写在减时线前：<code>6.</code>、<code>5._</code>。</li>
      <li><code>-</code> 延长一拍（增时线）；<code>~</code> 连音线（前后同音合并时值）。</li>
      <li><code>[1 3 5]_</code> 和弦（同时发声）；<code>[音轨] 名称</code> 开始一个声部。</li>
      <li><b>连音符（三连音 / 五连音 / 六连音 / 七连音…）</b>：用圆括号括起 N 个音符或休止符，N 即连音数；N 个合占 M 个同类音符的时值（M 为小于 N 的最大 2 的幂）：三连音 3 占 2、五/六/七连音 5/6/7 占 4。例如 <code>(5_ 6_ 7_)</code> 三个八分三连音占 1 拍，<code>(1_ 2_ 3_ 4_ 5_)</code> 五个八分五连音占 2 拍，<code>(1__ 2__ 3__ 4__ 5__)</code> 五个十六分五连音占 1 拍，<code>(1_ 2_ 3_ 4_ 5_ 6_ 7_)</code> 七个八分七连音占 2 拍。渲染时组上方画弧度较大的圆滑连音弧，连音数（3/5/7）居中写在弧线上，弧线在数字处留空断开（不使用中括号）。</li>
      <li><b>歌词（每轨独立 · 一音一字 · 一音多字 · 多段歌词）</b>：简谱文本中加一行 <code>歌词: 好 一 朵 美 丽 的 茉 莉 花</code>（写在 <code>[音轨] 名称</code> 之后则归属该音轨；每个音符事件按时间顺序对应一个词，和弦算一个事件，用 <code>_</code> 占位表示该音无词，用 <code>[多字词]</code> 表示一个音对应多个字）。同一音轨要写<b>多段歌词</b>时，在 <code>[音轨]</code> 后连续写多行 <code>歌词:</code>（第 1 行主歌词、第 2 行第二段……），渲染时各段上下排列在该轨音符正下方。也可在左侧“乐曲信息”点 <b>输入歌词…</b>（默认编辑第一条勾选音轨），或在每条音轨行右侧点独立的 <b>词</b> 按钮单独编辑该音轨：歌词输入格直接出现在预览曲谱<b>该轨音符正下方</b>（合唱总谱模式下每条音轨都在自己声部的音符下方，互不串行），输入一个字自动跳到下一个音，按 <b>Tab</b> 留空占位并把歌词延后到下一个音（Shift+Tab 回上一音，Enter 或点击别处完成，Esc 取消；也可整句粘贴自动逐音分配）。<b>双击某个歌词格</b>可切换“一音多字”模式（该格变粉色，输入多个字都归属当前音且不再自动跳格；再次双击退出，Tab / Shift+Tab 仍可显式步进）。<b>在“词”按钮上点右键</b>可选择编辑第 1 / 2 / 3… 段歌词或清空本轨全部歌词；同一音轨多段词按行距上下排列，单轨合并时每条有歌词的音轨各占自己的行段，多轨分行与合唱总谱各轨相互独立。歌词随文本往返与图片 / PDF / SVG 导出。</li>
      <li><b>倚音</b>：<code>^5</code> 写在主音前面（如 <code>^5 3</code>、<code>^[1 3] 5</code>），渲染为带小斜线的小音符，记在主音左上方，不占独立拍位。</li>
      <li><b>专业谱面记号（v2.3）</b>：与上述音符语法配合使用，全部随简谱文本往返：
        <ul>
          <li><b>副标题</b>：头部字段 <code>副标题: 合唱谱</code>（显示在标题下方）。</li>
          <li><b>反复记号</b>：小节前加 <code>||:</code> 表示反复开始；小节末加 <code>:||</code> 表示反复结束（可写 <code>:||x3</code> 指定次数）。</li>
          <li><b>房子记号（第一 / 第二结尾）</b>：小节前加 <code>@1.</code>、<code>@2.</code>（可写到 <code>@5.</code>），渲染为带编号的横括线。</li>
          <li><b>力度与表情</b>：小节前加 <code>@p</code> <code>@pp</code> <code>@mp</code> <code>@mf</code> <code>@f</code> <code>@ff</code> <code>@sfz</code> 表示力度；加 <code>@cresc</code> 渐强、<code>@dim</code> 渐弱，在该小节上方画渐强 / 渐弱发夹线；与力度同小节时自动并排避让。</li>
          <li><b>曲中转调</b>：小节前加 <code>@转1=G(前7=后2)</code>（括号内说明可省略，如 <code>@转1=bE</code>），之后各小节按新调换算简谱数字并显示转调文字。</li>
          <li><b>变速</b>：小节前加 <code>@♩=96</code> 或 <code>@速度=96</code>，在该小节上方显示新的曲速。</li>
          <li><b>音上记号</b>：音符后加 <code>&gt;</code> 重音、<code>*</code> 延长记号（弧线加圆点）、<code>!</code> 呼吸记号（逗号状，写在音符右上方）。</li>
        </ul>
      </li>
      <li>修改文本后会自动解析刷新预览；也可以用 <b>F5 / “应用简谱文本”</b> 立即应用；解析出错时会提示行号。</li>
    </ul>

    <p><b>三、音轨与单轨/多轨输出</b></p>
    <ul>
      <li>左侧“音轨”列表可逐条勾选参与<b>预览、播放、导出</b>的音轨。</li>
      <li>“输出方式”可选三种：<b>多轨分行</b>（每条音轨各自成谱，依次换行）、<b>单轨合并</b>（所选音轨合成一个声部，适合只看旋律或和弦；同一列里持续和弦音与重新起音的旋律同音相遇时，新起音的旋律音不再误加延音线，而持续和弦仍按原规则延续）、<b>合唱总谱</b>（所选音轨在同一系统内自上而下纵向对齐：左侧绘制连括号与声部标签，女高 / 女低 / 男高 / 男低自动缩写为 S. / A. / T. / B.，其余音轨显示原名；各声部小节线与音符纵向对齐，每条音轨的歌词排在该轨音符正下方，多段歌词在该轨下方上下排列；反复、房子、力度、转调等全局记号统一标在首声部上方；手动拖动小节线拉伸宽度会同步作用于所有声部）。</li>
      <li>点击音轨右侧的 ▶ 可试听该音轨音色。</li>
    </ul>

    <p><b>四、乐曲信息</b></p>
    <p>标题、作者、调号、拍号、速度均可直接在左侧修改；“简谱文本”头部字段与左侧信息实时同步。换调号后简谱数字会按新调自动重排。</p>

    <p><b>五、排版规则与外观（右侧面板）</b></p>
    <p>内置 5 套外观预设（经典 / 雅致 / 现代 / 简约 / 夜色），并可继续微调字体、字号、颜色与纸张背景。</p>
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
      <li><b>升降号浮标</b>：简谱中的 <code>#</code> <code>b</code> 与调号格式一致——缩小字号写在音符左上方；落在音符间距中时不占用长度，只有间距过窄放不下时才略微撑开。</li>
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
      <li><b>点选音符</b>：在“简谱预览”中单击任意音符，即可把它所在位置设为<b>播放起点</b>（进度条与时间同步；正在播放时会从该处继续播放），并在预览下方弹出编辑条：可直接修改<b>音高</b>（如 <code>5</code>、<code>b7,</code>、和弦写 <code>1 3 5</code>）与<b>时值</b>，点“应用修改”写回乐谱并重新排版；点“▶ 从此处播放”可从选中位置开始播放。</li>
      <li><b>MIDI 键盘</b>：在左侧“MIDI 键盘输入”中选择设备并点“启用 MIDI 键盘”。之后选中某个音符，直接按 MIDI 键盘按键即可<b>替换该音的音高</b>（和弦可在编辑条“MIDI 改”里选择替换第几个音）；也可选择“录制到”的目标音轨并点“● 录制”，从当前播放起点开始实时弹奏录入（录制结束后自动做节奏对齐）。无设备时可点“刷新”。</li>
      <li><b>过短音符改为倚音</b>：编辑条“改为倚音”可把当前选中音改为倚音；左侧“节奏自动对齐”中“过短音符改倚音 ≤”可选阈值（六十四分 / 三十二分 / 十六分音符）并点“批量转换”，把所选音轨中所有过短且后面有主音的音符改为倚音，原拍位并回前音 / 主音，小节时值保持不变。</li>
      <li><b>缩放</b>：在简谱预览中按住 <b>Ctrl 并滚动鼠标滚轮</b> 即可缩放页面（10% 步进，25%~400%），也可用预览下方的缩放下拉框；普通滚轮上下滚动页面。</li>
    </ul>

    <p><b>七、节奏自动对齐（模糊处理）</b></p>
    <p>左侧“节奏自动对齐（模糊处理）”用于处理不规范的输入与 MIDI 文件：自动把起音吸附到节拍网格、把近似时值吸附为常用音符时值，并修正小节里多出或缺少的微小空拍/重叠（例如 3/8 拍里少或多 1/32 音符（1/8 拍）的休止、4/4 拍里少或多 1/16 音符（1/4 拍）的休止）。强度可选：<b>关闭 / 轻度（≤ 三十二分音符，约 1/8 拍）/ 标准（≤ 十六分音符，约 1/4 拍）/ 强力（≤ 八分音符，约 1/2 拍）</b>；导入 MIDI、简谱文本、识谱结果与 MIDI 键盘录制时会按所选强度自动应用，也可以点“立即应用到当前乐谱”随时重算。三连音与本来就有的密集短音符会被保护。</p>

    <p><b>八、播放</b></p>
    <p>播放按钮（F5）调用 Windows 内置音源 Microsoft GS Wavetable Synth（也可在播放栏切换其他 MIDI 输出设备）。支持拖动进度、停止（Esc）、回到开头、点选音符设定播放起点；播放时高亮当前音符并自动翻页（可在“设置”中开关）。多轨模式下，每条音轨的连音线、休止符 0 均各自独立绘制与标注；和弦中每个音各自拥有一条连音线。</p>

    <p><b>九、导出</b></p>
    <p>“导出”菜单可输出：简谱图片 PNG（按设置的清晰度，多页自动编号）、PDF（A4 矢量）、SVG、MIDI 文件（按当前单轨合并 / 多轨分行 / 合唱总谱与所选音轨，合唱总谱按音轨分轨导出）以及简谱文本 .txt。</p>

    <p><b>十、图片识谱提示</b></p>
    <ul>
      <li>本地模型完全离线，适合清晰的电子版/印刷版单旋律简谱；能识别标题、作者、调号、拍号、速度、减时线、附点、八度点与和弦记号，上下叠写的多声部行会被跳过（日志会提示）。连音线弧线不会被本地模型识别（时值可能略短），请核对后手动修正。</li>
      <li>照片、手写谱或复杂谱面，建议在“设置”里填好外接视觉模型的 Base URL、API Key、模型名，再在“识别图片”中选择“外接视觉模型”。外接模型还能识别多声部并输出 <code>[音轨] 名称</code> 分段。</li>
    </ul>

    <p><b>十一、快捷键</b></p>
    <p>F5 播放/暂停　·　Esc 停止　·　Ctrl+O 打开 MIDI　·　Ctrl+I 识别图片　·　Ctrl+E 导出 PNG　·　Ctrl+, 设置　·　Ctrl+Enter（简谱文本页）应用</p>
    <p style="color:#9A9A9A; margin-top:14px;">作者：hmchen　·　{APP_EN_NAME} v{__version__}</p>
    </body></html>"""