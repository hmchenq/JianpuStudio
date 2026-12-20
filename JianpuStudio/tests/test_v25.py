# -*- coding: utf-8 -*-
"""v2.5.0 回归测试：按音轨力度/渐强、全力度记号、合唱括号新样式与逐轨选择/排序、
预览中右键可视化插入辅助记号（音符级 + 小节级）。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.text_locator import measure_segment, scan_text_tokens


def _layout(txt, mode="single", brackets="square"):
    sc = parse_jianpu_text(txt)
    o = options_from_preset("经典")
    o.choir_bracket = brackets
    return sc, o, layout_score(sc, o, mode)


def _path_bbox(it):
    xs, ys = [], []
    for cmd in it.path:
        code = cmd[0]
        vals = cmd[1:]
        if code == "Z":
            continue
        for k in range(0, len(vals) - 1, 2):
            xs.append(vals[k])
            ys.append(vals[k + 1])
    return min(xs), min(ys), max(xs), max(ys)


def _hair_lines(lay):
    """渐强/渐弱发夹线（两条细长描边线）——返回全部匹配的线项。"""
    out = []
    for p in lay.pages:
        for it in p:
            if getattr(it, "kind", "") != "line":
                continue
            dx = abs(it.x2 - it.x)
            dy = abs(it.y2 - it.y)
            if dx > 30 and dy < 0.2 * dx and getattr(it, "cap", "") == "round" and it.width < 3.0:
                out.append(it)
    return out


TWO_TRACK = """标题: 双轨记号
调号: 1=C
拍号: 4/4
速度: 84
---
[音轨] 旋律
| 1 2 3 4 | 5 6 5 - | @cresc 4 3 2 1 | 2 5 1 - |
[音轨] 根音低音
| 1, - 5, - | 1, - 5, - | 4, @mf - 1 - | 5, @ff - 1 - |
"""


class V25TextTests(unittest.TestCase):
    def test_per_track_dynamics_and_hairpins(self):
        sc = parse_jianpu_text(TWO_TRACK)
        t0, t1 = sc.tracks
        self.assertEqual(t0.dynamics, {})
        self.assertEqual(t0.hairpins, {3: "cresc"})
        self.assertEqual(t1.dynamics, {3: "mf", 4: "ff"})
        self.assertEqual(t1.hairpins, {})
        # 兼容旧接口：Score 上的镜像只反映第一音轨
        self.assertEqual(sc.dynamics, {})
        self.assertEqual(sc.hairpins, {3: "cresc"})
        # 往返后仍按音轨保存，第 2 音轨的 mf/ff 不会串到第 1 音轨
        flat = score_to_text(sc, "multi")
        sc2 = parse_jianpu_text(flat)
        self.assertEqual(sc2.tracks[0].dynamics, {})
        self.assertEqual(sc2.tracks[0].hairpins, {3: "cresc"})
        self.assertEqual(sc2.tracks[1].dynamics, {3: "mf", 4: "ff"})
        self.assertEqual(sc2.tracks[1].hairpins, {})
        # 文本里 @mf 必须位于“根音低音”分节内
        sec_bass = flat.split("[音轨] 根音低音", 1)[1]
        self.assertIn("@mf", sec_bass)
        self.assertNotIn("@mf", flat.split("[音轨] 根音低音", 1)[0])

    def test_all_dynamics_tokens(self):
        vals = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sfz", "fp", "sf"]
        bars = " ".join(f"| @{v} 1 2 3 4" for v in vals) + " | | @dim 1 2 3 4 | | @渐弱 1 2 3 4 |"
        txt = f"标题: 力度全集\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n{bars}\n"
        sc = parse_jianpu_text(txt)
        tr = sc.tracks[0]
        for i, v in enumerate(vals, 1):
            self.assertEqual(tr.dynamics.get(i), v, (i, v, tr.dynamics))
        self.assertEqual(tr.hairpins.get(len(vals) + 1), "dim")
        self.assertEqual(tr.hairpins.get(len(vals) + 2), "dim")
        flat = score_to_text(sc)
        for v in vals:
            self.assertIn(f"@{v}", flat)
        sc2 = parse_jianpu_text(flat)
        self.assertEqual(sc2.tracks[0].dynamics, tr.dynamics)

    def test_choir_bracket_header_roundtrip(self):
        base = """标题: 括号头
