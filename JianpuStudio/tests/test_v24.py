# -*- coding: utf-8 -*-
"""v2.4.0 回归测试：浮标升降号、专业装饰音与倚音、副标题/文字曲速、系统括号与辅助记号面板。"""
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
from app.layout import RenderOptions, layout_score, options_from_preset
from app.renderer import JianpuRenderer


def _layout(txt, mode="single", brackets="square"):
    sc = parse_jianpu_text(txt)
    o = options_from_preset("经典")
    o.choir_bracket = brackets
    return sc, o, layout_score(sc, o, mode)


class V24TextTests(unittest.TestCase):
    def test_ornament_and_grace_roundtrip(self):
        txt = """标题: 装饰音
副标题: 测试副标题
调号: 1=C
拍号: 4/4
速度: 柔情的
---
| #4 3 2 1 | ^5 6 ^l7 1 | 3 5^2 6 5^l2 | 1↑ 2↓ 3w 4W |
| 1x 2t 3T 4u | 1U 2! 3* 4> | 1~ 2 3 4 | 5_ 6_ 7_ 1 2 3 |
"""
        sc = parse_jianpu_text(txt)
        self.assertEqual(sc.subtitle, "测试副标题")
        self.assertEqual(sc.tempo_text, "柔情的")
        self.assertAlmostEqual(sc.bpm, 72.0)
        self.assertTrue(sc.tracks[0].notes)
        flat = score_to_text(sc)
        self.assertIn("副标题: 测试副标题", flat)
        self.assertIn("速度: 柔情的", flat)
        for code in ("↑", "↓", "w", "W", "x", "t", "T", "u", "U", "^5", "^l7", "5^2", "5^l2"):
            self.assertIn(code, flat)
        sc2 = parse_jianpu_text(flat)
        self.assertEqual(sc2.tempo_text, "柔情的")
        self.assertAlmostEqual(sc2.bpm, 72.0)
        n1 = sum(len(t.notes) for t in sc.tracks)
        n2 = sum(len(t.notes) for t in sc2.tracks)
        self.assertEqual(n1, n2)
        orn = set()
        for n in sc2.tracks[0].notes:
            orn |= set(n.ornaments)
        self.assertTrue({"slide_up", "slide_down", "mordent", "mordent_lower",
                         "mordent_double", "trill", "trill_long", "turn", "turn_inv"} <= orn, orn)

    def test_numeric_tempo_keeps_note_symbol(self):
        txt = "标题: 速度测试\n调号: 1=C\n拍号: 4/4\n速度: 96\n---\n| 1 2 3 4 |\n"
        sc = parse_jianpu_text(txt)
        self.assertEqual(sc.tempo_text, "")
        self.assertAlmostEqual(sc.bpm, 96.0)
        flat = score_to_text(sc)
        self.assertIn("速度: 96", flat)
        self.assertNotIn("柔情的", flat)


