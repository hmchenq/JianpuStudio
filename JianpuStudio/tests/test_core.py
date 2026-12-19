# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.jianpu_line import build_lines, decompose_duration
from app.jianpu_text import JianpuParseError, parse_jianpu_text, score_to_text
from app.midi_io import export_midi, load_midi
from app.model import Note, Score, Track
from app.fuzzy import fuzzy_correct
from app.theory import (jianpu_to_pitch, key_label, parse_key, pitch_to_jianpu)


class TheoryTests(unittest.TestCase):
    def test_pitch_roundtrip(self):
        for tonic, flats in [(0, False), (7, False), (5, True), (10, True), (3, True)]:
            for p in range(36, 96):
                acc, digit, octv = pitch_to_jianpu(p, tonic, flats)
                self.assertEqual(jianpu_to_pitch(acc, digit, octv, tonic), p, (p, tonic, flats))

    def test_key_parse(self):
        self.assertEqual(parse_key("1=bB"), (10, True))
        self.assertEqual(parse_key("1=#F"), (6, False))
        self.assertEqual(parse_key("Bb"), (10, True))
        self.assertEqual(parse_key("F#"), (6, False))
        self.assertEqual(parse_key("bE大调"), (3, True))
        self.assertEqual(parse_key("B"), (11, False))
        self.assertEqual(key_label(10, True), "1=bB")

    def test_jianpu_examples(self):
        # 1=G：G4 是中音 1，D5 是中音 5，C4 是低音 4
        self.assertEqual(pitch_to_jianpu(67, 7), ("", 1, 0))
        self.assertEqual(pitch_to_jianpu(74, 7), ("", 5, 0))
        self.assertEqual(pitch_to_jianpu(60, 7), ("", 4, -1))
        # 1=F 使用降号：F4 是 1，Bb4 是 4，Eb5 是 b7
        self.assertEqual(pitch_to_jianpu(70, 5, True), ("", 4, 0))
        self.assertEqual(pitch_to_jianpu(75, 5, True), ("b", 7, 0))


class DecomposeTests(unittest.TestCase):
    def test_values(self):
        self.assertEqual(decompose_duration(Fraction(1)), [Fraction(1)])
        self.assertEqual(decompose_duration(Fraction(3, 2)), [Fraction(3, 2)])
        self.assertEqual(decompose_duration(Fraction(2)), [Fraction(2)])
        self.assertEqual(decompose_duration(Fraction(5, 2)), [Fraction(2), Fraction(1, 2)])
        self.assertEqual(decompose_duration(Fraction(3, 4)), [Fraction(3, 4)])
        self.assertEqual(decompose_duration(Fraction(5, 4)), [Fraction(1), Fraction(1, 4)])


