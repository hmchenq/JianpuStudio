# -*- coding: utf-8 -*-
"""界面冒烟测试：真实窗口下驱动主界面，验证渲染、切预设、文本编辑、导出、播放。"""
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = os.path.join(os.environ.get("TEMP", "."), "jp_build", "ui_test")
os.makedirs(TMP, exist_ok=True)

from PySide6.QtCore import QTimer, QSettings, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from app.theme import app_stylesheet
from app.main_window import MainWindow

app = QApplication(sys.argv)
app.setStyle("Fusion")
app.setFont(QFont("Microsoft YaHei UI", 9))
app.setStyleSheet(app_stylesheet())
# 用独立的测试设置目录，避免污染用户配置
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, os.path.join(TMP, "cfg"))
win = MainWindow()
win.show()
win.raise_()

results = []
steps = []
idx = {"i": 0}


def shot(name):
    p = os.path.join(TMP, name)
    win.grab().save(p)
    return p


def s1():
    p = shot("01_main_default.png")
    results.append(("default window", win.score.title, len(win.score.tracks), win._page_count, p))
    assert win.score.tracks and win._page_count >= 1


def s2():
    win.preset_buttons["雅致"].click()
    win.cb_dur.setChecked(True)
    win.sl_dur.setValue(120)
    win.opts.show_measure_numbers = True
    win.cb_measure_no.setChecked(True)
    results.append(("preset 雅致", win.opts.preset, win.opts.font_family,
                    win.opts.duration_spacing, win.opts.duration_strength, win.lbl_dur.text()))


def s2b():
    # 排版规则：拖动排序（把“两端对齐”拖到最上方）+ 其他轨填充切换，确认排序已写入设置
    from PySide6.QtCore import QPoint
    panel = win.rule_panel
    row = win._rule_rows["justify"]
    panel.begin_drag(row)
    top_y = win._rule_rows[panel.ids()[0]].mapToGlobal(QPoint(0, 4)).y()
    panel.drag_to(top_y)
    panel.end_drag()
    first = panel.ids()[0]
    win._rule_rows["rest_other"].cb.setChecked(True)
    win.rest_combo.setCurrentIndex(1)
    win._save_opts()
    import json as _json
    saved = _json.loads(win.settings.value("appearance", "{}"))
    results.append(("rule order", first, saved.get("layout_order", [])[:3], saved.get("other_track_rest")))
    assert first == "justify"
    assert saved.get("other_track_rest") == "blank"
    assert win.opts.pad_other_tracks is True
    win.rest_combo.setCurrentIndex(0)


def s3():
    p = shot("02_preset_yazhi_measure_no.png")
    results.append(("shot2", p))


def s4():
    # 切到文本页并制造错误、再修正
    win.tabs.setCurrentIndex(1)
    txt = win.text_edit.toPlainText()
    win.text_edit.setPlainText(txt.replace("6_ 5_ 5 3 5", "6_ 5_ 5 ? 5"))
    results.append(("text invalid", win._apply_text_silent(), win.lbl_text_status.text()))


def s5():
    p = shot("03_text_error.png")
    win.text_edit.setPlainText(win.text_edit.toPlainText().replace("?", "3"))
    results.append(("text fixed", win._apply_text_silent(), win.lbl_text_status.text()))
    txt = win.text_edit.toPlainText()
    results.append(("text len", len(txt)))


def s6():
    win.tabs.setCurrentIndex(0)
    shot("04_text_fixed.png")


def s7():
    # 单轨合并
    win.radio_single.click()
    results.append(("mode", win.mode, win._page_count))


def s8():
    shot("05_single_mode.png")
    win.radio_multi.click()


def s9():
    # 只保留第一条音轨
    for i in range(len(win.score.tracks)):
        item = win.track_list.item(i)
        w = win.track_list.itemWidget(item)
        cb = w.findChild(__import__("PySide6.QtWidgets", fromlist=["QCheckBox"]).QCheckBox)
        cb.setChecked(i == 0)
    results.append(("track filter", [t.selected for t in win.score.tracks], win._page_count))