class V24LayoutTests(unittest.TestCase):
    def test_accidental_float_zero_width_and_glyph(self):
        txt_plain = "标题: 浮标\n调号: 1=C\n拍号: 4/4\n速度: 80\n---\n| 4 3 2 1 | 5 6 7 1' |\n"
        txt_acc = txt_plain.replace("| 4 3 2 1 |", "| #4 3 2 1 |")
        sc1, o1, l1 = _layout(txt_plain)
        sc2, o2, l2 = _layout(txt_acc)
        # 音符水平位置完全一致：升降号不占间距/音符空间
        xs1 = [round(b.x, 4) for b in l1.symbols if b.sym is not None and b.sym.kind == "note"]
        xs2 = [round(b.x, 4) for b in l2.symbols if b.sym is not None and b.sym.kind == "note"]
        self.assertEqual(len(xs1), len(xs2))
        self.assertEqual(xs1, xs2[:len(xs1)])
        # 乐谱中使用专业 ♯ 字形（而不是普通 # 字符）
        texts = [getattr(it, "text", "") for p in l2.pages for it in p]
        self.assertTrue(any("♯" in t for t in texts), texts[:30])
        # 浮标字号明显小于主音符字号
        acc_sizes = [it.size for p in l2.pages for it in p
                     if getattr(it, "kind", "") == "text" and "♯" in getattr(it, "text", "")]
        self.assertTrue(acc_sizes)
        self.assertLess(max(acc_sizes), 16.0 * 4)

    def test_text_tempo_header_hides_note_symbol(self):
        txt = "标题: 柔板\n调号: 1=C\n拍号: 4/4\n速度: 如歌的慢板\n---\n| 1 2 3 4 |\n"
        sc, o, lay = _layout(txt)
        self.assertEqual(sc.tempo_text, "如歌的慢板")
        self.assertAlmostEqual(sc.bpm, 60.0)
        texts = [getattr(it, "text", "") for p in lay.pages for it in p]
        self.assertIn("如歌的慢板", texts)
        self.assertFalse(any(t.strip() in ("=", "♩=", "♩ =") for t in texts), texts[:30])

    def test_ornament_paths_and_grace_items(self):
        txt = "标题: 装饰音排版\n调号: 1=C\n拍号: 4/4\n速度: 80\n---\n| 1↑ 2↓ 3w 4W | 1x 2t 3T 4u! | 1U ^5 1 ^l6 2 | 3 5^2 6 5^l2 |\n"
        sc, o, lay = _layout(txt)
        paths = [it for p in lay.pages for it in p if getattr(it, "kind", "") == "path" and it.path]
        self.assertTrue(paths, "装饰音应使用矢量路径绘制")
        # 短/长颤音使用 tr 文本加波浪线
        texts = [getattr(it, "text", "") for p in lay.pages for it in p]
        self.assertGreaterEqual(texts.count("tr"), 2)
        # 换气记号：使用填充路径
        fills = [it for p in lay.pages for it in p if getattr(it, "kind", "") == "path" and getattr(it, "fill", False)]
        self.assertTrue(fills)

    def test_choir_bracket_path_style(self):
        txt = """标题: 括号测试
调号: 1=C
拍号: 4/4
速度: 80

[音轨] 女高音
| 1 2 3 4 |
[音轨] 女低音
| 3 2 1 4 |
"""
        _, _, sq = _layout(txt, mode="choir", brackets="square")
        _, _, br = _layout(txt, mode="choir", brackets="brace")
        psq = [it for p in sq.pages for it in p if getattr(it, "kind", "") == "path" and getattr(it, "fill", False)]
        pbr = [it for p in br.pages for it in p if getattr(it, "kind", "") == "path" and getattr(it, "fill", False)]
        self.assertTrue(psq and pbr)
        sig_sq = [tuple(round(v, 2) if isinstance(v, float) else v for v in cmd) for it in psq for cmd in it.path]
        sig_br = [tuple(round(v, 2) if isinstance(v, float) else v for v in cmd) for it in pbr for cmd in it.path]
        self.assertNotEqual(sig_sq, sig_br)

    def test_render_png_smoke(self):
        import tempfile
        from app.renderer import export_png
        txt = "标题: 渲染冒烟\n副标题: 副标题\n调号: 1=C\n拍号: 4/4\n速度: 柔情的\n---\n| #4 3 2 1 | 1↑ 2↓ 3w 4W | 1^5 1 2 3 | 1 2 3 4! |\n"
        _, o, lay = _layout(txt)
        with tempfile.TemporaryDirectory() as d:
            files = export_png(lay, o, os.path.join(d, "out.png"), 1.2)
            self.assertTrue(files and os.path.getsize(files[0]) > 2000)


class V24WindowTests(unittest.TestCase):
    def test_meta_widgets_and_palette(self):
        from app.main_window import MainWindow, TEMPO_TEXT_PRESETS, _parse_tempo_input
        self.assertEqual(_parse_tempo_input("柔情的", 100.0), (float(TEMPO_TEXT_PRESETS["柔情的"]), "柔情的"))
        self.assertEqual(_parse_tempo_input("♩=88", 100.0), (88.0, ""))
        self.assertEqual(_parse_tempo_input("90 BPM", 100.0), (90.0, ""))
        self.assertEqual(_parse_tempo_input("♩=", 100.0), (100.0, ""))
        win = MainWindow()
        try:
            self.assertTrue(hasattr(win, "subtitle_edit"))
            self.assertTrue(hasattr(win, "tempo_combo"))
            self.assertFalse(hasattr(win, "choir_bracket_combo"), "v2.7 起已移除“默认括号”控件，默认不括")
            self.assertTrue(hasattr(win, "right_rail"))
            self.assertTrue(hasattr(win, "title_menu_bar"))
            self.assertTrue(hasattr(win, "palette_scroll"))
            self.assertEqual(len(win.palette_buttons), 43)  # 四组：13 基础 + 12 力度/表情 + 9 装饰音 + 9 结构全部平铺
            win.text_edit.setPlainText("标题: 面板测试\n调号: 1=C\n拍号: 4/4\n速度: 82\n---\n| 3 5 6_ 3 | 2 1 7 6 |\n")
            win._apply_text_silent(True)
            t = win.text_edit.toPlainText()
            i = t.find("5")
            c = win.text_edit.textCursor()
            c.setPosition(i)
            win.text_edit.setTextCursor(c)
            win._palette_apply("acc:#")
            self.assertIn("#5", win.text_edit.toPlainText())
            win._palette_apply("orn_slide_up")
            self.assertIn("#5↑", win.text_edit.toPlainText())
            # 文本光标在音符内点击前倚音：自动在主音前加 ^ 并选中倚音占位
            win._palette_apply("grace_pre")
            nt = win.text_edit.toPlainText()
            self.assertIn("^#5 #5↑", nt)
            self.assertTrue(win._apply_text_silent(True))
            self.assertIn("5", win.text_edit.toPlainText())
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
