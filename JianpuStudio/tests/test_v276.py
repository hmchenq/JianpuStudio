# -*- coding: utf-8 -*-
"""v2.7.6–v2.7.7 回归测试：单轨合并模式的“时值/写法”与其它输出模式一致。
v2.7.7 起单轨合并改为“每条音轨固定占自己的声部行”，同拍同音高按音轨分别保留。

修复点：
1. 单轨合并的一列只是时间网格的一格，横向间距必须按网格拍长（sym.dur）计权；旧实现把被伴奏
   截断的主旋律音符的 glyph_dur（记谱符形时值）当成间距时值，导致一小节的时值权重被重复放大
   （例如 4/4 小节权重 6.25 而非 4.0），时值间距与多轨分行 / 合唱总谱 / 总谱模式不一致。
2. 主声部（第一所选音轨）在最上行；当某列只有伴奏起音、主声部只是延续时，伴奏音不能顶到
   最上行冒充旋律（旧实现会让旋律行凭空多出短音符，例如 3 3 3__ 4 5）。
3. 主声部延续音被其他声部同音重新起音合并到伴奏行时，主旋律行仍须补画增时线“—”。
4. 逐音减时线：列主音无减时线、伴奏音有减时线（或反之）时，减时线成组与绘制必须按每个音
   自己的符形（tone_glyph）处理，不能只看列级 sym.underlines。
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

from app.jianpu_text import parse_jianpu_text
from app.layout import layout_score, options_from_preset, _LayoutEngine

CHORUS_EXAMPLE = os.path.join(os.path.dirname(ROOT), "示例", "示例简谱_四声部合唱_欢乐颂.txt")


def _load_chorus():
    with open(CHORUS_EXAMPLE, "r", encoding="utf-8") as fh:
        return fh.read()


def _capture_layout(src: str, mode: str = "single", mpl: int = 3):
    sc = parse_jianpu_text(src)
    o = options_from_preset("经典")
    o.measures_per_line = mpl
    rec = []
    orig = _LayoutEngine._place_system

    def _wrap(self, gi, system, *a, **k):
        for me in system:
            rec.append((gi, me))
        return orig(self, gi, system, *a, **k)

    _LayoutEngine._place_system = _wrap
    try:
        lay = layout_score(sc, o, mode)
    finally:
        _LayoutEngine._place_system = orig
    return sc, o, lay, rec


def _has_hline(lay, cx: float, y_lo: float, y_hi: float) -> bool:
    for pg in lay.pages:
        for it in pg:
            if getattr(it, "kind", "") != "line":
                continue
            if abs(it.y2 - it.y) > 0.05:
                continue
            if abs(it.x2 - it.x) < 0.5:
                continue
            x1, x2 = sorted((it.x, it.x2))
            if x1 - 0.5 <= cx <= x2 + 0.5 and y_lo <= it.y <= y_hi:
                return True
    return False


class V276SingleMergeTests(unittest.TestCase):
    def test_single_measure_duration_weights_equal_beats(self):
        """单轨合并每小节的时值权重之和必须等于拍长（4/4 = 4.0），且每格权重 = 网格拍长。"""
        src = _load_chorus()
        sc, o, lay, rec = _capture_layout(src, "single", mpl=3)
        self.assertGreaterEqual(len(rec), 16)
        for gi, me in rec:
            mlen = float(me["measure"].duration) if hasattr(me["measure"], "duration") else 4.0
            total = sum(float(e.get("dur_r", 0.0)) for e in me["entries"])
            self.assertAlmostEqual(total, mlen, places=4,
                                   msg=f"第 {me['measure'].number} 小节时值权重和 {total} != {mlen}")
        # 第 1 小节有 9 列（含两个十六分伴奏起音），旧实现按 glyph_dur 会把权重放大到 6.25
        me1 = [me for gi, me in rec if me["measure"].number == 1][0]
        self.assertEqual(len(me1["entries"]), 9)
        self.assertAlmostEqual(sum(e["dur_r"] for e in me1["entries"]), 4.0, places=4)
        # 第一列网格拍长 0.5（主旋律 3 为四分音符、被 0.5 拍后的伴奏起音截断），间距权重必须是 0.5 而非 1.0
        self.assertAlmostEqual(me1["entries"][0]["dur_r"], 0.5, places=4)
        self.assertEqual(float(me1["entries"][0]["sym"].glyph_dur), 1.0)

    def test_single_melody_row_only_contains_primary_onsets(self):
        """单轨合并最上行只能出现主声部（第一所选音轨）的新起音，不能混入伴奏延续/重新起音。"""
        sc, o, lay, rec = _capture_layout(_load_chorus(), "single", mpl=3)
        prim_track = sc.tracks[0]
        self.assertEqual(prim_track.name, "女高音")
        me1 = [me for gi, me in rec if me["measure"].number == 1][0]
        row0 = []
        for e in me1["entries"]:
            sym = e["sym"]
            for t in e["tones"]:
                if t.get("hidden"):
                    continue
                if float(t.get("vlevel", 0.0)) < 0.5:
                    # 最上行可见音必须来自主声部在本列新起音
                    ok = False
                    for g, n in t.get("src") or []:
                        nt = sc.tracks[g].notes[n]
                        if int(g) == 0 and nt.start == sym.start:
                            ok = True
                    self.assertTrue(ok, f"列 {float(sym.start)} 的最上行出现了非主声部新起音: {t.get('digit')}")
                    row0.append(t["digit"])
        # 第 1 小节女高音 3 3 4 5（旧实现会混入伴奏的十六分 3__ 变成 3 3 3 4 5）
        self.assertEqual(row0, ["3", "3", "4", "5"])
        # 伴奏密集起音、主声部延续的列（0.5 / 1.5 / 1.75 / 2.5 / 3.5）最上行不得出现可见音
        for st in (0.5, 1.5, 1.75, 2.5, 3.5):
            ent = [e for e in me1["entries"] if float(e["sym"].start) == st]
            self.assertTrue(ent, f"缺少列 {st}")
            vis_row0 = [t for t in ent[0]["tones"]
                        if not t.get("hidden") and float(t.get("vlevel", 0.0)) < 0.5]
            self.assertEqual(vis_row0, [], f"列 {st} 最上行不应有伴奏音")

    def test_single_melody_sustain_dash_kept_when_rearticulated_by_other_voice(self):
        """第 4 小节女高音 2 -（二分音符）在整拍处被女低音同音重新起音：上行仍须画增时线“—”。"""
        sc, o, lay, rec = _capture_layout(_load_chorus(), "single", mpl=3)
        me4 = [me for gi, me in rec if me["measure"].number == 4][0]
        ent14 = [e for e in me4["entries"] if float(e["sym"].start) == 14.0][0]
        top_y = [t for t in ent14["tones"]
                 if not t.get("hidden") and float(t.get("vlevel", 0.0)) < 0.5][0]["y"]
        # 字号 S：取上行数字文本的 size
        S = None
        for pg in lay.pages:
            for it in pg:
                if getattr(it, "kind", "") == "text" and it.text == "2" and abs(it.y - top_y) < 0.5:
                    S = float(it.size)
                    break
            if S:
                break
        self.assertTrue(S and S > 0)
        ent15 = [e for e in me4["entries"] if float(e["sym"].start) == 15.0][0]
        # 这一列可见音被放到伴奏行（不再顶到最上行）
        vis = [t for t in ent15["tones"] if not t.get("hidden")]
        self.assertTrue(all(float(t.get("vlevel", 0.0)) >= 0.5 for t in vis))
        # 但上行的增时线必须存在（与数字基线相差约 0.345*S 的细横线，中心在该列 cx）
        cx = float(ent15["cx"])
        self.assertTrue(_has_hline(lay, cx, top_y - 0.55 * S, top_y - 0.15 * S),
                        "主旋律行缺少增时线“—”")

    def test_single_per_tone_underline_drawn_even_if_column_has_none(self):
        """第 1 小节第 2 拍列：上行为四分音符（无减时线），男低音八分音符 3, 的减时线必须画出。"""
        sc, o, lay, rec = _capture_layout(_load_chorus(), "single", mpl=3)
        me1 = [me for gi, me in rec if me["measure"].number == 1][0]
        ent = [e for e in me1["entries"] if float(e["sym"].start) == 1.0][0]
        # 列级符形来自主声部四分音符：无减时线
        self.assertEqual(ent["sym"].underlines, 0)
        # 男低音（track 3）在该列新起音 3,：八分音符（tone_glyph ul=1）
        cand = []
        for t in ent["tones"]:
            if t.get("hidden"):
                continue
            if t.get("ul") == 1:
                for g, n in t.get("src") or []:
                    nt = sc.tracks[g].notes[n]
                    if int(g) == 3 and nt.start == 1.0:
                        cand.append(t)
        self.assertTrue(cand, "未找到男低音八分音符 3,")
        t = cand[0]
        self.assertTrue(float(t.get("vlevel", 0.0)) >= 0.5)
        # 布局后该音下方应存在一条覆盖该音中心的减时线
        S = float(o.font_size)
        self.assertIn("digit_cx", t)
        self.assertTrue(_has_hline(lay, t["digit_cx"], t["y"] + 0.15 * S, t["y"] + 1.1 * S),
                        "男低音八分音符 3, 的减时线缺失")

    def test_single_every_track_row_matches_multi_track(self):
        """单轨合并按“每条音轨固定占自己的声部行”排版：每一轨、每一小节的数字/音区点/减时线/附点
        都必须与该音轨在多轨分行模式下的音符事件逐项一致（四声部《欢乐颂》4 轨 × 16 小节全覆盖）。"""
        from app.jianpu_line import build_lines
        src = _load_chorus()
        sc, o, lay, rec = _capture_layout(src, "single", mpl=3)
        lines_multi = build_lines(sc, "multi")
        me_by_num = {me["measure"].number: me for _gi, me in rec}
        self.assertEqual(len(sc.tracks), 4)
        for g in range(4):
            base = float(g)  # 四声部每轨单音：第 g 轨固定在 g 行
            for mi in range(16):
                me = me_by_num[mi + 1]
                got = []
                for e in me["entries"]:
                    sym = e["sym"]
                    for t in e["tones"]:
                        if t.get("hidden"):
                            continue
                        if abs(float(t.get("vlevel", -1.0)) - base) < 0.01:
                            p = t["pitch"]
                            got.append((float(sym.start - me["measure"].start), t["digit"], p.octave,
                                        t.get("ul"), bool(t.get("dot"))))
                msym = lines_multi[g].measures[mi]
                want = []
                for sy in msym.symbols:
                    if sy.kind != "note":
                        continue
                    for p in sy.pitches:
                        want.append((float(sy.start - msym.start), str(p.digit), p.octave,
                                     int(sy.underlines), bool(sy.aug_dot)))
                self.assertEqual(sorted(got), sorted(want),
                                 msg=f"第 {g + 1} 轨（{sc.tracks[g].name}）第 {mi + 1} 小节符形与多轨分行不一致")

    def test_single_each_track_lane_covers_full_measure_duration(self):
        """单轨合并每一轨在自己的声部行上覆盖的时值必须正好等于拍长（4/4 → 4 拍），
        不能因为声部混排出现 4.5 拍或缺少拍子。"""
        sc, o, lay, rec = _capture_layout(_load_chorus(), "single", mpl=3)
        me_by_num = {me["measure"].number: me for _gi, me in rec}
        for g in range(4):
            base = float(g)
            for mnum, me in me_by_num.items():
                ms = me["measure"].start
                mend = ms + me["measure"].duration
                ivs = []
                for e in me["entries"]:
                    sym = e["sym"]
                    for t in e["tones"]:
                        if t.get("hidden"):
                            continue
                        if abs(float(t.get("vlevel", -1.0)) - base) >= 0.01:
                            continue
                        for gg, nn in t.get("src") or []:
                            if int(gg) != g:
                                continue
                            nt = sc.tracks[int(gg)].notes[int(nn)]
                            if getattr(nt, "grace", False) or nt.dur <= 0:
                                continue
                            s0 = max(nt.start, ms, sym.start)
                            e0 = min(nt.end, mend)
                            if e0 > s0:
                                ivs.append((s0, e0))
                # 合并区间后检查从本小节起点到终点连续覆盖（《欢乐颂》各轨均无休止符）
                ivs.sort()
                cur = ms
                for s0, e0 in ivs:
                    if s0 > cur:
                        break
                    if e0 > cur:
                        cur = e0
                self.assertEqual(cur, mend,
                                 msg=f"第 {g + 1} 轨第 {mnum} 小节在自己的声部行只覆盖到第 {float(cur - ms)} 拍（应为 {float(mend - ms)} 拍）")


if __name__ == "__main__":
    unittest.main()