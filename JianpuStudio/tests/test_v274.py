# -*- coding: utf-8 -*-
"""v2.7.4 回归测试：参考资料比例、多段歌词段号、前奏无含义括号、合唱动态显隐、
每轨 MIDI 音色/端口/通道、多段歌词对话框与设置页。"""
import os
import sys
import shutil
import tempfile
import unittest
from fractions import Fraction

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import mido
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel

_app = QApplication.instance() or QApplication([])

from app.dialogs import SettingsDialog
from app.jianpu_text import JianpuParseError, parse_jianpu_text, score_to_text
from app.layout import RenderOptions, layout_score, options_from_preset
from app.midi_io import export_midi, load_midi
from app.model import (CUSTOM_INSTRUMENTS_KEY, Note, Score, Track, format_custom_instruments,
                       parse_custom_instruments, resolve_instrument)
from app.player import PlaybackEngine


def _pump(n=8):
    for _ in range(n):
        QApplication.processEvents()


class _IsolatedSettings:
    def __enter__(self):
        self._old_format = QSettings.defaultFormat()
        self._tmp = tempfile.mkdtemp(prefix="jp274ui_")
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._tmp)
        return self

    def __exit__(self, *exc):
        QSettings.setDefaultFormat(self._old_format)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, "")
        shutil.rmtree(self._tmp, ignore_errors=True)
        return False


SOLO_TXT = """标题: 多段歌词与前奏括号测试
调号: 1=G
拍号: 4/4
速度: 96
---
[音轨] 独唱
| (( 6 6 1 2 | 3 4 5 6 | 3 - 2 - )) | 1 2 3 4 | 5 6 5 - | 1 - - - |
歌词: 这 是 第 一 段 歌 词 演 示 啊 朋 友 请 听 我 唱 完 这
歌词: 这 是 第 二 段 歌 词 演 示 啊 朋 友 请 听 我 唱 完 这
"""

CHOIR_TXT = """标题: 齐唱转分轨测试
调号: 1=C
拍号: 4/4
速度: 100
---
[音轨] 合唱
| 1 2 3 4 | 5 5 5 - | 6 6 6 - | 5 - - - | 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 0 0 0 0 |
[音轨] 男高 I
| 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 1 1 1 - | 2 2 2 - | 3 - 3 - | 2 - - - |
[音轨] 男高 II
| 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 3 3 3 - | 2 2 2 - | 1 - 1 - | 7, - - - |
[音轨] 男低
| 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 0 0 0 0 | 5, 5, 5, - | 6, 6, 6, - | 5, - 3, - | 2, - - - |
"""


def _phrase_paths(lay):
    out = []
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") != "path" or not getattr(it, "path", None) or not getattr(it, "fill", False):
                continue
            xs, ys = [], []
            for cmd in it.path:
                nums = [v for v in cmd[1:] if isinstance(v, (int, float))]
                xs += nums[0::2]
                ys += nums[1::2]
            if ys and (max(ys) - min(ys)) > 20:
                out.append((it, min(xs), max(xs), min(ys), max(ys)))
    return out