调号: 1=C
拍号: 4/4
速度: 80
{header}
[音轨] S.
| 1 2 3 4 |
[音轨] A.
| 3 2 1 2 |
[音轨] T.
| 5 5 5 5 |
[音轨] B.
| 1, 1, 1, 1, |
"""
        sc = parse_jianpu_text(base.format(header="括号: 1 3"))
        self.assertEqual([t.bracket for t in sc.tracks], [True, False, True, False])
        flat = score_to_text(sc, "multi")
        self.assertIn("括号: 1 3", flat)
        sc2 = parse_jianpu_text(flat)
        self.assertEqual([t.bracket for t in sc2.tracks], [True, False, True, False])
        # 全部括住时不输出多余的头
        sc.tracks[1].bracket = True
        sc.tracks[3].bracket = True
        self.assertNotIn("括号:", score_to_text(sc, "multi"))
        # 全部不括：显式写“括号: 无”并正确读回
        for t in sc.tracks:
            t.bracket = False
        flat_none = score_to_text(sc, "multi")
        self.assertIn("括号: 无", flat_none)
        self.assertEqual([t.bracket for t in parse_jianpu_text(flat_none).tracks], [False] * 4)


class V25LayoutTests(unittest.TestCase):
    def test_multi_track_marks_stay_on_own_track(self):
        sc, o, lay = _layout(TWO_TRACK, mode="multi")
        texts = [(it.text, it.x, it.y) for p in lay.pages for it in p if getattr(it, "kind", "") == "text"]
        mf_items = [t for t in texts if t[0] == "mf"]
        ff_items = [t for t in texts if t[0] == "ff"]
        self.assertEqual(len(mf_items), 1, "mf 只应画一次（第 2 音轨）")
        self.assertEqual(len(ff_items), 1, "ff 只应画一次（第 2 音轨）")
        # 第 1 音轨（旋律）第 1 行音符的纵坐标范围：第 2 音轨的 mf 应明显在它们下方
        g0 = [b for b in lay.symbols if b.sym is not None and b.kind == "note" and b.group == 0]
        g1 = [b for b in lay.symbols if b.sym is not None and b.kind == "note" and b.group == 1]
        self.assertTrue(g0 and g1)
        self.assertGreater(mf_items[0][2], max(b.y for b in g0[:4]))
        # 第 1 音轨的渐强线（第 3 小节）不应出现在第 2 音轨所在系统里
        hl = _hair_lines(lay)
        self.assertEqual(len(hl), 2, "第 1 音轨的渐强线应由上下两条线组成")
        bass_top = min(b.y for b in g1)
        # 渐强线不应落在第 2 音轨的音符行附近（旧版会把所有轨的记号画到每一行）
        self.assertTrue(all(max(it.y, it.y2) < bass_top for it in hl), ([it.y for it in hl], bass_top))

    def test_choir_per_track_marks_no_duplicate(self):
        txt = """标题: 合唱力度
调号: 1=C
拍号: 4/4
速度: 96
---
[音轨] S.
| 1 1 5 5 | 6 6 5 - |
[音轨] A.
| @p 3 3 1 1 | 4 4 3 - |
[音轨] T.
| 5 5 5 5 | @cresc 1 1 1 - |
[音轨] B.
| @f 1, 1, 1, 1, | 1, 1, 1, - |
"""
        sc, o, lay = _layout(txt, mode="choir")
        texts = [getattr(it, "text", "") for p in lay.pages for it in p if getattr(it, "kind", "") == "text"]
        self.assertEqual(texts.count("p"), 1)
        self.assertEqual(texts.count("f"), 1)
        self.assertEqual(texts.count("cresc"), 0)   # 渐强用线绘制，不画文字
        # 渐强线只出现 1 组（第 3 音轨第 2 小节），由上下两条线组成
        self.assertEqual(len(_hair_lines(lay)), 2)

    def test_choir_bracket_style_and_subset(self):
        txt = """标题: 括号分组