def s10():
    shot("06_one_track.png")
    # 改元信息
    win.title_edit.setText("茉莉花 · 测试标题")
    win.title_edit.textEdited.emit(win.title_edit.text())
    win.key_combo.setCurrentIndex(win.key_combo.findText("1=C"))
    win.tempo_combo.setCurrentText("♩=100")
    win.tempo_combo.currentTextChanged.emit(win.tempo_combo.currentText())
    results.append(("meta", win.score.title, win.score.tonic, win.score.bpm))


def s11():
    results.append(("window title", win.windowTitle()))
    # 导出
    try:
        from app.renderer import export_png, export_pdf, export_svg
        from app.midi_io import export_midi, load_midi
        lay = win._ensure_layout()
        f1 = export_png(lay, win.opts, os.path.join(TMP, "out.png"), 2.0)
        export_pdf(lay, win.opts, os.path.join(TMP, "out.pdf"))
        f3 = export_svg(lay, win.opts, os.path.join(TMP, "out.svg"))
        export_midi(win.score, os.path.join(TMP, "out.mid"), mode="multi", selected_only=True)
        back = load_midi(os.path.join(TMP, "out.mid"))
        import json as _json
        saved = _json.loads(win.settings.value("appearance", "{}"))
        results.append(("export", [os.path.basename(x) for x in f1], os.path.getsize(os.path.join(TMP, "out.pdf")),
                        [os.path.basename(x) for x in f3], len(back.tracks), back.title))
        results.append(("saved appearance", saved.get("duration_spacing"), saved.get("duration_strength")))
    except Exception as e:
        traceback.print_exc()
        results.append(("export FAIL", repr(e)))


def s12():
    # 播放
    win.title_edit.setText("茉莉花（片段）")
    win.title_edit.textEdited.emit(win.title_edit.text())
    win.key_combo.setCurrentIndex(win.key_combo.findText("1=bE"))
    win.tempo_combo.setCurrentText("♩=82")
    win.tempo_combo.currentTextChanged.emit(win.tempo_combo.currentText())
    # 重新全选音轨
    win._set_all_tracks(True)


def s13():
    win._toggle_play()
    results.append(("play started", win.player.playing, win.btn_play.text()))


def s14():
    beat = win.player.current_beat()
    results.append(("play tick", round(beat, 2) if beat is not None else None, win.canvas.beat is not None,
                    win.lbl_time.text(), win.slider.value()))
    shot("07_playing.png")


def s15():
    win._toggle_play()   # 暂停
    results.append(("paused", win.player.playing, win.btn_play.text(), round(win._resume_beat, 2)))


def s16():
    win._rewind()
    win._stop_playback()
    results.append(("stopped", win.player.playing, win._resume_beat, win.lbl_time.text()))
    # 外观：夜色预设 + 噪声检查
    win.preset_buttons["夜色"].click()


def s17():
    shot("08_night.png")
    results.append(("night", win.opts.preset, win.opts.page_bg))
    win.preset_buttons["经典"].click()


def s18():
    win.close()
    app.quit()


STEPS = [s1, s2, s2b, s3, s4, s5, s6, s7, s8, s9, s10, s11, s12, s13, s14, s15, s16, s17, s18]
DELAYS = [900, 300, 300, 350, 200, 250, 300, 350, 350, 300, 400, 300, 250, 500, 900, 200, 250, 450, 350, 250]


def run_next():
    i = idx["i"]
    if i >= len(STEPS):
        app.quit()
        return
    idx["i"] = i + 1
    try:
        STEPS[i]()
    except Exception:
        traceback.print_exc()
        results.append((f"STEP {i+1} EXC", traceback.format_exc().splitlines()[-1]))
    QTimer.singleShot(DELAYS[i + 1] if i + 1 < len(DELAYS) else 200, run_next)


QTimer.singleShot(600, run_next)
code = app.exec()
print("==== UI SMOKE RESULTS ====")
for r in results:
    print(*r, sep=" | ")
print("exit", code)