class V274TextRoundTripTests(unittest.TestCase):
    def test_phrase_parens_roundtrip_and_tuplet_disambiguation(self):
        sc = parse_jianpu_text(SOLO_TXT)
        tr = sc.tracks[0]
        self.assertEqual(tr.paren_ranges, [(Fraction(0), Fraction(12))])
        self.assertEqual(len(tr.notes), 18)
        txt = score_to_text(sc, "multi")
        self.assertIn("(( ", txt)
        self.assertIn(" )) ", txt)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[0].paren_ranges, [(Fraction(0), Fraction(12))])
        self.assertEqual([(n.start, n.dur) for n in sc2.tracks[0].notes],
                         [(n.start, n.dur) for n in tr.notes])
        # 单圆括号连音组仍按连音解析，不误判为前奏括号
        sc3 = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| ( 5_ 6_ 7_ ) 1 2 3 |\n")
        self.assertEqual(sc3.tracks[0].paren_ranges, [])
        self.assertEqual([n.dur for n in sc3.tracks[0].notes[:3]],
                         [Fraction(1, 3), Fraction(1, 3), Fraction(1, 3)])
        # 非连音的单圆括号作为片段括号
        sc4 = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| ( 1 2 ) 3 4 |\n")
        self.assertEqual(sc4.tracks[0].paren_ranges, [(Fraction(0), Fraction(2))])
        with self.assertRaises(JianpuParseError):
            parse_jianpu_text("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| (( 1 2 | 3 4 |\n")

    def test_multi_verse_lyrics_roundtrip(self):
        sc = parse_jianpu_text(SOLO_TXT)
        tr = sc.tracks[0]
        self.assertEqual(tr.notes[0].lyric_for_verse(0), "这")
        self.assertEqual(tr.notes[0].lyric_for_verse(1), "这")
        self.assertEqual(tr.notes[2].lyric_for_verse(0), "第")
        self.assertEqual(tr.notes[2].lyric_for_verse(1), "第")
        self.assertEqual(tr.notes[4].lyric_for_verse(0), "段")
        self.assertEqual(tr.notes[4].lyric_for_verse(1), "段")
        txt = score_to_text(sc, "multi")
        self.assertEqual(txt.count("歌词:"), 2)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual([n.lyric_for_verse(0) for n in sc2.tracks[0].notes],
                         [n.lyric_for_verse(0) for n in tr.notes])
        self.assertEqual([n.lyric_for_verse(1) for n in sc2.tracks[0].notes],
                         [n.lyric_for_verse(1) for n in tr.notes])

    def test_instrument_port_channel_roundtrip(self):
        txt = ("标题: 音色测试\n调号: 1=C\n拍号: 4/4\n---\n"
               "[音轨] 弦乐\n音色: 小提琴\n端口: Profire 610 MIDI\n通道: 3\n| 1 2 3 4 |\n"
               "[音轨] 长笛\n音色: @Kontakt 长笛\n| (( 5 6 7 1 )) |\n"
               "[音轨] 自动\n| 1 - - - |\n")
        sc = parse_jianpu_text(txt)
        self.assertEqual(len(sc.tracks), 3)
        t0, t1, t2 = sc.tracks
        self.assertEqual((t0.instrument_mode, t0.program, t0.midi_port, t0.midi_channel),
                         ("gm", 40, "Profire 610 MIDI", 2))
        self.assertEqual((t1.instrument_mode, t1.instrument_custom), ("custom", "Kontakt 长笛"))
        self.assertEqual(t2.instrument_mode, "auto")
        self.assertEqual(t2.instrument_name, "跟随音源")
        out = score_to_text(sc, "multi")
        self.assertIn("音色: 小提琴", out)
        self.assertIn("音色: @Kontakt 长笛", out)
        self.assertIn("端口: Profire 610 MIDI", out)
        self.assertIn("通道: 3", out)
        sc2 = parse_jianpu_text(out)
        self.assertEqual((sc2.tracks[0].instrument_mode, sc2.tracks[0].program,
                          sc2.tracks[0].midi_port, sc2.tracks[0].midi_channel),
                         ("gm", 40, "Profire 610 MIDI", 2))
        self.assertEqual((sc2.tracks[1].instrument_mode, sc2.tracks[1].instrument_custom),
                         ("custom", "Kontakt 长笛"))
        # 自动音轨不输出多余元数据
        self.assertNotIn("端口:", out.split("[音轨] 自动")[1])

    def test_custom_library_parse_format_and_resolve(self):
        entries = parse_custom_instruments("交响弦乐 = 0:48\nKontakt 长笛 = 0:0:73\n钢琴 = 0\n# 注释\n")
        self.assertEqual(entries[0], {"name": "交响弦乐", "program": 48, "bank_msb": 0, "bank_lsb": -1})
        self.assertEqual(entries[1], {"name": "Kontakt 长笛", "program": 73, "bank_msb": 0, "bank_lsb": 0})
        self.assertEqual(entries[2], {"name": "钢琴", "program": 0, "bank_msb": -1, "bank_lsb": -1})
        txt = format_custom_instruments(entries)
        self.assertEqual(parse_custom_instruments(txt), entries)
        with self.assertRaises(ValueError):
            parse_custom_instruments("坏行没有等号")
        with self.assertRaises(ValueError):
            parse_custom_instruments("越界 = 200")
        t = Track(name="t", program=5, notes=[], instrument_mode="custom", instrument_custom="Kontakt 长笛")
        r = resolve_instrument(t, entries)
        self.assertTrue(r["send_program"])
        self.assertEqual((r["program"], r["bank_msb"], r["bank_lsb"]), (73, 0, 0))
        t.instrument_custom = "不存在"
        r2 = resolve_instrument(t, entries)
        self.assertFalse(r2["send_program"])
        ta = Track(name="a", program=33, notes=[], instrument_mode="auto")
        self.assertFalse(resolve_instrument(ta, entries)["send_program"])


