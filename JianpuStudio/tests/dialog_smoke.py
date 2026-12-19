# -*- coding: utf-8 -*-
"""对话框冒烟测试：识图对话框（本地模型真实识别）、设置、帮助。"""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = os.path.join(os.environ.get("TEMP", "."), "jp_build", "ui_test")
os.makedirs(TMP, exist_ok=True)
IMG = os.path.join(os.environ.get("TEMP", "."), "jp_build", "preview", "rich_经典.png")

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QDialog

from app.theme import app_stylesheet
from app.dialogs import HelpDialog, RecognizeDialog, SettingsDialog
from app.main_window import MainWindow

app = QApplication(sys.argv)
app.setStyle("Fusion")
app.setFont(QFont("Microsoft YaHei UI", 9))
app.setStyleSheet(app_stylesheet())
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, os.path.join(TMP, "cfg2"))

win = MainWindow()
win.show()

state = {"t0": None, "poll": 0}
log = []


def step_open():
    win.close()
    dlg = RecognizeDialog(win, IMG, win.settings)
    state["dlg"] = dlg
    dlg.show()
    dlg.raise_()


def step_shot_before():
    state["dlg"].grab().save(os.path.join(TMP, "10_recog_dialog.png"))
    state["dlg"]._start()
    state["t0"] = time.time()


def step_poll():
    dlg = state["dlg"]
    state["poll"] += 1
    if dlg._running and time.time() - state["t0"] < 40:
        QTimer.singleShot(300, step_poll)
        return
    log.append(("running", dlg._running, "elapsed", round(time.time() - state["t0"], 2)))
    try:
        dlg.grab().save(os.path.join(TMP, "11_recog_done.png"))
    except Exception:
        pass
    r = dlg.result
    log.append(("result", None if r is None else (r.title, r.author, r.key_text, r.time_text, r.bpm, len(r.body_lines))))
    if r is not None:
        for ln in r.body_lines:
            log.append(("  line", ln))
        log.append(("  log", dlg.lbl_log.text()))
        log.append(("  status", dlg.lbl_status.text()))
    else:
        log.append(("  fail log", dlg.lbl_log.text()))
    QTimer.singleShot(300, step_apply)


def step_apply():
    dlg = state["dlg"]
    if dlg.result is not None:
        dlg._apply()
        log.append(("apply final_score", None if dlg.final_score is None else (dlg.final_score.title, len(dlg.final_score.tracks),
                                                                              sum(len(t.notes) for t in dlg.final_score.tracks))))
        if dlg.final_score is not None:
            win._set_score(dlg.final_score)
            win.grab().save(os.path.join(TMP, "12_after_apply.png"))
    QTimer.singleShot(300, step_settings)


def step_settings():
    s = SettingsDialog(win, win.settings)
    s.show()
    state["set"] = s
    QTimer.singleShot(350, lambda: step_settings_shot(s))


def step_settings_shot(s):
    s.grab().save(os.path.join(TMP, "13_settings.png"))
    s.close()
    QTimer.singleShot(200, step_help)


def step_help():
    h = HelpDialog(win)
    h.show()
    QTimer.singleShot(350, lambda: step_help_shot(h))


def step_help_shot(h):
    h.grab().save(os.path.join(TMP, "14_help.png"))
    h.close()
    QTimer.singleShot(200, finish)


def finish():
    try:
        win.close()
    except Exception:
        pass
    app.quit()


QTimer.singleShot(700, step_open)
QTimer.singleShot(1200, step_shot_before)
QTimer.singleShot(1600, step_poll)
app.exec()
print("==== DIALOG SMOKE ====")
for item in log:
    print(*item, sep=" | ")
print("done")