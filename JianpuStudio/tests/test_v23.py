# -*- coding: utf-8 -*-
"""v2.3.0 回归测试：单轨合并延音语义、合唱总谱、专业记号、多段歌词与行内编辑。"""
import os
import sys
import unittest
from fractions import Fraction as F

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

_app = QApplication.instance() or QApplication([])
from app.model import Score, Track, Note
from app.jianpu_line import build_lines
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import RenderOptions, layout_score


CHOIR_TXT = """标题: 合唱测试
副标题: 合唱谱
调号: 1=C
拍号: 4/4
速度: 80

[音轨] 女高音
歌词: 春 风 吹 _ _ _ _ _
歌词: 二 段 词 _ _ _ _ _
| ||: 1 2 3 4 | 5 3 4 5 | @1. 6 5 3 1 :|| |
[音轨] 女低音
歌词: 低 声 部 _ _ _ _ _
| 1_ 2_ 3_ 4_ 5 3 | 4 3 2 3 | 1 5 1 - |
[音轨] 男高音
| 3 3 3 3 | 2 2 2 2 | 3 5 5 1 |
[音轨] 男低音
| 1, 1, 1, 1, | 5, 5, 5, 5, | @转1=G(前7=后2) @f 1, 2, 3, 1, |
"""


class V23TextTests(unittest.TestCase):
    def test_professional_roundtrip(self):
        txt = """标题: 专业记号测试
副标题: 混声合唱
作者: hmchen
调号: 1=bB
拍号: 4/4
速度: 80

[音轨] 女高音
歌词: 小 星 星 _ _ _ _
歌词: 满 天 都 是 _ _ _
| ||: 5> 5 3 5 | 6* 5! - 5 | @mf @cresc 1' 1' 6 5 :||
| @1. @转1=G(前7=后2) 4 4 3 2 | @2. @p @dim 1 - - - |
[音轨] 女低音
| 3 3 1 3 | 4 3 - 3 | 3 3 4 3 | 2 2 1 - |
"""
        sc = parse_jianpu_text(txt)
        self.assertEqual(sc.subtitle, "混声合唱")
        self.assertEqual(len(sc.tracks), 2)
        tr0 = sc.tracks[0]
        self.assertEqual(tr0.name, "女高音")
        self.assertIn(1, sc.repeat_start)
        self.assertIn(3, sc.repeat_end)
        self.assertEqual(sc.dynamics.get(3), "mf")
        self.assertEqual(sc.dynamics.get(5), "p")
        self.assertEqual(sc.hairpins.get(3), "cresc")
        self.assertEqual(sc.hairpins.get(5), "dim")
        self.assertEqual(sc.voltas.get(4), "1.")
        self.assertEqual(sc.voltas.get(5), "2.")
        self.assertTrue(any(k[0] == 4 and k[1] == 7 for k in sc.key_changes), sc.key_changes)
        n0 = next(n for n in tr0.notes if n.start == 0 and not n.grace)
        n4 = next(n for n in tr0.notes if n.start == 4 and not n.grace)
        n5 = next(n for n in tr0.notes if n.start == 5 and not n.grace)
        self.assertTrue(n0.accent)
        self.assertTrue(n4.fermata)
        self.assertTrue(n5.breath)
        self.assertEqual(tr0.notes[0].lyric_for_verse(0), "小")
        self.assertEqual(tr0.notes[0].lyric_for_verse(1), "满")
        # 序列化 -> 再解析 -> 再序列化 必须稳定且字段保留
        t2 = score_to_text(sc, "multi")
        sc2 = parse_jianpu_text(t2)
        t3 = score_to_text(sc2, "multi")
        self.assertEqual(t2, t3)
        self.assertEqual(sc2.tracks[0].notes[0].lyric_for_verse(1), "满")
        self.assertIn(3, sc2.repeat_end)
        self.assertEqual(sc2.hairpins.get(5), "dim")
        self.assertEqual(sc2.voltas.get(5), "2.")

    def test_empty_first_verse_preserved(self):
        sc = Score(title="t", tonic=0)
        tr = Track("旋律", notes=[Note(60, F(0), F(1)), Note(62, F(1), F(1))])
        tr.notes[0].set_lyric_for_verse(1, "二")
        tr.notes[1].set_lyric_for_verse(1, "段")
        sc.tracks.append(tr)
        txt = score_to_text(sc, "single")
        self.assertEqual(txt.count("歌词:"), 2, txt)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[0].notes[0].lyric_for_verse(0), "")
        self.assertEqual(sc2.tracks[0].notes[0].lyric_for_verse(1), "二")
        self.assertEqual(sc2.tracks[0].notes[1].lyric_for_verse(1), "段")

    def test_clone_preserves_everything(self):
        sc = parse_jianpu_text(CHOIR_TXT)
        sc.tracks[0].dynamics[1] = "mf"
        sc.voltas[1] = "1."
        sc.repeat_end[1] = 2
        sc.key_changes.append((2, 7, False, "转1=G"))
        sc.tracks[0].label = "S."
        c = sc.clone()
        self.assertEqual(c.subtitle, "合唱谱")
        # v2.5 起力度/渐强按音轨保存（不再把第 4 音轨的 @f 混进第 1 音轨）
        self.assertEqual(c.tracks[0].dynamics, {1: "mf"})
        self.assertEqual(c.tracks[3].dynamics, {3: "f"})
        self.assertEqual(c.voltas.get(1), "1.")
        self.assertEqual(c.voltas.get(3), "1.")
        self.assertEqual(c.repeat_end.get(1), 2)
        self.assertEqual(c.repeat_end.get(3), 2)
        self.assertIn((2, 7, False, "转1=G"), c.key_changes)
        self.assertTrue(any(k[0] == 3 and k[1] == 7 for k in c.key_changes), c.key_changes)
        self.assertEqual(c.tracks[0].label, "S.")
        self.assertEqual(c.tracks[0].notes[0].lyric_for_verse(1), "二")
        c.tracks[0].notes[0].set_lyric_for_verse(1, "改")
        c.tracks[0].dynamics[1] = "ff"
        c.repeat_start.add(2)
        self.assertEqual(sc.tracks[0].notes[0].lyric_for_verse(1), "二")
        self.assertEqual(sc.tracks[0].dynamics[1], "mf")
        self.assertNotIn(2, sc.repeat_start)


