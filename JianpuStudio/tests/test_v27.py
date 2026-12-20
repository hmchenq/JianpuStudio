# -*- coding: utf-8 -*-
"""v2.7.0 回归测试：组别胶囊标签、去掉默认括号（默认不括）、右侧栏自适应宽度与折叠、
单行标题栏（程序名 + 菜单 + 功能按钮 + 窗口控制）。"""
import os
import sys
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton

_app = QApplication.instance() or QApplication([])

from app import APP_NAME
from app.demo import DEMO_FOUR_TRACK
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import RenderOptions, layout_score, options_from_preset
from app.model import Track, make_blank_score


def _pump(n=8):
    for _ in range(n):
        QApplication.processEvents()


def _tall_bracket_paths(lay):
    """统计左侧系统括号填充路径（填充 path 且高度 > 60 px；数字/常规记号不是填充 path）。"""
    out = []
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") != "path" or not getattr(it, "path", None) or not getattr(it, "fill", False):
                continue
            ys = []
            for cmd in it.path:
                vals = [v for v in cmd[1:] if isinstance(v, (int, float))]
                ys.extend(vals[1::2])
            if ys and (max(ys) - min(ys)) > 60:
                out.append(it)
    return out


class _IsolatedSettings:
    """让 MainWindow 的 QSettings 写入临时目录，避免测试污染真实配置。"""

    def __enter__(self):
        self._old_format = QSettings.defaultFormat()
        self._tmp = tempfile.mkdtemp(prefix="jp27ui_")
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._tmp)
        return self

    def __exit__(self, *exc):
        QSettings.setDefaultFormat(self._old_format)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, "")
        shutil.rmtree(self._tmp, ignore_errors=True)
        return False


class V27DefaultBracketTests(unittest.TestCase):
    def test_blank_score_and_unset_tracks_default_no_bracket(self):
        sc = make_blank_score()
        self.assertEqual(sc.tracks[0].bracket_style, "none")
        self.assertFalse(sc.tracks[0].bracket)
        o = options_from_preset("经典")
        self.assertEqual(o.choir_bracket, "none")
        lay = layout_score(sc, o, "choir")
        self.assertEqual(_tall_bracket_paths(lay), [])

        txt = ("标题: 默认不括\n调号: 1=C\n拍号: 4/4\n---\n"
               "[音轨] 旋律\n| 1 2 3 4 |\n[音轨] 低音\n| 1, - 5, - |\n")
        sc2 = parse_jianpu_text(txt)
        self.assertEqual([t.bracket_style for t in sc2.tracks], ["", ""])
        self.assertEqual([t.bracket for t in sc2.tracks], [False, False])
        lay2 = layout_score(sc2, o, "choir")
        self.assertEqual(_tall_bracket_paths(lay2), [], "未设置括号样式的音轨不应再被默认套上括号")

    def test_legacy_default_bracket_setting_is_migrated_to_none(self):
        old = RenderOptions.from_dict({"choir_bracket": "square", "preset": "经典"})
        self.assertEqual(old.choir_bracket, "none", "旧配置里的默认括号值应被忽略（默认不括）")
        sc = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| 1 2 3 4 |\n[音轨] 低音\n| 1, - 5, - |\n")
        lay = layout_score(sc, old, "choir")
        self.assertEqual(_tall_bracket_paths(lay), [])

    def test_explicit_group_brackets_still_render_and_roundtrip(self):
        sc = parse_jianpu_text(DEMO_FOUR_TRACK)
        self.assertEqual([t.bracket_style for t in sc.tracks], ["square", "square", "brace", "brace"])
        o = options_from_preset("经典")
        lay = layout_score(sc, o, "choir")
        self.assertTrue(_tall_bracket_paths(lay), "显式选择了方括号/花括号的分组仍应绘制系统括号")
        flat = score_to_text(sc, "choir")
        self.assertIn("分组:", flat)
        sc2 = parse_jianpu_text(flat)
        self.assertEqual([(t.group, t.bracket_style) for t in sc2.tracks],
                         [(t.group, t.bracket_style) for t in sc.tracks])
        # 新组默认不括：纯数字组未指定括号时不画括号
        sc3 = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| 1 2 3 4 |\n[音轨] 低音\n| 1, - 5, - |\n")
        flat3 = score_to_text(sc3, "choir")
        self.assertIn("括号: 无", flat3)
        self.assertEqual([t.bracket for t in parse_jianpu_text(flat3).tracks], [False, False])
        self.assertEqual(_tall_bracket_paths(layout_score(parse_jianpu_text(flat3), o, "choir")), [])


