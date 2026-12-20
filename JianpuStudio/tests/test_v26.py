# -*- coding: utf-8 -*-
"""v2.6.0 回归测试：新建空白简谱、预览键盘/MIDI 直接输入与可配置按键、音轨改名 /
组别 / 括号下拉与按组同步、附点紧跟前音、升降号加粗浮标、四轨密集示例。"""
import os
import sys
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QComboBox

_app = QApplication.instance() or QApplication([])

from app.demo import DEMOS, DEMO_FOUR_TRACK
from app.entry_keys import (DEFAULT_ENTRY_KEYS, ENTRY_ACTION_ORDER, load_entry_keys,
                            normalize_key_token, pretty_key, save_entry_keys)
from app.jianpu_line import build_lines
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.model import Fraction, make_blank_score


def _layout(txt, mode="single", brackets="square"):
    sc = parse_jianpu_text(txt)
    o = options_from_preset("经典")
    o.choir_bracket = brackets
    return sc, o, layout_score(sc, o, mode)


class V26ModelTextTests(unittest.TestCase):
    def test_blank_score_defaults_and_blank_layout(self):
        sc = make_blank_score()
        self.assertEqual(len(sc.tracks), 1)
        tr = sc.tracks[0]
        self.assertEqual(tr.name, "旋律")
        self.assertEqual(tr.notes, [])
        self.assertEqual(sc.tonic, 0)               # 1=C
        self.assertFalse(sc.use_flats)
        self.assertEqual((sc.time_num, sc.time_den), (4, 4))
        self.assertEqual(sc.bpm, 90.0)
        self.assertEqual(sc.min_measures, 4)
        lines = build_lines(sc, "choir")
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(lines[0].measures), 4)
        total_syms = 0
        for m in lines[0].measures:
            kinds = [(sy.kind, sy.dur) for sy in m.symbols]
            # 空白占位小节：一个整小节休止符 + 三条增时线（显示为 0 - - -）
            self.assertEqual(kinds, [("rest", Fraction(4))] + [("dash", Fraction(1))] * 3)
            total_syms += len(m.symbols)
        self.assertEqual(total_syms, 16)
        o = options_from_preset("经典")
        lay = layout_score(sc, o, "choir")
        self.assertEqual(len(lay.pages), 1)
        self.assertTrue(any(b.kind == "rest" for b in lay.symbols))

    def test_group_bracket_roundtrip_and_numeric_group_hidden(self):
        txt = """标题: 分组测试
副标题: 高声部方括号 / 低声部花括号
调号: 1=C
拍号: 4/4
速度: 96
分组: 高声部=方括号; 低声部=花括号

[音轨] 女高音
组别: 高声部
| 1 2 3 4 | 5 4 3 2 |
[音轨] 女低音
组别: 高声部
| 3 4 5_ 6_ 5 - | 4 3 2 1 |
[音轨] 男高音
组别: 低声部
| 1, 2, 3, 4, | 5, 4, 3, 2, |
[音轨] 男低音
组别: 低声部
| 1, - 5, - | 1, - 2, - |
"""
        sc = parse_jianpu_text(txt)
        self.assertEqual([t.group for t in sc.tracks], ["高声部", "高声部", "低声部", "低声部"])
        self.assertEqual([t.bracket_style for t in sc.tracks], ["square", "square", "brace", "brace"])
        flat = score_to_text(sc, "choir")
        self.assertIn("分组:", flat)
        self.assertIn("组别: 高声部", flat)
        self.assertIn("组别: 低声部", flat)
        sc2 = parse_jianpu_text(flat)
        self.assertEqual([(t.name, t.group, t.bracket_style, len(t.notes)) for t in sc2.tracks],
                         [(t.name, t.group, t.bracket_style, len(t.notes)) for t in sc.tracks])
        o = options_from_preset("经典")
        lay = layout_score(sc, o, "choir")
        texts = [it.text for p in lay.pages for it in p if getattr(it, "kind", "") == "text"]
        # 文字组名显示在谱面（每个系统各一次），每条音轨一个声部标签
        self.assertGreaterEqual(texts.count("高声部"), 1)
        self.assertGreaterEqual(texts.count("低声部"), 1)
        for lab in ("S.", "A.", "T.", "B."):
            self.assertEqual(texts.count(lab), 1)
        # 两组括号：方括号（含右侧细竖线）+ 花括号（书法填充路径），均非空矢量路径
        paths = [it for p in lay.pages for it in p if getattr(it, "kind", "") == "path"]
        self.assertGreaterEqual(len(paths), 2)

    def test_numeric_group_name_not_drawn_but_brackets_work(self):
        txt = """标题: 纯数字分组
调号: 1=C
拍号: 4/4
速度: 90
分组: 1=方括号; 2=花括号

[音轨] 一
组别: 1
| 1 2 3 4 |
[音轨] 二
组别: 2
| 5, 6, 7, 1 |
"""
        sc, o, lay = _layout(txt, mode="choir")
        self.assertEqual([t.group for t in sc.tracks], ["1", "2"])
        self.assertEqual([t.bracket_style for t in sc.tracks], ["square", "brace"])
        texts = [it.text for p in lay.pages for it in p if getattr(it, "kind", "") == "text"]
        # 纯数字组名不在谱面显示（标题叫“纯数字分组”，组别 1 / 2 不应作为文字标签出现在谱面上）
        self.assertNotIn("数字组", texts)
        self.assertNotIn("组 1", texts)
        self.assertNotIn("组 2", texts)
        paths = [it for p in lay.pages for it in p if getattr(it, "kind", "") == "path"]
        self.assertGreaterEqual(len(paths), 2)
        # 改回文字组名后立即显示在谱面
        sc.tracks[0].group = "高声部"
        lay2 = layout_score(sc, o, "choir")
        texts2 = [it.text for p in lay2.pages for it in p if getattr(it, "kind", "") == "text"]
        self.assertEqual(texts2.count("高声部"), 1)

    def test_dot_attaches_to_preceding_note_and_accidental_floats_bold(self):
        sc, o, lay = _layout("标题: 附点\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n| 1. 2_ 3 #4 |\n")
        notes = [n for n in sc.tracks[0].notes if not n.grace]
        self.assertEqual([(str(n.start), str(n.dur), n.pitch) for n in notes],
                         [("0", "3/2", 60), ("3/2", "1/2", 62), ("2", "1", 64), ("3", "1", 66)])
        boxes = [b for b in lay.symbols if b.kind == "note"]
        self.assertEqual(len(boxes), 4)
        circles = [it for p in lay.pages for it in p if it.kind == "circle"]
        self.assertGreaterEqual(len(circles), 1)
        dot = min(circles, key=lambda c: c.y)      # 附点在数字右侧靠近基线，八度点不存在于本谱
        # 附点圆心紧跟前音 1 的包围盒右缘（而不是被放在两音正中）
        gap_to_prev = dot.x - (boxes[0].x + boxes[0].w)
        self.assertGreaterEqual(gap_to_prev, -2.0)
        self.assertLess(gap_to_prev, 0.35 * 21.0)
        # 后音 2 在附点之后，与附点之间留有明显间距
        self.assertGreater(boxes[1].x - dot.x, 4.0 * max(1.0, gap_to_prev))
        # 加粗 ♯ 浮标：位于 #4 数字左上方、字号明显小于数字、bold=True
        digit4 = max((it for p in lay.pages for it in p
                      if it.kind == "text" and it.text == "4" and it.size >= 15), key=lambda it: it.x)
        sharp = next(it for p in lay.pages for it in p if it.kind == "text" and it.text == "♯")
        # 浮标以数字左端为中心微偏右贴左上角（不占数字空间），字号明显更小、加粗、位于数字上方
        self.assertTrue(sharp.bold)
        self.assertLess(sharp.size, 0.62 * digit4.size)
        self.assertLess(sharp.x, digit4.x + 0.15 * digit4.size)
        self.assertGreater(sharp.x, digit4.x - 0.2 * digit4.size)
        self.assertLess(sharp.y, digit4.y)

    def test_accidental_zero_width_same_spacing(self):
        """浮标升降号不占间距与音符空间：同一行数字的 x 坐标与不带升降号时完全一致。"""
        _, _, lay_a = _layout("| 1 2 3 4 | 1 2 3 4 |")
        _, _, lay_b = _layout("| 1 2 3 #4 | 1 2 3 #4 |")
        ba = [b for b in lay_a.symbols if b.kind == "note"]
        bb = [b for b in lay_b.symbols if b.kind == "note"]
        self.assertEqual(len(ba), 8)
        self.assertEqual(len(bb), 8)
        for a, b in zip(ba, bb):
            self.assertAlmostEqual(a.x, b.x, places=4)
            self.assertAlmostEqual(a.w, b.w, places=4)
        # 降号（♭，加粗浮标）在降号调中按 ♭ 字形绘制
        sc_f, o_f, lay_f = _layout("调号: 1=bE\n拍号: 4/4\n速度: 90\n---\n| 1 b3 4 5 |\n")
        flats = [it for p in lay_f.pages for it in p if it.kind == "text" and it.text == "♭"]
        small_flats = [it for it in flats if it.y > 160.0]   # 排除谱头调号里的大号 ♭
        self.assertGreaterEqual(len(small_flats), 1)
        self.assertTrue(all(it.bold for it in small_flats))