class V23SingleMergeTieTests(unittest.TestCase):
    def test_rearticulated_melody_not_tied_but_chord_still_ties(self):
        s = Score(title="t", tonic=0, time_num=4, time_den=4)
        # 旋律每拍重新起音 C4（与持续和弦同音高叠写），最后一拍换成 D4
        s.tracks.append(Track("旋律", notes=[
            Note(60, F(0), F(1)), Note(60, F(1), F(1)),
            Note(60, F(2), F(1)), Note(62, F(3), F(1)),
        ]))
        # 和弦 C4 持续整小节（记谱为一个全音符，单轨合并时作为持续音延续）
        s.tracks.append(Track("和弦", notes=[Note(60, F(0), F(4))]))
        ln = build_lines(s, "single")[0]
        notes = [x for x in ln.measures[0].symbols if x.kind == "note"]
        self.assertEqual([x.start for x in notes], [F(0), F(1), F(2), F(3)])
        # 第 2、3 拍旋律重新起音：旋律音本身不能带延音线（持续和弦的隐藏延续音仍保留内部 tie_in_idx 但不画弧线）
        self.assertFalse(notes[1].tie_in_idx - notes[1].hidden_idx, "第 2 拍重新起音的旋律 C4 不应带延音线")
        self.assertFalse(notes[2].tie_in_idx - notes[2].hidden_idx, "第 3 拍重新起音的旋律 C4 不应带延音线")
        # 第 4 拍：旋律 D4 重新起音（无延音）；但和弦 C4 仍在持续，应从第 3 拍延续下来（隐藏音）
        self.assertTrue(notes[3].tie_in)
        self.assertIn(0, notes[3].tie_in_idx)
        self.assertIn(0, notes[3].hidden_idx)
        p0 = notes[3].pitches[0]
        self.assertEqual(p0.midi, 60)


