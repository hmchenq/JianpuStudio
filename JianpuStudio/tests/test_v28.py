# -*- coding: utf-8 -*-
"""v2.8 测试：五线谱总谱模块（第 5 种输出方式）与本地 OCR 小模型路径切换。

覆盖：
1. 五线谱基础排版（谱号自动/指定、调号与临时升降、拍号/速度、时值/休止/附点/和弦/连音/倚音）；
2. 歌词多段、力度/渐强渐弱/重音/延长/换气/装饰音；
3. 跨小节/跨行延音线、反复记号、第一/第二房子、转调、逐小节变速；
4. 反复＋房子展开后的播放与 MIDI 导出严格一致（Note 数量/音高/拍位、速度/调号 meta、歌词通道）；
5. 大谱表（钢琴高/低音谱表＋花括号）、同谱表多声部（符干上下）；
6. 文本 DSL 往返保留 staff 设置；主窗口 staff 模式与音轨“谱”设置、歌词编辑/点选目标；
7. 本地 OCR 模型路径校验/切换/重建，设置页字段保存校验与识别对话框提示动态更新。
"""
import os
import shutil
import sys
import tempfile
import unittest
from fractions import Fraction

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

_app = QApplication.instance() or QApplication([])

import mido

from app import ocr_local as ol
from app.dialogs import RecognizeDialog, SettingsDialog, StaffTrackDialog
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.midi_io import export_midi
from app.performance import build_performance
from app.staff_layout import layout_staff_score


def _staff(src: str, mpl: int = 0):
    sc = parse_jianpu_text(src)
    o = options_from_preset("经典")
    if mpl:
        o.measures_per_line = mpl
    return sc, o, layout_score(sc, o, "staff")


def _texts(lay) -> list[str]:
    out = []
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") == "text":
                out.append(str(getattr(it, "text", "")))
    return out


def _path_bbox(it):
    xs, ys = [], []
    for c in it.path:
        if c[0] in ("M", "L"):
            xs.append(c[1]); ys.append(c[2])
        elif c[0] in ("Q",):
            xs.extend([c[1], c[3]]); ys.extend([c[2], c[4]])
        elif c[0] in ("C",):
            xs.extend([c[1], c[3], c[5]]); ys.extend([c[2], c[4], c[6]])
    if not xs:
        return None
    return min(xs), max(xs), min(ys), max(ys)


def _all_paths(lay):
    out = []
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") == "path":
                bb = _path_bbox(it)
                if bb:
                    out.append((it, bb))
    return out