class V274LayoutTests(unittest.TestCase):
    def test_lyric_proportions_verse_numbers_and_barline_height(self):
        sc = parse_jianpu_text(SOLO_TXT)
        o = options_from_preset("经典")
        o.measures_per_line = 4
        lay = layout_score(sc, o, "multi")
        S = int(round(o.font_size * 96.0 / 72.0))
        lyr_px = max(12.0, S * 0.80)
        all_items = [it for pg in lay.pages for it in pg]
        # 歌词字号应明显大于旧版（约 0.68S），达到 0.80S 量级
        lyric_items = [it for it in all_items if getattr(it, "kind", "") == "text" and it.text in ("这", "是")]
        # “这/是”各两段；“这”在首尾各出现一次
        self.assertEqual(len(lyric_items), 6)
        for it in lyric_items:
            self.assertAlmostEqual(float(it.size), lyr_px, delta=0.6)
            self.assertGreaterEqual(float(it.size), S * 0.78)
        # 多段歌词段号 1./2. 各一处，行距约 1.42×歌词字号
        nums = [it for it in all_items if getattr(it, "kind", "") == "text" and it.text in ("1.", "2.")]
        self.assertEqual(sorted(it.text for it in nums), ["1.", "2."])
        self.assertAlmostEqual(abs(float(nums[0].y) - float(nums[1].y)), lyr_px * 1.42, delta=1.5)
        # 小节线高度：相对字号 S 明显加高，接近专业总谱比例（约 2×数字视觉高度 / ≈1.8–2.1S）
        heights = [h["y1"] - h["y0"] for h in lay.measure_handles if h.get("measure") == 1]
        self.assertTrue(heights)
        self.assertGreaterEqual(heights[0] / S, 1.50)
        self.assertLessEqual(heights[0] / S, 2.20)

    def test_choir_dynamic_visibility_qi_sing_to_three_parts(self):
        sc = parse_jianpu_text(CHOIR_TXT)
        orig = [(t.name, len(t.notes)) for t in sc.tracks]
        o = options_from_preset("经典")
        o.measures_per_line = 4
        lay = layout_score(sc, o, "choir")
        texts = [it.text for pg in lay.pages for it in pg if getattr(it, "kind", "") == "text"]
        self.assertEqual(texts.count("T."), 2)
        self.assertEqual(texts.count("B."), 1)
        self.assertEqual(texts.count("S."), 0)
        # 每小节只记一次小节手柄：8 小节（第一行单轨不重复记录 4 次，第二行多声部也只记活跃轨）
        self.assertEqual(len(lay.measure_handles), 8)
        # 仅多声部系统有一条贯穿整行的细竖线（系统线是 stroke path，不是填充路径）
        tall_lines = []
        for pg in lay.pages:
            for it in pg:
                if getattr(it, "kind", "") == "path" and not getattr(it, "fill", False) and it.path:
                    ys = []
                    for cmd in it.path:
                        nums = [v for v in cmd[1:] if isinstance(v, (int, float))]
                        ys += nums[1::2]
                    if ys and (max(ys) - min(ys)) > 70 and len(it.path) <= 2:
                        tall_lines.append(it)
        self.assertEqual(len(tall_lines), 1)
        # 不改动音轨数据（音轨数量/名称/音符数保持原样，没有复制或拆分）
        self.assertEqual([(t.name, len(t.notes)) for t in sc.tracks], orig)
        # 系统切分：前 4 小节为 {0}，后 4 小节为 {1,2,3}
        from app.jianpu_line import build_lines
        from app.layout import _LayoutEngine
        lines = build_lines(sc, "choir", True, "zero")
        eng = _LayoutEngine(sc, lines, o, "choir")
        eff = eng._choir_measure_activity(8)
        self.assertEqual(eff[:4], [{0}] * 4)
        self.assertEqual(eff[4:], [{1, 2, 3}] * 4)
        systems = eng._group_choir_systems([100.0] * 8, eff, 50.0)
        self.assertEqual((systems[0][0], systems[1][0]), ([0, 1, 2, 3], [4, 5, 6, 7]))
        self.assertEqual((systems[0][1], systems[1][1]), ((0,), (1, 2, 3)))

    def test_choir_single_active_switch_stays_plain_single_line(self):
        txt = ("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律一\n| 1 2 3 4 | 5 5 5 - | 0 0 0 0 | 0 0 0 0 |\n"
               "[音轨] 旋律二\n| 0 0 0 0 | 0 0 0 0 | 6 6 5 - | 4 - - - |\n")
        sc = parse_jianpu_text(txt)
        o = options_from_preset("经典")
        o.measures_per_line = 4
        lay = layout_score(sc, o, "choir")
        texts = [it.text for pg in lay.pages for it in pg if getattr(it, "kind", "") == "text"]
        self.assertNotIn("V1", texts)
        self.assertNotIn("V2", texts)
        tall_lines = []
        for it in [x for pg in lay.pages for x in pg]:
            if getattr(it, "kind", "") == "path" and not getattr(it, "fill", False) and it.path:
                ys = []
                for cmd in it.path:
                    nums = [v for v in cmd[1:] if isinstance(v, (int, float))]
                    ys += nums[1::2]
                if ys and (max(ys) - min(ys)) > 70 and len(it.path) <= 2:
                    tall_lines.append(it)
        self.assertEqual(tall_lines, [])
        self.assertEqual(len(lay.measure_handles), 4)

    def test_phrase_parens_render_open_and_close_across_systems(self):
        sc = parse_jianpu_text(SOLO_TXT)
        o = options_from_preset("经典")
        o.measures_per_line = 2
        lay = layout_score(sc, o, "multi")
        paths = _phrase_paths(lay)
        self.assertEqual(len(paths), 2, "跨系统前奏括号应只在起始行画左括号、结束行画右括号")
        self.assertLess(paths[0][2], paths[1][1])
        # 回退到每行 4 小节时也完整绘制一对括号
        o2 = options_from_preset("经典")
        o2.measures_per_line = 4
        lay2 = layout_score(sc, o2, "multi")
        self.assertEqual(len(_phrase_paths(lay2)), 2)

    def test_phrase_parens_do_not_change_playback_events(self):
        sc1 = parse_jianpu_text(SOLO_TXT)
        sc2 = parse_jianpu_text(SOLO_TXT.replace("(( ", "").replace(" ))", ""))
        self.assertEqual(sc2.tracks[0].paren_ranges, [])
        e1, b1 = PlaybackEngine().build_events(sc1)
        e2, b2 = PlaybackEngine().build_events(sc2)
        self.assertEqual(b1, b2)
        # 去掉端口字段后事件里的 (time, order, status, d1, d2) 完全一致
        self.assertEqual([(e[0], e[1], e[3], e[4], e[5]) for e in e1],
                         [(e[0], e[1], e[3], e[4], e[5]) for e in e2])


