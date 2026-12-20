# -*- coding: utf-8 -*-
"""v2.7.5 回归测试：总谱模式（固定显示全部声部）、歌词通道右键插入与 MIDI 歌词导出、
前奏括号避让小节线/反复线、反复与第一/第二房子等辅助记号在播放与导出中真正生效。"""
import os
import sys
import shutil
import tempfile
import time
import unittest
from fractions import Fraction

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import mido
from PySide6.QtCore import QPointF, QSettings
from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])

from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.midi_io import export_midi
from app.performance import build_performance, unfold_measures
from app.player import PlaybackEngine

TPB = 480


def _pump(n=8):
    for _ in range(n):
        QApplication.processEvents()


class _IsolatedSettings:
    def __enter__(self):
        self._old_format = QSettings.defaultFormat()
        self._tmp = tempfile.mkdtemp(prefix="jp275ui_")
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._tmp)
        return self

    def __exit__(self, *exc):
        QSettings.setDefaultFormat(self._old_format)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, "")
        shutil.rmtree(self._tmp, ignore_errors=True)
        return False


def _decode_gbk_meta(text: str) -> str:
    """mido 默认以 latin-1 读出 GBK 字节，这里还原为中文。"""
    try:
        return text.encode("latin-1").decode("gbk")
    except Exception:
        return text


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


# =========================================================================== 反复 / 房子展开
class V275UnfoldTests(unittest.TestCase):
    def _sc(self, body: str):
        return parse_jianpu_text("调号: 1=C\n拍号: 4/4\n速度: 120\n\n[音轨] 旋律\n" + body + "\n")

    def test_repeat_x_times(self):
        sc = self._sc("| ||: 1 2 3 4 | 5 6 7 1' :||x3 |")
        self.assertEqual(unfold_measures(sc, 2), [1, 2, 1, 2, 1, 2])

    def test_first_and_second_ending_standard(self):
        # 标准：第一房子在 :|| 之前，第二房子在 :|| 之后
        sc = self._sc("| ||: 1 2 3 4 | @1. 5 6 7 1' :|| @2. 1' 7 6 5 |")
        self.assertEqual(unfold_measures(sc, 3), [1, 2, 1, 3])

    def test_endings_after_repeat_end_compat(self):
        # 兼容写法：:|| 之后紧跟 @1. / @2. 两小节房子
        sc = self._sc("| ||: 1 2 3 4 | 5 6 7 1' :|| | @1. 1' 2' 3' 4' | @2. 5' 6' 7' 1'' |")
        self.assertEqual(unfold_measures(sc, 4), [1, 2, 3, 1, 2, 4])

    def test_third_ending_parsed_and_unfolded(self):
        sc = self._sc("| ||: 1 2 3 4 | @1. 5 6 7 1' :||x3 | @2. 1' 7 6 5 | @3. 4 3 2 1 |")
        # 三遍反复：第一房子在重复体内，第二、第三房子写在 :|| 之后，按遍次 1/2/3 选择
        self.assertEqual(unfold_measures(sc, 4), [1, 2, 1, 3, 1, 4])

    def test_no_repeat_keeps_all_measures(self):
        sc = self._sc("| 1 2 3 4 | 5 6 7 1' |")
        self.assertEqual(unfold_measures(sc, 2), [1, 2])


# =========================================================================== 演奏计划：辅助记号
MARK_TXT = """标题: 辅助记号演奏测试
调号: 1=C
拍号: 4/4
速度: 120

[音轨] 旋律
| @mf 1 2 3 4 |
| @cresc 5 6 7 1' |
| @f 5> 4 3 2 |
| @fp 3_! 4_ 5 - 0 |
| @p 6* 6 6 6 |
| @sfz 1 2 3 4 |
| 1t 2w 3u 4↑ |
| 1 2 3 4 |
"""