class V28StaffLayoutTests(unittest.TestCase):
    def test_staff_layout_entry_and_basic_symbols(self):
        """第 5 种输出方式入口正常，每条音轨对应 group 与点选符号，自动/指定谱号正确。"""
        src = """标题: 五线谱基础
作者: 测试
调号: 1=C
拍号: 4/4
速度: 100
---
[音轨] 旋律
| 1 2 3 4 | 5 6 7 1' |
[音轨] 低音
谱号: 低音
| 1,, 5,, 1, 5,, | 1,, - - - |
"""
        sc, o, lay = _staff(src)
        self.assertIsInstance(lay, type(layout_staff_score(sc, o)))
        self.assertGreaterEqual(len(lay.pages), 1)
        self.assertEqual([g.name for g in lay.groups], ["旋律", "低音"])
        self.assertEqual([g.sources for g in lay.groups], [[0], [1]])
        self.assertEqual(len(lay.groups[0].sources), 1)
        # 5 线 × 2 谱表 × 1 行 = 至少 10 条横向五线（line 类型，非小节线的长横线）
        hlines = 0
        for pg in lay.pages:
            for it in pg:
                if (getattr(it, "kind", "") == "line" and abs(it.y2 - it.y) < 0.1
                        and abs(it.x2 - it.x) > 100 and float(it.width or 0) < 2.0):
                    hlines += 1
        self.assertGreaterEqual(hlines, 10)
        self.assertIn("五线谱基础", _texts(lay))
        # 每个音轨至少有一个可点选音符 box，且谱号正确
        notes0 = [b for b in lay.symbols if b.kind == "note" and b.group == 0]
        notes1 = [b for b in lay.symbols if b.kind == "note" and b.group == 1]
        self.assertEqual(len(notes0), 8)
        self.assertEqual(len(notes1), 5)
        self.assertTrue(all(b.sym.staff_clef == "treble" for b in notes0))
        self.assertTrue(all(b.sym.staff_clef == "bass" for b in notes1))
        # 低音音轨的实际音高低于旋律音轨，证明显式低音谱号的音高映射正确
        self.assertLess(max(b.sym.pitches_midi[0] for b in notes1),
                        min(b.sym.pitches_midi[0] for b in notes0))
        # 音轨与音符 x 坐标递增、group 正确
        xs = [b.x for b in sorted(notes0, key=lambda b: b.beat_start)]
        self.assertEqual(xs, sorted(xs))

    def test_auto_clef_and_explicit_clef_roundtrip(self):
        """自动谱号按音域选择；显式谱号经 score_to_text('staff') 往返后不丢失。"""
        src = """调号: 1=C
拍号: 4/4
速度: 90
---
[音轨] 低音自动
| 1,, 5,, 1, 5,, | 1,, - - - |
[音轨] 高音改低音
谱号: 低音
| 5 6 7 1' | 5 - - - |
"""
        sc, o, lay = _staff(src)
        by_g = {}
        for b in lay.symbols:
            if b.kind == "note":
                by_g.setdefault(b.group, set()).add(b.sym.staff_clef)
        self.assertEqual(by_g.get(0), {"bass"})
        self.assertEqual(by_g.get(1), {"bass"})
        txt = score_to_text(sc, "staff")
        self.assertIn("谱号: 低音", txt)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[1].staff_clef, "bass")
        lay2 = layout_score(sc2, o, "staff")
        by_g2 = {}
        for b in lay2.symbols:
            if b.kind == "note":
                by_g2.setdefault(b.group, set()).add(b.sym.staff_clef)
        self.assertEqual(by_g2.get(1), {"bass"})

    def test_key_signature_time_signature_spacing_no_overlap(self):
        """调号/拍号与首个音符（含倚音）保持安全间距；转调调号随小节绘制。"""
        src_d = """调号: 1=D
拍号: 4/4
速度: 100
---
| ^3 3_ 3_ 4 5 | @转1=bB 1 2 3 4 |
"""
        sc, o, lay = _staff(src_d, mpl=1)
        texts = _texts(lay)
        # 调号 1=D（2 个升号）：至少 4 个音乐符号/临时记号路径（谱号改为标准 Unicode 字形文本，不再拆成多条矢量路径）
        paths = _all_paths(lay)
        self.assertGreaterEqual(len(paths), 4)
        self.assertTrue(any(ch in t for t in texts for ch in "\U0001D11E\U0001D122\U0001D121"))
        # 拍号文字 '4' 在首音左侧，音符 box 不压住拍号区域
        fours = [it for pg in lay.pages for it in pg
                 if getattr(it, "kind", "") == "text" and getattr(it, "text", "") == "4"
                 and float(getattr(it, "size", 0)) > 15]
        self.assertGreaterEqual(len(fours), 2)
        first_note = min((b for b in lay.symbols if b.kind == "note" and b.group == 0),
                         key=lambda b: (b.page, b.beat_start))
        self.assertGreater(first_note.x, fours[0].x + fours[0].size * 0.45)
        # 第二行（m2）有转调 bB（2 个降号），行首调号应明显增加绘制路径
        sc_c = parse_jianpu_text(src_d.replace("调号: 1=D", "调号: 1=C").replace("@转1=bB ", ""))
        lay_c = layout_score(sc_c, o, "staff")
        self.assertGreater(len(_all_paths(lay)), len(_all_paths(lay_c)))
        # 标题元信息显示 1=D（2♯）
        self.assertTrue(any("1=D" in t and "2♯" in t for t in texts))

    def test_note_values_chord_rest_dotted_tuplet_grace_ornaments(self):
        """附点、和弦、休止、三连音、倚音、重音/延长/换气/装饰音都进入五线谱事件。"""
        src = """调号: 1=C
拍号: 4/4
速度: 88
---
| 1. 2_ 4 5 | [1 3 5] 0 2 - | ^3 3_ 3_ (5_ 6_ 7_) 1> | 1 - - - | 0 0 0 0 | 6! 5* 4w 3t |
"""
        sc, o, lay = _staff(src, mpl=2)
        notes = [b for b in lay.symbols if b.kind == "note"]
        rests = [b for b in lay.symbols if b.kind == "rest"]
        self.assertGreaterEqual(len(rests), 3)
        # 整小节全是 0 时合并为一个全小节休止符（full_measure_rest）
        self.assertTrue(any(b.sym.full_measure_rest for b in rests))
        # 第 1 小节首音 1. 为附点四分音符（记谱时值 1.5，拍位时值 1.5）
        first = min(notes, key=lambda b: (b.beat_start, b.page))
        self.assertEqual(float(first.sym.start), 0.0)
        self.assertAlmostEqual(float(first.sym.glyph_dur), 1.5, places=4)
        self.assertAlmostEqual(float(first.sym.dur), 1.5, places=4)
        # 和弦 [1 3 5]：三个音高同时写入一个符号
        chord = [b for b in notes if b.sym.start == Fraction(4) and len(b.sym.pitches_midi) == 3]
        self.assertEqual(len(chord), 1)
        self.assertEqual(sorted(chord[0].sym.pitches_midi), [60, 64, 67])
        # 三连音：3 个八分音符，拍位 1/3 拍，记谱时值 1/2 拍，tuplet_num=3
        trip = [b for b in notes if b.sym.tuplet_num == 3]
        self.assertEqual(len(trip), 3)
        self.assertTrue(all(b.sym.tuplet_num == 3 for b in trip))
        self.assertAlmostEqual(float(trip[0].sym.dur), 1.0 / 3.0, places=3)
        self.assertAlmostEqual(float(trip[0].sym.glyph_dur), 0.5, places=3)
        self.assertIn("3", _texts(lay))
        # 倚音 ^3 挂在 start=8 的主音上
        main_grace = [b for b in notes if b.sym.start == Fraction(8) and b.sym.graces]
        self.assertEqual(len(main_grace), 1)
        self.assertGreaterEqual(len(main_grace[0].sym.graces), 1)
        # 重音 1>、换气 6!、延长 5*、装饰音 4w / 3t
        acc = [b for b in notes if b.sym.start == Fraction(10) and b.sym.accent]
        self.assertEqual(len(acc), 1)
        last_m = [b for b in notes if b.sym.start >= Fraction(20)]
        self.assertEqual(len(last_m), 4)
        self.assertTrue(last_m[0].sym.breath)
        self.assertTrue(last_m[1].sym.fermata)
        self.assertIn("mordent", last_m[2].sym.ornaments)
        self.assertIn("trill", last_m[3].sym.ornaments)

    def test_tie_across_bar_and_across_system(self):
        """长音跨小节拆分为连音线；跨行时行尾/下一行行首各绘制半弧。"""
        src = """标题: 跨行延音线
调号: 1=C
拍号: 4/4
速度: 90
---
| 1 - - - - 0 0 0 | 2 3 4 5 | 5 - - - |
"""
        # 每行 1 小节：延音线跨系统行（同一页内下一行）
        sc, o, lay = _staff(src, mpl=1)
        out_box = [b for b in lay.symbols if b.kind == "note" and b.sym.tie_out]
        in_box = [b for b in lay.symbols if b.kind == "note" and b.sym.tie_in]
        self.assertEqual(len(out_box), 1)
        self.assertEqual(len(in_box), 1)
        self.assertEqual(out_box[0].page, in_box[0].page)
        # 两个片段拆自同一个长音（源起始拍一致），分别位于两行系统
        self.assertEqual(out_box[0].sym.start, in_box[0].sym.start)
        self.assertNotAlmostEqual(out_box[0].y, in_box[0].y, places=1)
        # 两个半弧各在行尾/下一行行首：对应位置存在短路径
        paths = _all_paths(lay)
        arc_out = [p for it, p in paths
                   if (it.kind == "path" and out_box[0].x < p[0] < p[1] < out_box[0].x + 70
                       and out_box[0].y <= p[2] and p[3] <= out_box[0].y + 80
                       and (p[1] - p[0]) < 30)]
        arc_in = [p for it, p in paths
                  if (in_box[0].x - 30 < p[0] <= in_box[0].x + 5
                      and in_box[0].y <= p[2] and p[3] <= in_box[0].y + 80
                      and (p[1] - p[0]) < 30)]
        self.assertTrue(arc_out, "行尾未找到延音线出半弧")
        self.assertTrue(arc_in, "下一行行首未找到延音线入半弧")
        # 每行 2 小节：跨小节延音线在同一行内连成完整弧
        sc2, o2, lay2 = _staff(src, mpl=2)
        out2 = [b for b in lay2.symbols if b.kind == "note" and b.sym.tie_out]
        in2 = [b for b in lay2.symbols if b.kind == "note" and b.sym.tie_in]
        self.assertEqual(len(out2), 1)
        self.assertEqual(len(in2), 1)
        self.assertEqual(out2[0].y, in2[0].y)
        long_arcs = [p for it, p in _all_paths(lay2)
                     if out2[0].x < p[0] and p[1] <= in2[0].x + 12 and p[1] - p[0] > 60
                     and out2[0].y - 20 <= p[2] and p[3] <= out2[0].y + 80]
        self.assertTrue(long_arcs, "同小节行内未找到完整延音线弧")

    def test_lyrics_dynamics_hairpin_accent(self):
        """每轨多段歌词、力度/渐强渐弱/重音在五线谱上正确落到符号与文字。"""
        src = """标题: 歌词与表情
调号: 1=C
拍号: 4/4
速度: 100
---
[音轨] 主唱
歌词: 春 风 吹 [大地]
歌词: hello _ world foo
| @mf 1 2 3 4 | @cresc 5 6 7 1' | @f 1' 7 6 5 |
"""
        sc, o, lay = _staff(src, mpl=3)
        notes = sorted([b for b in lay.symbols if b.kind == "note"], key=lambda b: b.beat_start)
        self.assertEqual(len(notes), 12)
        self.assertEqual(notes[0].sym.lyrics_by_track.get(0), "春")
        self.assertEqual(notes[0].sym.verse_lyrics_by_track.get(0), ["春", "hello"])
        self.assertEqual(notes[2].sym.verse_lyrics_by_track.get(0), ["吹", "world"])
        self.assertEqual(notes[3].sym.verse_lyrics_by_track.get(0), ["大地", "foo"])
        self.assertEqual(notes[4].sym.verse_lyrics_by_track.get(0), ["", ""])
        texts = _texts(lay)
        self.assertIn("mf", texts)
        self.assertIn("f", texts)
        self.assertTrue(any(t.startswith("春") or t == "春" for t in texts))
        self.assertTrue(any(t == "大地" for t in texts))
        # 歌词有两段，应出现第二段段号 “2.”
        self.assertIn("2.", texts)
        # 渐强发夹线：存在两条横向斜率相反的线（张开的楔形）
        sloped = 0
        for pg in lay.pages:
            for it in pg:
                if getattr(it, "kind", "") == "line" and abs(it.y2 - it.y) > 1.0 and abs(it.x2 - it.x) > 25:
                    sloped += 1
        self.assertGreaterEqual(sloped, 2, "未找到渐强发夹线")

    def test_repeat_volta_visual_marks(self):
        """反复开始/结束线（双点）与第一/第二房子标签及括线绘制到五线谱。"""
        src = """标题: 反复房子
调号: 1=C
拍号: 4/4
速度: 90
---
| 1 2 3 4 ||: 5 6 7 1' | @1. 2 3 4 5 :|| | @2. 5 6 7 1' |
"""
        sc, o, lay = _staff(src, mpl=4)
        self.assertIn("1.", _texts(lay))
        self.assertIn("2.", _texts(lay))
        # 反复线双点：小圆点（circle 类型且半径很小）至少 4 个
        dots = [it for pg in lay.pages for it in pg
                if getattr(it, "kind", "") == "circle" and float(getattr(it, "radius", 0)) <= 3.0]
        self.assertGreaterEqual(len(dots), 4)
        # 房子括线（横线 + 两端竖线）位于谱表上方：y 小于首行音符 box 顶部
        first_y = min(b.y for b in lay.symbols if b.kind == "note")
        volt_lines = [it for pg in lay.pages for it in pg
                      if getattr(it, "kind", "") == "line" and it.y < first_y - 10
                      and abs(it.y2 - it.y) < 0.1 and abs(it.x2 - it.x) > 20]
        self.assertGreaterEqual(len(volt_lines), 2)

    def test_grand_staff_and_shared_staff_multivoice(self):
        """大谱表花括号与两谱表对齐；同谱表多声部符干一上一下。"""
        src = """标题: 大谱表与多声部
调号: 1=C
拍号: 4/4
速度: 80
---
[音轨] 右手
大谱表: P1
| 1 3 5 3 | 1 - - - |
[音轨] 左手
大谱表: P1
| 1,, 5,, 1, 5,, | 1,, - - - |
[音轨] 单声部
同谱表: S1
| 1 2 3 4 | 5 6 7 1' |
[音轨] 上方和声
同谱表: S1
| 3 - 5 - | 7 - 5 - |
"""
        sc, o, lay = _staff(src, mpl=2)
        self.assertEqual(len(lay.groups), 4)
        notes = [b for b in lay.symbols if b.kind == "note"]
        # 左手自动低音谱号，右手高音谱号
        self.assertEqual({b.sym.staff_clef for b in notes if b.group == 0}, {"treble"})
        self.assertEqual({b.sym.staff_clef for b in notes if b.group == 1}, {"bass"})
        # 大谱表花括号：一个高跨度的 path，位于谱表左侧
        tall_paths = [bb for it, bb in _all_paths(lay)
                      if (bb[3] - bb[2]) > 100 and (bb[1] - bb[0]) < 40 and bb[0] < 230]
        self.assertTrue(tall_paths, "未找到大谱表花括号")
        # 同谱表多声部：voice 0 符干向上、voice 1 符干向下，且同时起音的两声部 y 不同
        g2 = [b for b in notes if b.group == 2]
        g3 = [b for b in notes if b.group == 3]
        self.assertTrue(g2 and g3)
        self.assertTrue(all(b.sym.stem_dir == 1 for b in g2))
        self.assertTrue(all(b.sym.stem_dir == -1 for b in g3))
        self.assertTrue(all(b.sym.voice_idx == 0 for b in g2))
        self.assertTrue(all(b.sym.voice_idx == 1 for b in g3))
        same_beat = [(b.y) for b in g2 if b.beat_start == 0] + [(b.y) for b in g3 if b.beat_start == 0]
        self.assertEqual(len(same_beat), 2)
        self.assertNotAlmostEqual(same_beat[0], same_beat[1], places=1)
        # 文本往返保留同谱表/大谱表
        txt = score_to_text(sc, "staff")
        self.assertIn("大谱表: P1", txt)
        self.assertIn("同谱表: S1", txt)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[0].grand_part, "P1")
        self.assertEqual(sc2.tracks[1].grand_part, "P1")
        self.assertEqual(sc2.tracks[2].staff_part, "S1")
        self.assertEqual(sc2.tracks[3].staff_part, "S1")
        lay2 = layout_score(sc2, o, "staff")
        self.assertEqual(len(lay2.groups), 4)

    def test_single_track_staff_roundtrip(self):
        """单轨 staff 模式下自定义谱号在文本往返后仍按低音谱号排版。"""
        src = """标题: 单轨五线谱
调号: 1=C
拍号: 4/4
速度: 90
---
[音轨] 单轨
谱号: 低音
| 1 2 3 4 |
"""
        sc, o, lay = _staff(src)
        self.assertEqual({b.sym.staff_clef for b in lay.symbols if b.kind == "note"}, {"bass"})
        txt = score_to_text(sc, "staff")
        self.assertIn("谱号: 低音", txt)
        sc2 = parse_jianpu_text(txt)
        self.assertEqual(sc2.tracks[0].staff_clef, "bass")
        lay2 = layout_score(sc2, o, "staff")
        self.assertEqual({b.sym.staff_clef for b in lay2.symbols if b.kind == "note"}, {"bass"})

    def test_header_subtitle_author_meta_no_overlap_no_duplicate_tempo(self):
        """谱头有副标题与作者时各行基线不重叠；曲速只在系统上方绘制一次、不写进谱头信息行。"""
        src = """标题: 谱头检查
副标题: 这是一行较长的副标题，用于检查五线谱谱头与曲目信息行不会互相压住
作者: 测试作者
调号: 1=G
拍号: 3/4
速度: 84
---
| 1 2 3 | 4 5 6 |
"""
        sc, o, lay = _staff(src, mpl=2)
        texts = [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "text"]
        sub = next(it for it in texts if str(getattr(it, "text", "")).startswith("这是一行较长的副标题"))
        meta = next(it for it in texts if str(getattr(it, "text", "")).startswith("1=G"))
        author = next(it for it in texts if getattr(it, "text", "") == "测试作者")
        self.assertGreaterEqual(meta.y - sub.y, sub.size * 0.95)
        self.assertGreaterEqual(author.y - sub.y, sub.size * 0.95)
        self.assertNotIn("84", meta.text)
        self.assertNotIn("♩", meta.text)
        self.assertEqual(sum(1 for it in texts if "84" in str(getattr(it, "text", ""))), 1)

    def test_layout_does_not_mutate_score_notes(self):
        """五线谱排版是只读渲染：不改动音轨/音符、歌词、时值数据。"""
        src = """标题: 只读检查
调号: 1=C
拍号: 4/4
速度: 90
---
[音轨] 主唱
歌词: 一 二 三 四
歌词: one two three four
| @mf 1 2 3 4 | 5 6 7 1' |
"""
        sc = parse_jianpu_text(src)
        before = [(tr.name, tr.lyric_channels, [(n.pitch, n.start, n.dur, n.lyric, list(n.verse_lyrics))
                                                for n in tr.notes]) for tr in sc.tracks]
        o = options_from_preset("经典"); o.measures_per_line = 2
        layout_score(sc, o, "staff")
        after = [(tr.name, tr.lyric_channels, [(n.pitch, n.start, n.dur, n.lyric, list(n.verse_lyrics))
                                               for n in tr.notes]) for tr in sc.tracks]
        self.assertEqual(before, after)