class V26EntryKeyTests(unittest.TestCase):
    def test_defaults_and_pretty(self):
        self.assertEqual(DEFAULT_ENTRY_KEYS["half"], "-")
        self.assertEqual(DEFAULT_ENTRY_KEYS["quarter"], "=")
        self.assertEqual(DEFAULT_ENTRY_KEYS["dot"], "Space")
        self.assertEqual(DEFAULT_ENTRY_KEYS["triplet"], "Ctrl+3")
        self.assertEqual(DEFAULT_ENTRY_KEYS["quintuplet"], "Ctrl+5")
        self.assertEqual(DEFAULT_ENTRY_KEYS["septuplet"], "Ctrl+7")
        self.assertEqual(DEFAULT_ENTRY_KEYS["undo"], "Backspace")
        self.assertEqual(pretty_key("Space"), "空格")
        self.assertEqual(pretty_key("Backspace"), "退格")
        self.assertEqual(normalize_key_token(" "), "")
        self.assertEqual(normalize_key_token("空格"), "Space")
        self.assertEqual(normalize_key_token("B"), "b")

    def test_save_load_roundtrip_and_conflict_fallback(self):
        tmp = tempfile.mkdtemp(prefix="jp26keys_")
        try:
            s = QSettings(os.path.join(tmp, "keys.ini"), QSettings.IniFormat)
            custom = dict(DEFAULT_ENTRY_KEYS)
            custom["triplet"] = "F6"
            custom["dot"] = "F7"
            custom["half"] = ""
            saved = save_entry_keys(s, custom)
            self.assertEqual(saved["triplet"], "F6")
            self.assertEqual(saved["dot"], "F7")
            self.assertEqual(saved["half"], "-")      # 空值回退默认
            loaded = load_entry_keys(s)
            self.assertEqual(loaded["triplet"], "F6")
            self.assertEqual(loaded["dot"], "F7")
            self.assertEqual(loaded["half"], "-")
            # 冲突按键：两个动作写成同一键时，后者回退默认，不产生重复映射
            custom2 = dict(DEFAULT_ENTRY_KEYS)
            custom2["dot"] = "F6"
            custom2["triplet"] = "F6"
            save_entry_keys(s, custom2)
            loaded2 = load_entry_keys(s)
            self.assertEqual(loaded2["dot"], "F6")
            self.assertEqual(loaded2["triplet"], "Ctrl+3")
            self.assertEqual(len({v.lower() for v in loaded2.values()}), len(ENTRY_ACTION_ORDER))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class V26DemoTests(unittest.TestCase):
    def test_four_track_dense_demo(self):
        self.assertIs(DEMOS[0][1], DEMO_FOUR_TRACK)
        self.assertIn("四轨密集示例", DEMOS[0][0])
        sc = parse_jianpu_text(DEMO_FOUR_TRACK)
        self.assertEqual(len(sc.tracks), 4)
        self.assertEqual([t.name for t in sc.tracks], ["女高音", "女低音", "男高音", "男低音"])
        self.assertEqual([t.group for t in sc.tracks], ["高声部", "高声部", "低声部", "低声部"])
        self.assertEqual([t.bracket_style for t in sc.tracks], ["square", "square", "brace", "brace"])
        total_notes = sum(len(t.notes) for t in sc.tracks)
        self.assertGreater(total_notes, 300)         # 音符密集
        for tr in sc.tracks:
            self.assertEqual(len(tr.notes) >= 60, True, tr.name)
            self.assertEqual(tr.end, Fraction(64), tr.name)   # 16 小节 × 4 拍
        for tr, bl in zip(sc.tracks, build_lines(sc, "choir")):
            self.assertEqual(len(bl.measures), 16, tr.name)
            for m in bl.measures:
                tot = sum((sy.dur for sy in m.symbols if sy.kind in ("note", "rest")), Fraction(0))
                self.assertEqual(tot, Fraction(4), (tr.name, m.number, tot))
        self.assertEqual(sc.tracks[0].dynamics.get(1), "mf")
        self.assertEqual(sc.tracks[0].dynamics.get(9), "f")
        self.assertEqual(sc.tracks[0].hairpins.get(13), "cresc")
        self.assertEqual(sc.tracks[0].hairpins.get(15), "dim")
        self.assertEqual(sc.tracks[1].dynamics.get(9), "mf")
        self.assertEqual(sc.tracks[3].dynamics.get(1), "p")
        # 文本往返保留四轨、组别、括号、小节数与歌词/力度
        flat = score_to_text(sc, "choir")
        sc2 = parse_jianpu_text(flat)
        self.assertEqual([(t.name, t.group, t.bracket_style, len(t.notes)) for t in sc2.tracks],
                         [(t.name, t.group, t.bracket_style, len(t.notes)) for t in sc.tracks])
        self.assertEqual(sc2.tracks[0].hairpins.get(13), "cresc")
        # 排版：多页、声部标签、文字组名逐步出现在每个系统
        o = options_from_preset("经典")
        lay = layout_score(sc, o, "choir")
        self.assertGreaterEqual(len(lay.pages), 2)
        texts = [it.text for p in lay.pages for it in p if getattr(it, "kind", "") == "text"]
        for lab in ("S.", "A.", "T.", "B."):
            self.assertGreaterEqual(texts.count(lab), 2)
        # 每个系统都出现“高声部”和“低声部”文字组名，且数量一致
        self.assertEqual(texts.count("高声部"), texts.count("低声部"))
        self.assertGreaterEqual(texts.count("高声部"), 3)