class TextRoundTripTests(unittest.TestCase):
    TEXT = """标题: 测试曲
作者: 张三
调号: 1=G
拍号: 3/4
速度: 88

| 5 6 1' 2' | [1 3 5]_ 5, 2 | 3. 2 1 | 0 0 0 | 6__ 5__ 3 2. 1 |
"""

    def test_parse(self):
        s = parse_jianpu_text(self.TEXT)
        self.assertEqual(s.title, "测试曲")
        self.assertEqual(s.author, "张三")
        self.assertEqual((s.tonic, s.use_flats), (7, False))
        self.assertEqual((s.time_num, s.time_den), (3, 4))
        self.assertEqual(s.bpm, 88)
        self.assertEqual(len(s.tracks), 1)
        notes = s.tracks[0].notes
        # 第一小节：5 6 1' 2'（1=G：D5 E5 G5 A5）
        self.assertEqual([n.pitch for n in notes[:4]], [74, 76, 79, 81])
        # 和弦 [1 3 5]_：三个音同时从第 4 拍开始（G4 B4 D5）
        chord = [n for n in notes if n.start == 4]
        self.assertEqual(sorted(n.pitch for n in chord), [67, 71, 74])
        self.assertEqual(chord[0].dur, Fraction(1, 2))
        # 低音 5, 在第 4.5 拍
        low5 = [n for n in notes if n.start == Fraction(9, 2)]
        self.assertEqual([n.pitch for n in low5], [62])

    def test_roundtrip_midi(self):
        s = parse_jianpu_text(self.TEXT)
        s.tracks[0].notes.append(s.tracks[0].notes[0].__class__(pitch=60, start=Fraction(10), dur=Fraction(3, 2)))
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "a.mid")
            export_midi(s, p, mode="multi")
            s2 = load_midi(p)
            self.assertEqual(s2.bpm, 88)
            self.assertEqual((s2.time_num, s2.time_den), (3, 4))
            self.assertEqual(s2.tonic, 7)
            n1 = sorted((n.pitch, n.start, n.dur) for n in s.tracks[0].notes)
            n2 = sorted((n.pitch, n.start, n.dur) for n in s2.tracks[0].notes)
            self.assertEqual(n1, n2)

    def test_text_roundtrip(self):
        s = parse_jianpu_text(self.TEXT)
        t = score_to_text(s, "single")
        s2 = parse_jianpu_text(t)
        self.assertEqual(s.tracks[0].notes, s2.tracks[0].notes)
        self.assertEqual(score_to_text(s2, "single"), t)

    def test_error(self):
        with self.assertRaises(JianpuParseError):
            parse_jianpu_text("1 2 x 4")
        with self.assertRaises(JianpuParseError):
            parse_jianpu_text("- 1 2")

    def test_multi_section(self):
        txt = "调号: 1=C\n[音轨] 旋律\n| 1 2 3 4 |\n[音轨] 低音\n| 1, - 5, - |\n"
        s = parse_jianpu_text(txt)
        self.assertEqual(len(s.tracks), 2)
        self.assertEqual(s.tracks[1].name, "低音")
        self.assertEqual(s.tracks[1].notes[0].dur, Fraction(2))
        out = score_to_text(s, "multi")
        self.assertIn("[音轨] 低音", out)
        s2 = parse_jianpu_text(out)
        self.assertEqual(len(s2.tracks), 2)


class LineTests(unittest.TestCase):
    def test_measures_and_ties(self):
        s = parse_jianpu_text("拍号: 2/4\n| 1 - | 3. 5_ | 1' 2' | 5 - - |")
        lines = build_lines(s, "single")
        self.assertEqual(len(lines), 1)
        ln = lines[0]
        # 最后一小节的 5--- 实际 3 拍 > 2 拍，被小节线自动拆为两小节并用连线相接
        self.assertEqual(len(ln.measures), 5)
        kinds = [sym.kind for sym in ln.measures[0].symbols]
        self.assertEqual(kinds, ["note", "dash"])
        m2 = ln.measures[1].symbols
        self.assertTrue(m2[0].aug_dot)
        self.assertEqual(m2[1].underlines, 1)
        self.assertEqual([p.octave for p in ln.measures[2].symbols[0].pitches], [1])
        m4, m5 = ln.measures[3], ln.measures[4]
        self.assertTrue(m4.symbols[0].tie_out)
        self.assertTrue(m5.symbols[0].tie_in)
        self.assertEqual(m4.symbols[0].dur, Fraction(2))

    def test_dotted_and_sixteenth(self):
        s = parse_jianpu_text("拍号: 4/4\n| 5_ 5_ 6_ 6_ 7__ 7__ 7__ 7__ 1'__ 1'__ 1'__ 1'__ |")
        ln = build_lines(s, "single")[0]
        m = ln.measures[0]
        self.assertEqual(len(ln.measures), 1)
        self.assertEqual(sum(1 for sym in m.symbols if sym.underlines == 1), 4)
        self.assertEqual(sum(1 for sym in m.symbols if sym.underlines == 2), 8)

    def test_empty_score(self):
        self.assertEqual(build_lines(Score(), "multi"), [])