调号: 1=C
拍号: 4/4
速度: 80
---
[音轨] S.
| 1 2 3 4 |
[音轨] A.
| 3 2 1 2 |
[音轨] T.
| 5 5 5 5 |
[音轨] B.
| 1, 1, 1, 1, |
"""
        sc, o, lay_sq = _layout(txt, mode="choir", brackets="square")
        fills_all = [it for p in lay_sq.pages for it in p if getattr(it, "kind", "") == "path" and it.fill]
        self.assertEqual(len(fills_all), 1, "四轨全部括住时只有 1 个方括号")
        sc2, o2, lay_br = _layout(txt, mode="choir", brackets="brace")
        fills_br = [it for p in lay_br.pages for it in p if getattr(it, "kind", "") == "path" and it.fill]
        self.assertEqual(len(fills_br), 1, "四轨全部括住时只有 1 个花括号")
        # 花括号为平滑曲线（含大量顶点），方括号有直竖脊；两者轮廓不同
        self.assertGreater(len(fills_br[0].path), 80)
        self.assertNotEqual([tuple(round(v, 2) if isinstance(v, float) else v for v in c) for c in fills_all[0].path],
                            [tuple(round(v, 2) if isinstance(v, float) else v for v in c) for c in fills_br[0].path])
        # 逐轨选择：只括第 1、3 音轨（不连续 → 两组独立括号），且各自只覆盖本音轨高度
        sc.tracks[0].bracket = True
        sc.tracks[1].bracket = False
        sc.tracks[2].bracket = True
        sc.tracks[3].bracket = False
        lay_sub = layout_score(sc, o, "choir")
        fills_sub = [it for p in lay_sub.pages for it in p if getattr(it, "kind", "") == "path" and it.fill]
        self.assertEqual(len(fills_sub), 2)
        b0 = _path_bbox(fills_sub[0])
        b1 = _path_bbox(fills_sub[1])
        self.assertLess(b0[3], b1[1], "两组括号应上下分离，不连成一个")
        self.assertGreater(b1[1] - b0[1], 40)   # 中间隔开一整个声部
        # v2.7.2：每行头部共用一条贯穿整行的细竖线，括号不再各自带断开的细线
        lines = [it for p in lay_sub.pages for it in p
                 if getattr(it, "kind", "") == "path" and not it.fill and len(it.path) == 2
                 and it.path[0][0] == "M" and it.path[1][0] == "L"
                 and abs(it.path[0][2] - it.path[1][2]) > 5]
        self.assertEqual(len(lines), 1, "一行（系统）只画一条贯穿整行的系统竖线")
        y_top_line = min(lines[0].path[0][2], lines[0].path[1][2])
        y_bot_line = max(lines[0].path[0][2], lines[0].path[1][2])
        # v2.7.3：方括号燕尾尖端允许略高于系统竖线起点（约 0.1S），竖线仍从首声部顶部附近贯穿到底
        self.assertGreaterEqual(y_top_line, b0[1] - 0.12 * (b0[3] - b0[1]),
                                "系统竖线起点应在首声部顶部附近（仅允许燕尾尖端小幅上探）")
        self.assertLessEqual(y_top_line, b0[3])
        self.assertGreater(y_bot_line, b1[3] + 20.0, "系统竖线应继续向下贯穿未括入括号的声部")
        # 全部不括：不画任何组括号，但每行头部仍有一条贯穿整行的系统竖线
        for t in sc.tracks:
            t.bracket = False
        lay_none = layout_score(sc, o, "choir")
        fills_none = [it for p in lay_none.pages for it in p if getattr(it, "kind", "") == "path" and it.fill]
        self.assertEqual(len(fills_none), 0)
        lines_none = [it for p in lay_none.pages for it in p
                      if getattr(it, "kind", "") == "path" and not it.fill and len(it.path) == 2
                      and it.path[0][0] == "M" and it.path[1][0] == "L"
                      and abs(it.path[0][2] - it.path[1][2]) > 5]
        self.assertEqual(len(lines_none), 1)
        self.assertGreater(abs(lines_none[0].path[0][2] - lines_none[0].path[1][2]), 100)

    def test_v273_professional_bracket_anchoring(self):
        """v2.7.3：方括号竖脊贴近系统线、燕尾越过竖线收尖；花括号尖端搭线、尖角探出竖脊左缘。"""
        txt = """标题: 括号锚定