class _IsolatedSettings:
    """让 MainWindow 的 QSettings 写入临时目录，避免测试污染用户真实配置。"""

    def __enter__(self):
        self._old_format = QSettings.defaultFormat()
        self._tmp = tempfile.mkdtemp(prefix="jp26ui_")
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._tmp)
        return self

    def __exit__(self, *exc):
        QSettings.setDefaultFormat(self._old_format)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, "")
        shutil.rmtree(self._tmp, ignore_errors=True)
        return False


class V26WindowTests(unittest.TestCase):
    def _key(self, win, tok, mods=Qt.NoModifier, keycode=0, text=None):
        mp = {"Space": Qt.Key_Space, "Backspace": Qt.Key_Backspace, "Esc": Qt.Key_Escape,
              "-": Qt.Key_Minus, "=": Qt.Key_Equal, "'": Qt.Key_Apostrophe,
              ",": Qt.Key_Comma, "#": Qt.Key_NumberSign}
        kc = keycode or mp.get(tok, ord(tok.upper()) if len(tok) == 1 else 0)
        tx = (tok if len(tok) == 1 else "") if text is None else text
        ev = QKeyEvent(QEvent.KeyPress, kc, mods, tx)
        return win._handle_entry_key(ev)

    def _new_win(self):
        from app.main_window import MainWindow
        win = MainWindow()
        win.resize(1440, 920)
        win.show()
        QApplication.processEvents()
        return win

    def test_startup_loads_four_track_demo_in_choir_mode(self):
        with _IsolatedSettings():
            win = self._new_win()
            try:
                self.assertEqual(len(win.score.tracks), 4)
                self.assertEqual(win.mode, "choir")
                self.assertTrue(win.radio_choir.isChecked())
                self.assertGreaterEqual(win._page_count, 1)
                pages = win._last_layout.pages
                texts = [getattr(it, "text", "") for p in pages for it in p]
                self.assertGreaterEqual(texts.count("高声部"), 1)
                self.assertEqual(texts.count("高声部"), texts.count("低声部"))
                # 每个系统四声部各一个声部标签，组名与声部标签数量一致
                n_sys = texts.count("高声部")
                for lab in ("S.", "A.", "T.", "B."):
                    self.assertEqual(texts.count(lab), n_sys)
                # 至少 3 个系统（16 小节按每行 4~6 小节换行）
                self.assertGreaterEqual(n_sys, 3)
                # 左栏默认宽度自适应，打开即足够宽（无需手动拉伸）
                self.assertGreaterEqual(win.track_list.width(), 300)
                self.assertLessEqual(win.track_list.width(), 620)
            finally:
                win.close()

    def test_new_blank_and_keyboard_input(self):
        with _IsolatedSettings():
            win = self._new_win()
            try:
                win.new_blank_score()
                QApplication.processEvents()
                self.assertEqual(len(win.score.tracks), 1)
                self.assertEqual(win.score.tracks[0].name, "旋律")
                self.assertEqual(win.score.min_measures, 4)
                self.assertEqual(win.mode, "choir")
                self.assertTrue(win.radio_choir.isChecked())
                self.assertTrue(win._input_mode)
                self.assertTrue(win.btn_kb_input.isChecked())
                self.assertIn("输入中", win.lbl_entry_state.text())
                self.assertIn("旋律", win.lbl_entry_state.text())
                self.assertEqual(win._page_count, 1)
                self.assertEqual(win._entry_track_idx, 0)
                tr = win.score.tracks[0]
                # 1 2 -5 =6 7<空格> #4
                for tok in ["1", "2"]:
                    self.assertTrue(self._key(win, tok))
                self.assertTrue(self._key(win, "-"))
                self.assertIn("半拍", win.lbl_entry_state.text())
                self.assertTrue(self._key(win, "5"))
                self.assertTrue(self._key(win, "="))
                self.assertIn("1/4拍", win.lbl_entry_state.text())
                self.assertTrue(self._key(win, "6"))
                self.assertTrue(self._key(win, "7"))
                self.assertTrue(self._key(win, "Space"))
                self.assertTrue(self._key(win, "#"))
                self.assertTrue(self._key(win, "4"))
                notes = tr.notes
                self.assertEqual([(str(n.start), str(n.dur), n.pitch) for n in notes],
                                 [("0", "1", 60), ("1", "1", 62), ("2", "1/2", 67),
                                  ("5/2", "1/4", 69), ("11/4", "3/2", 71), ("17/4", "1", 66)])
                self.assertEqual(tr.notes[-1].pitch, 66)       # #4 = F#4
                # 文本同步且可重新解析
                txt = win.text_edit.toPlainText()
                self.assertIn("[音轨] 旋律", txt)
                self.assertIn("#4", txt)
                sc2 = parse_jianpu_text(txt)
                self.assertEqual([(n.pitch, n.dur) for n in sc2.tracks[0].notes],
                                 [(n.pitch, n.dur) for n in notes])
                # Backspace 撤销最后一个音
                self.assertTrue(self._key(win, "Backspace"))
                self.assertEqual(len(tr.notes), 5)
                # 再按一次 Space：给前音 7 再增加一个附点时值 → 3/2 + 1/2 = 2 拍
                self.assertTrue(self._key(win, "Space"))
                self.assertEqual(tr.notes[4].dur, Fraction(2))
                # 数字 1-7/0 固定键且不修改设置；0 只前进拍位、不新建音符；Esc 退出输入模式
                cur_before = win._entry_cursor
                n_before = len(tr.notes)
                self.assertTrue(self._key(win, "0"))
                self.assertEqual(len(tr.notes), n_before)
                self.assertEqual(win._entry_cursor, cur_before + 1)
                self.assertTrue(self._key(win, "Esc"))
                self.assertFalse(win._input_mode)
                self.assertFalse(win.btn_kb_input.isChecked())
            finally:
                win.close()

    def test_triplet_octave_and_midi_entry(self):
        with _IsolatedSettings():
            win = self._new_win()
            try:
                win.new_blank_score()
                QApplication.processEvents()
                tr = win.score.tracks[0]
                # Ctrl+3 三连音：先输入三个八分音符
                for tok in ["-", "1", "-", "2", "-", "3"]:
                    self.assertTrue(self._key(win, tok))
                self.assertEqual([n.dur for n in tr.notes], [Fraction(1, 2)] * 3)
                ok = self._key(win, "3", mods=Qt.ControlModifier, keycode=Qt.Key_3)
                self.assertTrue(ok)
                self.assertEqual([str(n.dur) for n in tr.notes], ["1/3", "1/3", "1/3"])
                self.assertEqual([str(n.start) for n in tr.notes], ["0", "1/3", "2/3"])
                self.assertIn("( 1_ 2_ 3_ )", win.text_edit.toPlainText())
                # 八度键：前音升 / 降八度
                p0 = tr.notes[-1].pitch
                self.assertTrue(self._key(win, "'"))
                self.assertEqual(tr.notes[-1].pitch, p0 + 12)
                self.assertTrue(self._key(win, ","))
                self.assertEqual(tr.notes[-1].pitch, p0)

                # 换干净空白谱测试 MIDI 输入（沿用待输入时值）
                win.new_blank_score()
                QApplication.processEvents()
                tr = win.score.tracks[0]
                self._key(win, "-")                    # 半拍前缀
                win._entry_insert_midi(64, 100)        # E4
                win._entry_insert_midi(67, 88)         # G4
                # 待输入时值为一次性前缀：第 1 个 MIDI 音为半拍，第 2 个恢复默认四分音符
                self.assertEqual([(str(n.dur), n.pitch, n.velocity) for n in tr.notes],
                                 [("1/2", 64, 100), ("1", 67, 88)])
                # 未知按键不消费；关闭输入模式后画布上的数字键不再写入音符
                self.assertFalse(self._key(win, "q"))
                win._set_input_mode(False)
                self.assertFalse(win._input_mode)
                self.assertFalse(win.btn_kb_input.isChecked())
                n0 = len(tr.notes)
                ev = QKeyEvent(QEvent.KeyPress, Qt.Key_1, Qt.NoModifier, "1")
                QApplication.sendEvent(win.canvas, ev)
                self.assertEqual(len(tr.notes), n0)
            finally:
                win.close()

    def test_track_rename_group_bracket_sync_and_insert(self):
        with _IsolatedSettings():
            win = self._new_win()
            try:
                win.new_blank_score()
                QApplication.processEvents()
                # 末尾插入新轨（新组）
                win._insert_new_track("end", None, True)
                QApplication.processEvents()
                self.assertEqual(len(win.score.tracks), 2)
                self.assertEqual([t.group for t in win.score.tracks], ["1", "2"])
                self.assertEqual(win.score.tracks[1].name, "音轨 2")
                self.assertEqual(win._entry_track_idx, 1)
                # 在第 1 轨下方插入（同组）
                win._insert_new_track("below", ref_idx=0, new_group=False)
                QApplication.processEvents()
                self.assertEqual(len(win.score.tracks), 3)
                self.assertEqual([t.group for t in win.score.tracks], ["1", "1", "2"])
                self.assertEqual(win._entry_track_idx, 1)
                # 改名（直接编辑音轨行输入框）
                self.assertGreaterEqual(len(win._track_name_edits), 3)
                ed = next(ed for i, ed in win._track_name_edits if i == 0)
                ed.setText("主旋律")
                win._on_track_name_edited(0, ed)
                QApplication.processEvents()
                self.assertEqual(win.score.tracks[0].name, "主旋律")
                self.assertIn("主旋律", win.input_track_combo.itemText(0))
                self.assertIn("[音轨] 主旋律", win.text_edit.toPlainText())
                # 空名自动恢复“音轨 N”
                ed = next(ed for i, ed in win._track_name_edits if i == 0)
                ed.setText("   ")
                win._on_track_name_edited(0, ed)
                QApplication.processEvents()
                self.assertEqual(win.score.tracks[0].name, "音轨 1")

                # 把第 1、2 轨归入文字组“高声部”，设置方括号并检验同组同步
                cb = QComboBox()
                cb.setEditable(True)
                cb.addItem("高声部")
                cb.setCurrentText("高声部")
                win._on_track_group_committed(0, cb)
                QApplication.processEvents()
                win._on_track_group_committed(1, cb)
                QApplication.processEvents()
                self.assertEqual([t.group for t in win.score.tracks], ["高声部", "高声部", "2"])
                bc = QComboBox()
                bc.addItem("方括号", "square")
                bc.addItem("花括号", "brace")
                bc.addItem("不括", "none")
                bc.setCurrentIndex(1)                  # 花括号
                win._on_track_bracket_style_combo(0, bc)
                QApplication.processEvents()
                # 同组两轨同步为花括号，另一组不受影响
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["brace", "brace", "none"])
                # 在组内另一条音轨上改为“不括”，同组同步为 none
                bc.setCurrentIndex(2)
                win._on_track_bracket_style_combo(1, bc)
                QApplication.processEvents()
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["none", "none", "none"])
                # 第 3 轨改名为花括号组内同步：把第 3 轨并入“高声部”后自动继承该组样式 none
                cb.setCurrentText("高声部")
                win._on_track_group_committed(2, cb)
                QApplication.processEvents()
                self.assertEqual([t.group for t in win.score.tracks], ["高声部"] * 3)
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["none"] * 3)
                # 改回方括号并检查谱面（无括号路径）与文本往返保留组别
                bc.setCurrentIndex(0)
                win._on_track_bracket_style_combo(1, bc)
                QApplication.processEvents()
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["square"] * 3)
                txt = win.text_edit.toPlainText()
                sc2 = parse_jianpu_text(txt)
                self.assertEqual([(t.group, t.bracket_style) for t in sc2.tracks],
                                 [("高声部", "square")] * 3)
                # 不同组各自使用不同括号：第 3 轨拆到“低声部”并设为花括号
                cb.setCurrentText("低声部")
                win._on_track_group_committed(2, cb)
                QApplication.processEvents()
                bc.setCurrentIndex(1)
                win._on_track_bracket_style_combo(2, bc)
                QApplication.processEvents()
                self.assertEqual([(t.group, t.bracket_style) for t in win.score.tracks],
                                 [("高声部", "square"), ("高声部", "square"), ("低声部", "brace")])
                sc3 = parse_jianpu_text(win.text_edit.toPlainText())
                self.assertEqual([(t.group, t.bracket_style) for t in sc3.tracks],
                                 [("高声部", "square"), ("高声部", "square"), ("低声部", "brace")])
                # 拖动排序同步改变音轨顺序，设置跟随原音轨
                win._on_track_reordered(0, 3)         # 把第 1 轨拖到末尾
                QApplication.processEvents()
                self.assertEqual([t.group for t in win.score.tracks], ["高声部", "低声部", "高声部"])
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["square", "brace", "square"])
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)