class V23ChoirLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = parse_jianpu_text(CHOIR_TXT)
        cls.opts = RenderOptions(spacing_model="reference", measures_per_line=0, choir_bracket="square")
        cls.lay = layout_score(cls.sc, cls.opts, "choir")

    @staticmethod
    def _measure_starts(lay):
        out = {}
        for b in lay.symbols:
            if b.sym is None or b.sym.kind != "note":
                continue
            key = (b.group, int(b.sym.measure))
            # 记录 (x, y) 作为该声部该小节首音位置
            out.setdefault(key, []).append((b.x, b.y))
        return {k: (min(v)[0], min(t[1] for t in v)) for k, v in out.items()}

    def test_voice_labels_bracket_and_lyrics_under_each_staff(self):
        pg = self.lay.pages[0]
        texts = [it.text for it in pg if getattr(it, "kind", "") == "text"]
        for lab in ("S.", "A.", "T.", "B."):
            self.assertIn(lab, texts)
        # 连括号存在：跨越四个声部的长竖线
        notes = [b for b in self.lay.symbols if b.sym is not None and b.sym.kind == "note"]
        gy = sorted({round(b.y) for b in notes})
        self.assertEqual(len(gy), 4, gy)
        vlines = [it for it in pg if getattr(it, "kind", "") == "line"
                  and abs(it.x - it.x2) < 0.1 and abs(it.y - it.y2) > 150]
        if not vlines:
            # v2.4 起合唱系统括号为填充矢量路径（方括号 / 花括号），不再用三条直线拼接
            def _path_h(it):
                if getattr(it, "kind", "") != "path" or not getattr(it, "path", None):
                    return 0.0
                ys = [cmd[i] for cmd in it.path for i in range(2, len(cmd), 2)
                      if isinstance(cmd[i], (int, float))]
                return (max(ys) - min(ys)) if ys else 0.0
            vlines = [it for it in pg if _path_h(it) > 150]
        self.assertTrue(vlines, "缺少左侧合唱连括号")

        # 每轨歌词在各自声部音符正下方：S 轨两段词上下排列，A 轨第 1 段在 A 轨下方
        b0 = next(b for b in notes if b.group == 0 and b.sym.start == 0)
        b1 = next(b for b in notes if b.group == 1 and b.sym.start == 0)
        self.assertIn(0, b0.lyric_y_map)
        self.assertNotIn(1, b0.lyric_y_map)
        self.assertIn(1, b1.lyric_y_map)
        self.assertGreater(b1.lyric_y_map[1], b0.y)
        self.assertAlmostEqual(b1.lyric_y_map[1], b1.lyric_y, places=3)
        y_s1 = b0.lyric_y_map[0]
        y_s2 = y_s1 + b0.lyric_row_step
        self.assertGreater(b0.lyric_row_step, 5.0)
        self.assertLess(y_s2, b1.y, "S 声部第二段歌词不应压到 A 声部音符")
        lyric_items = [(it.x, it.y, it.text) for it in pg
                       if getattr(it, "kind", "") == "text" and it.text in ("春", "二", "低")]
        self.assertTrue(any(t == "春" and abs(y - y_s1) < 1.0 and abs(x - b0.lyric_x) < 3.0 for x, y, t in lyric_items), (b0.lyric_x, b0.lyric_y, lyric_items))
        self.assertTrue(any(t == "二" and abs(y - y_s2) < 1.0 and abs(x - b0.lyric_x) < 3.0 for x, y, t in lyric_items), (b0.lyric_x, y_s2, lyric_items))
        self.assertTrue(any(t == "低" and abs(y - b1.lyric_y_map[1]) < 1.0 and abs(x - b1.lyric_x) < 3.0 for x, y, t in lyric_items), (b1.lyric_x, b1.lyric_y_map[1], lyric_items))

    def test_measures_and_barlines_align_across_staves(self):
        st = self._measure_starts(self.lay)
        for m in range(3):
            xs = [st[(g, m)][0] for g in range(4)]
            self.assertLess(max(xs) - min(xs), 0.05, (m, xs))
        # 声部自上而下：S < A < T < B
        ys = [self._measure_starts(self.lay)[(g, 0)][1] for g in range(4)]
        self.assertEqual(ys, sorted(ys))
        # 反复记号、房子、力度、转调、发夹线都应产生实际绘制项
        pg = self.lay.pages[0]
        texts = [it.text for it in pg if getattr(it, "kind", "") == "text"]
        self.assertTrue(any("转1=G" in t for t in texts), texts[:30])
        self.assertTrue(any(t == "1." for t in texts))
        self.assertTrue(any(t == "f" for t in texts))

    def test_manual_stretch_applies_to_all_staves(self):
        base_st = self._measure_starts(self.lay)
        opts = RenderOptions(spacing_model="reference", measures_per_line=0,
                             manual_measure_w={2: 230.0})
        lay = layout_score(self.sc, opts, "choir")
        st = self._measure_starts(lay)
        # 第 2 小节手动拉伸到 230px（measure_handles 记录外宽 230 且标记 manual）
        h2 = next((h for h in lay.measure_handles if int(h["measure"]) == 2), None)
        self.assertIsNotNone(h2)
        self.assertTrue(h2.get("manual"))
        self.assertAlmostEqual(float(h2["outer_w"]), 230.0, delta=0.5)
        # 拉伸后第 2 小节 → 第 3 小节首音间距的增量应等于 230 − 原外宽，四个声部完全一致
        base_h2 = next(h for h in self.lay.measure_handles if int(h["measure"]) == 2)
        inc = 230.0 - float(base_h2["outer_w"])
        for g in range(4):
            base_d = base_st[(g, 2)][0] - base_st[(g, 1)][0]
            new_d = st[(g, 2)][0] - st[(g, 1)][0]
            self.assertAlmostEqual(new_d - base_d, inc, delta=0.6)
        # 且第 2、3 小节每声部首音仍纵向对齐（各轨首音 x 相同）
        for m in (1, 2):
            xs = [st[(g, m)][0] for g in range(4)]
            self.assertLess(max(xs) - min(xs), 0.05)

    def test_repeat_marks_do_not_overlap_notes(self):
        pg = self.lay.pages[0]
        b0 = next(b for b in self.lay.symbols if b.sym is not None and b.sym.kind == "note"
                  and b.group == 0 and b.sym.start == 0)
        # 反复开始圆点位于首音左侧，且不落入首音包围盒
        dots = [it for it in pg if getattr(it, "kind", "") == "circle"
                and abs(it.y - (b0.y + b0.h * 0.5)) < b0.h * 0.75 and it.x < b0.x]
        self.assertGreaterEqual(len(dots), 2, "反复开始记号应有冒号圆点")
        self.assertTrue(all(it.x + it.radius < b0.x - 0.5 for it in dots), [(it.x, it.radius, b0.x) for it in dots])