class V16Tests(unittest.TestCase):
    def test_barline_aligns_short_measure(self):
        txt = ("拍号: 4/4\n[音轨] 旋律\n| 1 2 3 4 | 5 6 7 1' |\n[音轨] 和弦\n"
               "| [1 3 5] - - - | [1 3 5]_ [1 3 5]_ [4 6 1'] [5 7 2'] | [1 3 5] - - - |\n")
        s = parse_jianpu_text(txt)
        ch = s.tracks[1]
        starts = {float(n.start) for n in ch.notes}
        self.assertIn(4.0, starts)
        self.assertIn(8.0, starts)
        lns = build_lines(s, "multi", pad_other=True, blank_rests=False)
        chord_ln = [l for l in lns if l.name == "和弦"][0]
        # 第 2 小节不足 4 拍，在末尾补休止 0
        toks = [x.to_token() for x in chord_ln.measures[1].symbols]
        self.assertIn("0", toks)
        # 第 3 小节从第 9 拍开始，不级联假延音
        for m in chord_ln.measures:
            for sym in m.symbols:
                self.assertFalse(sym.tie_in or sym.tie_out)

    def test_per_tone_ties(self):
        sc = Score(time_num=4, time_den=4)
        sc.tracks = [
            Track("旋律", notes=[Note(72, Fraction(0), Fraction(2)), Note(74, Fraction(2), Fraction(1))]),
            Track("和弦", notes=[Note(60, Fraction(0), Fraction(1)), Note(64, Fraction(0), Fraction(1)),
                              Note(60, Fraction(1), Fraction(1)), Note(64, Fraction(1), Fraction(1))]),
        ]
        ln = build_lines(sc, "single")[0]
        syms = [sy for m in ln.measures for sy in m.symbols if sy.kind == "note"]
        top = [p.midi for p in syms[0].pitches].index(72)
        self.assertEqual(syms[0].tie_out_idx, {top})
        self.assertEqual(syms[1].tie_in_idx, {top})
        self.assertEqual(syms[1].tie_out_idx, set())

    def test_fuzzy_short_and_long_bar(self):
        sc = Score(time_num=3, time_den=8)
        sc.tracks = [Track("t", notes=[Note(60, Fraction(0), Fraction(1, 2)),
                                       Note(62, Fraction(1, 2), Fraction(1, 2)),
                                       Note(64, Fraction(1), Fraction(3, 8)),
                                       Note(65, Fraction(3, 2), Fraction(3, 4))])]
        self.assertGreater(fuzzy_correct(sc, "normal"), 0)
        ns = sc.tracks[0].notes
        self.assertEqual(ns[2].dur, Fraction(1, 2))  # 少了 1/32 音符(0.125拍) → 补到八分音符
        self.assertEqual(ns[3].start, Fraction(3, 2))
        self.assertEqual(fuzzy_correct(sc, "normal"), 0)  # 幂等
        # 多了 1/16 音符(0.25拍) 的尾音 → 修剪
        sc2 = Score(time_num=4, time_den=4)
        sc2.tracks = [Track("t", notes=[Note(60, 0, 1), Note(62, 1, 1), Note(64, 2, 1),
                                        Note(65, 3, Fraction(17, 16))])]
        fuzzy_correct(sc2, "normal")
        self.assertEqual(sc2.tracks[0].notes[-1].dur, Fraction(1))

    def test_fuzzy_noop_light_keeps_legato(self):
        sc = Score(time_num=4, time_den=4)
        sc.tracks = [Track("t", notes=[Note(60, 0, 1), Note(62, 1, 1), Note(64, 2, 1),
                                        Note(65, 3, 1)])]
        self.assertEqual(fuzzy_correct(sc, "strong"), 0)
        self.assertEqual([n.dur for n in sc.tracks[0].notes], [1, 1, 1, 1])

    def test_fuzzy_exact_barline_no_change(self):
        sc = Score(time_num=4, time_den=4)
        notes = [Note(60, 0, 1), Note(62, 1, 1), Note(64, 2, 1), Note(65, 3, 1)]
        notes += [Note(72, 4 + i * 0.25 if False else Fraction(4) + Fraction(i, 4), Fraction(1, 4)) for i in range(8)]
        sc.tracks = [Track("t", notes=notes)]
        self.assertEqual(fuzzy_correct(sc, "strong"), 0)
        self.assertEqual(sc.tracks[0].notes[3].dur, Fraction(1))


if __name__ == "__main__":
    unittest.main(verbosity=2)