调号: 1=C
拍号: 4/4
速度: 80
---
[音轨] S.
组别: 高声部
括号: 方括号
| 1 2 3 4 |
[音轨] A.
组别: 高声部
括号: 方括号
| 3 2 1 2 |
[音轨] T.
组别: 低声部
括号: 花括号
| 5 5 5 5 |
[音轨] B.
组别: 低声部
括号: 花括号
| 1, 1, 1, 1, |
"""
        sc, o, lay = _layout(txt, mode="choir", brackets="square")
        items = lay.pages[0]
        line = [it for it in items if getattr(it, "kind", "") == "path" and not it.fill and len(it.path) == 2][0]
        x_line = line.path[0][1]
        fills = [it for it in items if getattr(it, "kind", "") == "path" and it.fill]
        self.assertEqual(len(fills), 2, "方括号与花括号各 1 个")
        sq = next(it for it in fills if len(it.path) <= 14)
        br = next(it for it in fills if len(it.path) > 80)
        sb = _path_bbox(sq)
        bb = _path_bbox(br)
        # 方括号：竖脊紧贴系统线左侧，燕尾越过系统线收成细尖
        self.assertLess(sb[0], x_line)
        self.assertGreater(sb[2], x_line, "方括号燕尾应越过系统竖线并以细尖收尾")
        x_r = sq.path[1][-2]   # 第一条 Q 的终点 = 竖脊右缘
        self.assertGreater(x_line - x_r, 0.0)
        self.assertLess(x_line - x_r, 0.36 * (sb[2] - sb[0]), "方括号竖脊应紧贴系统竖线而非远离")
        # 花括号：上下尖端搭到系统线上，中部尖角略探出方括号竖脊左缘
        self.assertGreaterEqual(bb[2], x_line, "花括号上下尖端应搭在系统竖线上")
        self.assertLess(bb[0], sb[0], "花括号中部尖角应比方括号竖脊左缘略向左探出")
        self.assertAlmostEqual((sb[0] - bb[0]) / (bb[2] - bb[0]), 0.26, delta=0.06,
                               msg="花括号尖角探出量应与样张比例一致")
        # 组别文字在括号左侧留出呼吸间距，不与竖脊相碰
        grp_texts = [it for it in items if getattr(it, "kind", "") == "text" and it.text in ("高声部", "低声部")]
        self.assertEqual(len(grp_texts), 2)
        for gt in grp_texts:
            self.assertLess(gt.x, sb[0] - 0.2 * (sb[2] - sb[0]))

    def test_voice_reorder_changes_choir_layout_order(self):
        txt = """标题: 排序
调号: 1=C
拍号: 4/4
速度: 80
---
[音轨] S.
| 1 2 3 4 |
[音轨] A.
| 3 2 1 2 |
[音轨] T.
| 5 5 5 5 |
[音轨] B.
| 1, 1, 1, 1, |
"""
        sc, o, lay1 = _layout(txt, mode="choir")
        def label_ys(lay):
            out = {}
            for p in lay.pages:
                for it in p:
                    if getattr(it, "kind", "") == "text" and it.text in ("S.", "A.", "T.", "B."):
                        out[it.text] = it.y
            return out
        y1 = label_ys(lay1)
        self.assertEqual(sorted(y1, key=lambda k: y1[k]), ["S.", "A.", "T.", "B."])
        # 把 B 拖到最上：B S. A. T.
        tr_b = sc.tracks.pop(3)
        sc.tracks.insert(0, tr_b)
        lay2 = layout_score(sc, o, "choir")
        y2 = label_ys(lay2)
        self.assertEqual(sorted(y2, key=lambda k: y2[k]), ["B.", "S.", "A.", "T."])


class V25LocatorTests(unittest.TestCase):
    def test_scan_tokens_align_with_parser(self):
        txt = """标题: 定位