class V23InlineLyricTests(unittest.TestCase):
    def _set_mode(self, w, mode):
        if mode == "choir":
            w.radio_choir.setChecked(True)
        elif mode == "single":
            w.radio_single.setChecked(True)
        else:
            w.radio_multi.setChecked(True)
        for _ in range(6):
            _app.processEvents()

    def test_edit_second_verse_inline(self):
        from app.main_window import MainWindow
        w = MainWindow()
        orig_mode = w.settings.value("output/mode")
        try:
            w.resize(1440, 900)
            self._set_mode(w, "multi")
            # 先给第一轨首音写入第 1 段主歌词“好”，用于验证编辑第 2 段不会覆盖第 1 段
            tr0 = w.score.tracks[0]
            nfirst = next(n for n in tr0.notes if n.start == 0 and not n.grace and n.dur > 0)
            nfirst.set_lyric_for_verse(0, "好")
            w._apply_opts_and_relayout(rebuild_text=True)
            w.show()
            for _ in range(4):
                _app.processEvents()
            # 默认 DEMO 第一轨首音已有第 1 段词“好”，这里编辑第 2 段
            w._edit_lyrics(0, 1)
            for _ in range(4):
                _app.processEvents()
            c = w.canvas
            self.assertTrue(c.lyric_editing())
            ents = c._lyric_entries
            self.assertTrue(ents)
            first = ents[0]
            self.assertEqual(first["text"], "")
            # 第 2 段编辑框应在第 1 段歌词行下方一个行距
            w._edit_lyrics(0, 0)
            for _ in range(4):
                _app.processEvents()
            ents0 = c._lyric_entries
            base_y = ents0[0]["ly_y"]
            row_step = float(getattr(ents0[0]["box"], "lyric_row_step", 0.0) or 0.0)
            self.assertGreater(row_step, 5.0)
            # 重新进入第 2 段并输入
            w._edit_lyrics(0, 1)
            for _ in range(4):
                _app.processEvents()
            ents = c._lyric_entries
            self.assertEqual(c._lyric_ctx.get("verse"), 1)
            self.assertAlmostEqual(ents[0]["ly_y"], base_y + row_step, places=2)
            ed = ents[0]["edit"]
            ed.setFocus()
            ed.setText("二")
            for _ in range(3):
                _app.processEvents()
            self.assertEqual(ents[0]["text"], "二")
            QTest.keyClick(ed, Qt.Key_Return)
            for _ in range(4):
                _app.processEvents()
            self.assertFalse(c.lyric_editing())
            tr = w.score.tracks[0]
            n0 = next(n for n in tr.notes if n.start == 0 and not n.grace and n.dur > 0)
            self.assertEqual(n0.lyric_for_verse(0), "好")
            self.assertEqual(n0.lyric_for_verse(1), "二")
            # 文本应保留两段歌词，且再次解析后第 2 段仍在第 2 段
            txt = w.text_edit.toPlainText()
            self.assertIn("歌词:", txt)
            sc2 = parse_jianpu_text(txt)
            m0 = next(n for n in sc2.tracks[0].notes if n.start == 0 and not n.grace and n.dur > 0)
            self.assertEqual(m0.lyric_for_verse(0), "好")
            self.assertEqual(m0.lyric_for_verse(1), "二")
        finally:
            w.settings.setValue("output/mode", orig_mode if orig_mode is not None else "multi")
            w.close()
            w.deleteLater()

    def test_choir_radio_switch_uses_choir_layout(self):
        from app.main_window import MainWindow
        w = MainWindow()
        orig_mode = w.settings.value("output/mode")
        try:
            w.resize(1440, 900)
            self._set_mode(w, "multi")
            self._set_mode(w, "choir")
            self.assertEqual(w.mode, "choir")
            lay = getattr(w, "_last_layout", None)
            self.assertIsNotNone(lay)
            self.assertIsNotNone(w.canvas.layout)
            # 合唱总谱：应有与所选音轨数一致的声部组，左侧绘制声部标签（女高→S. 等；普通轨道名原样显示）
            self.assertEqual(len(lay.groups), len(w.score.selected_tracks()))
            texts = [it.text for pg in lay.pages for it in pg if getattr(it, "kind", "") == "text"]
            names = [tr.name for tr in w.score.selected_tracks()]
            self.assertTrue(any(t in texts for t in ("S.", "旋律")), texts[:30])
            self.assertTrue(any(n in texts for n in names) or any(t in ("S.", "A.", "T.", "B.") for t in texts))
            # 多声部纵向对齐在同一系统内：各声部首音纵坐标不同且至少两组
            note_boxes = [b for b in lay.symbols if b.sym is not None and b.sym.kind == "note"]
            self.assertGreaterEqual(len({round(b.y) for b in note_boxes}), 2)
        finally:
            w.settings.setValue("output/mode", orig_mode if orig_mode is not None else "multi")
            w.close()
            w.deleteLater()