class V275PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.sc = parse_jianpu_text(MARK_TXT)
        self.tr = self.sc.tracks[0]
        self.plan = build_performance(self.sc, [self.tr])

    def _measure_notes(self, mnum):
        t0 = (mnum - 1) * 4 * TPB
        # 找到该源小节第一次出现对应的演奏小节起点
        pm = next(m for m in self.plan.measures if m["mnum"] == mnum)
        base = pm["perf_start_tick"]
        nxt = pm["perf_start_tick"] + pm["len_ticks"]
        return [d for d in self.plan.notes_by_track[0] if base <= d["start"] < nxt], base

    def test_dynamics_and_crescendo(self):
        m1, _ = self._measure_notes(1)
        self.assertEqual([d["vel"] for d in m1], [80, 80, 80, 80])          # @mf
        m2, _ = self._measure_notes(2)
        vels = [d["vel"] for d in m2]
        self.assertEqual(vels[0], 80)
        self.assertTrue(all(vels[i] < vels[i + 1] for i in range(len(vels) - 1)), vels)  # @cresc
        m3, _ = self._measure_notes(3)
        self.assertEqual([d["vel"] for d in m3], [118, 100, 100, 100])      # @f + 重音 > (+18)

    def test_fp_breath_and_fermata(self):
        m4, _ = self._measure_notes(4)
        self.assertEqual(m4[0]["vel"], 112)                                 # @fp 首音突强
        self.assertTrue(all(d["vel"] <= 52 for d in m4[1:]))                # 其后突弱
        self.assertEqual(m4[0]["end"] - m4[0]["start"], 192)                # 3_! 换气缩短：240→192
        # 延长记号 *：所在小节演奏时长增加 0.5 拍（1 拍音延长的 1/2）
        pm5 = next(m for m in self.plan.measures if m["mnum"] == 5)
        self.assertEqual(pm5["len_ticks"], 4 * TPB + 240)
        m5, _ = self._measure_notes(5)
        self.assertEqual(m5[0]["end"] - m5[0]["start"], 720)                # 6* 由 1 拍延为 1.5 拍
        self.assertEqual(m5[1]["start"] - m5[0]["start"], 720)              # 后续音顺延
        self.assertAlmostEqual(self.plan.total_sec, 16.25, places=3)

    def test_sfz_and_ornaments(self):
        m6, _ = self._measure_notes(6)
        self.assertEqual(m6[0]["vel"], 116)                                 # @sfz 首音
        self.assertTrue(all(d["vel"] == 48 for d in m6[1:]))                # 其余回到 @p
        m7, base = self._measure_notes(7)
        # 颤音(7 音)、波音(3 音)、回音(4 音)、上滑音(2 音) = 16 个发声
        self.assertEqual(len(m7), 7 + 3 + 4 + 2)
        trill = [d for d in m7 if d["start"] - base < TPB]
        self.assertEqual(len(trill), 7)
        self.assertEqual([d["pitch"] for d in trill[:4]], [60, 62, 60, 62])
        self.assertEqual(trill[0]["vel"], 48)
        self.assertTrue(all(d["vel"] < 48 for d in trill[1:-1]))    # 中间音略轻 0.88×
        self.assertEqual(trill[-1]["vel"], 48)
        m8, _ = self._measure_notes(8)
        self.assertEqual([d["pitch"] for d in m8], [60, 62, 64, 65])

    def test_tempo_change_and_key_marks(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120

[音轨] 旋律
| @♩=60 1 2 3 4 |
| @♩=240 @转1=G 5 6 7 1' |
"""
        sc = parse_jianpu_text(txt)
        plan = build_performance(sc, [sc.tracks[0]])
        self.assertEqual([m["bpm"] for m in plan.measures], [60.0, 240.0])
        self.assertAlmostEqual(plan.total_sec, 4.0 + 1.0, places=3)        # 4拍@60 + 4拍@240
        self.assertEqual(len(plan.tempo_marks), 2)
        self.assertEqual(plan.tempo_marks[1][0], 4 * TPB)
        self.assertEqual(len(plan.key_marks), 1)
        self.assertEqual(plan.key_marks[0][0], 4 * TPB)
        # 播放引擎同样使用演奏计划（第二小节速度翻倍）
        eng = PlaybackEngine()
        events, _total = eng.build_events(sc)
        ons = [e[0] for e in events if (e[3] & 0xF0) == 0x90]
        self.assertEqual(len(ons), 8)
        self.assertAlmostEqual(ons[4], 4.0, places=3)
        self.assertAlmostEqual(ons[5], 4.25, places=3)

    def test_playback_events_expand_repeats_and_voltages(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120

[音轨] 旋律
| ||: 1 2 3 4 | @1. 5 6 7 1' :|| @2. 1' 7 6 5 |
"""
        sc = parse_jianpu_text(txt)
        eng = PlaybackEngine()
        events, total_beats = eng.build_events(sc)
        ons = [e for e in events if (e[3] & 0xF0) == 0x90]
        # A B A C：4 小节 × 4 音 = 16 个音
        self.assertEqual(len(ons), 16)
        self.assertEqual(total_beats, float(sc.total_beats))
        # 第 2 小节从 4 拍 = 2.0 秒开始；第二遍从 4.0 秒开始；第二房子从 6.0 秒开始
        self.assertAlmostEqual(ons[4][0], 2.0, places=3)
        self.assertAlmostEqual(ons[8][0], 4.0, places=3)
        self.assertAlmostEqual(ons[12][0], 6.0, places=3)
        # 第二房子最高音 1'（C5=72）出现在 6.0 秒处
        self.assertEqual(ons[12][4], 72)

    def test_plan_seconds_and_seek_mapping(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120

[音轨] 旋律
| ||: 1 2 3 4 | @1. 5 6 7 1' :|| @2. 1' 7 6 5 |
"""
        sc = parse_jianpu_text(txt)
        plan = build_performance(sc, [sc.tracks[0]])
        self.assertEqual([m["mnum"] for m in plan.measures], [1, 2, 1, 3])
        self.assertAlmostEqual(plan.total_sec, 8.0, places=3)      # A B A C：4 遍 × 2 秒
        self.assertAlmostEqual(plan.first_time_for_beat(8.0), 6.0, places=3)
        # 演奏时间 3.0s 落在第一遍第 2 小节第 3 拍 → 源拍位 6.0
        self.assertAlmostEqual(plan.beat_at_time(3.0), 6.0, places=3)
        # 演奏时间 7.0s 落在第二房子（源第 3 小节）第 3 拍 → 源拍位 10.0
        self.assertAlmostEqual(plan.beat_at_time(7.0), 10.0, places=3)
        # 播放引擎从演奏秒 6.0 起播：只保留第二房子的 4 个音，首音时间 0
        eng = PlaybackEngine()
        ports = [""]
        cmap = {id(sc.tracks[0]): 0}
        ev = eng._events_from_plan(sc, plan, [sc.tracks[0]], ports, cmap, from_sec=6.0)
        ons = [e for e in ev if (e[3] & 0xF0) == 0x90]
        self.assertEqual(len(ons), 4)
        self.assertAlmostEqual(ons[0][0], 0.0, places=3)
        self.assertEqual([e[4] for e in ons], [72, 71, 69, 67])


# =========================================================================== MIDI 导出
class V275MidiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jp275mid_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_midi_export_repeats_voltas_lyrics_channels(self):
        txt = """标题: MIDI导出测试
调号: 1=C
拍号: 4/4
速度: 120

[音轨] 独唱
歌词: 一 二 三 四 五 六 七 八 九 十 百 千
歌词: 甲 乙 丙 丁 戊 己 庚 辛 壬 癸 子 丑
| ||: @mf 1 2 3 4 | @1. 5 6 7 1' :|| @2. @f 1' 7 6 5 |
"""
        sc = parse_jianpu_text(txt)
        p = os.path.join(self.tmp, "repeats_lyrics.mid")
        export_midi(sc, p, mode="multi", selected_only=True)
        mid = mido.MidiFile(p)
        self.assertGreaterEqual(len(mid.tracks), 2)
        # 音轨 0 为 meta 轨，音轨 1 为独唱
        mt = mid.tracks[1]
        abs_t = 0
        ons, lyr = [], []
        for msg in mt:
            abs_t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                ons.append((abs_t, msg.note, msg.velocity))
            elif msg.type == "lyrics":
                lyr.append((abs_t, _decode_gbk_meta(msg.text)))
        # A B A C：4 小节 × 4 音 = 16 个音，速度 120 → 每拍 480 tick、0.5 秒
        self.assertEqual(len(ons), 16)
        self.assertEqual([t for t, _p, _v in ons], [i * TPB for i in range(16)])
        # 第二房子：1' 7 6 5（1'=72）
        self.assertEqual([n for _t, n, _v in ons[12:16]], [72, 71, 69, 67])
        # @f 在第二房子生效：末遍首个音力度 100
        self.assertEqual(ons[12][2], 100)
        # 两段歌词都有：第一遍 A+B 两小节共 16 个歌词事件，末尾第二房子 8 个（4 音 × 2 段）
        self.assertEqual(len(lyr), 16 + 8 + 8)
        self.assertEqual([w for _t, w in lyr[:8]], ["一", "甲", "二", "乙", "三", "丙", "四", "丁"])
        self.assertEqual([t for t, _w in lyr[:8]], [0, 0, TPB, TPB, 2 * TPB, 2 * TPB, 3 * TPB, 3 * TPB])
        self.assertEqual([w for _t, w in lyr[8:16]],
                         ["五", "戊", "六", "己", "七", "庚", "八", "辛"])
        # 第二遍 A（第一房子跳过），然后进入第二房子 C：九 十 百 千 / 壬 癸 子 丑
        self.assertEqual([t for t, _w in lyr[16:20]], [8 * TPB, 8 * TPB, 9 * TPB, 9 * TPB])
        self.assertEqual([w for _t, w in lyr[16:24]], ["一", "甲", "二", "乙", "三", "丙", "四", "丁"])
        self.assertEqual([w for _t, w in lyr[24:32]],
                         ["九", "壬", "十", "癸", "百", "子", "千", "丑"])
        self.assertEqual([t for t, _w in lyr[24:28]], [12 * TPB, 12 * TPB, 13 * TPB, 13 * TPB])

    def test_midi_export_speed_and_key_change(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120

[音轨] 旋律
| @♩=60 1 2 3 4 |
| @♩=240 @转1=G 5 6 7 1' |
"""
        sc = parse_jianpu_text(txt)
        p = os.path.join(self.tmp, "speed_key.mid")
        export_midi(sc, p, mode="multi")
        mid = mido.MidiFile(p)
        meta = mid.tracks[0]
        abs_t = 0
        tempos, keys = [], []
        for msg in meta:
            abs_t += msg.time
            if msg.type == "set_tempo":
                tempos.append((abs_t, round(mido.tempo2bpm(msg.tempo), 2)))
            elif msg.type == "key_signature":
                keys.append((abs_t, msg.key))
        self.assertEqual(tempos, [(0, 60.0), (4 * TPB, 240.0)])
        self.assertEqual(keys[0], (0, "C"))
        self.assertEqual(keys[1], (4 * TPB, "G"))
        self.assertAlmostEqual(mid.length, 5.0, places=2)

    def test_midi_export_empty_second_lyric_channel_does_not_break(self):
        sc = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n\n[音轨] 旋律\n| 1 2 3 4 |\n歌词: 晨 风 吹 过\n")
        sc.tracks[0].lyric_channels = 2
        p = os.path.join(self.tmp, "empty_channel.mid")
        export_midi(sc, p, mode="single")
        mid = mido.MidiFile(p)
        lyrics = [msg for mt in mid.tracks for msg in mt if msg.type == "lyrics"]
        self.assertEqual([_decode_gbk_meta(m.text) for m in lyrics], ["晨", "风", "吹", "过"])

    def test_midi_export_score_mode_same_as_choir_multitrack(self):
        txt = """调号: 1=C
拍号: 4/4
分组: 钢琴=brace

[音轨] 右手
组别: 钢琴
括号: 花括号
| 1 2 3 4 |
[音轨] 左手
组别: 钢琴
括号: 花括号
| 1, - - - |
"""
        sc = parse_jianpu_text(txt)
        p = os.path.join(self.tmp, "score.mid")
        export_midi(sc, p, mode="score")
        mid = mido.MidiFile(p)
        self.assertEqual(len(mid.tracks), 3)
        self.assertEqual(sum(1 for m in mid.tracks[1] if m.type == "note_on" and m.velocity > 0), 4)
        self.assertEqual(sum(1 for m in mid.tracks[2] if m.type == "note_on" and m.velocity > 0), 1)


# =========================================================================== 总谱模式排版
SCORE_TXT = """标题: 钢琴与长笛小合奏
副标题: 总谱模式 · 固定显示全部声部
调号: 1=C
拍号: 4/4
速度: 100
分组: 木管=方括号; 钢琴=花括号

[音轨] 长笛
组别: 木管
括号: 方括号
音色: 长笛
| 5_ 6_ 5_ 4_ 3 1 | 0 0 0 0 |
[音轨] 右手
组别: 钢琴
括号: 花括号
音色: 钢琴
| 1 2 3 4 | 5 6 7 1' |
[音轨] 左手
组别: 钢琴
括号: 花括号
音色: 钢琴
| 1, - - - | 1, - - - |
"""


def _boxes_by_group_after(lay, beat_min):
    return [b for b in lay.symbols if b.kind in ("note", "rest") and b.beat_start >= beat_min]


class V275ScoreModeTests(unittest.TestCase):
    def test_score_mode_keeps_silent_voices_choir_hides_them(self):
        sc = parse_jianpu_text(SCORE_TXT)
        o = options_from_preset("经典")
        lay_choir = layout_score(sc, o, "choir")
        lay_score = layout_score(sc, o, "score")
        # 第 2 小节（拍位 >= 4）：长笛休止，合唱模式只显示钢琴两行；总谱模式连休止的长笛也保留
        choir_b2 = _boxes_by_group_after(lay_choir, 4)
        score_b2 = _boxes_by_group_after(lay_score, 4)
        groups_choir = {b.group for b in choir_b2}
        groups_score = {b.group for b in score_b2}
        self.assertGreaterEqual(len(score_b2), len(choir_b2) + 1)
        # 更直接地：长笛第 2 小节写的是整小节休止符 0——
        # 总谱模式仍然保留这条声部的休止符（3 组），合唱模式把整条无发声的声部隐藏（2 组、无休止符框）
        self.assertEqual(len(groups_score), 3)
        self.assertLess(len(groups_choir), 3)
        rests_score = [b for b in score_b2 if b.kind == "rest"]
        rests_choir = [b for b in choir_b2 if b.kind == "rest"]
        self.assertTrue(rests_score)
        self.assertFalse(rests_choir)
        # 文本往返保留模式（score 也使用分组段落格式）
        txt = score_to_text(sc, "score")
        self.assertIn("[音轨] 长笛", txt)
        self.assertIn("组别: 钢琴", txt)
        self.assertEqual(len(parse_jianpu_text(txt).tracks), 3)

    def test_score_mode_all_rest_measure_keeps_voice_rows(self):
        txt = ("调号: 1=C\n拍号: 4/4\n\n[音轨] 旋律\n| 1 2 3 4 | 0 0 0 0 |\n"
               "[音轨] 伴奏\n| 0 0 0 0 | 1, 2, 3, 4, |\n")
        sc = parse_jianpu_text(txt)
        o = options_from_preset("经典")
        lay = layout_score(sc, o, "score")
        b2 = [b for b in lay.symbols if b.kind == "rest" and b.beat_start >= 4]
        self.assertTrue(b2, "总谱模式第 2 小节应保留上方旋律轨的整小节休止符")
        # 两轨都在第 1、2 小节存在对应音符/休止符
        notes_b2 = [b for b in lay.symbols if b.kind == "note" and b.beat_start >= 4]
        self.assertTrue(notes_b2)


# =========================================================================== 前奏括号避让小节线
class V275PhraseParenTests(unittest.TestCase):
    def _check_no_cross(self, lay, min_gap):
        paths = _phrase_paths(lay)
        self.assertTrue(paths)
        # 收集所有竖向谱线（小节线 / 反复线 / 终止线）及其线宽
        vlines = []
        for pg in lay.pages:
            for it in pg:
                if getattr(it, "kind", "") != "line":
                    continue
                try:
                    x, y, x2, y2 = float(it.x), float(it.y), float(it.x2), float(it.y2)
                except Exception:
                    continue
                if abs(x - x2) < 0.6 and abs(y2 - y) > 30.0:
                    vlines.append((x, float(getattr(it, "width", 1.0) or 1.0), min(y, y2), max(y, y2)))
        self.assertTrue(vlines)
        for _it, x0, x1, y0, y1 in paths:
            same_row = [(vx, vw) for vx, vw, ya, yb in vlines if yb > y0 + 5 and ya < y1 - 5]
            self.assertTrue(same_row)
            for vx, _vw in same_row:
                gap = max(x0 - vx, vx - x1)
                # 任何竖向谱线都不允许进入括号（含控制点）范围
                self.assertGreater(gap, 1.0,
                                   f"前奏括号 x=[{x0:.1f},{x1:.1f}] 与小节线 x={vx:.1f} 相交")
                # 粗主小节线 / 反复粗线 / 终止粗线与括号之间保持 min_gap 净空
                if _vw >= 2.4:
                    self.assertGreater(gap, min_gap,
                                       f"前奏括号 x=[{x0:.1f},{x1:.1f}] 与主线 x={vx:.1f} 距离 {gap:.1f} 过近")
        return paths

    def test_paren_clears_normal_final_repeat_barlines(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120
---
[音轨] 主旋律
| (( 1 2 3 4 | 5 6 7 1' | 1' 7 6 5 | 4 3 2 1 )) | 1 - - - |
"""
        sc = parse_jianpu_text(txt)
        o = options_from_preset("经典")
        o.measures_per_line = 4
        lay = layout_score(sc, o, "multi")
        paths = self._check_no_cross(lay, 4.0)
        self.assertEqual(len(paths), 2)
        # 左括号在首小节线右侧，右括号在末小节线左侧
        handles = lay.measure_handles
        h_first = min(handles, key=lambda h: h["measure"])
        h_last = max((h for h in handles if not h.get("final")), key=lambda h: h["measure"])
        self.assertGreater(paths[0][1], h_first["x0"] + 4.0)
        self.assertLess(paths[1][2], h_last["x"] - 4.0)

    def test_paren_clears_repeat_lines_and_cross_system(self):
        txt = """调号: 1=C
拍号: 4/4
速度: 120
---
[音轨] 主旋律
| ||: (( 1 2 3 4 | 5 6 7 1' :|| )) | 1 - - - | 2 - - - |
"""
        sc = parse_jianpu_text(txt)
        # 先检查解析出的括号范围正好是前两小节（0..8 拍）
        self.assertEqual(sc.tracks[0].paren_ranges, [(Fraction(0), Fraction(8))])
        for mpl in (2, 4):
            o = options_from_preset("经典")
            o.measures_per_line = mpl
            lay = layout_score(sc, o, "multi")
            paths = self._check_no_cross(lay, 0.80 * 23.0)   # 反复线含圆点，留白 ≥ 0.80S
            self.assertEqual(len(paths), 2, f"每行 {mpl} 小节时应能画出左右括号")
            # 括号路径包围盒（含贝塞尔控制点）距反复粗线 ≥ 0.80S，实际曲线外缘距反复圆点（约 0.44S）仍有明显空隙
            S = 23.0
            handles = {h["measure"]: h for h in lay.measure_handles}
            h1, h2 = handles[1], handles[2]
            opening = min(paths, key=lambda p: p[1])
            closing = max(paths, key=lambda p: p[2])
            self.assertGreaterEqual(opening[1] - h1["x0"], 0.79 * S)
            self.assertGreaterEqual(h2["x"] - closing[2], 0.79 * S)

    def test_paren_does_not_move_note_ink(self):
        txt1 = "调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| (( 1 2 3 4 )) | 5 - - - |\n"
        txt2 = "调号: 1=C\n拍号: 4/4\n---\n[音轨] 旋律\n| 1 2 3 4 | 5 - - - |\n"
        o = options_from_preset("经典")
        lay1 = layout_score(parse_jianpu_text(txt1), o, "multi")
        lay2 = layout_score(parse_jianpu_text(txt2), o, "multi")
        # 前奏括号不改时值、不改音符数量
        n1 = [b for b in lay1.symbols if b.kind in ("note", "rest", "dash")]
        n2 = [b for b in lay2.symbols if b.kind in ("note", "rest", "dash")]
        self.assertEqual(len(n1), len(n2))


# =========================================================================== 主窗口界面
class V275WindowTests(unittest.TestCase):
    def _win(self):
        from app.main_window import MainWindow
        win = MainWindow()
        win.resize(1440, 920)
        win.show()
        _pump(12)
        return win

    def test_score_mode_radio_and_new_blank(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                self.assertTrue(hasattr(win, "radio_score"))
                self.assertIn("总谱模式", win.radio_score.text())
                # 切到总谱模式
                win.radio_score.setChecked(True)
                _pump(10)
                self.assertEqual(win.mode, "score")
                self.assertEqual(win.settings.value("output/mode"), "score")
                # 新建简谱仍应能正确切回合唱模式，且不残留总谱选中
                win.new_blank_score()
                _pump(10)
                self.assertEqual(win.mode, "choir")
                self.assertTrue(win.radio_choir.isChecked())
                self.assertFalse(win.radio_score.isChecked())
            finally:
                win.close()
                _pump(3)

    def test_lyric_zone_hit_and_insert_channels_roundtrip(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                sc = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n速度: 120\n\n[音轨] 独唱\n| 1 2 3 4 | 5 6 7 1' |\n歌词: 晨 风 吹 过 山 谷 回 响\n")
                win._set_score(sc, "")
                win.radio_multi.setChecked(True)
                _pump(14)
                tr = win.score.tracks[0]
                self.assertEqual(tr.lyric_verse_count(), 1)
                # 命中歌词区：音符盒下方 0.9 倍字高处
                box = next(b for b in win._last_layout.symbols if b.kind == "note" and b.page == 0)
                z = win.canvas.zoom
                pos = QPointF(
                    win.canvas.page_left() + (box.x + box.w / 2.0) * z,
                    win.canvas.page_top(box.page) + (box.y + box.h + 0.9 * box.h) * z)
                hit = win.canvas.hit_lyric_zone(pos)
                self.assertIsNotNone(hit)
                self.assertEqual(hit.kind, "note")
                self.assertAlmostEqual(hit.x, box.x, places=1)
                # 命中区域在音符上方时不应算作歌词区
                pos_up = QPointF(pos.x(), win.canvas.page_top(box.page) + (box.y + 0.2 * box.h) * z)
                self.assertIsNone(win.canvas.hit_lyric_zone(pos_up))
                # 右键区域信号 → 属于该音轨
                self.assertEqual(win._track_for_preview_box(hit), 0)
                # 菜单项包含“插入歌词”
                from PySide6.QtWidgets import QMenu
                menu = QMenu(win)
                win._fill_lyric_channel_menu(menu, 0)
                acts = [a.text() for a in menu.actions() if not a.isSeparator()]
                self.assertTrue(any("插入歌词" in a and "第 2 段" in a for a in acts), acts)
                # 连续插入两条通道（每次像第 1 段一样进入行内编辑）
                win._insert_lyric_channel(0)
                _pump(12)
                self.assertTrue(win.canvas.lyric_editing())
                self.assertEqual(int(win.canvas._lyric_ctx.get("verse", 0)), 1)
                self.assertEqual(tr.lyric_channels, 2)
                ents = list(win.canvas._lyric_entries or [])
                self.assertTrue(ents)
                win._on_lyrics_committed({"track": 0, "verse": 1, "items": [
                    (ents[0]["onset"], "阳"), (ents[1]["onset"], "光"), (ents[2]["onset"], "照"),
                    (ents[3]["onset"], "亮"), (ents[4]["onset"], "希"), (ents[5]["onset"], "望"),
                    (ents[6]["onset"], "远"), (ents[7]["onset"], "方")]})
                _pump(12)
                # 第 2 段已写入并能单独再编辑
                onsets = [e["onset"] for e in ents]
                n_by_start = {n.start: n for n in tr.notes if not n.grace}
                self.assertEqual(n_by_start[onsets[0]].lyric_for_verse(1), "阳")
                self.assertEqual(n_by_start[onsets[1]].lyric_for_verse(1), "光")
                self.assertEqual(n_by_start[onsets[4]].lyric_for_verse(1), "希")
                # 再次插入第 3 段并提交一个字
                win._insert_lyric_channel(0)
                _pump(12)
                self.assertEqual(tr.lyric_channels, 3)
                self.assertEqual(int(win.canvas._lyric_ctx.get("verse", 0)), 2)
                ents3 = list(win.canvas._lyric_entries or [])
                win._on_lyrics_committed({"track": 0, "verse": 2, "items": [(ents3[0]["onset"], "第")]})
                _pump(12)
                self.assertEqual(n_by_start[onsets[0]].lyric_for_verse(2), "第")
                # 界面文本含 3 行歌词；布局显示第 1/2/3 段段号
                txt = win.text_edit.toPlainText()
                self.assertEqual(txt.count("歌词:"), 3)
                all_txt = [it.text for pg in win._last_layout.pages for it in pg
                           if getattr(it, "kind", "") == "text"]
                for mark in ("1.", "2.", "3."):
                    self.assertIn(mark, all_txt)
                # 文本往返保留 3 条通道（即使第 3 段只有第一个字）
                sc_rt = parse_jianpu_text(txt)
                self.assertEqual(sc_rt.tracks[0].lyric_verse_count(), 3)
                self.assertEqual(sc_rt.tracks[0].notes[0].lyric_for_verse(2), "第")
                # 删除第 3 段
                win._remove_last_lyric_channel(0)
                _pump(12)
                self.assertEqual(win.score.tracks[0].lyric_verse_count(), 2)
                self.assertEqual(win.text_edit.toPlainText().count("歌词:"), 2)
                # 清空本轨全部歌词
                win._clear_track_lyrics(0)
                _pump(10)
                self.assertEqual(win.score.tracks[0].lyric_verse_count(), 1)
                self.assertNotIn("歌词:", win.text_edit.toPlainText())
            finally:
                win.close()
                _pump(3)

    def test_window_transport_seek_in_unfolded_time(self):
        with _IsolatedSettings():
            win = self._win()
            try:
                sc = parse_jianpu_text("调号: 1=C\n拍号: 4/4\n速度: 120\n\n[音轨] 旋律\n"
                                       "| ||: 1 2 3 4 | @1. 5 6 7 1' :|| @2. 1' 7 6 5 |\n")
                win._set_score(sc, "")
                _pump(12)
                win._update_transport_idle()
                self.assertAlmostEqual(win._total_sec, 8.0, places=3)
                # 源拍位 8.0（第二房子）首次出现在演奏 6.0 秒
                win._set_play_position(8.0, seek=False)
                self.assertAlmostEqual(win._play_pos_sec, 6.0, places=3)
                self.assertEqual(win.slider.value(), 750)
                # 拖动进度条到 50%（演奏 4.0s，正好回到第二遍第一小节开头 → 源拍位 0.0）
                win.slider.setValue(500)
                win._on_slider_released()
                _pump(6)
                self.assertAlmostEqual(win._play_pos_sec, 4.0, places=3)
                self.assertAlmostEqual(win._resume_beat, 0.0, places=3)
                self.assertFalse(win.player.playing)
            finally:
                win.close()
                _pump(3)

    def test_help_mentions_v275_features(self):
        from app.dialogs import help_html
        html = help_html()
        self.assertIn("总谱模式", html)
        self.assertIn("歌词通道", html)
        self.assertIn("插入歌词", html)
        self.assertNotIn("打开<b>多段歌词统一编辑对话框</b>", html)
        self.assertIn("v2.7.5", html)
        self.assertIn("反复", html)

    def test_builtin_ocr_license_attribution_present(self):
        """内置 RapidOCR / PaddleOCR 模型为 Apache-2.0：帮助文本、第三方声明与上游许可原文必须齐全。"""
        from pathlib import Path
        from app.dialogs import help_html
        html = help_html()
        for kw in ("RapidOCR", "PaddleOCR", "Apache-2.0", "PP-OCRv3", "THIRD_PARTY_NOTICES.md"):
            self.assertIn(kw, html)
        root = Path(__file__).resolve().parents[2]
        notices = root / "THIRD_PARTY_NOTICES.md"
        self.assertTrue(notices.exists(), "缺少 THIRD_PARTY_NOTICES.md")
        txt = notices.read_text(encoding="utf-8")
        for kw in ("Apache-2.0", "RapidOCR", "PaddleOCR", "Copyright (c) 2021 RapidOCR Authors",
                   "Copyright (c) 2016 PaddlePaddle Authors",
                   "ch_PP-OCRv3_det_infer.onnx", "ch_PP-OCRv3_rec_infer.onnx",
                   "ch_ppocr_mobile_v2.0_cls_infer.onnx"):
            self.assertIn(kw, txt)
        for rel in ("licenses/Apache-2.0.txt", "licenses/RapidOCR-LICENSE.txt", "licenses/PaddleOCR-LICENSE.txt"):
            self.assertTrue((root / rel).exists(), f"缺少 {rel}")
        rapid_lic = (root / "licenses" / "RapidOCR-LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("Apache License", rapid_lic)
        self.assertIn("Copyright (c) 2021 RapidAI", rapid_lic)
        paddle_lic = (root / "licenses" / "PaddleOCR-LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("Apache License", paddle_lic)
        self.assertIn("Copyright (c) 2016 PaddlePaddle Authors", paddle_lic)


if __name__ == "__main__":
    unittest.main()