class V27WindowTests(unittest.TestCase):
    def _win(self, width=1440, height=920):
        from app.main_window import MainWindow
        win = MainWindow()
        win.resize(width, height)
        win.show()
        _pump(15)
        return win

    def test_default_bracket_control_removed_and_track_row_capsules(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                self.assertFalse(hasattr(win, "choir_bracket_combo"))
                self.assertFalse(hasattr(win, "lbl_choir_bracket"))
                self.assertNotIn("默认括号", [lb.text() for lb in win.findChildren(QLabel)])
                # 每条音轨一个组别胶囊 + 一个括号下拉（不再是可编辑组别下拉）
                self.assertEqual(len(win._track_group_buttons), len(win.score.tracks))
                combos = [cb for cb in win.track_list.findChildren(QComboBox)
                          if [cb.itemData(i) for i in range(cb.count())] == ["square", "brace", "none"]]
                self.assertEqual(len(combos), len(win.score.tracks))
                for cb in combos:
                    self.assertFalse(cb.isEditable())
                    self.assertEqual([cb.itemData(i) for i in range(cb.count())], ["square", "brace", "none"])
                    self.assertIn(cb.currentData(), ("square", "brace", "none"))
                # 示例四轨：高声部=方括号、低声部=花括号
                self.assertEqual([(i, b.group_value) for i, b in win._track_group_buttons],
                                 [(0, "高声部"), (1, "高声部"), (2, "低声部"), (3, "低声部")])
                self.assertIn("高声部", win._track_group_buttons[0][1].text())
                self.assertEqual([cb.currentData() for cb in combos], ["square", "square", "brace", "brace"])
                # 新建空白简谱：纯数字组别显示为“组 1”，括号默认不括
                win.new_blank_score()
                _pump(10)
                btn = win._track_group_buttons[0][1]
                self.assertEqual(btn.group_value, "1")
                self.assertTrue(btn.text().startswith("组 1"))
                self.assertEqual(btn.objectName(), "groupPill")
                row0 = win.track_list.itemWidget(win.track_list.item(0))
                bcombo = next(cb for cb in row0.findChildren(QComboBox)
                              if [cb.itemData(i) for i in range(cb.count())] == ["square", "brace", "none"])
                self.assertEqual(bcombo.currentData(), "none")
                self.assertEqual(win.score.tracks[0].bracket_style, "none")
            finally:
                win.close()
                _pump(3)

    def test_group_capsule_popup_edit_and_join_sync(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                btn = win._track_group_buttons[0][1]
                win._show_group_picker(0, btn)
                _pump(5)
                pop = win._group_popup
                self.assertIsNotNone(pop)
                self.assertEqual(pop.edit.text(), "高声部")
                # 弹出面板里输入新组名并回车：新组默认不括
                pop.edit.setText("新声部")
                pop.edit.returnPressed.emit()
                _pump(12)
                self.assertEqual(win.score.tracks[0].group, "新声部")
                self.assertEqual(win.score.tracks[0].bracket_style, "none")
                self.assertIn("新声部", win._track_group_buttons[0][1].text())
                # 并入已有“高声部”：继承该组方括号；高声部其他轨（原第 2 轨）仍为方括号
                win._set_track_group(0, "高声部")
                _pump(12)
                self.assertEqual(win.score.tracks[0].group, "高声部")
                self.assertEqual([t.bracket_style for t in win.score.tracks], ["square", "square", "brace", "brace"])
                # 单独拆出新组：新组默认不括，原组不受影响
                win._set_track_group(2, "过渡声部")
                _pump(12)
                self.assertEqual(win.score.tracks[2].group, "过渡声部")
                self.assertEqual(win.score.tracks[2].bracket_style, "none")
                self.assertEqual(win.score.tracks[3].bracket_style, "brace")
                self.assertFalse(win.score.tracks[2].bracket)
            finally:
                win.close()
                _pump(3)

    def test_right_sidebar_default_width_fits_and_collapses(self):
        with _IsolatedSettings():
            win = self._win(1440, 920)
            try:
                sc = win.right_scroll
                inner = win.right_inner
                sizes = win.splitter.sizes()
                self.assertEqual(sizes[2], win._right_panel_width, "右侧栏默认宽度应直接采用按内容计算出的宽度")
                self.assertGreaterEqual(win._right_panel_width, 26 + 320)
                self.assertEqual(sc.horizontalScrollBar().maximum(), 0, "默认宽度下右侧栏不应需要横向滚动/拉伸")
                self.assertGreaterEqual(inner.width(), inner.sizeHint().width())
                # 关键下拉/数值控件完整落在可视区域内
                for c in [win.spacing_model_combo, win.font_combo, win.size_spin, win.fix_measure_spin,
                          win.mpl_spin, win.rest_combo, win.margin_spin, win.btn_clear_stretch]:
                    p = c.mapTo(inner, QPoint(0, 0))
                    self.assertLessEqual(p.x() + c.width(), inner.width() + 1, f"{type(c).__name__} 不应被裁切")
                self.assertEqual(win.spacing_model_combo.width(), 150)
                self.assertTrue(hasattr(win, "act_toggle_right"))
                center_before = sizes[1]
                # 折叠：外观栏隐藏，只留 26px 竖条，中间预览变宽
                win.right_rail.toggled.emit()
                _pump(10)
                self.assertTrue(win._right_collapsed)
                self.assertFalse(win.right_scroll.isVisible())
                self.assertEqual(win.right_panel_wrap.width(), 26)
                self.assertEqual(win.splitter.sizes()[2], 26)
                self.assertGreater(win.splitter.sizes()[1], center_before)
                self.assertTrue(bool(win.settings.value("view/right_collapsed", False, type=bool)))
                # 展开：恢复折叠前宽度
                win._toggle_right_panel()
                _pump(10)
                self.assertFalse(win._right_collapsed)
                self.assertTrue(win.right_scroll.isVisible())
                self.assertGreaterEqual(win.splitter.sizes()[2], win._right_panel_width - 2)
                self.assertEqual(sc.horizontalScrollBar().maximum(), 0)
                self.assertFalse(bool(win.settings.value("view/right_collapsed", False, type=bool)))
            finally:
                win.close()
                _pump(3)

    def test_titlebar_merged_single_row_with_menu_tools_and_window_controls(self):
        with _IsolatedSettings():
            win = self._win(1440, 920)
            try:
                from app.main_window import _TitleBar
                self.assertTrue(bool(win.windowFlags() & Qt.FramelessWindowHint), "应使用自定义无边框标题栏")
                self.assertIsInstance(win.title_bar, _TitleBar)
                self.assertEqual(win.windowTitle(), APP_NAME)
                self.assertEqual(win.title_bar.height(), 42)
                # v2.7.1：标题栏只留纯文字程序名 + 菜单 + 贯穿竖线 + 窗口控制；功能按钮回到下方独立工具栏
                self.assertEqual(win.brand_label.text(), "简谱工坊")
                self.assertNotIn("♪", win.brand_label.text())
                self.assertEqual(win.title_menu_bar.parentWidget(), win.title_bar)
                self.assertEqual(win.btn_win_min.parentWidget(), win.title_bar)
                self.assertEqual(win.btn_win_close.parentWidget(), win.title_bar)
                self.assertNotEqual(win.main_toolbar.parentWidget(), win.title_bar)
                self.assertEqual(win.title_sep.parentWidget(), win.title_bar)
                self.assertEqual(win.title_sep.height(), 20, "标题栏竖线恢复为普通短分隔线（真正贯穿整行的是简谱系统线）")
                self.assertFalse(win.tabs.tabBar().drawBase(), "标签栏不应绘制白色基线")
                self.assertEqual([a.text() for a in win.title_menu_bar.actions()],
                                 ["文件", "编辑", "播放", "视图", "帮助"])
                tip_texts = [a.text() for a in win.main_toolbar.actions() if not a.isSeparator()]
                for t in ("新建简谱", "打开 MIDI", "打开简谱文本", "识别图片", "设置…", "使用说明"):
                    self.assertIn(t, tip_texts)
                self.assertEqual(win.btn_title_export.text(), "导出 ▾")
                self.assertGreaterEqual(win.main_toolbar.mapTo(win, QPoint(0, 0)).y(), win.title_bar.height(),
                                        "功能工具栏应位于标题栏下方（原位置）")
                self.assertEqual([win.btn_win_min.objectName(), win.btn_win_max.objectName(), win.btn_win_close.objectName()],
                                 ["winMinBtn", "winMaxBtn", "winCloseBtn"])
                self.assertEqual([win.btn_win_min.text(), win.btn_win_max.text(), win.btn_win_close.text()],
                                 ["—", "□", "✕"])
                # 标题栏不再显示乐曲文件信息：切换示例/新建后窗口标题仍只有程序名
                win._load_demo(1)
                _pump(8)
                self.assertEqual(win.windowTitle(), APP_NAME)
                win.new_blank_score()
                _pump(8)
                self.assertEqual(win.windowTitle(), APP_NAME)
                # 1100px 最小宽度下，标题栏各项仍不重叠且窗口按钮完整可见
                win.resize(1100, 720)
                _pump(10)
                self.assertLess(win.title_menu_bar.geometry().right(), win.btn_win_min.geometry().left())
                self.assertLessEqual(win.btn_win_close.geometry().right(), win.title_bar.width())
                # 菜单里提供右侧外观栏折叠切换入口
                view_menu = next(a.menu() for a in win.title_menu_bar.actions() if a.text() == "视图")
                self.assertIn("折叠 / 展开右侧外观栏", [a.text() for a in view_menu.actions()])
            finally:
                win.close()
                _pump(3)


if __name__ == "__main__":
    unittest.main(verbosity=2)