class V23FuzzyLyricPreserveTests(unittest.TestCase):
    def test_clean_score_keeps_lyrics_and_markings(self):
        from app.fuzzy import fuzzy_correct
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "..", "示例", "示例简谱_四声部合唱_小星星.txt")
        with open(path, encoding="utf-8") as fh:
            sc = parse_jianpu_text(fh.read())
        n = fuzzy_correct(sc, "normal")
        self.assertEqual(n, 0)
        self.assertEqual([sum(1 for x in t.notes if x.lyric) for t in sc.tracks], [31, 31, 31, 31])
        self.assertEqual(sum(1 for x in sc.tracks[0].notes if x.lyric_for_verse(1)), 31)

    def test_dirty_timing_keeps_lyric_and_note_marks(self):
        from fractions import Fraction
        from app.fuzzy import fuzzy_correct
        sc = Score(title="t")
        tr = Track(name="旋律")
        n0 = Note(60, Fraction(0), Fraction(1)); n0.lyric = "跟"; n0.set_lyric_for_verse(1, "二")
        n0.accent = True; n0.fermata = True; n0.breath = True
        n1 = Note(62, Fraction(1), Fraction(1)); n1.lyric = "着"
        tr.notes = [n0, n1]
        sc.tracks = [tr]
        n0.start = Fraction(3, 100); n0.dur = Fraction(95, 100)   # 会被模糊对齐吸附回 0/1
        fuzzy_correct(sc, "normal")
        first = tr.notes[0]
        self.assertEqual(first.start, 0)
        self.assertEqual(first.lyric, "跟")
        self.assertEqual(first.lyric_for_verse(1), "二")
        self.assertTrue(first.accent and first.fermata and first.breath)
        self.assertIn("着", [x.lyric for x in tr.notes])