调号: 1=C
拍号: 4/4
速度: 80
---
[音轨] 旋律
| ^5 1 #2 3 | [1 3 5] 0 4~ 4 | ( 5_ 6_ 7_ ) 1. 2 | 3_ 4_ 5_ 6_ |
[音轨] 低音
| 1, - 5, - | 4, @mf - 1 - | 2, 2, 3, - | 5, - 1, - |
"""
        sc = parse_jianpu_text(txt)
        secs = scan_text_tokens(txt)
        self.assertEqual(len(secs), 2)
        for ti, tr in enumerate(sc.tracks):
            sec = secs[ti]
            self.assertEqual(len(sec["note_spans"]), sec["next_seq"])
            for nt in tr.notes:
                if getattr(nt, "grace", False):
                    continue   # 倚音不占主音符序号（与解析器 _tok_seq 规则一致）
                seq = getattr(nt, "_tok_seq", -1)
                self.assertIn(seq, sec["note_spans"], (ti, nt.start, seq, sec["note_spans"]))
                a, b, tok = sec["note_spans"][seq]
                # 该记号确实含数字，且字符区间切出来就是 tok
                self.assertTrue(any(ch.isdigit() for ch in tok), tok)
                nxt = sec["tokens"]
                hit = [x for x in nxt if x["start"] == a and x["end"] == b]
                self.assertTrue(hit, (a, b, tok))
        # 第 2 音轨第 3 小节（m3）的片段定位：换成 @ff 后重新解析应落在低音轨第 3 小节
        bass = secs[1]
        seq_m3 = None
        for seq, (a, b, tok) in bass["note_spans"].items():
            if tok == "2,":
                seq_m3 = seq
                break
        self.assertIsNotNone(seq_m3)
        a, b, tok = bass["note_spans"][seq_m3]
        seg = measure_segment(bass["tokens"], a)
        self.assertIsNotNone(seg)
        toks = [x["tok"] for x in seg["tokens"]]
        self.assertIn("2,", toks)
        self.assertNotIn("@mf", toks, "m3 与 m2 的 @mf 不应混在同一小节")
        new_text = txt[:seg["start"]] + "@ff " + " ".join(toks) + txt[seg["end"]:]
        sc2 = parse_jianpu_text(new_text)
        self.assertEqual(sc2.tracks[1].dynamics.get(3), "ff")
        self.assertEqual(sc2.tracks[1].dynamics.get(2), "mf")
        self.assertEqual(sc2.tracks[1].dynamics.get(4), None)


class V25WindowTests(unittest.TestCase):
    def _win(self):
        from app.main_window import MainWindow
        win = MainWindow()
        win.text_edit.setPlainText(TWO_TRACK)
        self.assertTrue(win._apply_text_silent(True))
        return win

    @staticmethod
    def _note_box(win, group, idx=0):
        boxes = [b for b in win._last_layout.symbols
                 if b.kind == "note" and b.sym is not None and getattr(b.sym, "kind", "") == "note" and b.group == group]
        return boxes[idx]

    def test_palette_groups_include_all_dynamics(self):
        from app.main_window import PALETTE_GROUPS
        names = [n for n, _ in PALETTE_GROUPS]
        self.assertEqual(len(PALETTE_GROUPS), 4)
        self.assertIn("力度 / 表情", names)
        dyn = dict(PALETTE_GROUPS)["力度 / 表情"]
        acts = {a for a, *_ in dyn}
        for v in ("p", "pp", "ppp", "mp", "mf", "f", "ff", "fff", "sfz", "fp", "cresc", "dim"):
            self.assertIn("insert:@" + v if v in ("cresc", "dim") else "insert:@" + v, acts)

    def test_preview_right_click_note_and_measure_actions(self):
        win = self._win()
        try:
            # 目标定位：第 2 音轨（根音低音）第 3 小节的 4,
            sb_bass = self._note_box(win, 1, 4)   # 低音第 1 小节 2 个音，第 2 小节 2 个音 -> index 4 是 m3 的 4,
            tgt = win._preview_target_for_symbol(sb_bass)
            self.assertIsNotNone(tgt)
            self.assertEqual(tgt["track"], 1)
            self.assertEqual(tgt["tok"], "4,")
            # 小节级：把第 3 小节力度改为 mp
            win._preview_apply_action("mdyn:mp", sb_bass, "力度 mp")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertEqual(sc.tracks[1].dynamics.get(3), "mp")
            self.assertEqual(sc.tracks[0].dynamics, {})
            self.assertEqual(sc.tracks[0].hairpins, {3: "cresc"})
            texts = [getattr(it, "text", "") for p in win._last_layout.pages for it in p]
            self.assertEqual(texts.count("mp"), 1)
            self.assertEqual(texts.count("ff"), 1)   # 仅第 4 小节原有的 ff
            # 小节级：第 4 小节渐强
            sb_bass2 = self._note_box(win, 1, 6)
            win._preview_apply_action("mhair:cresc", sb_bass2, "渐强")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertEqual(sc.tracks[1].hairpins.get(4), "cresc")
            # 清除本小节力度/渐强渐弱（不影响第 3 小节和第 1 轨）
            sb_bass2 = self._note_box(win, 1, 6)
            win._preview_apply_action("mclear:dynhair", sb_bass2, "清除")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertNotIn(4, sc.tracks[1].hairpins)
            self.assertNotIn(4, sc.tracks[1].dynamics)
            self.assertEqual(sc.tracks[1].dynamics.get(3), "mp")
            # 音符级：第 1 轨第 1 个音加上滑音
            sb0 = self._note_box(win, 0, 0)
            win._preview_apply_action("orn_slide_up", sb0, "上滑音")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertIn("slide_up", sc.tracks[0].notes[0].ornaments)
            # 音符级：升号 + 延音/重音
            sb0 = self._note_box(win, 0, 0)
            win._preview_apply_action("acc:#", sb0, "升号")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertEqual(sc.tracks[0].notes[0].pitch, 61)   # MIDI 61 = C#4
            # 第 2 轨第 1 个低音 1, 加前倚音
            sb1 = self._note_box(win, 1, 0)
            win._preview_apply_action("grace_pre", sb1, "前倚音")
            sc = parse_jianpu_text(win.text_edit.toPlainText())
            self.assertTrue(any(getattr(n, "grace", False) for n in sc.tracks[1].notes))
            # 文本仍可正常应用、轨道结构未被破坏
            self.assertEqual(len(sc.tracks), 2)
            self.assertEqual(len(sc.tracks[0].notes), 14)   # 4 + 3 + 4 + 3 个主音符
            self.assertEqual(len([n for n in sc.tracks[1].notes if not n.grace]), 8)
        finally:
            win.close()

    def test_track_drag_drop_reorders(self):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
        from PySide6.QtGui import QDropEvent
        from app.main_window import TRACK_MIME
        win = self._win()
        try:
            win.resize(1500, 900)
            win.show()
            QApplication.processEvents()
            tl = win.track_list
            self.assertEqual(tl.count(), 2)
            r0 = tl.visualItemRect(tl.item(0))
            r1 = tl.visualItemRect(tl.item(1))
            self.assertLess(r0.top(), r1.top())
            # 拖到第 2 行下半部 → 插入到末尾
            pos = QPoint(20, r1.center().y() + 6)
            self.assertEqual(tl._drop_insert(pos), 2)
            mime = QMimeData()
            mime.setData(TRACK_MIME, b"0")
            ev = QDropEvent(QPointF(pos), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            tl.dropEvent(ev)
            self.assertEqual([t.name for t in win.score.tracks], ["根音低音", "旋律"])
            txt = win.text_edit.toPlainText()
            self.assertLess(txt.find("[音轨] 根音低音"), txt.find("[音轨] 旋律"))
        finally:
            win.close()

    def test_track_bracket_toggle_and_reorder(self):
        win = self._win()
        try:
            # v2.7：默认不括——未设置括号样式的两条音轨初始都没有括号
            self.assertFalse(win.score.tracks[0].bracket)
            self.assertFalse(win.score.tracks[1].bracket)
            # 只括第 2 音轨
            win._on_track_bracket_toggle(1, True)
            self.assertFalse(win.score.tracks[0].bracket)
            self.assertTrue(win.score.tracks[1].bracket)
            # 直接把顺序调整为：根音低音、旋律
            win._on_track_reordered(0, 2)
            self.assertEqual([t.name for t in win.score.tracks], ["根音低音", "旋律"])
            self.assertFalse(win.score.tracks[1].bracket, "拖拽重排后逐轨括号设置应跟随原音轨")
            self.assertTrue(win.score.tracks[0].bracket)
            txt = win.text_edit.toPlainText()
            self.assertLess(txt.find("[音轨] 根音低音"), txt.find("[音轨] 旋律"))
            # 文本往返保留括号与力度所在音轨
            sc = parse_jianpu_text(txt)
            self.assertEqual(sc.tracks[0].name, "根音低音")
            self.assertEqual(sc.tracks[0].dynamics, {3: "mf", 4: "ff"})
            self.assertEqual(sc.tracks[0].bracket, True)
            self.assertEqual(sc.tracks[1].bracket, False)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()