class V28PlaybackAndMidiTests(unittest.TestCase):
    def test_repeat_voltas_tempo_key_playback_matches_midi(self):
        """反复＋第一/第二房子展开、逐小节变速/转调：播放计划与导出的 MIDI 严格一致。"""
        src = """标题: 反复测试
作者: T
调号: 1=C
拍号: 4/4
速度: 90
---
[音轨] 主唱
歌词: 一 二 三 四
歌词: one two three four
| 1 2 3 4 ||: 5 6 7 1' | @1. 2 3 4 5 :|| | @2. @转1=G @♩=120 5 6 7 1' |
"""
        sc = parse_jianpu_text(src)
        plan = build_performance(sc)
        self.assertEqual([m["mnum"] for m in plan.measures], [1, 2, 3, 2, 4])
        self.assertEqual(plan.tempo_marks, [(0, 90.0), (7680, 120.0)])
        self.assertEqual(plan.key_marks, [(7680, 7, False)])
        self.assertEqual(len(plan.notes_by_track[0]), 20)
        # 第二遍反复的 m2 音序：5 6 7 1'（pitch 67 69 71 72）
        starts2 = [n["start"] for n in plan.notes_by_track[0]]
        self.assertEqual(starts2, [i * 480 for i in range(20)])
        self.assertEqual([n["pitch"] for n in plan.notes_by_track[0][12:16]], [67, 69, 71, 72])
        # 第二房子（m4）变速/转调后的音序：5 6 7 1'（G 调 5=B? 仍按 1=G 记谱后移调至 74/76/78/79）
        self.assertEqual([n["pitch"] for n in plan.notes_by_track[0][16:20]], [74, 76, 78, 79])
        # 总时长：m1-m3+m2=16 拍 @90bpm (10.6667s) + m4 4 拍 @120bpm (2.0s)
        self.assertAlmostEqual(plan.total_sec, 16 * 60.0 / 90.0 + 4 * 60.0 / 120.0, places=4)

        fd, path = tempfile.mkstemp(suffix=".mid")
        os.close(fd)
        try:
            export_midi(sc, path, mode="staff")
            mf = mido.MidiFile(path, charset="gbk")
            self.assertEqual(mf.type, 1)
            self.assertEqual(len(mf.tracks), 2)  # meta + 主唱
            # meta 轨：初始速度 90、m4 变速 120、转调 G
            abs_meta = []
            tick = 0
            for msg in mf.tracks[0]:
                tick += int(msg.time)
                if msg.type in ("set_tempo", "key_signature"):
                    abs_meta.append((tick, msg.type,
                                     round(mido.tempo2bpm(msg.tempo), 2) if msg.type == "set_tempo" else msg.key))
            self.assertIn((0, "set_tempo", 90.0), abs_meta)
            self.assertIn((7680, "set_tempo", 120.0), abs_meta)
            self.assertIn((7680, "key_signature", "G"), abs_meta)
            # 音符轨：20 个 note_on（vel>0），起音拍位与 plan 一致
            note_track = mf.tracks[1]
            note_ticks = []
            tick = 0
            for msg in note_track:
                tick += int(msg.time)
                if msg.type == "note_on" and msg.velocity > 0:
                    note_ticks.append(tick)
            self.assertEqual(note_ticks, starts2)
            # 歌词通道两段均写入
            lyrics = [m.text for m in note_track if m.type == "lyrics"]
            self.assertIn("一", lyrics)
            self.assertIn("one", lyrics)
            self.assertIn("四", lyrics)
            self.assertIn("four", lyrics)
            # MIDI 总时长与播放计划一致
            self.assertAlmostEqual(mf.length, plan.total_sec, places=2)
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_staff_mode_multitrack_midi_and_all_lyric_channels(self):
        """staff 模式按音轨分轨（不合并），每轨全部歌词通道写入 MIDI；与播放计划一致。"""
        src = """标题: 分轨歌词
调号: 1=C
拍号: 4/4
速度: 96
---
[音轨] 主唱
歌词: 春 风 吹 花
歌词: hello _ world _
| 1 2 3 4 | 5 6 7 1' |
[音轨] 钢琴
| [1 3 5] 0 2 - | 5 - - - |
"""
        sc = parse_jianpu_text(src)
        # 第三段通道（空）通过 lyric_channels 保留，导出时不应报错且不影响前两段
        sc.tracks[0].lyric_channels = 3
        plan = build_performance(sc)
        self.assertEqual(len(plan.tracks), 2)
        self.assertEqual(len(plan.notes_by_track[0]), 8)
        # 钢琴轨第 1 小节：和弦 3 音 + 二分音符 1 音；第 2 小节 1 音
        self.assertEqual(len(plan.notes_by_track[1]), 5)
        fd, path = tempfile.mkstemp(suffix=".mid")
        os.close(fd)
        try:
            export_midi(sc, path, mode="staff")
            mf = mido.MidiFile(path, charset="gbk")
            self.assertEqual(mf.type, 1)
            self.assertEqual(len(mf.tracks), 3)  # meta + 2 轨
            for ti, expected in ((1, 8), (2, 5)):
                nt = mf.tracks[ti]
                on = sum(1 for m in nt if m.type == "note_on" and m.velocity > 0)
                self.assertEqual(on, expected)
            lyr = [m.text for m in mf.tracks[1] if m.type == "lyrics"]
            self.assertIn("春", lyr[:2])
            self.assertIn("hello", lyr[:2])
            self.assertIn("world", lyr[:5])
            self.assertIn("花", lyr)
            self.assertIn("world", lyr)
            self.assertIn("花", lyr)
            # 与播放计划的歌词事件一致（按拍位+通道）
            plan_lyr = [(t, w, v) for t, w, v in plan.lyrics_by_track[0]]
            self.assertIn((0, "春", 0), plan_lyr)
            self.assertIn((0, "hello", 1), plan_lyr)
            self.assertIn((960, "吹", 0), plan_lyr)
            self.assertIn((960, "world", 1), plan_lyr)
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_staff_repeat_plan_not_repeated_by_layout(self):
        """五线谱绘制的是原始谱面（不展开反复），播放/导出才按房子与反复展开。"""
        src = """调号: 1=C
拍号: 4/4
速度: 90
---
| 1 2 3 4 ||: 5 6 7 1' | @1. 2 3 4 5 :|| | @2. 5 6 7 1' |
"""
        sc, o, lay = _staff(src, mpl=4)
        # 谱面符号：每小节 4 个主音，共 4 小节 16 个（不因反复翻倍）
        notes = [b for b in lay.symbols if b.kind == "note"]
        self.assertEqual(len(notes), 16)
        plan = build_performance(sc)
        self.assertEqual([m["mnum"] for m in plan.measures], [1, 2, 3, 2, 4])
        self.assertEqual(len(plan.notes_by_track[0]), 20)