class V231SingleMergeLayoutTests(unittest.TestCase):
    def test_demo_single_merge_has_clean_melody_lane_and_no_tie_spaghetti(self):
        from app.demo import DEMO_MOLI
        from app.layout import RenderOptions, layout_score
        sc = parse_jianpu_text(DEMO_MOLI)
        opts = RenderOptions(spacing_model="reference", measures_per_line=0)
        lay = layout_score(sc, opts, "single")
        arcs = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "arc"]
        self.assertEqual(len(arcs), 0, "单轨合并中持续和弦不应再拆成重复数字并画延音弧线")
        # 主声部（旋律）始终位于最上行：m1 第一列旋律 3 的 y 应高于和弦 5、1
        lay_notes = [b for b in lay.symbols if b.sym is not None and b.sym.kind == "note"
                     and b.beat_start == F(0)]
        self.assertTrue(lay_notes)
        # 盒子的 y 取顶行，旋律 3 应占据最上行（顶行与旋律同高）；用符号音级判断
        sym0 = lay_notes[0].sym
        self.assertEqual(sym0.primary_idx, 0)

    def test_sustained_chord_uses_dashes_not_repeated_tied_digits(self):
        s = Score(title="t", tonic=0, time_num=4, time_den=4)
        s.tracks.append(Track("旋律", notes=[
            Note(60, F(0), F(1)), Note(62, F(1), F(1)),
            Note(64, F(2), F(1)), Note(65, F(3), F(1)),
        ]))
        s.tracks.append(Track("伴奏", notes=[
            Note(48, F(0), F(4)), Note(52, F(0), F(4)), Note(55, F(0), F(4)),
        ]))
        ln = build_lines(s, "single")[0]
        m = ln.measures[0]
        hs = [s for s in m.symbols if s.kind == "note"]
        self.assertEqual([x.start for x in hs], [F(0), F(1), F(2), F(3)])
        # 第 2-4 拍：伴奏 1/3/5 全部作为延续隐藏，不再画成带弧线的重复数字
        # 首拍：旋律与和弦同时起音，全部显示（1 个旋律 + 3 个和弦音）
        self.assertEqual(len(hs[0].hidden_idx), 0)
        self.assertEqual(len(hs[0].pitches), 4)
        for k in (1, 2, 3):
            x = hs[k]
            # 仅旋律新起音可见，持续和弦音全部隐藏，不再画成带弧线的重复数字
            self.assertEqual(len(x.hidden_idx), len(x.pitches) - 1)
            vis_primary = [i for i in range(len(x.pitches)) if i not in x.hidden_idx]
            self.assertEqual(len(vis_primary), 1)
            self.assertEqual(x.pitches[vis_primary[0]].midi, [60, 62, 64, 65][k])
        # 旋律每拍重新起音，都不应带延音线
        for x in hs:
            self.assertFalse(x.tie_in_idx - x.hidden_idx)
        opts = RenderOptions(spacing_model="reference", measures_per_line=0)
        lay = layout_score(s, opts, "single")
        arcs = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "arc"]
        self.assertEqual(len(arcs), 0)
        # 有增时线（隐藏延续在整拍处绘制的横线）：至少 9 条（3 个和弦音 × 3 拍）
        eng_items = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "line"
                     and abs(it.x2 - it.x) > 2 and abs(it.y2 - it.y) < 0.01]
        self.assertGreaterEqual(len(eng_items), 9)

    def test_long_melody_note_cut_by_accompaniment_keeps_true_glyph(self):
        from app.layout import RenderOptions, layout_score
        s = Score(title="t", tonic=0, time_num=4, time_den=4)
        s.tracks.append(Track("旋律", notes=[Note(60, F(0), F(2)), Note(62, F(2), F(1)), Note(64, F(3), F(1))]))
        ar = [Note(p, F(i, 2), F(1, 2)) for i, p in enumerate([60, 64, 67, 72, 67, 64, 67, 72])]
        s.tracks.append(Track("伴奏", notes=ar))
        ln = build_lines(s, "single")[0]
        notes = [x for x in ln.measures[0].symbols if x.kind == "note"]
        first = notes[0]
        self.assertEqual(first.glyph_dur, F(2))
        self.assertEqual(first.underlines, 0)
        self.assertTrue(all(x.underlines == 0 for x in notes if x.start in (F(2), F(3))),
                        "旋律四分音符不应因伴奏半拍起音被误标减时线")
        opts = RenderOptions(spacing_model="reference", measures_per_line=0)
        lay = layout_score(s, opts, "single")
        arcs = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "arc"]
        self.assertEqual(len(arcs), 0)

    def test_cross_bar_tie_still_drawn_in_single_merge(self):
        from app.layout import RenderOptions, layout_score
        s = Score(title="t", tonic=0, time_num=4, time_den=4)
        s.tracks.append(Track("旋律", notes=[Note(60, F(0), F(5)), Note(64, F(5), F(3))]))
        s.tracks.append(Track("伴奏", notes=[Note(48, F(0), F(8))]))
        opts = RenderOptions(spacing_model="reference", measures_per_line=0)
        lay = layout_score(s, opts, "single")
        arcs = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "arc"]
        self.assertGreaterEqual(len(arcs), 2, "跨小节延音线仍需保留")

    def test_fast_melody_over_held_chord_keeps_separate_per_tone_glyphs(self):
        s = Score(title="t", tonic=2, use_flats=True, time_num=4, time_den=4)
        # 旋律四个十六分音符；伴奏为二分和弦（不应被主声部的双下划线污染）
        s.tracks.append(Track("旋律", notes=[Note(72, F(0), F(1, 4)), Note(72, F(1, 4), F(1, 4)),
                                              Note(72, F(1, 2), F(1, 4)), Note(72, F(3, 4), F(1, 4)),
                                              Note(75, F(1), F(1)), Note(75, F(2), F(1)), Note(75, F(3), F(1))]))
        s.tracks.append(Track("伴奏", notes=[Note(63, F(0), F(2)), Note(67, F(0), F(2)), Note(70, F(0), F(2)),
                                              Note(68, F(2), F(2)), Note(72, F(2), F(2)), Note(75, F(2), F(2))]))
        ln = build_lines(s, "single")[0]
        col = ln.measures[0].symbols[0]
        self.assertEqual(col.underlines, 2)
        # 首个 pitch 对应十六分旋律（ul=2），其余和弦音各自为二分音符（ul=0）
        prim_ti = [i for i, (ul, _) in col.tone_glyph.items() if ul == 2]
        chord_ti = [i for i, (ul, _) in col.tone_glyph.items() if ul == 0]
        self.assertEqual(len(prim_ti), 1)
        self.assertEqual(len(chord_ti), 3)


    def test_merged_same_pitch_follows_primary_melody_duration(self):
        # 旋律 6_ 与伴奏和弦中的 6（二分音符）同音高同时起音：单轨合并按音轨固定分行，
        # 两轨各自保留一个 6（不再合并吞掉时值），旋律行 6 八分音符标减时线，伴奏行 6 二分音符无减时线。
        s = Score(title="t", tonic=2, use_flats=True, time_num=4, time_den=4)
        s.tracks.append(Track("旋律", notes=[Note(75, F(0), F(1)), Note(75, F(1), F(1)),
                                              Note(72, F(2), F(1, 2)), Note(70, F(5, 2), F(1, 2)),
                                              Note(67, F(3), F(1, 2)), Note(70, F(7, 2), F(1, 2))]))
        s.tracks.append(Track("伴奏", notes=[Note(63, F(0), F(2)), Note(67, F(0), F(2)), Note(70, F(0), F(2)),
                                              Note(68, F(2), F(2)), Note(72, F(2), F(2)), Note(75, F(2), F(2))]))
        ln = build_lines(s, "single")[0]
        col = ln.measures[0].symbols[2]  # start=2，旋律 6_ 与和弦 6 同音高同拍起音
        self.assertEqual(col.start, F(2))
        merged_ti = [i for i, p in enumerate(col.pitches) if p.midi == 72]
        self.assertEqual(len(merged_ti), 2, "单轨合并按音轨固定分行：旋律与伴奏的同音 6 各自保留")
        mel_ti = [i for i in merged_ti if any(g == 0 for g, _n in col.tone_src[i])]
        acc_ti = [i for i in merged_ti if any(g == 1 for g, _n in col.tone_src[i])]
        self.assertEqual(len(mel_ti), 1)
        self.assertEqual(len(acc_ti), 1)
        self.assertEqual(col.tone_glyph[mel_ti[0]][0], 1, "旋律行 6 必须保留八分音符的减时线")
        self.assertEqual(col.tone_glyph[acc_ti[0]][0], 0, "伴奏行 6 是二分音符，不应被旋律的减时线污染")


    def test_single_merge_underlines_stay_joined_across_varying_chord_columns(self):
        # 复现《茉莉花》第 5 小节：伴奏整小节和弦，旋律 1_ 2_ | 3_ 2_ | 3 | 5_ 6_
        # 每拍内两个八分音符的减时线必须各自连成一条（共 3 条长减时线），不能因合并和弦音数变化被切成单字短横。
        s = Score(title="t", tonic=2, use_flats=True, time_num=4, time_den=4)
        s.tracks.append(Track("旋律", notes=[
            Note(63, F(0), F(1, 2)), Note(65, F(1, 2), F(1, 2)),
            Note(67, F(1), F(1, 2)), Note(65, F(3, 2), F(1, 2)),
            Note(67, F(2), F(1)), Note(70, F(3), F(1, 2)), Note(72, F(7, 2), F(1, 2)),
        ]))
        s.tracks.append(Track("伴奏", notes=[
            Note(63, F(0), F(4)), Note(67, F(0), F(4)), Note(70, F(0), F(4)),
        ]))
        lay = layout_score(s, RenderOptions(spacing_model="reference", measures_per_line=0), "single")
        def long_h(score_lay):
            return [it for pg in score_lay.pages for it in pg
                    if getattr(it, "kind", "") == "line" and abs(it.y2 - it.y) < 0.01
                    and abs(it.x2 - it.x) > 40.0]
        self.assertEqual(len(long_h(lay)), 3, "第 5 小节的 1-2、3-2、5-6 三组减时线应分别连成整段")

        # 复现第 6 小节：旋律 1' 1' | 6_ 5_ | 3_ 5_，伴奏前两拍 [1 3 5] 后两拍 [4 6 1']
        s2 = Score(title="t", tonic=2, use_flats=True, time_num=4, time_den=4)
        s2.tracks.append(Track("旋律", notes=[
            Note(75, F(0), F(1)), Note(75, F(1), F(1)),
            Note(72, F(2), F(1, 2)), Note(70, F(5, 2), F(1, 2)),
            Note(67, F(3), F(1, 2)), Note(70, F(7, 2), F(1, 2)),
        ]))
        s2.tracks.append(Track("伴奏", notes=[
            Note(63, F(0), F(2)), Note(67, F(0), F(2)), Note(70, F(0), F(2)),
            Note(68, F(2), F(2)), Note(72, F(2), F(2)), Note(75, F(2), F(2)),
        ]))
        lay2 = layout_score(s2, RenderOptions(spacing_model="reference", measures_per_line=0), "single")
        self.assertEqual(len(long_h(lay2)), 2, "第 6 小节的 6-5、3-5 两组减时线应分别连成整段")



    def test_choir_multi_page_breaks_and_fits_each_page(self):
        # 40 小节四声部合唱：必须正确分页，且每页内容都在页面底边以上（修复第一页因页顶判断失效永不换页）
        from app.layout import RenderOptions, layout_score
        s = Score(title="分页测试", tonic=0, time_num=4, time_den=4)
        for ti, name in enumerate(["女高", "女低", "男高", "男低"]):
            notes = []
            base = 60 + ti * 2
            for m in range(40):
                for b in range(4):
                    notes.append(Note(base + [0, 2, 4, 2][b], F(m * 4 + b), F(1)))
            s.tracks.append(Track(name, notes=notes))
        opts = RenderOptions(spacing_model="reference", measures_per_line=0)
        lay = layout_score(s, opts, "choir")
        self.assertGreaterEqual(len(lay.pages), 3, "长合唱谱应分成多页而不是全部挤在第一页")
        for pi, pg in enumerate(lay.pages):
            self.assertTrue(pg, f"第 {pi + 1} 页不应为空")
            max_y = max(getattr(it, "y", 0.0) + getattr(it, "h", 0.0) for it in pg)
            self.assertLessEqual(max_y, lay.page_h - 20.0, f"第 {pi + 1} 页内容越出页面底部")
        # 后续页应有 running header 标题，且只出现一次
        for pi in range(1, len(lay.pages)):
            titles = [it for it in lay.pages[pi]
                      if getattr(it, "kind", "") == "text" and getattr(it, "text", "") == "分页测试"]
            self.assertEqual(len(titles), 1, f"第 {pi + 1} 页应各绘制一次页眉标题")
        self.assertTrue(any(getattr(g, "end_page", 0) > 0 for g in lay.groups))


if __name__ == "__main__":
    unittest.main(verbosity=2)