class V274MidiTests(unittest.TestCase):
    def _score(self):
        tr_auto = Track(name="跟随", program=0, notes=[Note(60, Fraction(0), Fraction(1))], instrument_mode="auto")
        tr_gm = Track(name="小提琴", program=40, notes=[Note(62, Fraction(0), Fraction(1))],
                      instrument_mode="gm", midi_channel=2)
        tr_custom = Track(name="长笛", program=0, notes=[Note(64, Fraction(0), Fraction(1))],
                          instrument_mode="custom", instrument_custom="Kontakt 长笛", midi_port="LoopMIDI A")
        tr_other = Track(name="弦乐", program=0, notes=[Note(65, Fraction(0), Fraction(1))],
                         midi_port="LoopMIDI A")
        sc = Score(title="音色测试", tracks=[tr_auto, tr_gm, tr_custom, tr_other])
        return sc, parse_custom_instruments("Kontakt 长笛 = 0:0:73")

    def test_build_events_modes_channels_ports_and_banks(self):
        sc, lib = self._score()
        eng = PlaybackEngine()
        eng.custom_instruments = lib
        events, _end = eng.build_events(sc)
        progs = {}
        banks = {}
        ports = {}
        for e in events:
            t, order, port, st, d1, d2 = e
            if st & 0xF0 == 0xC0:
                progs[(port, st & 0x0F)] = d1
            if (t < 1e-9 and st & 0xF0 == 0xB0 and d1 in (0, 32)
                    and not (port == "" and st & 0x0F == 0)):
                banks.setdefault((port, st & 0x0F), []).append((d1, d2))
            if st & 0xF0 == 0x90:
                ports[(port, st & 0x0F, d1)] = port
        # 跟随音源：绝不发 Program Change；GM 第 3 轨通道 2 发 40（默认端口）
        self.assertIn(("", 2), progs)
        self.assertEqual(progs[("", 2)], 40)
        self.assertNotIn(("", 0), progs, "auto 轨不应发送 Program Change")
        # 自定义轨在独立端口 LoopMIDI A 使用通道 0，带 Bank 0/0 + Program 73
        self.assertEqual(banks.get(("LoopMIDI A", 0))[:2], [(0, 0), (32, 0)])
        self.assertEqual(progs.get(("LoopMIDI A", 0)), 73)
        # 映射端口记录：auto 与 GM 在默认端口，自定义/other 在 LoopMIDI A
        self.assertIn(("", 0, 60), ports)
        self.assertIn(("", 2, 62), ports)
        self.assertIn(("LoopMIDI A", 0, 64), ports)
        self.assertIn(("LoopMIDI A", 1, 65), ports)

    def test_export_midi_custom_bank_and_explicit_channel(self):
        sc, lib = self._score()
        tmp = tempfile.mkdtemp(prefix="jp274mid_")
        try:
            p = os.path.join(tmp, "out.mid")
            export_midi(sc, p, mode="multi", selected_only=True, custom_library=lib)
            mid = mido.MidiFile(p)
            tracks = mid.tracks[1:]
            self.assertEqual(len(tracks), 4)
            # 第一轨 auto：沿用 program 0，仅一个 program_change
            t0 = tracks[0]
            pc0 = [m for m in t0 if m.type == "program_change"]
            self.assertEqual((pc0[0].channel, pc0[0].program), (0, 0))
            self.assertFalse([m for m in t0 if m.type == "control_change" and m.control in (0, 32)])
            # 第二轨 GM 显式通道 2（显示通道 3）
            t1 = tracks[1]
            pc1 = [m for m in t1 if m.type == "program_change"][0]
            self.assertEqual((pc1.channel, pc1.program), (2, 40))
            # 第三轨自定义：先 CC0=0, CC32=0 再 program 73
            t2 = tracks[2]
            setup2 = [m for m in t2 if m.type in ("control_change", "program_change") and m.time == 0]
            vals = [(m.type, getattr(m, "control", None), getattr(m, "program", None), m.value if m.type == "control_change" else None) for m in setup2]
            self.assertEqual(vals[:3], [("control_change", 0, None, 0), ("control_change", 32, None, 0),
                                        ("program_change", None, 73, None)])
            # 通道规划：显式通道 2 保留给 GM 轨；auto 轨取 0；自定义与 other 依次取 1/3
            self.assertEqual([m.channel for m in t2 if m.type == "note_on"][0], 1)
            t3 = tracks[3]
            self.assertEqual([m.channel for m in t3 if m.type == "note_on"][0], 3)
            # 重新导入：带 program_change 的音轨为 gm
            sc2 = load_midi(p)
            self.assertEqual([tr.instrument_mode for tr in sc2.tracks], ["gm", "gm", "gm", "gm"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_load_midi_without_program_change_stays_auto(self):
        tmp = tempfile.mkdtemp(prefix="jp274mid_")
        try:
            p = os.path.join(tmp, "noprog.mid")
            mid = mido.MidiFile(type=1, ticks_per_beat=480)
            mt = mido.MidiTrack()
            mid.tracks.append(mt)
            mt.append(mido.MetaMessage("track_name", name="Melody", time=0))
            mt.append(mido.Message("note_on", channel=0, note=60, velocity=80, time=0))
            mt.append(mido.Message("note_off", channel=0, note=60, velocity=0, time=480))
            mid.save(p)
            sc = load_midi(p)
            self.assertEqual(len(sc.tracks), 1)
            self.assertEqual(sc.tracks[0].instrument_mode, "auto")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class V274WindowTests(unittest.TestCase):
    def _win(self):
        from app.main_window import MainWindow
        win = MainWindow()
        win.resize(1440, 920)
        win.show()
        _pump(12)
        return win

    def test_track_instrument_combo_and_settings_midi_tab(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                self.assertEqual(len(win._track_instrument_combos), len(win.score.tracks))
                tr = win.score.tracks[0]
                combo = win._track_instrument_combos[0][1]
                self.assertEqual(combo.itemData(0), "auto")
                self.assertEqual(combo.itemText(0), "跟随音源（默认）")
                self.assertGreaterEqual(combo.findData("gm:40"), 0)
                self.assertGreaterEqual(combo.findData("gm:127"), 0)
                combo.setCurrentIndex(combo.findData("gm:40"))
                win._on_track_instrument_combo(0, combo)
                _pump(10)
                self.assertEqual((tr.instrument_mode, tr.program), ("gm", 40))
                self.assertEqual(tr.instrument_name, "小提琴")
                self.assertIn("音色: 小提琴", win.text_edit.toPlainText())
                combo.setCurrentIndex(combo.findData("auto"))
                win._on_track_instrument_combo(0, combo)
                _pump(10)
                self.assertEqual(tr.instrument_mode, "auto")
                self.assertEqual(tr.instrument_name, "跟随音源")
                # 设置页 → MIDI 音色：自定义库与每轨端口/通道
                dlg = SettingsDialog(win, win.settings, tracks=win.score.tracks, devices=[(-1, "系统默认 · GS"), (0, "LoopMIDI A")])
                self.assertEqual(dlg.tabs.count(), 3)
                self.assertIn("MIDI", dlg.tabs.tabText(2))
                dlg.ed_custom.setPlainText("交响弦乐 = 0:48\nKontakt 长笛 = 0:0:73")
                dlg._track_port_combos[1].setCurrentIndex(dlg._track_port_combos[1].findData("LoopMIDI A"))
                dlg._track_chan_combos[1].setCurrentIndex(dlg._track_chan_combos[1].findData(4))
                vals = dlg.save()
                dlg.close()
                _pump(5)
                lib = vals["midi/custom_library"]
                self.assertEqual([e["name"] for e in lib], ["交响弦乐", "Kontakt 长笛"])
                self.assertEqual(win.score.tracks[1].midi_port, "LoopMIDI A")
                self.assertEqual(win.score.tracks[1].midi_channel, 4)
                self.assertEqual(len(win.custom_instruments), 2)
                self.assertEqual(win.player.custom_instruments, win.custom_instruments)
                self.assertEqual(win.score.tracks[0].midi_port, "")
                self.assertEqual(win.score.tracks[0].midi_channel, -1)
            finally:
                win.close()
                _pump(3)

    def test_lyric_channel_and_paren_context_actions(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                tr = win.score.tracks[0]
                # v2.7.5：多段歌词对话框已取消；改为右键音符下方“插入歌词”新增通道并像第 1 段一样行内编辑
                self.assertFalse(hasattr(win, "_edit_lyrics_multi"))
                win._insert_lyric_channel(0)
                _pump(12)
                self.assertTrue(win.canvas.lyric_editing())
                self.assertEqual(int(win.canvas._lyric_ctx.get("verse", 0)), 1)
                self.assertEqual(tr.lyric_channels, 2)
                ents = list(win.canvas._lyric_entries or [])
                self.assertTrue(ents)
                items = [(e["onset"], "凝" if i == 0 else ("望" if i == 1 else "")) for i, e in enumerate(ents)]
                win._on_lyrics_committed({"track": 0, "verse": 1, "items": items})
                _pump(12)
                onsets = sorted({n.start for n in tr.notes if not getattr(n, "grace", False) and n.dur > 0})
                first_notes = [next(n for n in tr.notes if n.start == st and not getattr(n, "grace", False)) for st in onsets]
                self.assertEqual(first_notes[0].lyric_for_verse(1), "凝")
                self.assertEqual(first_notes[1].lyric_for_verse(1), "望")
                # 第 1 段同样按行内编辑写入主歌词，确保两段都有段号
                win._edit_lyrics(0, 0)
                _pump(8)
                win._on_lyrics_committed({"track": 0, "verse": 0,
                                          "items": [(onsets[0], "遥"), (onsets[1], "望")]})
                _pump(12)
                txt = win.text_edit.toPlainText()
                self.assertGreaterEqual(txt.count("歌词:"), 2)
                all_txt = [it.text for pg in win._last_layout.pages for it in pg
                           if getattr(it, "kind", "") == "text"]
                self.assertIn("1.", all_txt)
                self.assertIn("2.", all_txt)
                # 右键前奏括号动作：设起点/终点 → 合并成范围；包住小节；清空
                base_paths = len(_phrase_paths(win._last_layout))
                win._apply_paren_action("start", 0, Fraction(8), Fraction(1))
                win._apply_paren_action("end", 0, Fraction(8), Fraction(2))
                _pump(10)
                self.assertEqual(tr.paren_ranges, [(Fraction(8), Fraction(10))])
                self.assertEqual(len(_phrase_paths(win._last_layout)), base_paths + 2)
                win._apply_paren_action("measure", 0, Fraction(0), Fraction(1))
                _pump(10)
                self.assertEqual(tr.paren_ranges, [(Fraction(0), Fraction(4)), (Fraction(8), Fraction(10))])
                self.assertIn("(( ", win.text_edit.toPlainText())
                self.assertEqual(len(_phrase_paths(win._last_layout)), base_paths + 4)
                win._apply_paren_action("clear", 0, Fraction(0), Fraction(1))
                _pump(10)
                self.assertEqual(tr.paren_ranges, [])
                self.assertNotIn("(( ", win.text_edit.toPlainText())
                self.assertEqual(len(_phrase_paths(win._last_layout)), base_paths)
            finally:
                win.close()
                _pump(3)

    def test_lyrics_verses_dialog_removed(self):
        from app import dialogs as dlg_mod
        self.assertFalse(hasattr(dlg_mod, "LyricsVersesDialog"))
        # 显式通道数可在文本往返中保留（即使第 2 段为空）
        from app.jianpu_text import parse_jianpu_text, score_to_text
        sc = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n| 1 2 3 4 |\n")
        sc.tracks[0].lyric_channels = 2
        txt = score_to_text(sc, mode="multi")
        self.assertEqual(txt.count("歌词:"), 2)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[0].lyric_verse_count(), 2)


if __name__ == "__main__":
    unittest.main()