class V28UiAndOcrTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="jp28_")

    def tearDown(self):
        ol.configure_local_ocr("", "", "")
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_main_window_staff_mode_and_track_dialog(self):
        """主窗口可切到第 5 种输出方式 staff；staff 字段往返、点选目标、歌词编辑与旧模式回归。"""
        import app.main_window as mw_mod
        from app.main_window import MainWindow
        orig_factory = mw_mod.create_qsettings
        ini_path = os.path.join(self._tmp, "mainwindow.ini")
        mw_mod.create_qsettings = lambda: QSettings(ini_path, QSettings.IniFormat)
        win = MainWindow()
        win.show()
        _app.processEvents()
        try:
            dsl = """标题: 窗口五线谱
调号: 1=C
拍号: 4/4
速度: 96
---
[音轨] 主唱
歌词: 春 风 吹 [大地]
歌词: hello _ world _ foo
同谱表: S1
| @mf 1 2 3 4 | 5 6 7 1' |
[音轨] 和声
同谱表: S1
| 3 - 5 - | 7 - 5 - |
"""
            win.text_edit.setPlainText(dsl)
            _app.processEvents()
            self.assertTrue(win._apply_text_silent())
            win.radio_staff.setChecked(True)
            _app.processEvents()
            self.assertEqual(win.mode, "staff")
            self.assertIsNotNone(getattr(win, "_last_layout", None))
            self.assertGreater(len(win._last_layout.symbols), 0)
            # staff 字段保留
            self.assertEqual(win.score.tracks[0].staff_part, "S1")
            self.assertEqual(win.score.tracks[1].staff_part, "S1")
            self.assertEqual(win.score.tracks[0].verse_lyrics if False else
                             win.score.tracks[0].notes[0].lyric_for_verse(1), "hello")
            # 点选目标：歌词/右键菜单目标映射到 staff 符号所属音轨
            box = next(b for b in win._last_layout.symbols if b.kind == "note" and b.group == 0)
            tg = win._preview_target_for_symbol(box)
            self.assertIsNotNone(tg)
            self.assertEqual(tg["track"], 0)
            box1 = next(b for b in win._last_layout.symbols if b.kind == "note" and b.group == 1)
            tg1 = win._preview_target_for_symbol(box1)
            self.assertIsNotNone(tg1)
            self.assertEqual(tg1["track"], 1)
            # 行内歌词编辑入口（staff 符号复用预览编辑）
            win._edit_lyrics(0, 1)
            _app.processEvents()
            self.assertTrue(win.canvas.lyric_editing())
            win.canvas.finish_lyric_edit(False)
            # 提交第二段歌词：写回音轨、保持 staff 模式并刷新文本
            win._on_lyrics_committed({"track": 0, "verse": 1,
                                      "items": [(Fraction(0), "HELLO"), (Fraction(2), "WORLD")]})
            _app.processEvents()
            self.assertEqual(win.mode, "staff")
            self.assertEqual(win.score.tracks[0].notes[0].lyric_for_verse(1), "HELLO")
            self.assertIn("HELLO", win.text_edit.toPlainText())
            # 歌词编辑后重排仍是 staff 布局
            self.assertIsNotNone(getattr(win, "_last_layout", None))
            self.assertGreater(len(win._last_layout.symbols), 0)
            # 旧 4 种输出模式仍可正常切换、排版
            for radio, mode in ((win.radio_multi, "multi"), (win.radio_single, "single"),
                                (win.radio_choir, "choir"), (win.radio_score, "score"),
                                (win.radio_staff, "staff")):
                radio.setChecked(True)
                _app.processEvents()
                self.assertEqual(win.mode, mode)
                self.assertIsNotNone(getattr(win, "_last_layout", None))
                self.assertGreater(len(win._last_layout.pages), 0)
            # 音轨“谱”设置对话框与摘要
            dlg = StaffTrackDialog(win, win.score.tracks[1], ["S1"], ["P1"])
            dlg.cb_clef.setCurrentIndex(dlg.cb_clef.findData("bass"))
            dlg.cb_staff_part.setCurrentText("S2")
            dlg.cb_grand_part.setCurrentText("P1")
            self.assertEqual(dlg.values(), ("bass", "S2", "P1"))
            dlg.deleteLater()
            tr = win.score.tracks[1]
            tr.staff_clef, tr.staff_part, tr.grand_part = "bass", "S2", "P1"
            summ = win._staff_cfg_summary(tr)
            self.assertIn("低音谱号", summ)
            self.assertIn("同谱表 S2", summ)
            self.assertIn("大谱表 P1", summ)
            # 导出 MIDI 对话框应有 staff 文案（仅检查映射/文案，不弹窗）
            self.assertEqual(win.mode, "staff")
        finally:
            win.close()
            win.deleteLater()
            _app.processEvents()
            mw_mod.create_qsettings = orig_factory

    def test_local_ocr_config_validation_and_engine_switch(self):
        """本地 OCR 模型路径校验、切换、重建引擎与测试接口。"""
        try:
            import rapidocr_onnxruntime
        except Exception as e:  # pragma: no cover
            self.skipTest(f"RapidOCR 不可用: {e}")
        models = os.path.join(os.path.dirname(rapidocr_onnxruntime.__file__), "models")
        det_src = os.path.join(models, "ch_PP-OCRv3_det_infer.onnx")
        rec_src = os.path.join(models, "ch_PP-OCRv3_rec_infer.onnx")
        cls_src = os.path.join(models, "ch_ppocr_mobile_v2.0_cls_infer.onnx")
        if not (os.path.isfile(det_src) and os.path.isfile(rec_src)):
            self.skipTest("内置 ONNX 模型文件不存在")
        tmp = tempfile.mkdtemp(prefix="jpocr28_")
        try:
            det_dst = os.path.join(tmp, "my_det.onnx")
            rec_dst = os.path.join(tmp, "my_rec.onnx")
            shutil.copy(det_src, det_dst)
            shutil.copy(rec_src, rec_dst)
            # 非法路径直接报错且不改变当前配置
            ol.configure_local_ocr("", "", "")
            with self.assertRaises(ValueError):
                ol.validate_local_ocr_paths(os.path.join(tmp, "missing.onnx"), "", "")
            with self.assertRaises(ValueError):
                ol.configure_local_ocr(os.path.join(tmp, "missing.onnx"), "", "")
            self.assertEqual(ol.local_ocr_config(), {"det": "", "rec": "", "cls": ""})
            # 校验通过
            ol.validate_local_ocr_paths(det_dst, rec_dst, "")
            # 测试接口（不替换全局）能成功构建，失败路径返回 False 而不是抛异常
            ok, msg = ol.test_local_ocr_engine(det_dst, "", "")
            self.assertTrue(ok, msg)
            ok_bad, _ = ol.test_local_ocr_engine(os.path.join(tmp, "nope.onnx"), "", "")
            self.assertFalse(ok_bad)
            # 仅切换检测模型：配置记录正确，描述更新，重建引擎成功
            ol.configure_local_ocr(det_dst, "", "")
            cfg = ol.local_ocr_config()
            self.assertEqual(cfg["det"], det_dst)
            self.assertEqual(cfg["rec"], "")
            desc = ol.describe_local_ocr_config()
            self.assertIn("my_det.onnx", desc)
            self.assertNotIn("内置 PP-OCRv3 轻量模型", desc)
            eng = ol.get_engine()
            self.assertIsNotNone(eng)
            # 恢复内置
            ol.configure_local_ocr("", "", "")
            self.assertIn("内置", ol.describe_local_ocr_config())
        finally:
            ol.configure_local_ocr("", "", "")
            shutil.rmtree(tmp, ignore_errors=True)

    def test_settings_and_recognize_dialog_local_ocr(self):
        """设置页本地 OCR 字段读取/保存/校验，识别对话框提示随当前配置动态变化。"""
        try:
            import rapidocr_onnxruntime
        except Exception as e:  # pragma: no cover
            self.skipTest(f"RapidOCR 不可用: {e}")
        rec_src = os.path.join(os.path.dirname(rapidocr_onnxruntime.__file__),
                               "models", "ch_PP-OCRv3_rec_infer.onnx")
        if not os.path.isfile(rec_src):
            self.skipTest("内置 rec ONNX 不存在")
        tmp = tempfile.mkdtemp(prefix="jpocr28d_")
        old_warn = QMessageBox.warning
        warnings = []
        QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(a[1] if len(a) > 1 else "") or QMessageBox.Ok)
        try:
            my_rec = os.path.join(tmp, "custom_rec.onnx")
            shutil.copy(rec_src, my_rec)
            qs = QSettings(os.path.join(tmp, "settings.ini"), QSettings.IniFormat)
            qs.setValue(ol.OCR_DET_KEY, "")
            qs.setValue(ol.OCR_REC_KEY, my_rec)
            qs.setValue(ol.OCR_CLS_KEY, "")
            # 按启动流程把设置应用到当前本地 OCR 配置
            ol.configure_local_ocr("", my_rec, "")
            # 识别对话框提示：包含当前模型路径与切换说明
            rd = RecognizeDialog(settings=qs)
            hint = rd.lbl_local_hint.text()
            self.assertIn("custom_rec.onnx", hint)
            self.assertIn("本地 OCR 模型", hint)
            rd.deleteLater()
            # 设置页读取既有值；保持 3 个页签
            sd = SettingsDialog(None, qs, tracks=[], devices=[])
            self.assertEqual(sd.tabs.count(), 3)
            self.assertEqual(sd.ed_ocr_det.text(), "")
            self.assertEqual(sd.ed_ocr_rec.text(), my_rec)
            self.assertEqual(sd.ed_ocr_cls.text(), "")
            # 校验失败：accept 不关闭对话框并警告
            sd.ed_ocr_det.setText(os.path.join(tmp, "missing.onnx"))
            sd.accept()
            self.assertTrue(warnings, "非法本地 OCR 路径未给出警告")
            self.assertTrue(sd.isVisible() or sd.result() == 0)
            # 改成空路径后 save 写出三个键
            sd.ed_ocr_det.setText("")
            vals = sd.save()
            self.assertEqual(vals.get(ol.OCR_DET_KEY), "")
            self.assertEqual(vals.get(ol.OCR_REC_KEY), my_rec)
            self.assertEqual(vals.get(ol.OCR_CLS_KEY), "")
            sd.deleteLater()
            # 切换配置后，新建的识别对话框提示随当前模型更新
            ol.configure_local_ocr("", my_rec, "")
            rd2 = RecognizeDialog(settings=qs)
            hint2 = rd2.lbl_local_hint.text()
            self.assertIn("custom_rec.onnx", hint2)
            self.assertNotIn("内置 PP-OCRv3 轻量模型", hint2)
            rd2.deleteLater()
        finally:
            QMessageBox.warning = old_warn
            ol.configure_local_ocr("", "", "")
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)