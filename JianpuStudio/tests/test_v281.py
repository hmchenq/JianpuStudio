# -*- coding: utf-8 -*-
"""v2.8.1 测试：五线谱总谱排版修复与增强。

覆盖：
1. 中音谱号全链路：五线谱设置对话框、DSL 解析/往返（中音 / alto / c 谱号等）、Unicode 谱号字形与音高定位；
2. 系统括号复用简谱版：方括号 / 花括号 / 不括、大谱表默认花括号与显式覆盖、单谱表不画括号；
3. 符杠组统一符干方向且只画一条符干（修复双符干 / 多余符尾）；
4. 力度文字与渐强/渐弱发夹线绘制在所属音轨谱表上方（多谱表逐轨归属）；
5. 固定每行小节数时不再被估算宽度额外拆行 / 产生孤行；
6. 同谱表多声部歌词避让向下符干；上方/下方声部重音与延长记号分置外侧；
7. 前倚音不压小节线、后倚音短倚音带斜线、颤音 tr 字体、呼吸/延长记号上移到谱表上沿；
8. 中音谱号四升号调号间距不粘连且音级位置正确。
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])

from app.dialogs import StaffTrackDialog
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.model import Track


def _staff(src: str, mpl: int = 4):
    sc = parse_jianpu_text(src)
    o = options_from_preset("经典")
    if mpl:
        o.measures_per_line = mpl
    return sc, o, layout_score(sc, o, "staff")


def _text_items(lay):
    return [it for pg in lay.pages for it in pg if getattr(it, "kind", "") == "text"]


def _texts(lay) -> list[str]:
    return [str(getattr(it, "text", "")) for it in _text_items(lay)]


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


def _path_items(lay):
    out = []
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") == "path":
                bb = _path_bbox(it)
                if bb:
                    out.append((it, bb))
    return out


def _long_hlines(page):
    rows = []
    for it in page:
        if (getattr(it, "kind", "") == "line" and abs(it.y2 - it.y) < 0.1
                and abs(it.x2 - it.x) > 200 and float(it.width or 0) < 2.0):
            rows.append(float(it.y))
    return sorted(set(round(y, 2) for y in rows))


def _systems(lay):
    """把长横线按五线谱的 5 条一组聚类，返回 [[y1..y5], ...]。"""
    ys = _long_hlines(lay.pages[0])
    groups = []
    for y in ys:
        if not groups or y - groups[-1][-1] > 14.0:
            groups.append([y])
        else:
            groups[-1].append(y)
    return groups


def _staff_sp(sys_rows):
    return (sys_rows[-1] - sys_rows[0]) / 4.0


def _note_boxes(lay):
    return [b for b in lay.symbols if getattr(b, "kind", "") == "note"]


def _notehead_ellipses(page):
    return [it for it in page
            if getattr(it, "kind", "") == "ellipse"
            and 10.5 <= float(it.w) <= 13.5
            and 5.0 <= float(it.h) <= 9.5
            and abs(float(it.rot) + 22.0) <= 3.0]


def _vertical_lines(page, min_len=12.0):
    out = []
    for it in page:
        if getattr(it, "kind", "") == "line" and abs(it.x2 - it.x) < 0.2:
            length = abs(it.y2 - it.y)
            if length >= min_len:
                out.append(it)
    return out


class V281CleftAndDialogTests(unittest.TestCase):
    def test_staff_track_dialog_has_alto_clef(self):
        tr = Track(name="中提琴", staff_clef="alto")
        dlg = StaffTrackDialog(None, tr)
        datas = [dlg.cb_clef.itemData(i) for i in range(dlg.cb_clef.count())]
        self.assertEqual(datas, ["auto", "treble", "bass", "alto"])
        self.assertEqual(dlg.cb_clef.currentData(), "alto")
        self.assertEqual(dlg.values()[0], "alto")
        dlg.cb_clef.setCurrentIndex(dlg.cb_clef.findData("treble"))
        self.assertEqual(dlg.values()[0], "treble")
        dlg.deleteLater()

    def test_alto_clef_dsl_aliases_and_roundtrip(self):
        for alias in ("中音", "中音谱号", "c谱号", "alto", "C"):
            sc = parse_jianpu_text(f"标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                                   f"[音轨] A\n谱号: {alias}\n| 1 - - - |")
            self.assertEqual(sc.tracks[0].staff_clef, "alto", alias)
            self.assertIn("谱号: 中音", score_to_text(sc).splitlines())
        # 简谱输出方式不受五线谱谱号设置影响
        sc = parse_jianpu_text("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                               "[音轨] A\n谱号: 中音\n| 1 - - - |")
        o = options_from_preset("经典")
        for mode in ("single", "multi", "choir", "score"):
            lay = layout_score(sc, o, mode)
            self.assertGreaterEqual(len(lay.pages), 1)

    def test_clef_glyphs_unicode_and_pitch_position(self):
        expected = {
            "treble": ("\U0001D11E", 5.0),   # C4 在高音谱表下加一线：top+5sp
            "alto": ("\U0001D121", 2.0),     # C4 在中音谱表第三线：top+2sp
            "bass": ("\U0001D122", -1.0),    # C4 在低音谱表上加一线：top-1sp
        }
        for clef, (glyph, offset_sp) in expected.items():
            src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                   f"[音轨] A\n谱号: {clef}\n| 1 - - - |")
            _, _, lay = _staff(src, mpl=4)
            clef_texts = [it for it in _text_items(lay) if it.text == glyph]
            self.assertEqual(len(clef_texts), 1, clef)
            self.assertEqual(clef_texts[0].family, "Segoe UI Symbol")
            systems = _systems(lay)
            self.assertEqual(len(systems), 1)
            top = systems[0][0]
            sp = _staff_sp(systems[0])
            boxes = _note_boxes(lay)
            self.assertEqual(len(boxes), 1)
            self.assertEqual(boxes[0].sym.staff_clef, clef)
            cy = boxes[0].y + boxes[0].h / 2.0
            self.assertAlmostEqual((cy - top) / sp, offset_sp, delta=0.45,
                                   msg=f"{clef} C4 位置错误")


class V281BracketTests(unittest.TestCase):
    def test_square_brace_none_reuse_jianpu_style(self):
        # 方括号：简化路径（直线/少量曲线），覆盖两张谱表全高
        src_sq = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                  "[音轨] A\n组别: 女声\n括号: 方括号\n| 1 - - - |\n"
                  "[音轨] B\n组别: 女声\n括号: 方括号\n| 2 - - - |\n")
        _, _, lay = _staff(src_sq)
        paths = _path_items(lay)
        self.assertEqual(len(paths), 1)
        it, (x0, x1, y0, y1) = paths[0]
        self.assertTrue(it.fill)
        self.assertLessEqual(len(it.path), 12)
        systems = _systems(lay)
        self.assertEqual(len(systems), 2)
        self.assertLessEqual(y0, systems[0][0] + 1.0)
        self.assertGreaterEqual(y1, systems[1][-1] - 1.0)
        staff_x0 = min(float(l.x) for l in lay.pages[0]
                       if getattr(l, "kind", "") == "line" and abs(l.y2 - l.y) < 0.1
                       and abs(l.x2 - l.x) > 200)
        self.assertLess(x0, staff_x0)
        self.assertAlmostEqual(x1, staff_x0, delta=6.0)
        self.assertIn("女声", _texts(lay))

        # 花括号：复用简谱版密曲线填充路径
        src_br = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                  "[音轨] A\n组别: 女声\n括号: 花括号\n| 1 - - - |\n"
                  "[音轨] B\n组别: 女声\n括号: 花括号\n| 2 - - - |\n")
        _, _, lay_br = _staff(src_br)
        p_br = _path_items(lay_br)
        self.assertEqual(len(p_br), 1)
        self.assertGreater(len(p_br[0][0].path), 100)
        self.assertIn("女声", _texts(lay_br))

        # 不括：不画括号路径；文字组别仍显示
        src_none = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                    "[音轨] A\n组别: 女声\n括号: 不括\n| 1 - - - |\n"
                    "[音轨] B\n组别: 女声\n括号: 不括\n| 2 - - - |\n")
        _, _, lay_none = _staff(src_none)
        self.assertEqual(len(_path_items(lay_none)), 0)
        self.assertIn("女声", _texts(lay_none))

        # 单张谱表不画系统括号
        src_one = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
                   "[音轨] A\n组别: 独\n括号: 方括号\n| 1 - - - |\n")
        _, _, lay_one = _staff(src_one)
        self.assertEqual(len(_path_items(lay_one)), 0)

    def test_grand_staff_default_brace_and_square_override(self):
        base = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n")
        grand = ("[音轨] A\n大谱表: P\n{br}| 1 - - - |\n"
                 "[音轨] B\n谱号: 低音\n大谱表: P\n{br}| 1, - - - |\n")
        _, _, lay = _staff(base + grand.format(br=""))
        paths = _path_items(lay)
        self.assertEqual(len(paths), 1)
        self.assertGreater(len(paths[0][0].path), 100)  # 默认花括号
        self.assertTrue(paths[0][0].fill)
        y0, y1 = paths[0][1][2], paths[0][1][3]
        systems = _systems(lay)
        self.assertLessEqual(y0, systems[0][0] + 1.0)
        self.assertGreaterEqual(y1, systems[1][-1] - 1.0)

        _, _, lay_sq = _staff(base + grand.format(br="括号: 方括号\n"))
        paths_sq = _path_items(lay_sq)
        self.assertEqual(len(paths_sq), 1)
        self.assertLessEqual(len(paths_sq[0][0].path), 12)  # 显式方括号覆盖默认花括号


class V281BeamAndDynamicsTests(unittest.TestCase):
    def test_beam_group_uniform_direction_and_single_stem(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n| 1_ 7_ 1_ 7_ | 1_ 2_ 3_ 4_ |\n")
        _, _, lay = _staff(src)
        notes = _note_boxes(lay)
        self.assertEqual(len(notes), 8)
        # 同一符杠组（每两枚八分音符）符干方向必须一致
        for i in (0, 2, 4, 6):
            self.assertEqual(notes[i].sym.stem_dir, notes[i + 1].sym.stem_dir,
                             f"第 {i // 2 + 1} 组符杠方向不一致")
        # m1 低音 C4 + 高音 B4 的符杠组应统一向上（旧实现会一上一下甚至双符干）
        self.assertEqual(notes[0].sym.stem_dir, 1)
        self.assertEqual(notes[1].sym.stem_dir, 1)
        # 每枚音符符头旁只允许有一条符干（修复前会多画一条）
        page = lay.pages[0]
        sp = _staff_sp(_systems(lay)[0])
        ells = _notehead_ellipses(page)
        self.assertEqual(len(ells), 8)
        vlines = _vertical_lines(page, 15.0)
        for ell in ells:
            cnt = 0
            for ln in vlines:
                if abs(ln.x - ell.x) > 1.1 * sp:
                    continue
                ya, yb = min(ln.y, ln.y2), max(ln.y, ln.y2)
                if yb < ell.y - 0.5 * sp or ya > ell.y + 1.2 * sp:
                    continue
                cnt += 1
            self.assertEqual(cnt, 1, f"符头 x={ell.x:.1f} 处符干数量为 {cnt}")

    def test_dynamics_and_hairpins_above_applied_staff(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] 上声部\n| 1 2 3 4 | @dim 5 6 7 1' |\n"
               "[音轨] 低声部\n| @mp 1, 2, 3, 4, | @cresc 5,, 6,, 7,, 1, |\n")
        _, _, lay = _staff(src)
        systems = _systems(lay)
        self.assertEqual(len(systems), 2)
        top_top, top_bot = systems[0][0], systems[0][-1]
        bot_top, bot_bot = systems[1][0], systems[1][-1]

        # 力度文字 mp 在低声部谱表上方（不是在谱表下方）
        mp = [it for it in _text_items(lay) if it.text == "mp"]
        self.assertEqual(len(mp), 1)
        self.assertLess(mp[0].y, bot_top - 3.0)
        self.assertGreater(mp[0].y, top_bot)  # 位于两谱表之间，属于第二谱表的力度带

        # 发夹线（斜线）：上声部 @dim 两条在上声部上方；低声部 @cresc 两条在低声部上方
        hp = [it for it in lay.pages[0]
              if getattr(it, "kind", "") == "line"
              and abs(it.x2 - it.x) > 20 and abs(it.y2 - it.y) > 2.0]
        self.assertEqual(len(hp), 4)
        top_hp = [l for l in hp if max(l.y, l.y2) < top_top - 1.0]
        bot_hp = [l for l in hp if min(l.y, l.y2) > top_bot and max(l.y, l.y2) < bot_top - 1.0]
        self.assertEqual(len(top_hp), 2)
        self.assertEqual(len(bot_hp), 2)
        # 发夹线横向覆盖所应用谱表的第 2 小节
        n2_top = [b for b in _note_boxes(lay) if b.group == 0 and b.sym.measure == 2]
        n2_bot = [b for b in _note_boxes(lay) if b.group == 1 and b.sym.measure == 2]
        for l in top_hp:
            xa, xb = min(l.x, l.x2), max(l.x, l.x2)
            self.assertGreater(xa, min(b.x for b in n2_top) - 80.0)
            self.assertLess(xb, max(b.x + b.w for b in n2_top) + 80.0)
        for l in bot_hp:
            xa, xb = min(l.x, l.x2), max(l.x, l.x2)
            self.assertGreater(xa, min(b.x for b in n2_bot) - 80.0)
            self.assertLess(xb, max(b.x + b.w for b in n2_bot) + 80.0)


class V281PaginationAndPolyphonyTests(unittest.TestCase):
    def test_fixed_measures_per_line_not_extra_split(self):
        meas = "| " + " | ".join(f"{d} - - -" for d in ["1", "2", "3", "4", "5", "6", "7", "1"]) + " |"
        src = f"标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n[音轨] A\n{meas}\n"
        _, _, lay = _staff(src, mpl=4)
        self.assertEqual(len(lay.pages), 1)
        systems = _systems(lay)
        self.assertEqual(len(systems), 2)
        notes = _note_boxes(lay)
        self.assertEqual(len(notes), 8)
        counts = [0, 0]
        for b in notes:
            cy = b.y + b.h / 2.0
            idx = 0 if abs(cy - systems[0][0]) < abs(cy - systems[1][0]) else 1
            counts[idx] += 1
        self.assertEqual(counts, [4, 4])  # 不得出现 4+3+1 孤行

    def test_duet_lyrics_below_down_stems_and_lower_voice_marks(self):
        src = ("标题: T\n调号: 1=G\n拍号: 3/4\n速度: 84\n---\n"
               "[音轨] 上\n同谱表: V\n歌词: 山 谷 里 回 声 荡\n"
               "| @mp 1 2 3 | 4 3> 2 | 1> 2 3 |\n"
               "[音轨] 下\n同谱表: V\n| 6, 7, 1 | 2> 1 7, | 1,* - - |\n")
        _, _, lay = _staff(src)
        systems = _systems(lay)
        self.assertEqual(len(systems), 1)
        top, bottom = systems[0][0], systems[0][-1]
        sp = _staff_sp(systems[0])
        page = lay.pages[0]
        note_boxes = _note_boxes(lay)
        up = [b for b in note_boxes if b.sym.voice_idx == 0]
        low = [b for b in note_boxes if b.sym.voice_idx == 1]
        self.assertEqual(len(up), 9)
        self.assertEqual(len(low), 7)
        self.assertTrue(all(b.sym.stem_dir == 1 for b in up))
        self.assertTrue(all(b.sym.stem_dir == -1 for b in low))

        # 歌词位于向下符干之下，不被符干/符杠穿过
        vlines = _vertical_lines(page, 15.0)
        low_stem_bottoms = []
        for b in low:
            cx, cy = b.x + b.w / 2.0, b.y + b.h / 2.0
            for ln in vlines:
                if abs(ln.x - cx) > 1.2 * sp:
                    continue
                ya, yb = min(ln.y, ln.y2), max(ln.y, ln.y2)
                if yb > cy + 10.0 and ya < cy + 0.8 * sp:
                    low_stem_bottoms.append(yb)
        self.assertGreaterEqual(len(low_stem_bottoms), len(low))
        max_stem_bottom = max(low_stem_bottoms)
        lyr = [it for it in _text_items(lay) if it.text in "山谷里回声荡"]
        self.assertEqual(len(lyr), 6)
        for it in lyr:
            self.assertGreater(it.y - it.size * 0.95, max_stem_bottom + 2.0,
                               f"歌词 {it.text} 与向下符干重叠")

        # 力度 mp 在谱表上方
        mp = [it for it in _text_items(lay) if it.text == "mp"]
        self.assertEqual(len(mp), 1)
        self.assertLess(mp[0].y, top - 3.0)

        # 上方声部重音在符头上方；下方声部重音在符头下方
        accs = [it for it in _text_items(lay) if it.text == ">"]
        self.assertGreaterEqual(len(accs), 2)
        low_m2 = next(b for b in low if b.sym.measure == 2)
        up_m2_third = next(b for b in up if b.sym.measure == 2 and b.x > low_m2.x + 20)
        low_cx = low_m2.x + low_m2.w / 2.0
        up_cx = up_m2_third.x + up_m2_third.w / 2.0
        a_low = min(accs, key=lambda t: abs(t.x - low_cx))
        a_up = min(accs, key=lambda t: abs(t.x - up_cx))
        self.assertGreater(a_low.y, low_m2.y + low_m2.h + 2.0)  # 下方声部：> 在符头下方
        self.assertLess(a_up.y, up_m2_third.y + 2.0)            # 上方声部：> 在符头上方

        # 下方声部延长记号画在谱表/音符下方（不是夹到上方声部里）
        fpaths = _path_items(lay)
        self.assertEqual(len(fpaths), 1)
        _, (_, _, fy0, fy1) = fpaths[0]
        self.assertGreater(fy0, bottom + 10.0)
        low_last = max(low, key=lambda b: b.x)
        fcx = (fpaths[0][1][0] + fpaths[0][1][1]) / 2.0
        self.assertLess(abs(fcx - (low_last.x + low_last.w / 2.0)), sp * 1.5)


class V281NotationAuditTests(unittest.TestCase):
    def test_pre_grace_does_not_touch_barline(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n| 1 - - - | ^2 5> 4 3 2 |\n")
        _, _, lay = _staff(src)
        systems = _systems(lay)
        top, bottom = systems[0][0], systems[0][-1]
        notes = _note_boxes(lay)
        self.assertEqual(len(notes), 5)
        first_m2 = next(b for b in notes if b.sym.measure == 2)
        # 第 1、2 小节之间的小节线（贯穿谱表的竖线）
        bars = [l for l in _vertical_lines(lay.pages[0], 25.0)
                if min(l.y, l.y2) <= top + 1.0 and max(l.y, l.y2) >= bottom - 1.0
                and l.x < first_m2.x]
        self.assertGreaterEqual(len(bars), 1)
        bar_x = max(l.x for l in bars)
        graces = [it for it in lay.pages[0]
                  if getattr(it, "kind", "") == "ellipse"
                  and 7.5 <= float(it.w) <= 10.0 and 4.5 <= float(it.h) <= 7.0
                  and abs(float(it.rot) + 20.0) <= 3.0 and it.y > top]
        self.assertEqual(len(graces), 1)
        g = graces[0]
        self.assertGreater(g.x - g.w / 2.0, bar_x + 2.0,
                           "前倚音左缘压到小节线")

    def test_post_grace_short_has_slash(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n| 1^2 2 3 4 |\n")
        sc, _, lay = _staff(src)
        gnotes = [n for n in sc.tracks[0].notes if n.grace and n.grace_after]
        self.assertEqual(len(gnotes), 1)
        systems = _systems(lay)
        top = systems[0][0]
        graces = [it for it in lay.pages[0]
                  if getattr(it, "kind", "") == "ellipse"
                  and 7.5 <= float(it.w) <= 10.0 and 4.5 <= float(it.h) <= 7.0
                  and abs(float(it.rot) + 20.0) <= 3.0 and it.y > top]
        self.assertEqual(len(graces), 1)
        g = graces[0]
        slash = [it for it in lay.pages[0]
                 if getattr(it, "kind", "") == "line"
                 and 8.0 <= abs(it.x2 - it.x) <= 25.0
                 and 4.0 <= abs(it.y2 - it.y) <= 15.0
                 and min(it.x, it.x2) - 2.0 <= g.x <= max(it.x, it.x2) + 15.0
                 and min(it.y, it.y2) - 2.0 <= g.y <= max(it.y, it.y2) + 12.0]
        self.assertGreaterEqual(len(slash), 1, "后倚音短倚音缺少斜线")

    def test_trill_times_new_roman_bold_italic(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n| 1t 2 3 4 |\n")
        _, _, lay = _staff(src)
        tr = [it for it in _text_items(lay) if it.text == "tr"]
        self.assertEqual(len(tr), 1)
        self.assertEqual(tr[0].family, "Times New Roman")
        self.assertTrue(tr[0].bold)
        self.assertTrue(tr[0].italic)

    def test_breath_and_fermata_sit_above_staff_top(self):
        src = ("标题: T\n调号: 1=C\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n| 1! 2* 3 4 | 1 - - - |\n")
        _, _, lay = _staff(src)
        top = _systems(lay)[0][0]
        paths = _path_items(lay)
        self.assertGreaterEqual(len(paths), 2)
        for it, (_, _, y0, y1) in paths[:2]:
            self.assertLess(y1, top, "呼吸/延长记号应位于谱表上沿附近，不贴低音符头")
            self.assertGreater(y1, top - 2.0 * _staff_sp(_systems(lay)[0]) - 5.0)

    def test_alto_key_signature_four_sharps_spacing_and_steps(self):
        src = ("标题: T\n调号: 1=E\n拍号: 4/4\n速度: 90\n---\n"
               "[音轨] A\n谱号: 中音\n| 1 - - - | 2 - - - |\n")
        _, _, lay = _staff(src)
        systems = _systems(lay)
        top = systems[0][0]
        sp = _staff_sp(systems[0])
        first_note = _note_boxes(lay)[0]
        strokes = [l for l in lay.pages[0]
                   if getattr(l, "kind", "") == "line" and abs(l.x2 - l.x) < 0.2
                   and 8.0 <= abs(l.y2 - l.y) <= 18.0 and l.x < first_note.x - 10.0]
        strokes.sort(key=lambda l: l.x)
        # 每个升号由两笔竖线组成（相距约 0.3sp），按 x 聚类
        clusters = []
        for l in strokes:
            if not clusters or l.x - clusters[-1][-1].x > 4.0:
                clusters.append([l])
            else:
                clusters[-1].append(l)
        self.assertEqual(len(clusters), 4, f"应有 4 个升号，实际 {len(clusters)}")
        centers = [sum(l.x for l in c) / len(c) for c in clusters]
        for a, b in zip(centers, centers[1:]):
            self.assertGreaterEqual(b - a, 0.95 * sp, "中音谱号四升号调号粘连")
        # 中音谱号 4 升号位置：F4 / C4 / G4 / D4 → 相对顶线 0.5 / 2.0 / 0.0 / 1.5 sp
        want = [0.5, 2.0, 0.0, 1.5]
        for c, exp in zip(clusters, want):
            mid = sum((min(l.y, l.y2) + max(l.y, l.y2)) / 2.0 for l in c) / len(c)
            cy = mid + 0.20 * sp  # 升号中心比两笔竖线中点高 0.2sp
            self.assertAlmostEqual((cy - top) / sp, exp, delta=0.45,
                                   msg="中音谱号调号音级位置错误")


    def test_hairpin_clears_high_notes_and_ledger_lines(self):
        src = ("标题: T\n调号: 1=D\n拍号: 4/4\n速度: 88\n---\n"
               "[音轨] A\n谱号: 中音\n| @cresc 1' 7 6 5 | @f 6 - - 0 |\n")
        _, _, lay = _staff(src)
        notes = _note_boxes(lay)
        m1 = [b for b in notes if b.sym.measure == 1]
        self.assertEqual(len(m1), 4)
        highest_top = min(b.y for b in m1)
        hp = [it for it in lay.pages[0]
              if getattr(it, "kind", "") == "line"
              and abs(it.x2 - it.x) > 20.0 and abs(it.y2 - it.y) > 2.0]
        self.assertEqual(len(hp), 2, "应有两条渐强发夹线")
        hp_bottom = max(max(l.y, l.y2) for l in hp)
        self.assertLess(hp_bottom, highest_top - 1.0,
                        "渐强发夹线压住高音符头/加线")
        f = [it for it in _text_items(lay) if it.text == "f"]
        self.assertEqual(len(f), 1)
        m2 = [b for b in notes if b.sym.measure == 2]
        self.assertLess(f[0].y, min(b.y for b in m2), "力度 f 应位于音符上方")


if __name__ == "__main__":
    unittest.main()