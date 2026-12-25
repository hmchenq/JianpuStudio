# -*- coding: utf-8 -*-
"""简谱排版引擎：把简谱行计算为可绘制的图元（页/文本/线/圆/弧），不依赖窗口。"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from PySide6.QtGui import QFont, QFontMetricsF

from .jianpu_line import ORNAMENT_ORDER, JLine, JMeasure, JSymbol, build_lines, value_to_glyph
from .model import Score
from .theory import key_label


# ----------------------------------------------------------------------------- 颜色工具
def _hex_to_rgb(c: str) -> tuple[int, int, int]:
    c = (c or "#000000").strip()
    if c.startswith("#"):
        c = c[1:]
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception:
        return 0, 0, 0


def mix(c1: str, c2: str, t: float) -> str:
    """c1 与 c2 线性混合，t=0 取 c1，t=1 取 c2。"""
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(round(r1 + (r2 - r1) * t))
    g = int(round(g1 + (g2 - g1) * t))
    b = int(round(b1 + (b2 - b1) * t))
    return f"#{r:02X}{g:02X}{b:02X}"


# ----------------------------------------------------------------------------- 外观选项
# 排版规则（可在右侧“排版规则”里拖动排序：越靠前优先级越高，生成简谱时按该顺序执行规则）
LAYOUT_RULE_IDS = [
    "pad_last",     # 曲尾不足小节自动补 0
    "spacing",      # 音符间距系数
    "duration",     # 时值间距（只影响非标准音符；附点追加一半间距）
    "spacing_model",# 间距模型：参考谱近似均匀 / 按拍比例＋最小字距
    "fix_measure",  # 固定小节长度（按字号 S 的倍数指定）
    "balance",      # 小节长度均衡（各小节统一到同一宽度）
    "manual_stretch", # 手动拉伸小节长度（在预览中拖动小节线，逐个覆盖小节宽度）
    "sym_edges",    # 小节首尾留白对称（第一个音与最后一个音到小节线的距离相等）
    "fit",          # 越界自动收紧（不越出页面）
    "orphan",       # 末行孤行小节调济（自动换行时）
    "mpl",          # 固定每行小节数
    "justify",      # 两端对齐（行内音符间距平均缩放，行尾贴页边）
    "line_spacing", # 行距
    "rest_other",   # 其他音轨不发音处：标 0 / 空白
    "margin",       # 页边距
    "ul_thick",     # 减时线粗细
    "dot_size",     # 附点大小
    "show_title",   # 显示标题区
    "show_meta",    # 显示曲目信息
    "show_track",   # 显示音轨名称
    "show_mno",     # 显示小节号
    "show_page",    # 显示页码
]


@dataclass
class RenderOptions:
    preset: str = "经典"
    font_family: str = "KaiTi"
    font_size: float = 16.0            # 数字字号（pt）
    note_spacing: float = 1.62         # 音符间距（× 字号像素）
    note_spacing_on: bool = True       # 是否启用“音符间距系数”规则
    line_spacing: float = 1.0          # 行距系数
    line_spacing_on: bool = True       # 是否启用“行距”规则
    measures_per_line: int = 0         # 每行小节数，0 = 自动；>0 即启用“固定每行小节数”规则
    underline_thickness: float = 0.075 # 减时线粗细（× 字号像素）
    underline_on: bool = True          # 是否启用“减时线粗细”规则
    dot_size: float = 1.0              # 附点/八度点大小系数
    dot_on: bool = True                # 是否启用“附点大小”规则
    duration_spacing: bool = True      # 时值间距规则：只影响非标准音符（x/4 拍为四分以外的音符；x/8 拍为八分以外）
    duration_strength: float = 1.0     # 时值间距强度：0=非标准音符与标准拍等宽，1=严格按拍成比例，最高 9.0（900%）
    spacing_model_on: bool = True      # 间距模型规则开关
    spacing_model: str = "reference"   # 间距模型："reference" 参考谱近似均匀 ｜ "beat" 按拍比例＋最小字距
    fix_measure_on: bool = False       # 固定小节长度规则开关
    fix_measure_s: float = 10.5        # 固定小节长度（× 字号 S）
    manual_stretch_on: bool = True     # 手动拉伸小节长度规则开关
    manual_measure_w: dict = field(default_factory=dict)  # 手动拉伸：{小节号(int): 外宽 px}
    symmetric_edges: bool = True       # 首尾留白对称规则：小节第一个音与最后一个音到小节线的距离相等
    balance_measures: bool = True      # 小节长度均衡：各小节统一到同一宽度（尽量均一）
    pad_last_measure: bool = True      # 曲尾不足一小节时用休止符 0 补足
    accidental_float: bool = True      # 旧版选项（v2.4 起升降号始终以浮标写在音符左上角、不占间距；保留字段兼容旧配置）
    choir_bracket: str = "none"        # 兼容旧接口/测试：未显式设置括号样式时的兜底值；v2.7 起默认不括、界面已移除“默认括号”
    auto_fit: bool = True              # 越界自动收紧：小节 / 整行过宽时按比例收紧音符间距，绝不越出页宽
    orphan_adjust: bool = True         # 自动换行时避免末行只剩孤零零 1 小节
    pad_other_tracks: bool = True      # 多轨分行时把各音轨补到总时长相同时（其余音轨不发音处按下面方式填充）
    other_track_rest: str = "zero"     # 其他音轨不发音处的填充："zero" 标 0 ｜ "blank" 空白
    page_margin_on: bool = True        # 是否启用“页边距”规则
    note_color: str = "#1E2433"
    accent_color: str = "#4F46E5"
    page_bg: str = "#FFFFFF"
    page_margin_mm: float = 16.0       # 左右页边距（mm）
    page_margin_top_mm: float = 16.0   # 上页边距（mm）
    page_margin_bottom_mm: float = 14.0  # 下页边距（mm）
    show_title_block: bool = True
    show_meta: bool = True
    show_track_names: bool = True
    show_measure_numbers: bool = False
    show_page_numbers: bool = True
    justify: bool = True
    layout_order: list = field(default_factory=lambda: list(LAYOUT_RULE_IDS))

    def copy(self) -> "RenderOptions":
        d = dict(self.__dict__)
        d["layout_order"] = list(self.layout_order)
        d["manual_measure_w"] = dict(self.manual_measure_w or {})
        return RenderOptions(**d)

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["layout_order"] = list(self.layout_order)
        d["manual_measure_w"] = {str(k): float(v) for k, v in (self.manual_measure_w or {}).items()}
        return d

    def rule_order(self) -> list[str]:
        """规范化后的规则顺序：只保留已知规则 id，缺失的规则补在末尾。"""
        seen: list[str] = []
        for rid in (self.layout_order or []):
            if rid in LAYOUT_RULE_IDS and rid not in seen:
                seen.append(rid)
        for rid in LAYOUT_RULE_IDS:
            if rid not in seen:
                seen.append(rid)
        # 旧版保存的排序里没有新增规则：把“间距模型 / 固定小节长度”放到宽度类规则之前，符合默认计算顺序
        def _move_before(rid, targets):
            if rid not in seen:
                return
            idx = seen.index(rid)
            pos = None
            for tname in targets:
                if tname in seen and seen.index(tname) < idx:
                    p = seen.index(tname)
                    pos = p if pos is None else min(pos, p)
            if pos is not None:
                seen.pop(idx)
                seen.insert(pos, rid)
        _move_before("spacing_model", ("fix_measure", "balance", "fit"))
        _move_before("fix_measure", ("balance",))
        _move_before("manual_stretch", ("fit",))
        _move_before("sym_edges", ("fit",))
        return seen

    @classmethod
    def from_dict(cls, d: dict) -> "RenderOptions":
        opts = cls()
        for k, v in (d or {}).items():
            if not hasattr(opts, k):
                continue
            cur = getattr(opts, k)
            try:
                if k == "layout_order":
                    if isinstance(v, (list, tuple)):
                        opts.layout_order = [str(x) for x in v]
                elif k == "manual_measure_w":
                    if isinstance(v, dict):
                        clean = {}
                        for kk, vv in v.items():
                            try:
                                n = int(kk)
                                w = float(vv)
                                if 1 <= n <= 9999 and 60.0 <= w <= 4000.0:
                                    clean[n] = w
                            except Exception:
                                pass
                        opts.manual_measure_w = clean
                elif isinstance(cur, bool):
                    setattr(opts, k, bool(v))
                elif isinstance(cur, int) and not isinstance(cur, bool):
                    setattr(opts, k, int(v))
                elif isinstance(cur, float):
                    setattr(opts, k, float(v))
                else:
                    setattr(opts, k, str(v))
            except Exception:
                pass
        if str(opts.other_track_rest) not in ("zero", "blank"):
            opts.other_track_rest = "zero"
        if str(opts.spacing_model) not in ("reference", "beat"):
            opts.spacing_model = "reference"
        if str(opts.choir_bracket) not in ("square", "brace", "none"):
            opts.choir_bracket = "none"
        # v2.7：去掉“默认括号”控件，默认不括；旧配置里保存的 choir_bracket 不再生效（避免旧值继续兜底画括号）
        opts.choir_bracket = "none"
        opts.fix_measure_s = max(4.0, min(40.0, float(opts.fix_measure_s or 10.5)))
        if not isinstance(opts.manual_measure_w, dict):
            opts.manual_measure_w = {}
        opts.layout_order = opts.rule_order()
        return opts


PRESETS: dict[str, dict] = {
    "经典": dict(preset="经典", font_family="KaiTi", font_size=16.0, note_spacing=1.62, line_spacing=1.0,
               underline_thickness=0.075, dot_size=1.0,
               note_color="#1E2433", accent_color="#4F46E5", page_bg="#FFFFFF"),
    "雅致": dict(preset="雅致", font_family="FangSong", font_size=16.5, note_spacing=1.74, line_spacing=1.12,
               underline_thickness=0.068, dot_size=0.95,
               note_color="#2B2A28", accent_color="#9A5B2D", page_bg="#FBF7EE"),
    "现代": dict(preset="现代", font_family="Microsoft YaHei", font_size=15.0, note_spacing=1.58, line_spacing=1.05,
               underline_thickness=0.085, dot_size=1.05,
               note_color="#111827", accent_color="#0E9F9B", page_bg="#FFFFFF"),
    "简约": dict(preset="简约", font_family="DengXian", font_size=15.5, note_spacing=1.7, line_spacing=1.05,
               underline_thickness=0.07, dot_size=1.0,
               note_color="#262626", accent_color="#6B7280", page_bg="#FAFAFA"),
    "夜色": dict(preset="夜色", font_family="Microsoft YaHei", font_size=15.5, note_spacing=1.62, line_spacing=1.0,
               underline_thickness=0.085, dot_size=1.05,
               note_color="#E8EAF2", accent_color="#8B93FF", page_bg="#191C2A"),
}


def options_from_preset(name: str, base: Optional[RenderOptions] = None) -> RenderOptions:
    opts = base.copy() if base else RenderOptions()
    for k, v in PRESETS.get(name, PRESETS["经典"]).items():
        setattr(opts, k, v)
    return opts


# ----------------------------------------------------------------------------- 图元
@dataclass
class Item:
    kind: str                      # text | line | circle | arc | rect | ellipse | path
    x: float = 0.0
    y: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    text: str = ""
    size: float = 0.0
    color: str = "#000000"
    family: str = ""
    bold: bool = False
    italic: bool = False
    align: str = "left"            # left | center | right（x 为左端/中心/右端）
    width: float = 1.0             # 线宽
    w: float = 0.0                 # rect 宽 / ellipse 直径
    h: float = 0.0                 # rect 高 / ellipse 直径
    radius: float = 0.0            # 圆角 / 圆半径
    lift: float = 0.0              # 弧的拱高
    cap: str = "round"             # 线端样式 round | flat
    rot: float = 0.0               # ellipse 旋转角度（度）
    # 通用矢量路径：命令列表 ("M",x,y) / ("L",x,y) / ("C",x1,y1,x2,y2,x,y) / ("Q",x1,y1,x,y) / ("Z",)
    path: list = field(default_factory=list)
    fill: bool = False             # path 是否填充（否则描边，线宽 width）


@dataclass
class SymBox:
    page: int
    x: float
    y: float
    w: float
    h: float
    group: int
    beat_start: Fraction
    beat_end: Fraction
    kind: str
    sym: object = None            # 对应的 JSymbol（点选音符修改时使用）
    lyric_x: float = 0.0          # 该音符歌词的中心 x（页面坐标，供行内歌词输入框定位）
    lyric_y: float = 0.0          # 该音符歌词首行的基线 y（页面坐标）
    lyric_y_map: dict = field(default_factory=dict)  # 多轨合并时 音轨号 -> 该轨歌词基线 y
    lyric_row_step: float = 0.0   # 多轨歌词行距（px）


@dataclass
class GroupInfo:
    name: str
    sources: list[int]
    start_page: int
    end_page: int


@dataclass
class LayoutResult:
    page_w: float
    page_h: float
    pages: list[list[Item]] = field(default_factory=list)
    symbols: list[SymBox] = field(default_factory=list)
    groups: list[GroupInfo] = field(default_factory=list)
    measure_handles: list[dict] = field(default_factory=list)
    symbols_by_page: dict[int, list[SymBox]] = field(init=False, repr=False)

    def __post_init__(self):
        self.symbols_by_page = {}
        for b in self.symbols:
            self.symbols_by_page.setdefault(b.page, []).append(b)


A4_W_MM, A4_H_MM = 210.0, 297.0
# 参考简谱《红豆词》实测：一行 3 小节时，每个小节平均约占版心宽度的 1/3（375px / 1128px ≈ 0.333）。
# 小节默认长度以此为基准：默认时值比例下，一个完整小节（任意拍号）的音符+间距总宽 ≈ 版心宽度 × 该比例。
REF_MEASURE_FRAC = 1.0 / 3.0
REF_NOTE_SPACING = 1.62               # 预设“经典”的基准音符间距（用于把“音符间距”滑杆作为倍率）


def _mm_to_px(mm: float) -> float:
    return mm / 25.4 * 96.0


class _LayoutEngine:
    def __init__(self, score: Score, lines: list[JLine], opts: RenderOptions, mode: str = "multi"):
        self.score = score
        self.jlines = lines
        self.o = opts
        self.mode = mode or "multi"
        # v2.7.5：新增“总谱模式”（score）：与合唱总谱一样多声部纵向对齐，
        # 但固定显示全部声部，不启用“按小节发声自动显隐声部”，适合普通乐器总谱。
        self.choir = (self.mode in ("choir", "score"))
        self.fixed_score = (self.mode == "score")
        # v2.7.7：单轨合并按“每条音轨固定占自己的声部行”排（不再按音高混排各轨）：
        # 先算每条音轨的最大同时发声数（复音和弦深度，至少 1 行），再按所选音轨顺序累加出各轨起始行。
        # 四声部合唱（每轨单音）→ 第 1/2/3/4 轨分别固定在 0/1/2/3 行；旋律 + 三音和弦伴奏 → 旋律 0 行、和弦 1..3 行。
        self._voice_lane_base: dict[int, float] = {}
        if self.mode == "single" and lines:
            _src_idx = list(getattr(lines[0], "source_indices", []) or [])
            if len(_src_idx) > 1:
                _lane = 0.0
                for _g in _src_idx:
                    self._voice_lane_base[int(_g)] = _lane
                    _lane += float(max(1, self._track_polyphony(int(_g))))
        self.content_x_off = 0.0   # 合唱总谱左侧括号/声部标签占用的缩进
        self.S = int(round(opts.font_size * 96.0 / 72.0))
        o = opts
        self.W = _mm_to_px(A4_W_MM)
        self.H = _mm_to_px(A4_H_MM)
        self.margin = _mm_to_px(o.page_margin_mm if o.page_margin_on else 16.0)
        self.margin_top = _mm_to_px(o.page_margin_top_mm if o.page_margin_on else 16.0)
        self.margin_bottom = _mm_to_px(o.page_margin_bottom_mm if o.page_margin_on else 14.0)
        self.line_spacing = float(o.line_spacing) if o.line_spacing_on else 1.0
        self.pad_m = self.S * 0.30           # 小节线与音符之间的留白（须在计算 Q 之前定义）

        sc = score
        self._has_score_marks = bool(getattr(sc, "repeat_start", None) or getattr(sc, "repeat_end", None)
                                     or getattr(sc, "voltas", None) or getattr(sc, "dynamics", None)
                                     or getattr(sc, "hairpins", None) or getattr(sc, "key_changes", None)
                                     or getattr(sc, "tempo_changes", None)
                                     or any(getattr(t, "dynamics", None) or getattr(t, "hairpins", None)
                                            for t in (getattr(sc, "tracks", None) or [])))
        self._has_key_changes = bool(getattr(sc, "key_changes", None))
        self.page_bg = o.page_bg
        self.note_color = o.note_color
        self.accent = o.accent_color
        self.muted = mix(o.note_color, o.page_bg, 0.42)
        self.faint = mix(o.note_color, o.page_bg, 0.78)

        S = self.S
        self.cap_h = 0.72 * S
        # ---- 按拍成比例的间距基准 -------------------------------------------------
        # 规则（默认 100% 时值间距）：一个“拍单位”音符的（音符+间距）长度 = 它细分出的两个音符长度之和：
        #   x/4 拍：四分 = 2 × 八分 = 4 × 十六分；  x/8 拍：八分 = 2 × 十六分 = 4 × 三十二分；以此类推。
        # 每小节默认目标宽度 = 版心宽度 × REF_MEASURE_FRAC（参考《红豆词》每小节约占版心 1/3）。
        try:
            _num, _den = float(getattr(score, "time_num", 4) or 4), float(getattr(score, "time_den", 4) or 4)
            if _num <= 0 or _den <= 0:
                raise ValueError
        except Exception:
            _num, _den = 4.0, 4.0
        self.measure_q = _num * 4.0 / _den          # 一个完整小节含多少个四分音符时值（4/4→4，3/8→1.5）
        self.measure_target = (self.W - 2 * self.margin) * REF_MEASURE_FRAC
        spacing_k = max(0.2, float(o.note_spacing if o.note_spacing_on else REF_NOTE_SPACING) / REF_NOTE_SPACING)
        # Q：默认一个四分音符的“音符+间距”周期；整小节绘制宽 = 2*pad_m + Q × measure_q = measure_target
        self.Q = max(8.0, (self.measure_target - 2 * self.pad_m) / self.measure_q * spacing_k)
        # 标准音符（拍单位）：x/4 拍为四分音符、x/8 拍为八分音符、x/2 拍为二分音符……
        # 时值间距只作用于非标准音符，标准音符的周期恒为 Q_std。
        self.std_q = Fraction(4, int(_den))         # 标准音符含多少个四分音符时值（4/4→1，3/8→1/2）
        self.Q_std = self.Q * float(self.std_q)
        self.slot = S * o.note_spacing
        self.slot_dash = self.Q
        self.min_slot = self.slot
        self.bar_w = max(1.3, S * 0.068)
        self.ul_thick = max(1.3, S * (o.underline_thickness if o.underline_on else 0.075))
        self.ul_first = 0.125 * S            # 第一条减时线距基线
        self.ul_gap = max(self.ul_thick + 0.085 * S, 0.16 * S)
        self.dot_d = max(3.0, S * 0.165 * (o.dot_size if o.dot_on else 1.0))
        self.dot_r = self.dot_d / 2.0
        self.dot_row = self.dot_d + max(1.5, S * 0.065)
        self.chord_step = S * 1.02
        # 终止线：左细线约 1.6px、右粗线约 2.8px、两线间距约 1.6px
        self.final_thin = 1.6                     # 左细线
        self.final_thick = 2.8                    # 右粗线
        self.final_gap = 1.6                      # 两线之间的间隙
        # 终止线预留区（从细线中心到行末右边界）：细线右半宽 + 两线白色间隙 + 粗线宽度，
        # 使粗线右缘恰好落在行末（页面右边界），且两线边缘之间的视觉间隙 = final_gap（约 1.6px）
        self.final_extra = self.final_thin / 2.0 + self.final_gap + self.final_thick

        self.title_px = int(round(S * 1.92))
        self.meta_px = max(13, int(round(S * 0.80)))
        self.small_px = max(9, int(round(S * 0.46)))
        self.track_px = max(12, int(round(S * 0.64)))
        self.acc_px = max(10, int(round(S * 0.60)))

        self.digit_family = o.font_family or "KaiTi"
        self.ui_family = o.font_family or "KaiTi"
        self._fm_cache: dict[tuple, QFontMetricsF] = {}
        self._dw: dict[str, float] = {}
        fm = self._fm(self.digit_family, S, False)
        for ch in "01234567#b":
            self._dw[ch] = fm.horizontalAdvance(ch)
        self._acc_w = {"": 0.0}
        for a in ("#", "b"):
            self._acc_w[a] = fm.horizontalAdvance(a) * 0.78
        # 浮标式升降号：缩小写在音符左上角（贴在数字左上方），不占间距、不占音符空间
        self.acc_float_px = max(8, int(round(S * 0.50)))
        self.acc_float_dy = 0.44 * S
        self.acc_glyph = {"#": "♯", "b": "♭"}
        self.acc_family = "Segoe UI Symbol"
        ffm = self._fm(self.ui_family, self.acc_float_px, False)
        self._acc_fw = {a: ffm.horizontalAdvance(a) for a in ("#", "b")}

        self.pages: list[list[Item]] = []
        self.symbols: list[SymBox] = []
        self.groups: list[GroupInfo] = []
        self.measure_handles: list[dict] = []
        self.page_idx = 0
        self.y = self.margin_top
        self._new_page_items()
        self.headers_done_pages: set[int] = set()

    # ------------------------------------------------------------------ 字体度量
    def _font(self, family: str, px: float, bold: bool = False) -> QFont:
        f = QFont(family or self.digit_family)
        f.setPixelSize(max(1, int(round(px))))
        f.setBold(bold)
        f.setHintingPreference(QFont.PreferNoHinting)
        return f

    def _fm(self, family: str, px: float, bold: bool = False) -> QFontMetricsF:
        key = (family, int(round(px)), bold)
        if key not in self._fm_cache:
            self._fm_cache[key] = QFontMetricsF(self._font(family, px, bold))
        return self._fm_cache[key]

    # ------------------------------------------------------------------ 页面管理
    def _new_page_items(self):
        self.pages.append([])
        self.page_idx = len(self.pages) - 1

    def _add(self, item: Item):
        self.pages[self.page_idx].append(item)

    def _add_quarter_note(self, x: float, y_base: float, px: float, color: str):
        """以 x 为左边界、y_base 为文字基线高度，矢量画一个四分音符 ♩。"""
        head_w = px * 0.78
        head_h = px * 0.56
        cx = x + head_w / 2.0 + px * 0.04
        cy = y_base - px * 0.10
        self._add(Item("ellipse", x=cx, y=cy, w=head_w, h=head_h, rot=-22.0, color=color))
        stem_x = cx + head_w / 2.0 - px * 0.07
        self._add(Item("line", x=stem_x, y=cy + px * 0.02, x2=stem_x, y2=y_base - px * 1.14,
                       width=max(1.3, px * 0.10), color=color, cap="round"))

    def _content_left(self) -> float:
        return self.margin + float(getattr(self, "content_x_off", 0.0) or 0.0)

    def _content_right(self) -> float:
        return self.W - self.margin

    def _content_width(self) -> float:
        return self.W - 2 * self.margin - float(getattr(self, "content_x_off", 0.0) or 0.0)

    def _content_bottom(self) -> float:
        return self.H - self.margin_bottom

    def _page_top_after_header(self) -> float:
        if self.page_idx == 0:
            return self.y
        # 后续页顶部：小号标题 running header
        if 0 not in self.headers_done_pages:
            pass
        title = (self.score.title or "").strip()
        top = self.margin_top * 0.72
        if title and self.o.show_title_block:
            self._add(Item("text", x=self.margin, y=top + self.small_px * 0.9, text=title,
                           size=self.small_px, color=self.muted, family=self.ui_family, align="left"))
        self.headers_done_pages.add(self.page_idx)
        return top + self.small_px * 2.4

    def _new_page(self):
        self._new_page_items()
        self._page_content_top = self._page_top_after_header()
        self.y = self._page_content_top

    # ------------------------------------------------------------------ 头部
    def _draw_first_header(self):
        """谱头：标题居中；调号（降/升号作上标浮标）+ 分数拍号在左；曲速在调号拍号下方；
        作者右对齐（可用 / 或换行分成多行）。谱头与音轨之间不画分隔线。"""
        o = self.o
        S = self.S
        x_l, x_r, cx = self.margin, self.W - self.margin, self.W / 2.0
        y = self.margin_top * 0.80
        if not o.show_title_block:
            self.y = y
            return
        title = (self.score.title or "").strip() or "未命名乐曲"
        tfm = self._fm(self.ui_family, self.title_px, True)
        y_title = y + tfm.ascent() * 0.98
        self._add(Item("text", x=cx, y=y_title, text=title, size=self.title_px, color=self.note_color,
                       family=self.ui_family, bold=True, align="center"))
        y_bottom = y_title + self.title_px * 0.20
        sub = (getattr(self.score, "subtitle", "") or "").strip()
        if sub:
            sub_px = max(13, int(round(S * 0.82)))
            y_sub = y_bottom + sub_px * 1.22
            self._add(Item("text", x=cx, y=y_sub, text=sub, size=sub_px, color=self.note_color,
                           family=self.ui_family, align="center"))
            y_bottom = y_sub + sub_px * 0.25

        author = (self.score.author or "").strip()
        mp = self.meta_px
        segs = [s.strip() for s in re.split(r"[/／\n]+", author) if s.strip()] if author else []

        if not o.show_meta:
            if segs:
                y_a = y_bottom + mp * 1.40
                for i, seg in enumerate(segs[:3]):
                    self._add(Item("text", x=x_r, y=y_a + i * mp * 1.36, text=seg, size=mp,
                                   color=self.note_color, family=self.ui_family, align="right"))
                y_bottom = y_a + (len(segs[:3]) - 1) * mp * 1.36 + mp * 0.30
            self.y = y_bottom + S * 0.80
            return

        # ---- 专业简谱谱头：标题 / 副标题居中，调号 + 分数拍号在左，曲速紧随其下，
        #      作者（词曲）右上右对齐；整个表头紧凑地压在第一行谱表上方。
        fm_key = self._fm(self.ui_family, mp, True)
        y0 = y_bottom + mp * 1.72
        txt = key_label(self.score.tonic, self.score.use_flats)      # 例如 1=bE / 1=#F / 1=C
        rest = txt[2:] if txt.startswith("1=") else txt
        acc = rest[0] if rest[:1] in ("b", "#") else ""
        letter = rest[1:] if acc else rest
        prefix = "1="
        x = x_l
        self._add(Item("text", x=x, y=y0, text=prefix, size=mp, color=self.note_color,
                       family=self.ui_family, bold=True, align="left"))
        x += fm_key.horizontalAdvance(prefix) + mp * 0.02
        if acc:
            acc_px = mp * 0.72
            acc_sym = {"#": "♯", "b": "♭"}.get(acc, acc)
            acc_w = self._fm(self.acc_family, acc_px, False).horizontalAdvance(acc_sym)
            self._add(Item("text", x=x, y=y0 - mp * 0.46, text=acc_sym, size=acc_px,
                           color=self.note_color, family=self.acc_family, bold=False, align="left"))
            x += acc_w + mp * 0.045
        self._add(Item("text", x=x, y=y0, text=letter, size=mp, color=self.note_color,
                       family=self.ui_family, bold=True, align="left"))
        x_key_end = x + fm_key.horizontalAdvance(letter)

        # 拍号：标准上下叠写的分数拍号，与调号同一视觉重心（分子 / 分数线 / 分母）
        ts_px = mp * 0.98
        tfm_ts = self._fm(self.ui_family, ts_px, True)
        num_s, den_s = str(self.score.time_num), str(self.score.time_den)
        bar_w_t = max(tfm_ts.horizontalAdvance(num_s), tfm_ts.horizontalAdvance(den_s)) * 1.14 + mp * 0.12
        bar_cx = x_key_end + mp * 1.02 + bar_w_t / 2.0
        bar_y = y0 - mp * 0.30
        cap_ts = tfm_ts.capHeight() or ts_px * 0.70
        self._add(Item("text", x=bar_cx, y=bar_y - mp * 0.16, text=num_s, size=ts_px, color=self.note_color,
                       family=self.ui_family, bold=True, align="center"))
        self._add(Item("line", x=bar_cx - bar_w_t / 2.0, y=bar_y, x2=bar_cx + bar_w_t / 2.0, y2=bar_y,
                       width=max(1.8, mp * 0.080), color=self.note_color, cap="flat"))
        self._add(Item("text", x=bar_cx, y=bar_y + mp * 0.14 + cap_ts, text=den_s, size=ts_px,
                       color=self.note_color, family=self.ui_family, bold=True, align="center"))

        # ---- 第二行：曲速（紧跟在调号/拍号正下方）
        #      数值速度画“♩ = 82”；文字速度描述（如“柔情的”“如歌的慢板”）只显示文字，不显示 ♩=
        y_tempo = y0 + mp * 1.52
        tempo_text = (getattr(self.score, "tempo_text", "") or "").strip()
        if tempo_text:
            tp_txt_px = max(11.5, mp * 0.96)
            self._add(Item("text", x=x_l, y=y_tempo, text=tempo_text, size=tp_txt_px,
                           color=self.note_color, family=self.ui_family, align="left"))
        else:
            tp_px = max(10.0, mp * 0.84)
            tp_glyph = tp_px * 1.02
            self._add_quarter_note(x_l, y_tempo, tp_glyph, self.note_color)
            fm_tp = self._fm(self.ui_family, tp_px, False)
            x_tp = x_l + tp_glyph * 1.04
            self._add(Item("text", x=x_tp, y=y_tempo, text="=", size=tp_px, color=self.note_color,
                           family=self.ui_family, align="left"))
            x_tp += fm_tp.horizontalAdvance("=") + tp_px * 0.22
            self._add(Item("text", x=x_tp, y=y_tempo, text=f"{self.score.bpm:g}", size=tp_px,
                           color=self.note_color, family=self.ui_family, align="left"))

        # ---- 作者：与调号/拍号同一行，右上右对齐，多行（“【清】曹雪芹 / 刘雪庵”）
        y_author_end = y0
        for i, seg in enumerate(segs[:3]):
            ya = y0 + i * mp * 1.38
            self._add(Item("text", x=x_r, y=ya, text=seg, size=mp * 0.98, color=self.note_color,
                           family=self.ui_family, align="right"))
            y_author_end = ya
        y_block_bottom = max(y_tempo + mp * 0.50, y_author_end + mp * 0.30)
        # 表头与第一行谱表之间保持紧凑而清晰的专业谱间距
        self.y = y_block_bottom + S * 0.76

    # ------------------------------------------------------------------ 小节预处理
    @staticmethod
    def _dur_weight(dur) -> float:
        """时值间距权重（简谱惯例）：四分=1，附点八分≈0.91，八分≈0.81，十六分≈0.68，三十二分≈0.59。"""
        try:
            d = float(dur)
        except Exception:
            d = 1.0
        if d <= 0:
            d = 1.0
        if d >= 1.0:
            f = 1.0 + 0.16 * math.log2(d)        # 二分 1.16、附点四分 1.09
        else:
            f = 0.36 + 0.64 * math.sqrt(d)
        return max(0.52, min(1.20, f))

    def _measure_entries(self, m: JMeasure) -> dict:
            """把一个小节拆成排版项。每个项只记录“墨迹宽度”（ink_w）与节奏时值，
            具体间距由 _shape_spacing 依所选间距模型统一计算（不再把长音符居中放进大槽里）。"""
            S = self.S
            o = self.o
            entries: list[dict] = []
            syms = m.symbols
            nsym = len(syms)
            last_rows = 1
            for idx, sym in enumerate(syms):
                e: dict = {"sym": sym}
                if sym.kind == "dash":
                    e["ink_w"] = S * 0.72
                    e["cx_off"] = e["ink_w"] / 2.0
                    e["content_w"] = e["ink_w"]
                    e["digit_area_w"] = e["ink_w"]
                    e["grace_w"] = 0.0
                    e["post_grace_w"] = 0.0
                    e["tones"] = []
                    e["n_rows"] = max(1, int(last_rows))
                    e["dur_r"] = 1.0
                    e["gap_r"] = 1.0
                    try:
                        e["beat"] = int(sym.start - m.start)
                    except Exception:
                        e["beat"] = 0
                    entries.append(e)
                    continue
                if sym.kind == "blank":
                    e["ink_w"] = 0.0
                    e["cx_off"] = 0.0
                    e["content_w"] = 0.0
                    e["digit_area_w"] = 0.0
                    e["grace_w"] = 0.0
                    e["post_grace_w"] = 0.0
                    e["tones"] = []
                    d = float(sym.dur) if sym.dur and sym.dur > 0 else 1.0
                    fd = 0
                    j = idx + 1
                    while j < nsym and syms[j].kind == "dash":
                        fd += 1
                        j += 1
                    d = max(0.0625, d - fd)
                    base_d = (d / 1.5) if sym.aug_dot else d
                    e["dur_r"] = max(0.02, d / float(self.std_q))
                    e["gap_r"] = max(0.02, base_d / float(self.std_q))
                    try:
                        e["beat"] = int(sym.start - m.start)
                    except Exception:
                        e["beat"] = 0
                    entries.append(e)
                    continue
                tones = []
                if sym.kind == "rest":
                    dw = self._dw["0"]
                    tones.append({"pitch": None, "digit": "0", "acc": "", "acc_w": 0.0, "dw": dw, "level": 0})
                else:
                    n = len(sym.pitches)
                    _hid = set(getattr(sym, "hidden_idx", None) or ())
                    _pg = int(getattr(sym, "primary_idx", -1))
                    _srcs = getattr(sym, "tone_src", None) or []
                    _tg_all = getattr(sym, "tone_glyph", None) or {}
                    for i, p in enumerate(sym.pitches):
                        # 升降号一律采用左上角浮标，零宽度：不占用间距与音符空间
                        acc_w = 0.0
                        dw = self._dw.get(str(p.digit), self._dw["0"])
                        _is_prim = False
                        if _pg >= 0 and i < len(_srcs):
                            for _g_p, _n_p in (_srcs[i] or []):
                                try:
                                    if int(_g_p) != _pg:
                                        continue
                                    _nt_p = self.score.tracks[int(_g_p)].notes[int(_n_p)]
                                    # 主声部“在本列真正新起音”的音占主旋律行；主声部在此前起音、一直延续的
                                    # 隐藏音也归属主旋律行（用于在本行画增时线 —）；
                                    # 主声部延续音被其他声部同音重新起音合并时，归入伴奏行，不占旋律行。
                                    if i in _hid:
                                        _is_prim = True
                                        break
                                    if (not getattr(_nt_p, "grace", False) and _nt_p.dur > 0
                                            and _nt_p.start == sym.start):
                                        _is_prim = True
                                        break
                                except Exception:
                                    continue
                        _owner_g = None
                        if i < len(_srcs) and _srcs[i]:
                            try:
                                _owner_g = int(_srcs[i][0][0])
                            except Exception:
                                _owner_g = None
                        _tg_i = _tg_all.get(i)
                        tones.append({"pitch": p, "digit": str(p.digit), "acc": p.acc, "acc_w": acc_w,
                                      "dw": dw, "level": n - 1 - i, "hidden": i in _hid,
                                      "primary": _is_prim, "track": _owner_g,
                                      "src": list(_srcs[i]) if i < len(_srcs) else [],
                                      "ul": (int(_tg_i[0]) if _tg_i else None),
                                      "dot": (bool(_tg_i[1]) if _tg_i else None)})
                content_w = max((t["acc_w"] + t["dw"]) for t in tones)
                digit_area_w = max(t["dw"] for t in tones)
                _gv_sym = getattr(sym, "glyph_dur", None)
                _merged_col = int(getattr(sym, "primary_idx", -1)) >= 0
                # 单轨合并：一列只是“时间网格”的一格（下一起音到来前的时值），横向间距必须按这格的真实拍长计算；
                # glyph_dur 是该列主声部音符自身（可能被伴奏截短）的记谱符形时值，只用于减时线/附点，
                # 不能再参与间距计算（否则四分音符会被按 1 拍、八分伴奏按 0.5 拍重复计权，时值间距失真）。
                if _merged_col:
                    d = float(sym.dur if sym.dur and sym.dur > 0 else 1.0)
                else:
                    d = float(_gv_sym if _gv_sym is not None else (sym.dur if sym.dur and sym.dur > 0 else 1.0))
                fd = 0
                j = idx + 1
                while j < nsym and syms[j].kind == "dash":
                    fd += 1
                    j += 1
                if sym.aug_dot and fd > 0 and d - fd < Fraction(3, 2):
                    fd = 0
                d = max(0.0625, d - fd)
                base_d = d if _merged_col else ((d / 1.5) if sym.aug_dot else d)
                _allg = list(sym.graces) if (sym.kind == "note" and sym.graces) else []
                _pre_g = [g for g in _allg if not getattr(g, "after", False)]
                _post_g = [g for g in _allg if getattr(g, "after", False)]
                grace_w = (len(_pre_g) * S * 0.46 + S * 0.12) if _pre_g else 0.0
                post_grace_w = (len(_post_g) * S * 0.46 + S * 0.10) if _post_g else 0.0
                # 附点紧跟前音：把附点宽度计入本列 ink_w（数字仍按数字中心对齐），
                # 这样附点与自己的数字只隔很小的空隙，而下一列从附点之后才开始留间距。
                dot_w = (self._dot_gap_px() + 2.0 * self.dot_r) if sym.aug_dot else 0.0
                e["ink_w"] = grace_w + content_w + dot_w + post_grace_w
                e["cx_off"] = grace_w + content_w / 2.0
                e["content_w"] = content_w
                e["digit_area_w"] = digit_area_w
                e["grace_w"] = grace_w
                e["post_grace_w"] = post_grace_w
                e["tones"] = tones
                e["tgroup"] = int(getattr(sym, "tuplet_group", 0) or 0)
                e["dur_r"] = max(0.02, d / float(self.std_q))
                e["gap_r"] = max(0.02, base_d / float(self.std_q))
                last_rows = max(1, len(tones))
                try:
                    e["beat"] = int(sym.start - m.start)
                except Exception:
                    e["beat"] = 0
                entries.append(e)
            for e in entries:
                e["gap_before"] = 0.0
            # 反复记号（||: / :||）需要比普通小节线多占约 0.5 个字号的横向空间来容纳粗细双线与冒号点，
            # 否则首音/尾音会压住反复记号的圆点；作为该小节首/尾留白的下限，所有间距/等宽规则都需尊重。
            _rep_extra = 0.50 * self.S
            _rs = set(getattr(self.score, "repeat_start", None) or set())
            _re = dict(getattr(self.score, "repeat_end", None) or {})
            _lead_min = self.pad_m + (_rep_extra if int(m.number) in _rs else 0.0)
            _trail_min = self.pad_m + (_rep_extra if int(m.number) in _re else 0.0)
            return {"measure": m, "entries": entries,
                    "width": _lead_min + _trail_min,
                    "has_final": False, "lead_gap": _lead_min, "trail_gap": _trail_min,
                    "lead_min": _lead_min, "trail_min": _trail_min,
                    "mode": "reference", "shaped": False}

    def _track_polyphony(self, g: int) -> int:
        """音轨 g 的最大同时发声音符数（复音/和弦深度；跨音轨不合并计算），供单轨合并分配固定声部行。"""
        try:
            tr = self.score.tracks[int(g)]
        except Exception:
            return 1
        evs: list[tuple] = []
        for nt in (getattr(tr, "notes", None) or []):
            try:
                if getattr(nt, "grace", False) or nt.dur is None or nt.dur <= 0:
                    continue
                evs.append((nt.start, 1))
                evs.append((nt.end, -1))
            except Exception:
                continue
        if not evs:
            return 1
        # 同一时刻先处理结束（-1）再处理开始（+1）：前音到后音无缝衔接不算同时发声
        evs.sort(key=lambda e: (e[0], e[1]))
        cur = best = 0
        for _t, d in evs:
            cur += d
            if cur > best:
                best = cur
        return max(1, best)

    def _assign_vertical_shifts(self, system: list[dict]):
        """为每个音符列内的各音分配竖向行位（可含半行等小数行），保证接续延音的音保持上一列的
        精确行高（延音弧线全部水平连到同音），新进入的非延音音（如旋律音）插在相邻延音和弦音之间：
        行位按音高顺序排列，若插在两个相隔一行的和弦音之间则落在半行处（本行 chord_step 会自动加大
        以容纳半行间距），而不是把整列和弦推上/推下去导致延音线斜跨到别的数字行。"""
        prev_note = None
        for me in system:
            for e in me["entries"]:
                e["vshift"] = 0
                sym: JSymbol = e["sym"]
                if sym.kind != "note":
                    continue
                tones = e.get("tones") or []
                n = len(tones)
                if int(getattr(sym, "primary_idx", -1)) >= 0:
                    # 单轨合并：每条音轨固定占自己的声部行（按所选音轨顺序自上而下；复音轨的和弦音
                    # 在本轨占用的一段行内按音高从高到低排列）。各声部行不随音高交叉而互换，
                    # 保证每一轨的时值、增时线与减时线都能在自己的行里完整读取。
                    _groups: dict[int, list[int]] = {}
                    for i, t in enumerate(tones):
                        _tg_g = t.get("track")
                        if _tg_g is None:
                            _s0 = t.get("src") or []
                            try:
                                _tg_g = int(_s0[0][0]) if _s0 else -1
                            except Exception:
                                _tg_g = -1
                        _groups.setdefault(int(_tg_g), []).append(i)
                    levels = [0.0] * n
                    for _tg_g, _idxs in _groups.items():
                        _idxs.sort(key=lambda i: -tones[i].get("pitch").midi)
                        _b0 = float(self._voice_lane_base.get(int(_tg_g), 0.0))
                        for k, i in enumerate(_idxs):
                            levels[i] = _b0 + float(k)
                    for t, lv in zip(tones, levels):
                        t["vlevel"] = float(lv)
                    e["vlevel_list"] = [float(x) for x in levels]
                    prev_note = e
                    continue
                natural = [float(t.get("level", 0)) for t in tones]
                anchors: dict[int, float] = {}
                if prev_note is not None and n > 0:
                    p_out = self._tie_idx(prev_note["sym"], "tie_out")
                    c_in = self._tie_idx(sym, "tie_in")
                    if p_out and c_in:
                        for pti, pt in enumerate(prev_note.get("tones") or []):
                            if pti not in p_out:
                                continue
                            pp = pt.get("pitch")
                            if pp is None:
                                continue
                            for cti, ct in enumerate(tones):
                                if cti not in c_in:
                                    continue
                                cp = ct.get("pitch")
                                if cp is not None and cp.midi == pp.midi:
                                    anchors[cti] = float(pt.get("vlevel", pt.get("level", 0)))
                                    break
                if not anchors:
                    levels = natural
                else:
                    levels = [None] * n  # type: ignore[list-item]
                    for ai, lv in anchors.items():
                        levels[ai] = lv
                    aids = sorted(anchors)
                    # 低于最低锚点的音：向下按自然行距递推
                    a0 = aids[0]
                    for i in range(a0 - 1, -1, -1):
                        levels[i] = float(levels[a0]) + (a0 - i)
                    # 两个锚点之间：按音高顺序均匀插值
                    for ai_lo, ai_hi in zip(aids, aids[1:]):
                        k = ai_hi - ai_lo - 1
                        if k <= 0:
                            continue
                        lv_lo = float(levels[ai_lo])
                        lv_hi = float(levels[ai_hi])
                        step_gap = (lv_lo - lv_hi) / (k + 1.0)
                        for j in range(1, k + 1):
                            levels[ai_lo + j] = lv_lo - j * step_gap
                    # 高于最高锚点的音：向上按自然行距递推
                    ak = aids[-1]
                    for i in range(ak + 1, n):
                        levels[i] = float(levels[ak]) - (i - ak)
                for t, lv in zip(tones, levels):
                    t["vlevel"] = float(lv)
                e["vlevel_list"] = [float(x) for x in levels]
                prev_note = e

    def _line_metrics(self, measures_entries: list[dict]) -> dict:
        rows_up = rows_down = rows_ul = chord_depth = 0
        min_level = max_level = 0.0
        min_gap = 1.0
        levels_set: set[float] = {0.0}
        lyric_track_set: set[int] = set()
        has_tie = False
        has_grace = False
        has_tuplet = False
        has_lyric = False
        has_accent = False
        has_fermata = False
        has_breath = False
        has_ornament = False
        verse_counts: dict[int, int] = {}
        for me in measures_entries:
            for e in me["entries"]:
                sym: JSymbol = e["sym"]
                if getattr(sym, "accent", False):
                    has_accent = True
                if getattr(sym, "fermata", False):
                    has_fermata = True
                if getattr(sym, "breath", False):
                    has_breath = True
                if getattr(sym, "ornaments", None):
                    has_ornament = True
                if getattr(sym, "tuplet_group", 0):
                    has_tuplet = True
                if sym.kind != "blank":
                    _ul_row = min(sym.underlines, 4)
                    for _t_ul in (e.get("tones") or []):
                        if _t_ul.get("hidden"):
                            continue
                        _uv = _t_ul.get("ul")
                        if _uv is not None:
                            _ul_row = max(_ul_row, min(int(_uv), 4))
                    rows_ul = max(rows_ul, _ul_row)
                if sym.kind == "note":
                    for p in sym.pitches:
                        rows_up = max(rows_up, min(max(0, p.octave), 4))
                        rows_down = max(rows_down, min(max(0, -p.octave), 4))
                    lvs = [float(t.get("vlevel", t.get("level", 0))) for t in (e.get("tones") or [])]
                    for lv in lvs:
                        levels_set.add(round(lv, 4))
                        if lv < min_level:
                            min_level = lv
                        if lv > max_level:
                            max_level = lv
                    if len(lvs) >= 2:
                        sl = sorted(lvs)
                        for a_, b_ in zip(sl, sl[1:]):
                            dlt = b_ - a_
                            if dlt > 1e-6 and dlt < min_gap:
                                min_gap = dlt
                    chord_depth = max(chord_depth, min(max(0, len(sym.pitches) - 1), 4))
                _hidm = set(getattr(sym, "hidden_idx", None) or ())
                if ((sym.tie_in and (set(sym.tie_in_idx or ()) - _hidm))
                        or (sym.tie_out and (set(sym.tie_out_idx or ()) - _hidm))
                        or (sym.tie_in and not sym.tie_in_idx and not _hidm)
                        or (sym.tie_out and not sym.tie_out_idx and not _hidm)):
                    has_tie = True
                if getattr(sym, "graces", None):
                    has_grace = True
                if sym.kind == "note":
                    lbt = getattr(sym, "lyrics_by_track", None) or {}
                    lvt = getattr(sym, "verse_lyrics_by_track", None) or {}
                    got_map = False
                    for lti, ltxt in lbt.items():
                        lti = int(lti)
                        verses = lvt.get(lti) or lvt.get(str(lti)) or [ltxt or ""]
                        nz = 0
                        for vv, vt in enumerate(verses):
                            if vt:
                                nz = max(nz, vv + 1)
                        if ltxt or nz:
                            lyric_track_set.add(lti)
                            has_lyric = True
                            got_map = True
                            verse_counts[lti] = max(verse_counts.get(lti, 1), max(1, nz))
                    if not got_map and getattr(sym, "lyric", ""):
                        lyric_track_set.add(-1)
                        has_lyric = True
                        verse_counts[-1] = max(verse_counts.get(-1, 1), 1)
        chord_up = max(0.0, -min_level)
        chord_depth = max(0.0, max_level)
        # 非均匀行距映射：整数行之间用正常和弦行距；半行/小数行只压缩在需要的两行之间，
        # 既保证小数行仍有完整数字高度，又不会把整行所有和弦行一起撑得很高（避免多出空白或翻页）
        ul_block0 = (self.ul_first + (rows_ul - 1) * self.ul_gap + self.ul_thick) if rows_ul else (0.02 * self.S)
        dot_down0 = (0.07 * self.S + 2.0 * self.dot_r + (rows_down - 1) * self.dot_row) if rows_down else 0.0
        need_row = self.cap_h + ul_block0 + dot_down0 + 0.16 * self.S
        normal_gap = max(self.S * 1.06, need_row)
        if has_tie and (chord_depth > 0 or chord_up > 0):
            normal_gap = max(normal_gap, need_row + 0.34 * self.S)
        lv_sorted = sorted(levels_set)
        row_offsets: dict[float, float] = {}
        if not lv_sorted:
            row_offsets = {0.0: 0.0}
        elif len(lv_sorted) == 1:
            row_offsets = {lv_sorted[0]: 0.0}
        else:
            offs = [0.0]
            for a_, b_ in zip(lv_sorted, lv_sorted[1:]):
                dlt = b_ - a_
                gap_px = max(normal_gap * dlt, need_row) if dlt > 1e-6 else normal_gap
                offs.append(offs[-1] + gap_px)
            if 0.0 in lv_sorted:
                base_off = offs[lv_sorted.index(0.0)]
            elif lv_sorted[0] > 0.0:
                base_off = offs[0] - lv_sorted[0] * normal_gap
            else:
                base_off = offs[-1] + (0.0 - lv_sorted[-1]) * normal_gap
            row_offsets = {lv: off - base_off for lv, off in zip(lv_sorted, offs)}
        row_up_px = max(0.0, -min(row_offsets.values()))
        row_down_px = max(0.0, max(row_offsets.values()))
        lyric_tracks = sorted(lyric_track_set) if has_lyric else []
        lyric_row_count = sum(max(1, int(verse_counts.get(t, 1) or 1)) for t in lyric_tracks) if has_lyric else 0
        return dict(rows_up=rows_up, rows_down=rows_down, rows_ul=rows_ul,
                    chord_up=chord_up, chord_depth=chord_depth,
                    level_gap=min_gap, normal_gap=normal_gap,
                    row_offsets=row_offsets, row_up_px=row_up_px, row_down_px=row_down_px,
                    lyric_tracks=lyric_tracks, lyric_row_count=lyric_row_count,
                    lyric_verse_counts=verse_counts,
                    has_tie=has_tie, has_grace=has_grace,
                    has_accent=has_accent, has_fermata=has_fermata, has_breath=has_breath,
                    has_ornament=has_ornament,
                    has_tuplet=has_tuplet, has_lyric=has_lyric)

    def _vertical_metrics(self, lm: dict) -> dict:
        """按行（system）独立计算上下留白，保证每一行的减时线、八度点都画在本行自己音符的附近。"""
        S = self.S
        rows_up, rows_down, rows_ul = lm["rows_up"], lm["rows_down"], lm["rows_ul"]
        chord_depth = lm["chord_depth"]
        chord_up = int(lm.get("chord_up", 0) or 0)
        ul_block = (self.ul_first + (rows_ul - 1) * self.ul_gap + self.ul_thick) if rows_ul else (0.02 * S)
        dot_up_ext = (0.07 * S + 2.0 * self.dot_r + (rows_up - 1) * self.dot_row) if rows_up else 0.0
        dot_down_tail = (0.07 * S + 2.0 * self.dot_r + (rows_down - 1) * self.dot_row) if rows_down else 0.0
        # 和弦上下两行数字之间的步距：要容纳上行数字自身的减时线与低八度点，避免标号挤进下一行；
        # 有连音线时再留出空间，让每个和弦音的连线都能单独画在自己那一行上方。
        need_row = self.cap_h + ul_block + dot_down_tail + 0.16 * S
        chord_step = float(lm.get("normal_gap", 0.0) or 0.0)
        if chord_step <= 0.0:
            chord_step = max(S * 1.06, need_row)
            if lm["has_tie"] and (chord_depth > 0 or chord_up > 0):
                chord_step = max(chord_step, need_row + 0.34 * S)
        row_up_px = float(lm.get("row_up_px", chord_up * chord_step) or 0.0)
        row_down_px = float(lm.get("row_down_px", chord_depth * chord_step) or 0.0)
        top_ext = self.cap_h + (dot_up_ext + 0.02 * S if rows_up else 0.0) + row_up_px
        if lm.get("has_grace"):
            top_ext = max(top_ext, 1.52 * S)   # 给主音左上/右上方的倚音（小音符）留出空间
        if lm.get("has_tuplet"):
            top_ext += 1.06 * S                # 连音弧线（弧度加大、数字居中穿弧）标在音符/八度点上方
        if lm.get("has_accent"):
            top_ext += 0.46 * S
        if lm.get("has_ornament"):
            top_ext += 0.72 * S                # 装饰音（波音/颤音/回音/滑音）标在音符上方
        if lm.get("has_fermata"):
            top_ext += 0.72 * S
        if lm.get("has_breath"):
            top_ext += 0.10 * S
        # 小节级专业记号（反复房子/力度/渐变/转调/速度）画在行上方，需要额外留白
        mark_extra = 0.0
        if self._has_score_marks:
            mark_extra = 1.18 * S
            if getattr(self.score, "voltas", None):
                mark_extra = 1.70 * S
            if self._has_key_changes:
                mark_extra = 2.26 * S
        tie_space = 0.58 * S if lm["has_tie"] else 0.0
        above = top_ext + tie_space + mark_extra + 0.05 * S
        below_tone = ul_block + dot_down_tail
        # v2.7.4：按参考谱放大歌词字号（中文视觉高度≈数字字高）、拉开与减时线/小节线的距离，
        # 多段歌词行距也相应放宽；小节线底部统一留出 0.50S，与歌词首行之间保持清晰空隙。
        lyric_px = max(12.0, S * 0.80)
        lyric_row_step = lyric_px * 1.42
        lyr_rows = max(1, int(lm.get("lyric_row_count", 1) or 1))
        lyric_gap_top = 0.68 * S
        lyric_space = (lyric_gap_top + lyric_px * 0.86 + (lyr_rows - 1) * lyric_row_step
                       + 0.26 * lyric_px) if lm.get("has_lyric") else 0.0
        below = row_down_px + below_tone + lyric_space + 0.05 * S
        return dict(above=above, below=below, ul_block=ul_block, dot_up_ext=dot_up_ext,
                    dot_down_tail=dot_down_tail, chord_step=chord_step, top_ext=top_ext,
                    below_tone=below_tone, tie_space=tie_space, lyric_px=lyric_px,
                    lyric_gap_top=lyric_gap_top,
                    lyric_space=lyric_space, chord_up=chord_up, chord_depth=chord_depth,
                    lyric_tracks=list(lm.get("lyric_tracks") or []),
                    lyric_verse_counts=dict(lm.get("lyric_verse_counts") or {}),
                    lyric_row_count=lyr_rows, lyric_row_step=lyric_row_step,
                    row_offsets=dict(lm.get("row_offsets") or {}),
                    row_up_px=row_up_px, row_down_px=row_down_px)

    def _barline_extent(self, y_base: float, lm: dict, vm: dict) -> tuple[float, float]:
        """v2.7.4 专业小节线高度：普通行约 2.2 倍字高（上下留足空间），含八度点/减时线时
        继续包住这些记号并保留同等呼吸空隙；同一声部内统一高度。"""
        S = self.S
        rows_up = int(lm.get("rows_up", 0) or 0)
        dot_up_ext = float(vm.get("dot_up_ext", 0.0) or 0.0)
        row_up_px = float(vm.get("row_up_px", 0.0) or 0.0)
        row_down_px = float(vm.get("row_down_px", 0.0) or 0.0)
        top_pad = max(0.34 * S, dot_up_ext + 0.10 * S) if rows_up else 0.34 * S
        bar_top = y_base - row_up_px - self.cap_h - top_pad
        bar_bottom = (y_base + row_down_px + float(vm.get("below_tone", 0.0) or 0.0)
                      + 0.50 * S)
        return bar_top, bar_bottom

    def _verse_number_marks(self) -> set:
        """返回需要显示 “1. / 2.” 段号的 (音轨号, 段号, 起始拍) 集合：
        仅对同一音轨拥有 2 段及以上歌词的情况，在每段第一个有歌词的音符处标注段号。"""
        cache = getattr(self, "_verse_num_cache", None)
        if cache is not None and cache[0] is self.score:
            return cache[1]
        marks: set = set()
        for gi, tr in enumerate(self.score.tracks):
            max_v = 0
            for nt in tr.notes:
                if getattr(nt, "grace", False) or nt.dur <= 0:
                    continue
                try:
                    max_v = max(max_v, len(nt.all_lyrics()))
                except Exception:
                    max_v = max(max_v, 1)
            if max_v < 2:
                continue
            for v in range(max_v):
                starts = [nt.start for nt in tr.notes
                          if not getattr(nt, "grace", False) and nt.dur > 0
                          and nt.lyric_for_verse(v)]
                if starts:
                    marks.add((gi, v, min(starts)))
        self._verse_num_cache = (self.score, marks)
        return marks

    # ------------------------------------------------------------------ 主流程
    def run(self) -> LayoutResult:
        self._draw_first_header()
        # 记录本页正文起始 y（页面顶部的谱头/running header 之后），供合唱总谱分页判断
        # 是否已经位于页面顶部，避免把第一页误判为“已在页顶”而永远不换页。
        self._page_content_top = self.y
        if not self.jlines:
            self._draw_empty_state()
        elif self.choir:
            self._layout_choir()
        else:
            for gi, jline in enumerate(self.jlines):
                self._layout_line(gi, jline)
        self._draw_footers()
        res = LayoutResult(page_w=self.W, page_h=self.H, pages=self.pages, symbols=self.symbols,
                           groups=self.groups, measure_handles=list(self.measure_handles))
        return res

    def _draw_empty_state(self):
        S = self.S
        cx = self.W / 2
        cy = self.H * 0.42
        self._add(Item("text", x=cx, y=cy, text="♫", size=S * 4, color=self.faint, family="Segoe UI Symbol",
                       align="center"))
        self._add(Item("text", x=cx, y=cy + S * 3.2, text="打开一个 MIDI 文件，或导入图片 / 简谱文本开始",
                       size=max(13, S * 0.72), color=self.muted, family=self.ui_family, align="center"))
        self._add(Item("text", x=cx, y=cy + S * 4.6, text="支持多轨选择、单轨/多轨简谱输出、预览与系统音源播放",
                       size=max(11, S * 0.56), color=self.muted, family=self.ui_family, align="center"))

    def _marks_for_sources(self, sources, attr: str) -> dict:
        """取一组音轨（合并行）的力度/渐强记号；按音轨分别记录，避免第 2 音轨的记号跑到第一轨上方。
        兼容旧数据：所有 Track 都没有该字段时退回 Score 上的全局字典。"""
        tracks = getattr(self.score, "tracks", None) or []
        any_track = any(bool(getattr(t, attr, None)) for t in tracks)
        if not any_track:
            return dict(getattr(self.score, attr, None) or {})
        out: dict = {}
        srcs = list(sources or [])
        if not srcs and tracks:
            srcs = [len(tracks) - 1]
        for si in srcs:
            if not (0 <= si < len(tracks)):
                continue
            tm = dict(getattr(tracks[si], attr, None) or {})
            if si == 0:
                for k, v in (getattr(self.score, attr, None) or {}).items():
                    tm.setdefault(k, v)
            for k, v in tm.items():
                out.setdefault(k, v)
        return out

    def _layout_line(self, gi: int, jline: JLine):
        o = self.o
        S = self.S
        group = GroupInfo(name=jline.name, sources=list(jline.source_indices), start_page=self.page_idx,
                          end_page=self.page_idx)
        self.groups.append(group)

        # 声部标题：只有多音轨时才标注音轨名，单音轨不标
        multi_track = len(self.jlines) > 1
        if o.show_track_names and multi_track and (jline.name or "").strip():
            head_h = self.track_px * 2.35
            if self.y + head_h + S * 5 > self._content_bottom():
                self._new_page()
            self._draw_track_header(jline.name, group_index=gi)
            group.start_page = self.page_idx

        if not jline.measures:
            return
        # 终止线前的最后一小节若时值不足，用休止符 0 补足到完整小节长度
        src_measures = list(jline.measures)
        if o.pad_last_measure:
            src_measures[-1] = self._pad_last_measure(src_measures[-1])
        measures_entries = [self._measure_entries(m) for m in src_measures]
        measures_entries[-1]["has_final"] = True
        # 按“排版规则”的拖动顺序依次执行小节级规则（越靠前优先级越高）
        fixed = int(o.measures_per_line or 0) > 0
        def _ensure_shaped():
            if not measures_entries[0].get("shaped"):
                self._shape_spacing(measures_entries)
        def _run_width_rule(rid):
            if rid == "fix_measure" and o.fix_measure_on:
                _ensure_shaped(); self._fix_measure_length(measures_entries)
            elif rid == "balance" and o.balance_measures:
                _ensure_shaped(); self._balance_measures(measures_entries)
            elif rid == "manual_stretch" and o.manual_stretch_on:
                _ensure_shaped(); self._apply_manual_stretch(measures_entries)
            elif rid == "sym_edges" and o.symmetric_edges:
                _ensure_shaped(); self._apply_symmetric_edges(measures_entries)
            elif rid == "fit" and o.auto_fit:
                _ensure_shaped(); self._fit_measures(measures_entries)
        for rid in o.rule_order():
            if rid == "spacing_model" and o.spacing_model_on:
                self._shape_spacing(measures_entries)
            elif rid in ("fix_measure", "balance", "manual_stretch", "sym_edges", "fit"):
                _run_width_rule(rid)
        if not measures_entries[0].get("shaped"):
            self._shape_spacing(measures_entries)
            for rid in ("fix_measure", "balance", "manual_stretch", "sym_edges", "fit"):
                if rid in o.rule_order():
                    _run_width_rule(rid)
        # v2.7.4：前奏括号在行内小节线处收尾时，为该小节首尾多留一点呼吸空间，保证右括号不贴小节线
        _tr_src = jline.source_indices[0] if jline.source_indices else -1
        if 0 <= _tr_src < len(self.score.tracks):
            self._reserve_phrase_paren_room(measures_entries, self.score.tracks[_tr_src])

        systems = self._group_systems(measures_entries)
        line_heads: list[dict] = []
        for si, system in enumerate(systems):
            is_last_system = (si == len(systems) - 1)
            # 和弦叠写 / 多轨合并：让带延音线的同音高在各列保持同一水平行，延音弧线不再斜跨到别的数字行
            self._assign_vertical_shifts(system)
            # 每一行（system）单独计算减时线 / 八度点 / 和弦所需的上下空间
            lm = self._line_metrics(system)
            vm = self._vertical_metrics(lm)
            self._lm, self._vm = lm, vm
            need = vm["above"] + vm["below"]
            if self.y + need > self._content_bottom():
                self._new_page()
            self._place_system(gi, system, is_last_system, si, line_heads, lm, vm,
                               mark_sources=list(jline.source_indices))
            group.end_page = self.page_idx
        self._draw_ties(line_heads)

    # ------------------------------------------------------------------ 合唱总谱（多轨纵向对齐成一个系统）
    @staticmethod
    def _choir_voice_label(name: str, idx: int) -> str:
        n = (name or "").strip()
        low = n.lower()
        pairs = [("女高", "S."), ("女低", "A."), ("男高", "T."), ("男低", "B."),
                 ("soprano", "S."), ("alto", "A."), ("tenor", "T."), ("bass", "B."),
                 ("高音", "S."), ("中音", "A."), ("低音", "B.")]
        for k, v in pairs:
            if k in low:
                return v
        return n or f"V{idx + 1}"

    @staticmethod
    def _paren_gap_protect(me: dict, key: str) -> float:
        """前奏括号为该小节 lead/trail 预留的“不可压缩净空”像素数（key 为 'lead' 或 'trail'）。"""
        try:
            p = float(me.get(key + "_protect", 0.0) or 0.0)
            g = float(me.get(key + "_gap", 0.0) or 0.0)
        except Exception:
            return 0.0
        return max(0.0, min(p, g))

    def _phrase_paren_clearances(self, mnum: int, is_start: bool) -> float:
        """括号所在小节线一侧需要避开的实际占位宽度。
        反复线在 xx 一侧还带有细线 + 两个圆点（共约 0.44S 墨迹），因此反复处给到 0.86S，
        让括号曲线外缘与圆点之间仍有约 0.4S 的清晰呼吸空隙；普通小节线 0.24S。"""
        S = self.S
        if is_start:
            rs = set(getattr(self.score, "repeat_start", None) or set())
            return 0.86 * S if mnum in rs else 0.24 * S
        re_map = dict(getattr(self.score, "repeat_end", None) or {})
        return 0.86 * S if mnum in re_map else 0.24 * S

    def _reserve_phrase_paren_room(self, mes: list[dict], tr: Track):
        """v2.7.5：为每段前奏括号的起始小节与结束小节分别预留左右留白，
        让左右括号与普通小节线、反复线（双线+圆点）、终止线之间都保持清晰的呼吸空隙；
        既避免起点压在起始小节线上，也避免终点压线。"""
        ranges = []
        for rng in (getattr(tr, "paren_ranges", None) or []):
            try:
                rs, re = Fraction(rng[0]), Fraction(rng[1])
            except Exception:
                continue
            if re > rs:
                ranges.append((rs, re))
        if not ranges:
            return
        mlen = self.score.measure_len
        if mlen <= 0:
            return
        S = self.S
        pw = max(2.2, 0.16 * S)       # 括号最大半宽（与 _draw_phrase_paren 保持一致）
        bulge = 1.30 * pw             # 括号弧最外缘到尖端的距离
        lead_need: dict[int, float] = {}
        trail_need: dict[int, float] = {}
        lead_prot: dict[int, float] = {}
        trail_prot: dict[int, float] = {}
        for rs, re in ranges:
            # 起始小节：x_tip = x_first - 0.30S，最外缘 = x_tip - bulge
            ms = int(rs // mlen) + 1
            clear_l = self._phrase_paren_clearances(ms, True)
            need_l = 0.30 * S + bulge + clear_l + 0.06 * S
            lead_need[ms] = max(lead_need.get(ms, 0.0), need_l)
            # 行宽压缩时，这部分（括号弧宽 + 距小节线净空）不参与缩放，保证括号不因压缩又贴回小节线
            lead_prot[ms] = max(lead_prot.get(ms, 0.0), bulge + clear_l + 0.06 * S)
            # 结束小节：若在拍点小节线处结束，属前一拍所在小节；否则属当前小节
            if re % mlen == 0:
                me_num = int(re // mlen)
            else:
                me_num = int(re // mlen) + 1
            clear_r = self._phrase_paren_clearances(me_num, False)
            need_t = 0.26 * S + bulge + clear_r + 0.06 * S
            trail_need[me_num] = max(trail_need.get(me_num, 0.0), need_t)
            trail_prot[me_num] = max(trail_prot.get(me_num, 0.0), bulge + clear_r + 0.06 * S)
        for me in mes:
            try:
                mnum = int(me["measure"].number)
            except Exception:
                continue
            nl = lead_need.get(mnum)
            nt = trail_need.get(mnum)
            if nl is None and nt is None:
                continue
            lead = float(me.get("lead_gap", self.pad_m) or self.pad_m)
            trail = float(me.get("trail_gap", self.pad_m) or self.pad_m)
            new_l = max(lead, nl) if nl is not None else lead
            new_t = max(trail, nt) if nt is not None else trail
            if nl is not None:
                me["lead_protect"] = max(float(me.get("lead_protect", 0.0) or 0.0), lead_prot.get(mnum, 0.0))
            if nt is not None:
                me["trail_protect"] = max(float(me.get("trail_protect", 0.0) or 0.0), trail_prot.get(mnum, 0.0))
            dl, dt = new_l - lead, new_t - trail
            if dl <= 1e-6 and dt <= 1e-6:
                continue
            me["lead_gap"] = new_l
            me["trail_gap"] = new_t
            me["lead_min"] = max(float(me.get("lead_min", self.pad_m) or self.pad_m), new_l)
            me["trail_min"] = max(float(me.get("trail_min", self.pad_m) or self.pad_m), new_t)
            me["width"] = float(me.get("width", 0.0)) + dl + dt
            me["outer_w"] = float(me.get("outer_w", me["width"])) + dl + dt

    def _choir_shape_measures(self, mes: list[dict]):
        """按当前排版规则为一组小节建立间距（与单行路径同一套规则，只是不进行换行）。"""
        o = self.o
        self._shape_spacing(mes)
        for rid in o.rule_order():
            if rid == "spacing_model":
                if o.spacing_model_on:
                    self._shape_spacing(mes)
            elif rid == "fix_measure" and o.fix_measure_on:
                self._fix_measure_length(mes)
            elif rid == "balance" and o.balance_measures:
                self._balance_measures(mes)
            elif rid == "manual_stretch" and o.manual_stretch_on:
                self._apply_manual_stretch(mes)
            elif rid == "sym_edges" and o.symmetric_edges:
                self._apply_symmetric_edges(mes)
            elif rid == "fit" and o.auto_fit:
                self._fit_measures(mes)
        # 手工拉伸规则可能位于自定义排序中 spacing_model 之前/之后，这里补一次保证生效
        if o.manual_stretch_on and (getattr(o, "manual_measure_w", None) or {}):
            self._apply_manual_stretch(mes)
        self._refresh_widths(mes)

    def _choir_measure_activity(self, nm: int) -> list[set[int]]:
        """v2.7.4：按“MIDI 音轨在某小节是否有发声音符”计算显隐集合。

        与音轨数据无关，只决定合唱总谱在每个系统显示哪些谱表：齐唱/单轨段只显示有音符的那一条，
        其他轨在该时间段没有音符就不显示；从某小节起多条声部进入（如男高 I/II、男低）时，
        该小节起自动显示多条分轨。休止符 0 不是音符事件，整小节无发声音符的音轨在该小节隐藏。
        """
        mlen = self.score.measure_len
        act: list[set[int]] = [set() for _ in range(max(0, nm))]
        if mlen <= 0 or nm <= 0:
            return act
        for li, jl in enumerate(self.jlines):
            for si in (jl.source_indices or []):
                if not (0 <= si < len(self.score.tracks)):
                    continue
                tr = self.score.tracks[si]
                for nt in tr.notes:
                    if getattr(nt, "grace", False) or nt.dur <= 0:
                        continue
                    st, en = nt.start, nt.end
                    if en <= st:
                        continue
                    try:
                        mi = max(0, int(st // mlen))
                    except Exception:
                        mi = 0
                    while mi < nm and mi * mlen < en:
                        if (mi + 1) * mlen > st:
                            act[mi].add(li)
                        mi += 1
        # 全静音小节（所有轨都无音符）：沿用相邻有效声部集合，避免排出没有谱表的空白系统
        eff: list[set[int]] = [set() for _ in range(nm)]
        first_nonempty = next((set(s) for s in act if s), set())
        prev = set(first_nonempty)
        for mi in range(nm):
            if act[mi]:
                prev = set(act[mi])
                eff[mi] = set(prev)
            else:
                eff[mi] = set(prev) if prev else set(first_nonempty)
        if not any(eff) and self.jlines:
            for mi in range(nm):
                eff[mi] = set(range(len(self.jlines)))
        return eff

    def _group_choir_systems(self, weights: list[float], eff_active: list[set[int]],
                             indent: float) -> list[tuple[list[int], tuple[int, ...]]]:
        """按小节宽度 + 活跃声部集合划分合唱系统：声部集合变化处强制换行，
        使“齐唱单轨段”和“多声部分轨段”各自从完整的新行开始（与图1 总谱一致）。"""
        o = self.o
        full_w = self.W - 2.0 * self.margin
        fixed = int(o.measures_per_line or 0)
        systems: list[tuple[list[int], tuple[int, ...]]] = []
        cur: list[int] = []
        cur_set: tuple[int, ...] = ()
        cur_w = 0.0
        for mi, w in enumerate(weights):
            aset = tuple(sorted(eff_active[mi] if mi < len(eff_active) else set()))
            limit = (full_w - indent) if len(aset) >= 2 else full_w
            need_break = False
            if cur:
                if aset != cur_set:
                    need_break = True
                elif fixed > 0 and len(cur) >= fixed:
                    need_break = True
                elif fixed == 0 and cur_w + w > limit * 1.08 + 0.5:
                    need_break = True
            if need_break:
                systems.append((cur, cur_set))
                cur, cur_w, cur_set = [], 0.0, ()
            if not cur:
                cur_set = aset
            cur.append(mi)
            cur_w += w
        if cur:
            systems.append((cur, cur_set))
        return systems

    def _layout_choir(self):
        o = self.o
        S = self.S
        nst = len(self.jlines)
        # 声部组信息（每条音轨一个组，供点选/播放高亮使用）
        for li, jline in enumerate(self.jlines):
            self.groups.append(GroupInfo(name=jline.name, sources=list(jline.source_indices),
                                         start_page=self.page_idx, end_page=self.page_idx))
        # 左侧括号 + 声部标签占用的缩进（按全部音轨预估，多声部系统共用同一缩进）
        label_px = max(12, int(round(S * 0.62)))
        labels = [self._choir_voice_label(jl.name, li) for li, jl in enumerate(self.jlines)]
        lfm = self._fm(self.ui_family, label_px, True)
        max_lw = max([lfm.horizontalAdvance(t) for t in labels] or [0.0])

        def _tr_of(jl):
            si = jl.source_indices[0] if jl.source_indices else -1
            return self.score.tracks[si] if 0 <= si < len(self.score.tracks) else None

        # 每轨的（组别, 生效括号样式）：同一组连续音轨共用一个括号；样式为“不括”时不画括号
        _def_style = str(getattr(o, "choir_bracket", "none") or "none")
        if _def_style not in ("square", "brace", "none"):
            _def_style = "none"
        tinfo: list[tuple[str, str]] = []
        for jl in self.jlines:
            tr = _tr_of(jl)
            st = str(getattr(tr, "bracket_style", "") or "") if tr is not None else ""
            if st not in ("square", "brace", "none"):
                st = _def_style
            g = str(getattr(tr, "group", "1") or "1").strip() if tr is not None else "1"
            tinfo.append((g or "1", st))

        def _runs_for(active: list[int]) -> list[tuple[int, int, str, str]]:
            runs: list[tuple[int, int, str, str]] = []
            k = 0
            while k < len(active):
                g, st_y = tinfo[active[k]]
                k2 = k + 1
                while k2 < len(active) and tinfo[active[k2]] == (g, st_y):
                    k2 += 1
                runs.append((k, k2, g, st_y))
                k = k2
            return runs

        # 文字组名（非纯数字）写在对应括号左侧；纯数字组名仅作内部分组，不上谱面
        grp_px = max(11, int(round(S * 0.58)))
        gfm = self._fm(self.ui_family, grp_px, True)
        all_runs = _runs_for(list(range(nst)))
        max_gw = max([gfm.horizontalAdvance(g) for _i0, _i1, g, st in all_runs
                      if st != "none" and not g.isdigit()] or [0.0])
        group_shift = (max_gw + 0.34 * S) if max_gw > 0 else 0.0
        indent = group_shift + max(2.15 * S, max_lw + 1.30 * S)
        self.content_x_off = indent
        try:
            # 1) 每条音轨各自建立小节项并套用宽度规则
            all_entries: list[list[dict]] = []
            for jline in self.jlines:
                if not jline.measures:
                    all_entries.append([])
                    continue
                src_measures = list(jline.measures)
                if o.pad_last_measure:
                    src_measures[-1] = self._pad_last_measure(src_measures[-1])
                mes = [self._measure_entries(m) for m in src_measures]
                mes[-1]["has_final"] = True
                self._choir_shape_measures(mes)
                _tr_src = jline.source_indices[0] if jline.source_indices else -1
                if 0 <= _tr_src < len(self.score.tracks):
                    self._reserve_phrase_paren_room(mes, self.score.tracks[_tr_src])
                all_entries.append(mes)
            if any(not x for x in all_entries):
                return
            # 以小节号为轴：每条音轨有多少小节，以最长音轨为准补空小节（正常应由 build_lines 补齐）
            nm = max(len(x) for x in all_entries)
            for li, mes in enumerate(all_entries):
                while len(mes) < nm:
                    # 理论兜底：补一个整小节空白
                    mnum = len(mes) + 1
                    srcm = JMeasure(number=mnum, start=Fraction(mnum - 1) * self.score.measure_len,
                                    duration=self.score.measure_len, symbols=[])
                    me = self._measure_entries(srcm)
                    me["shaped"] = True
                    me["width"] = me.get("lead_gap", self.pad_m) + me.get("trail_gap", self.pad_m)
                    me["outer_w"] = me["width"]
                    mes.append(me)
            # 2) 活跃声部集合（合唱总谱：MIDI 音轨在该小节是否有发声音符决定显隐；
            #    总谱模式：固定显示全部声部，不自动显隐）与逐小节对齐宽度
            if self.fixed_score:
                eff_active = [set(range(nst)) for _ in range(nm)]
            else:
                eff_active = self._choir_measure_activity(nm)
            target_w = [0.0] * nm
            for mi in range(nm):
                act_li = sorted(eff_active[mi]) if eff_active[mi] else list(range(nst))
                for li in act_li:
                    if 0 <= li < nst and mi < len(all_entries[li]):
                        me = all_entries[li][mi]
                        w_out = float(me.get("outer_w", me.get("width", 0.0)))
                        if w_out > target_w[mi]:
                            target_w[mi] = w_out
                if target_w[mi] <= 0.0:
                    target_w[mi] = self.pad_m * 2.0 + 1.0
            for li in range(nst):
                for mi in range(nm):
                    me = all_entries[li][mi]
                    extra = self.final_extra if me.get("has_final") else 0.0
                    self._set_measure_width(me, max(self.pad_m * 2.0 + 1.0, target_w[mi] - extra))
                    me["outer_w"] = float(me["width"]) + extra
            # 3) 按声部集合变化强制换行（单轨齐唱段 / 多声部分轨段自动分成不同系统）
            weights = [0.0] * nm
            for mi in range(nm):
                weights[mi] = target_w[mi]
            systems = self._group_choir_systems(weights, eff_active, indent)
            heads_by_staff: list[list[dict]] = [[] for _ in range(nst)]
            for si, (mi_list, aset) in enumerate(systems):
                active = [li for li in aset if 0 <= li < nst]
                if not active:
                    active = [0]
                is_multi = len(active) >= 2
                self.content_x_off = indent if is_multi else 0.0
                mnums = [mi + 1 for mi in mi_list]
                mset = set(mnums)
                is_last = (si == len(systems) - 1)
                staff_entries: list[list[dict]] = []
                staff_lm: list[dict] = []
                staff_vm: list[dict] = []
                staff_need: list[float] = []
                for li in active:
                    ents = [me for me in all_entries[li] if int(me["measure"].number) in mset]
                    self._assign_vertical_shifts(ents)
                    lm = self._line_metrics(ents)
                    vm = self._vertical_metrics(lm)
                    staff_entries.append(ents)
                    staff_lm.append(lm)
                    staff_vm.append(vm)
                    staff_need.append(float(vm["above"]) + float(vm["below"]))
                k_act = len(active)
                gap_staff = S * 0.68
                bottom_after = S * (0.62 + 0.85 * max(0.0, self.line_spacing))
                total_h = sum(staff_need) + gap_staff * max(0, k_act - 1) + bottom_after
                _page_top = float(getattr(self, "_page_content_top", self.margin_top))
                if self.y + total_h > self._content_bottom() and self.y > _page_top + 1.0:
                    self._new_page()
                    for grp in self.groups:
                        grp.end_page = max(grp.end_page, self.page_idx)
                cur_top = self.y
                bounds: list[tuple[float, float]] = []
                for j, li in enumerate(active):
                    ents = staff_entries[j]
                    lm = staff_lm[j]
                    vm = staff_vm[j]
                    self.y = cur_top
                    heads: list[dict] = []
                    self._place_system(li, ents, is_last, si, heads,
                                       lm, vm,
                                       draw_numbers=(j == 0),
                                       record_handles=(j == 0),
                                       draw_global_marks=(j == 0),
                                       mark_sources=list(self.jlines[li].source_indices))
                    heads_by_staff[li].extend(heads)
                    y_base_i = cur_top + float(vm["above"])
                    bar_top_i, bar_bottom_i = self._barline_extent(y_base_i, lm, vm)
                    bounds.append((bar_top_i, bar_bottom_i))
                    if is_multi:
                        # 声部标签（位于总括号右侧、本声部音符左侧，垂直居中）
                        lbl = labels[li]
                        y_lbl = (bar_top_i + bar_bottom_i) / 2.0 + label_px * 0.34
                        x_lbl = self.margin + indent - 0.42 * S
                        self._add(Item("text", x=x_lbl, y=y_lbl, text=lbl, size=label_px,
                                       color=self.note_color, family=self.ui_family, bold=True, align="right"))
                    cur_top += staff_need[j] + gap_staff
                # 单声部系统（齐唱/前奏等）：按普通单行简谱显示，不画系统括号、贯穿竖线与声部标签
                if is_multi and bounds:
                    bg_runs = _runs_for(active)
                    bx = self.margin + 0.03 * S + group_shift
                    w_sq = max(2.6, 0.145 * S)
                    arm_sq = max(0.49 * S, w_sq + 0.33 * S, label_px * 0.66)
                    arm_br = max(0.56 * S, label_px * 0.78)
                    styles = [st for (_i0, _i1, _g, st) in bg_runs if st != "none"]
                    drawn_arms = [arm_sq if st == "square" else arm_br for st in styles]
                    line_arm = max(drawn_arms) if drawn_arms else arm_br
                    x_line = bx + line_arm + max(1.0, 0.075 * S)
                    x_spine_l = x_line - (w_sq + 0.15 * S)   # 方括号/花括号竖脊左缘共用基线
                    for (_i0, _i1, _g, _st) in bg_runs:
                        y_top_b = bounds[_i0][0]
                        y_bot_b = bounds[_i1 - 1][1]
                        if _st != "none":
                            self._draw_choir_bracket(x_line, y_top_b, y_bot_b, S, label_px, style=_st)
                        if not _g.isdigit():
                            y_g = (y_top_b + y_bot_b) / 2.0 + grp_px * 0.34
                            self._add(Item("text", x=x_spine_l - 0.29 * S, y=y_g, text=_g, size=grp_px,
                                           color=self.note_color, family=self.ui_family, bold=True,
                                           align="right"))
                    # 每行（系统）左侧一条贯穿全行的细竖线，连通本系统内所有活跃声部/组
                    self._add_path([("M", x_line, bounds[0][0]), ("L", x_line, bounds[-1][1])],
                                   width=max(1.0, 0.040 * S), cap="butt")
                self.y = cur_top - gap_staff + bottom_after
                for grp in self.groups:
                    grp.end_page = self.page_idx
            for li in range(nst):
                self._draw_ties(heads_by_staff[li])
        finally:
            self.content_x_off = 0.0

    def _draw_track_header(self, name: str, group_index: int):
        S = self.S
        tp = self.track_px
        y_text = self.y + tp * 0.98
        bar_h = tp * 0.96
        self._add(Item("rect", x=self.margin, y=y_text - bar_h * 0.88, w=max(3.0, S * 0.16), h=bar_h,
                       radius=max(1.5, S * 0.08), color=self.accent))
        self._add(Item("text", x=self.margin + S * 0.42, y=y_text, text=name, size=tp, color=self.accent,
                       family=self.ui_family, bold=True, align="left"))
        self.y = y_text + tp * 0.42 + S * 0.18

    def _pad_last_measure(self, m: JMeasure) -> JMeasure:
        """结尾最后一个小节时值不足整小节时，在末尾用休止符 0 补足（不修改原乐谱对象，只用于排版）。"""
        total = sum((s.dur for s in m.symbols if s.kind != "dash"), Fraction(0))  # 横线时值已计入主音符 dur，不重复累加
        rem = m.duration - total
        if rem <= 0:
            return m
        syms = list(m.symbols)
        t = m.start + total
        m_idx = max(0, m.number - 1)
        whole = int(rem)
        for _ in range(whole):
            syms.append(JSymbol(kind="rest", start=t, dur=Fraction(1), measure=m_idx))
            t += Fraction(1)
        frac = rem - whole
        for v in (Fraction(3, 4), Fraction(1, 2), Fraction(3, 8), Fraction(1, 4), Fraction(3, 16), Fraction(1, 8)):
            while frac >= v:
                ul, dot, _d = value_to_glyph(v)
                syms.append(JSymbol(kind="rest", underlines=ul, aug_dot=dot, start=t, dur=v, measure=m_idx))
                t += v
                frac -= v
        if len(syms) == len(m.symbols):
            return m
        return JMeasure(number=m.number, start=m.start, duration=m.duration, symbols=syms)

    def _measure_width(self, me: dict) -> float:
            ents = me["entries"]
            return (me.get("lead_gap", self.pad_m) + sum(e["ink_w"] for e in ents)
                    + sum(e.get("gap_before", 0.0) for e in ents) + me.get("trail_gap", self.pad_m))

    def _dot_gap_px(self) -> float:
        """附点圆左缘到前音数字（或减时线）右缘的空隙：紧贴前音。"""
        return self.S * 0.055

    def _refresh_widths(self, measures_entries: list[dict]):
        for me in measures_entries:
            me["width"] = self._measure_width(me)
            me["outer_w"] = me["width"] + (self.final_extra if me.get("has_final") else 0.0)

    def _shape_spacing(self, measures_entries: list[dict]):
        """建立音符之间的基础间距。两种模型：
        · reference（参考谱近似均匀）：数字之间视觉间距大体均匀，仅按相邻较短时值略作区分；
          附点音与其后补足半拍/一拍/两拍的短音按“同一排版单元”紧接（不再把附点音居中放进 1.5 倍大槽）。
        · beat（按拍比例＋最小字距）：以一拍为基本单位，时值越长周期越大，但每个音符至少保留舒适最小字距，
          排不下时由后面的小节均衡统一加宽小节，而不是硬压短音符。
        """
        o = self.o
        S = self.S
        mode = "reference" if str(o.spacing_model) == "reference" else "beat"
        if not o.spacing_model_on:
            mode = "reference"
        sk = max(0.2, float(o.note_spacing if o.note_spacing_on else REF_NOTE_SPACING) / REF_NOTE_SPACING)
        if mode == "reference":
            def base_gap(r: float) -> float:
                r = min(max(float(r), 0.125), 2.0)
                return S * (0.34 + 0.30 * (r ** 0.75)) * sk
            for me in measures_entries:
                ents = me["entries"]
                me["mode"] = "reference"
                me["lead_gap"] = float(me.get("lead_min", self.pad_m) or self.pad_m)
                for i, e in enumerate(ents):
                    e["gap_before"] = 0.0
                    if i == 0:
                        continue
                    prev = ents[i - 1]
                    ra = float(prev.get("gap_r", 1.0))
                    rb = float(e.get("gap_r", 1.0))
                    # 取相邻两者中较短的那个定间距：附点长音 + 短音 → 按短音的紧凑间距相接
                    e["gap_before"] = base_gap(min(ra, rb))
                me["trail_gap"] = float(me.get("trail_min", self.pad_m) or self.pad_m)
        else:
            gap_min = S * 0.34
            K = 0.0
            for me in measures_entries:
                for e in me["entries"]:
                    rr = max(0.02, float(e.get("dur_r", 1.0)))
                    K = max(K, (e["ink_w"] + gap_min) / rr)
            K *= sk
            for me in measures_entries:
                ents = me["entries"]
                me["mode"] = "beat"
                me["lead_gap"] = float(me.get("lead_min", self.pad_m) or self.pad_m)
                for e in ents:
                    e["gap_before"] = 0.0
                for i, e in enumerate(ents):
                    slot = max(e["ink_w"] + gap_min, K * float(e.get("dur_r", 1.0)))
                    gap_after = max(0.0, slot - e["ink_w"])
                    if i + 1 < len(ents):
                        ents[i + 1]["gap_before"] = gap_after
                    else:
                        me["trail_gap"] = max(float(me.get("trail_min", self.pad_m) or self.pad_m), gap_after)
        self._refresh_widths(measures_entries)
        for me in measures_entries:
            me["shaped"] = True

    def _shrink_gaps(self, gaps: list[float], want: float, floor: float) -> list[float]:
        """把间距总和压到 want：先按比例压缩，不低于 floor；若 floor 总和仍大于 want 再等比降到 want。"""
        total = sum(gaps)
        n = len(gaps)
        if want >= total or total <= 1e-9 or n == 0:
            return gaps
        if want <= n * floor:
            return [want / n for _ in gaps]
        excess_total = sum(max(0.0, g - floor) for g in gaps)
        if excess_total <= 1e-9:
            return [want / n for _ in gaps]
        kk = (want - n * floor) / excess_total
        kk = min(1.0, max(0.0, kk))
        return [floor + max(0.0, g - floor) * kk for g in gaps]

    def _set_measure_width(self, me: dict, target_outer: float):
        """把小节外宽设为 target_outer（含终止线预留）；余量/不足只分摊到音符间距上，数字墨迹宽度保持不动。
        开启“首尾留白对称”规则时，小节线到第一个音的距离 == 最后一个音到小节线（终止线左细线）的距离。"""
        avail = target_outer - (self.final_extra if me.get("has_final") else 0.0)
        ents = me["entries"]
        S = self.S
        ink = sum(e["ink_w"] for e in ents)
        base_gaps = [e.get("gap_before", 0.0) for e in ents[1:]] + [me.get("trail_gap", self.pad_m)]
        mode = me.get("mode", "reference")
        if getattr(self.o, "symmetric_edges", True):
            total_gap = max(0.0, avail - ink)
            n_int = max(0, len(ents) - 1)
            if n_int == 0:
                lead = trail_want = total_gap / 2.0
                gaps = []
            else:
                # 首尾留白对称的默认上限为 pad_m；含反复开始/结束记号的小节提高下限到 lead_min/trail_min，
                # 给双竖线与圆点留出足够位置（仍保持首尾留白相等，宽度不足时才等比压缩）。
                edge_min = max(self.pad_m, float(me.get("lead_min", self.pad_m) or self.pad_m),
                               float(me.get("trail_min", self.pad_m) or self.pad_m))
                edge = min(edge_min, total_gap / 2.0)
                lead = trail_want = edge
                base_int = [e.get("gap_before", 0.0) for e in ents[1:]]
                base_sum = sum(base_int)
                want_int = max(0.0, total_gap - 2.0 * edge)
                gaps = list(base_int)
                if abs(want_int - base_sum) > 1e-6:
                    if want_int > base_sum:
                        extra = want_int - base_sum
                        if mode == "beat" and base_sum > 1e-6:
                            gaps = [g + extra * (g / base_sum) for g in base_int]
                        else:
                            gaps = [g + extra / n_int for g in base_int]
                    else:
                        gaps = self._shrink_gaps(base_int, want_int, S * 0.06)
            me["lead_gap"] = lead
            for i, g in enumerate(gaps):
                ents[i + 1]["gap_before"] = g
            me["trail_gap"] = trail_want
            me["width"] = self._measure_width(me)
            me["outer_w"] = me["width"] + (self.final_extra if me.get("has_final") else 0.0)
            return
        lead = float(me.get("lead_min", self.pad_m) or self.pad_m)
        trail_floor = float(me.get("trail_min", self.pad_m) or self.pad_m)
        if base_gaps:
            base_gaps[-1] = max(base_gaps[-1], trail_floor)
        base_total = sum(base_gaps)
        want = max(0.0, avail - lead - ink)
        n = len(base_gaps)
        gaps = list(base_gaps)
        if abs(want - base_total) > 1e-6 and n > 0:
            if want > base_total:
                extra = want - base_total
                if mode == "beat" and base_total > 1e-6:
                    gaps = [g + extra * (g / base_total) for g in base_gaps]
                else:
                    gaps = [g + extra / n for g in base_gaps]
            else:
                gaps = self._shrink_gaps(base_gaps, want, S * 0.06)
        if gaps and gaps[-1] < trail_floor - 1e-6:
            deficit = trail_floor - gaps[-1]
            gaps[-1] = trail_floor
            ints = gaps[:-1]
            excess = sum(max(0.0, g - S * 0.06) for g in ints)
            if excess > 1e-9:
                kk = min(1.0, deficit / excess)
                for ii in range(len(ints)):
                    if ints[ii] > S * 0.06:
                        ints[ii] -= (ints[ii] - S * 0.06) * kk
                gaps = ints + [gaps[-1]]
        me["lead_gap"] = lead
        for i, g in enumerate(gaps[:-1]):
            ents[i + 1]["gap_before"] = g
        me["trail_gap"] = gaps[-1] if gaps else trail_floor
        me["width"] = self._measure_width(me)
        me["outer_w"] = me["width"] + (self.final_extra if me.get("has_final") else 0.0)

    def _fix_measure_length(self, measures_entries: list[dict]):
        """固定小节长度：所有小节外宽统一设为 指定值 × 字号 S。"""
        if not measures_entries:
            return
        target = max(4.0, float(self.o.fix_measure_s)) * self.S
        for me in measures_entries:
            self._set_measure_width(me, target)

    def _balance_measures(self, measures_entries: list[dict]):
        """小节长度均衡：所有小节统一到同一宽度，尽量保证全曲小节长度均一。
        指定值优先级：固定小节长度 > 每行小节数（版心宽 ÷ 每行小节数）> max(最宽小节固有宽, 版心 1/3)。"""
        if not measures_entries:
            return
        o = self.o
        content_w = self._content_width()
        mpl = int(o.measures_per_line or 0)
        if o.fix_measure_on:
            target = max(4.0, float(o.fix_measure_s)) * self.S
        elif mpl > 0:
            target = content_w / mpl
        else:
            max_nat = max(me.get("outer_w", me["width"]) for me in measures_entries)
            target = max(max_nat, content_w * REF_MEASURE_FRAC)
        for me in measures_entries:
            self._set_measure_width(me, target)

    def _apply_manual_stretch(self, measures_entries: list[dict]):
        """手动拉伸的小节：按用户拖动设定的宽度（px，含终止线预留）覆盖小节长度。"""
        wmap = getattr(self.o, "manual_measure_w", None) or {}
        if not wmap:
            return
        content_w = self._content_width()
        S = self.S
        for me in measures_entries:
            try:
                num = int(me["measure"].number)
            except Exception:
                continue
            val = wmap.get(num, wmap.get(str(num)))
            if val is None:
                continue
            try:
                target = float(val)
            except Exception:
                continue
            target = max(4.0 * S, min(content_w, target))
            self._set_measure_width(me, target)
            me["manual_w"] = target

    def _apply_symmetric_edges(self, measures_entries: list[dict]):
        """首尾留白对称规则：保持当前小节宽度不变，重新分配间距使首音与尾音到小节线的留白相等。"""
        for me in measures_entries:
            cur = me.get("outer_w", me["width"])
            self._set_measure_width(me, cur)

    def _fit_measures(self, measures_entries: list[dict]):
        """单个小节过宽（音符太多或间距设得过大）时压回版心宽度，保证不超出页面。"""
        content_w = self._content_width()
        for me in measures_entries:
            extra = self.final_extra if me["has_final"] else 0.0
            avail = content_w - extra
            if me["width"] > avail + 0.5:
                self._set_measure_width(me, content_w)
                me["fitted"] = True

    def _group_systems(self, measures_entries: list[dict]) -> list[list[dict]]:
        o = self.o
        content_w = self._content_width()
        fixed = int(o.measures_per_line or 0)
        systems: list[list[dict]] = []
        cur: list[dict] = []
        cur_w = 0.0
        for idx, me in enumerate(measures_entries):
            mw = me["width"] + (self.final_extra if me["has_final"] else 0.0)
            me["outer_w"] = mw
            if fixed > 0:
                # 固定“每行小节数”：严格按该数量分整行（末行可少）；过宽由 _place_system 统一收紧行内音符间距来适配页面
                cur.append(me)
                cur_w += mw
                if len(cur) >= fixed:
                    systems.append(cur)
                    cur, cur_w = [], 0.0
            else:
                # 自动换行：允许行宽最多超出 8%（例如间距预设略宽时仍保持参考图那样每行 3 小节），
                # 多出的部分在 _place_system 里按比例微调收紧到页宽。
                if cur and cur_w + mw > content_w * 1.08 + 0.5:
                    systems.append(cur)
                    cur, cur_w = [], 0.0
                cur.append(me)
                cur_w += mw
        if cur:
            systems.append(cur)
        # 避免末行只剩孤零零一个小节：从上一行挪一个小节下来
        # （等宽小节模型下每个小节都占统一宽度、末行不拉伸；单个小节留在末行左对齐更自然，不再挪动）
        all_uniform = bool(measures_entries) and all(me.get("shaped") for me in measures_entries)
        if (o.orphan_adjust and fixed == 0 and not all_uniform and len(systems) >= 2
                and len(systems[-1]) == 1 and len(systems[-2]) >= 2):
            cand = systems[-2][-1]
            if cand["outer_w"] + systems[-1][0]["outer_w"] <= content_w:
                systems[-1].insert(0, systems[-2].pop())
        return systems

# removed

    # ------------------------------------------------------------------ 专业矢量记号
    def _add_path(self, cmds: list, width: float = 1.4, fill: bool = False, cap: str = "round"):
        self._add(Item("path", path=cmds, width=max(0.6, float(width)), fill=bool(fill),
                       color=self.note_color, cap=cap))

    def _draw_choir_bracket(self, x_line: float, y_top: float, y_bot: float, S: float, label_px: float,
                            style: str | None = None):
        """雕刻风系统括号（v2.7.3 专业总谱样张）：中括号（方括号）或花括号（大括号），均为填充矢量路径。
        两者共用同一竖脊基线（x_line 左侧，方括号粗竖脊与花括号饱满主体上下对齐）：
        方括号：粗竖脊贴近系统竖线，上下长燕尾越过竖线收成细尖，外缘平缓外扬、内缘弧线收锋；
        花括号：修长书法大括号，上下端收尖并搭在系统竖线上，中部收成左向尖角，上下对称。"""
        style = str(style or getattr(self.o, "choir_bracket", "none") or "none")
        if style not in ("square", "brace"):
            return
        H = y_bot - y_top
        if H <= 1e-3:
            return
        w_sp = max(2.6, 0.145 * S)
        x_spine_l = x_line - (w_sp + 0.15 * S)   # 与 _place_choir 中组别文字基线一致
        if style == "brace":
            # 书法感花括号：上/下两段完全对称的三次贝塞尔中心线（尖端外卷 → 竖脊 → 中部左向尖角），
            # 沿中心线法向按弧长做粗细渐变（尖端极细、竖脊饱满、尖角前加粗再收尖），填充成平滑曲线轮廓。
            mid = (y_top + y_bot) / 2.0
            x_tip = x_line + 0.016 * S                  # 上下尖端搭到系统竖线上，与竖线融为一体
            x_cusp = x_spine_l - 0.108 * S              # 中部尖角比方括号竖脊左缘再探出约 0.11S
            arm = max(1.0, x_tip - x_cusp)              # 全宽约 0.42S，比旧版 0.56S 更修长紧凑
            x_stem = x_spine_l + 0.60 * w_sp            # 花括号主体略偏右，与上方方括号竖脊中轴对齐
            hw_stem = max(1.35, 0.077 * S)
            h1 = min(H * 0.19, 0.58 * S)
            h2 = min(H * 0.31, 1.00 * S)
            if h1 + h2 > H * 0.47:
                sc = (H * 0.47) / max(h1 + h2, 1e-6)
                h1 *= sc
                h2 *= sc

            def _cubic(p0, c1, c2, p3, n):
                pts = []
                for k in range(n + 1):
                    t = k / n
                    u = 1.0 - t
                    pts.append((u * u * u * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t * t * t * p3[0],
                                u * u * u * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t * t * t * p3[1]))
                return pts

            # 第一段：顶部尖端 → 竖脊上端（两段贝塞尔拼出“先外扬再内收”的流畅弯钩）
            seg1 = _cubic((x_tip, y_top),
                          (x_tip - 0.26 * arm, y_top - 0.004 * H),
                          (x_stem + 0.24 * arm, y_top + 0.012 * H),
                          (x_stem + 0.045 * arm, y_top + h1 * 0.46), 34)
            seg1b = _cubic((x_stem + 0.045 * arm, y_top + h1 * 0.46),
                           (x_stem + 0.008 * arm, y_top + h1 * 0.66),
                           (x_stem, y_top + h1 * 0.84),
                           (x_stem, y_top + h1), 22)
            seg2 = [(x_stem, y_top + h1 + (mid - h2 - (y_top + h1)) * k / 10.0) for k in range(1, 11)]
            # 第三段：竖脊下端 → 中部尖角（先竖直下行再向左收锋）
            seg3 = _cubic((x_stem, mid - h2),
                          (x_stem, mid - h2 * 0.46),
                          (x_stem - (x_stem - x_cusp) * 0.44, mid - 0.030 * H),
                          (x_cusp, mid), 42)
            center = seg1 + seg1b + seg2 + seg3
            # 累计弧长
            arc = [0.0]
            for k in range(1, len(center)):
                arc.append(arc[-1] + math.hypot(center[k][0] - center[k - 1][0],
                                                center[k][1] - center[k - 1][1]))
            total_len = max(arc[-1], 1e-6)
            s_hook = min(0.99, (arc[len(seg1) + len(seg1b) - 1]) / total_len)   # 弯钩结束处
            s_stem = min(0.995, (arc[len(seg1) + len(seg1b) + len(seg2) - 1]) / total_len)  # 竖脊结束处
            edge_l: list[tuple[float, float]] = []
            edge_r: list[tuple[float, float]] = []
            nc = len(center)

            def _ss(u: float) -> float:
                u = max(0.0, min(1.0, u))
                return u * u * (3.0 - 2.0 * u)

            for k, (cx, cy) in enumerate(center):
                if k == 0:
                    tx, ty = center[1][0] - cx, center[1][1] - cy
                elif k == nc - 1:
                    tx, ty = cx - center[k - 1][0], cy - center[k - 1][1]
                else:
                    tx, ty = center[k + 1][0] - center[k - 1][0], center[k + 1][1] - center[k - 1][1]
                tl = math.hypot(tx, ty) or 1.0
                nx, ny = -ty / tl, tx / tl
                s = arc[k] / total_len
                if k == nc - 1:
                    hw = 0.0
                elif s <= s_hook:
                    u = s / max(s_hook, 1e-6)
                    hw = hw_stem * (0.035 + 0.965 * (u ** 1.55))
                elif s <= s_stem:
                    u = (s - s_hook) / max(s_stem - s_hook, 1e-6)
                    hw = hw_stem * (1.0 + 0.045 * math.sin(math.pi * u))
                else:
                    u = (s - s_stem) / max(1.0 - s_stem, 1e-6)
                    # 尖角前略加粗成书法顿笔，再顺滑收尖
                    hw = hw_stem * ((1.0 + 0.22 * math.sin(math.pi * min(1.0, u * 1.12))) * (1.0 - _ss((u - 0.18) / 0.82)))
                edge_l.append((cx + nx * hw, cy + ny * hw))
                edge_r.append((cx - nx * hw, cy - ny * hw))

            def _mirror(pt):
                return pt[0], 2.0 * mid - pt[1]

            poly = list(edge_r)                               # 上半右轮廓：顶 → 尖角
            poly += [_mirror(p) for p in reversed(edge_r)]    # 下半右轮廓：尖角 → 底
            poly += [_mirror(p) for p in edge_l]              # 下半左轮廓：底 → 尖角
            poly += list(reversed(edge_l))                    # 上半左轮廓：尖角 → 顶
            cmds = [("M", poly[0][0], poly[0][1])]
            cmds += [("L", px_, py_) for px_, py_ in poly[1:]]
            cmds.append(("Z",))
            self._add_path(cmds, fill=True)
            return
        # 中括号（方括号）：粗竖脊贴近系统竖线，上下长燕尾越过竖线收成细尖；
        # 外缘平缓外扬（微拱）、内缘弧线收锋，外角与内折角都保持利落尖角（不圆润）。
        arm = max(0.49 * S, w_sp + 0.33 * S, label_px * 0.66)
        xL = x_spine_l
        xR = x_spine_l + w_sp
        xTip = xL + arm
        # 燕尾从尖端到内折角的竖向高度约 0.31S（随括号总高自适应收窄）
        hk = max(0.31 * S, min(0.068 * H, 0.46 * S))
        hk = min(hk, H * 0.20)
        over = min(0.10 * S, hk * 0.34)                # 尖端越过系统线起止点的小段，与样张一致
        out_drop = min(0.11 * S, H * 0.12)             # 竖脊外角相对顶/底边内收
        y_tip_t = y_top - over
        y_tip_b = y_bot + over
        y_in_t = y_tip_t + hk                          # 竖脊右缘上端（内折角）
        y_in_b = y_tip_b - hk                          # 竖脊右缘下端
        y_out_t = y_top + out_drop                     # 竖脊左缘上端（外角）
        y_out_b = y_bot - out_drop
        c_in_x = xR + 0.31 * (xTip - xR)               # 内缘二次曲线控制点：先陡后缓收向尖端
        c_out_x = xL + 0.42 * (xTip - xL)              # 外缘二次曲线控制点：平缓外扬
        bow = min(0.10 * S, (y_out_t - y_tip_t) * 0.18)
        self._add_path([
            ("M", xTip, y_tip_t),
            ("Q", c_in_x, y_tip_t + 0.50 * hk, xR, y_in_t),
            ("L", xR, y_in_b),
            ("Q", c_in_x, y_tip_b - 0.50 * hk, xTip, y_tip_b),
            ("Q", c_out_x, (y_out_b + y_tip_b) * 0.5 - bow, xL, y_out_b),
            ("L", xL, y_out_t),
            ("Q", c_out_x, (y_out_t + y_tip_t) * 0.5 + bow, xTip, y_tip_t),
            ("Z",),
        ], fill=True)
        # 不再在括号内部画细竖线：整行共用的贯穿竖线由 _place_choir 统一绘制

    def _arrow_head(self, tipx: float, tipy: float, fromx: float, fromy: float, S: float):
        dx, dy = tipx - fromx, tipy - fromy
        L = math.hypot(dx, dy) or 1.0
        ux, uy = dx / L, dy / L
        px, py = -uy, ux
        wing = 0.16 * S
        half = 0.085 * S
        lw = max(1.35, 0.055 * S)
        for sgn in (1.0, -1.0):
            wx = tipx - ux * wing + sgn * px * half
            wy = tipy - uy * wing + sgn * py * half
            self._add_path([("M", tipx, tipy), ("L", wx, wy)], width=lw)

    def _draw_ornament(self, oid: str, ox: float, oy: float, S: float):
        """在 (ox, oy) 上方居中绘制专业装饰音矢量记号。"""
        lw = max(1.5, 0.058 * S)

        def P(dx: float, dy: float) -> tuple[float, float]:
            return ox + dx * S, oy + dy * S

        if oid in ("slide_up", "slide_down"):
            sgn = -1.0 if oid == "slide_up" else 1.0
            x0, y0 = P(-0.34, -sgn * 0.12)
            c1x, c1y = P(-0.18, -sgn * 0.11)
            c2x, c2y = P(0.04, -sgn * 0.05)
            x3, y3 = P(0.36, sgn * 0.14)
            self._add_path([("M", x0, y0), ("C", c1x, c1y, c2x, c2y, x3, y3)], width=lw)
            self._arrow_head(x3, y3, c2x, c2y, S)
        elif oid in ("mordent", "mordent_lower"):
            pts = [(-0.28, 0.06), (-0.14, -0.13), (0.0, 0.06), (0.14, -0.13), (0.28, 0.06)]
            cmds = [("M",) + P(*pts[0])]
            cmds += [("L",) + P(*pt) for pt in pts[1:]]
            if oid == "mordent_lower":
                cmds += [("M",) + P(0.0, -0.02), ("L",) + P(0.0, 0.21)]
            self._add_path(cmds, width=lw)
        elif oid == "mordent_double":
            xs = [-0.38 + 0.095 * i for i in range(9)]
            cmds = [("M", ox + xs[0] * S, oy + 0.06 * S)]
            for i, xx in enumerate(xs[1:], 1):
                yy = -0.13 if i % 2 == 1 else 0.06
                cmds.append(("L", ox + xx * S, oy + yy * S))
            self._add_path(cmds, width=lw)
        elif oid in ("trill", "trill_long"):
            tr_px = max(10.5, S * 0.60)
            fam = "Times New Roman"
            if oid == "trill_long":
                self._add(Item("text", x=ox - 0.26 * S, y=oy + 0.20 * S, text="tr", size=tr_px,
                               color=self.note_color, family=fam, italic=True, bold=False, align="center"))
                x0, x1 = ox + 0.01 * S, ox + 0.62 * S
                yw = oy + 0.07 * S
                amp = 0.055 * S
                n = 8
                step = (x1 - x0) / n
                cmds = [("M", x0, yw)]
                for k in range(n):
                    cpx = x0 + step * (k + 0.5)
                    cpy = yw - amp if k % 2 == 0 else yw + amp
                    cmds.append(("Q", cpx, cpy, x0 + step * (k + 1), yw))
                self._add_path(cmds, width=max(1.3, 0.050 * S))
            else:
                self._add(Item("text", x=ox, y=oy + 0.20 * S, text="tr", size=tr_px,
                               color=self.note_color, family=fam, italic=True, bold=False, align="center"))
        elif oid in ("turn", "turn_inv"):
            sy = -1.0 if oid == "turn_inv" else 1.0
            p0 = P(-0.34, 0.02 * sy)
            c1 = P(-0.30, -0.16 * sy)
            c2 = P(-0.10, -0.17 * sy)
            p1 = P(-0.02, -0.02 * sy)
            c3 = P(0.05, 0.12 * sy)
            c4 = P(0.25, 0.15 * sy)
            p2 = P(0.34, -0.02 * sy)
            self._add_path([("M", p0[0], p0[1]),
                            ("C", c1[0], c1[1], c2[0], c2[1], p1[0], p1[1]),
                            ("C", c3[0], c3[1], c4[0], c4[1], p2[0], p2[1])], width=lw)

    def _draw_breath_mark(self, x: float, y: float, S: float):
        """专业换气记号：右上方小型逗号状实心矢量记号。"""
        self._add_path([
            ("M", x + 0.065 * S, y - 0.10 * S),
            ("C", x + 0.130 * S, y - 0.02 * S, x + 0.085 * S, y + 0.13 * S, x - 0.015 * S, y + 0.30 * S),
            ("C", x - 0.045 * S, y + 0.15 * S, x - 0.100 * S, y + 0.03 * S, x - 0.085 * S, y - 0.06 * S),
            ("C", x - 0.075 * S, y - 0.155 * S, x + 0.010 * S, y - 0.17 * S, x + 0.065 * S, y - 0.10 * S),
            ("Z",),
        ], fill=True)

    def _place_system(self, gi: int, system: list[dict], is_last_system: bool, sys_index: int,
                      line_heads: list[dict], lm: dict, vm: dict,
                      draw_numbers: bool = True, record_handles: bool = True,
                      draw_global_marks: bool = True,
                      mark_sources: list[int] | None = None):
        o = self.o
        S = self.S
        step = vm["chord_step"]
        dot_up_ext = vm["dot_up_ext"]
        dot_down_tail = vm["dot_down_tail"]
        chord_depth = lm["chord_depth"]
        rows_up, rows_down = lm["rows_up"], lm["rows_down"]
        content_w = self._content_width()

        total_w = sum(me["outer_w"] for me in system)
        # 手动拉伸优先：若行内含手动拉伸的小节且整行超出页宽（例如固定每行小节数时），
        # 优先压缩同行的非手动小节来适配页宽，尽量保持手动拉伸小节的设定宽度。
        if total_w > content_w + 1e-6 and any(me.get("manual_w") for me in system):
            man = [me for me in system if me.get("manual_w")]
            others = [me for me in system if not me.get("manual_w")]
            fixed_w = sum(me["outer_w"] for me in man)
            if others:
                mins = []
                for me in others:
                    ink_o = sum(e["ink_w"] for e in me["entries"])
                    mins.append(ink_o + 2.0 * self.pad_m + (self.final_extra if me.get("has_final") else 0.0))
                rem = content_w - fixed_w
                if rem >= sum(mins) + 1e-6:
                    nat = sum(me["outer_w"] for me in others)
                    raw = [(rem * (me["outer_w"] / nat) if nat > 0 else rem / len(others)) for me in others]
                    outs = [max(r, mn) for r, mn in zip(raw, mins)]
                    diff = sum(outs) - rem
                    if diff > 1e-6:
                        slack = [max(0.0, o - mn) for o, mn in zip(outs, mins)]
                        tot_sl = sum(slack)
                        if tot_sl > 1e-6:
                            outs = [max(mn, o - diff * sl / tot_sl) for o, mn, sl in zip(outs, mins, slack)]
                    elif diff < -1e-6:
                        # 有富余则按原宽比例补回去
                        base = sum(outs)
                        if base > 1e-6:
                            outs = [o + (-diff) * (o / base) for o in outs]
                    for me, nw in zip(others, outs):
                        self._set_measure_width(me, nw)
                    total_w = sum(me["outer_w"] for me in system)
        total_ink = sum(e["ink_w"] for me in system for e in me["entries"])
        total_extra = sum(self.final_extra for me in system if me.get("has_final"))
        total_gaps = total_w - total_ink - total_extra
        # 行宽适配：只伸缩音符之间的“间距”，数字本身的宽度（墨迹）保持不变。
        #  · 行内容比页面宽（固定每行小节数 + 音符多 / 间距大）：行内间距按同一比例收紧到页宽；
        #  · 开启两端对齐且不是最后一行：行内间距按同一比例拉开（或收紧），行尾精确落在右边界；
        #  · 最后一行不做两端对齐拉伸，保持左对齐（仅当过宽时按越界收紧处理）。
        target = total_w
        if total_w > content_w + 1e-6:
            if o.auto_fit or o.justify:
                target = content_w
        elif o.justify and not is_last_system and not any(me.get("manual_w") for me in system):
            target = content_w
        gscale = 1.0
        keep_prot = False

        def _gap_draw(me: dict, key: str, base: float) -> float:
            """按行缩放系数绘制 lead_gap/trail_gap；若保留前奏括号净空，则该净空不参与压缩。"""
            g = float(me.get(key + "_gap", self.pad_m) or self.pad_m)
            if not keep_prot:
                return g * base
            p = self._paren_gap_protect(me, key)
            return p + (g - p) * base

        if abs(target - total_w) > 1e-6 and total_gaps > 1e-6:
            budget = target - total_ink - total_extra
            prot_all = sum(self._paren_gap_protect(me, "lead") + self._paren_gap_protect(me, "trail")
                           for me in system)
            if budget > 1e-6:
                if prot_all > 1e-6 and budget >= prot_all and (total_gaps - prot_all) > 1e-6:
                    keep_prot = True
                    gscale = (budget - prot_all) / (total_gaps - prot_all)
                else:
                    gscale = budget / total_gaps
            else:
                gscale = 0.0

        page = self.page_idx
        y_base = self.y + vm["above"]
        tie_base_y = y_base - vm["top_ext"] - 0.015 * S
        chord_up = float(lm.get("chord_up", 0) or 0)
        row_up_px = float(vm.get("row_up_px", 0.0) or 0.0)
        row_down_px = float(vm.get("row_down_px", chord_depth * step) or 0.0)
        row_offsets = vm.get("row_offsets") or lm.get("row_offsets") or {}
        bar_top, bar_bottom = self._barline_extent(y_base, lm, vm)

        def low_dot_y(y_tone: float, n_ul: int) -> float:
            blk = (self.ul_first + (min(n_ul, 4) - 1) * self.ul_gap + self.ul_thick) if n_ul > 0 else 0.02 * S
            return y_tone + blk + 0.07 * S + self.dot_r

        def high_dot_y(y_tone: float) -> float:
            return y_tone - self.cap_h - 0.07 * S - self.dot_r

        def draw_ul(x1: float, x2: float, yy: float):
            self._add(Item("line", x=x1, y=yy, x2=x2, y2=yy, width=self.ul_thick,
                           color=self.note_color, cap="round"))

        x = self._content_left()
        final_bar_x = None
        end_bar_x = None
        sc_marks = self.score
        repeat_start_set = set(getattr(sc_marks, "repeat_start", None) or set())
        repeat_end_map = dict(getattr(sc_marks, "repeat_end", None) or {})
        volta_map = dict(getattr(sc_marks, "voltas", None) or {})
        # 力度与渐强/渐弱按音轨归属：每行（合唱总谱的每个声部、多轨分行的每条音轨）只画本轨记号
        dyn_map = self._marks_for_sources(mark_sources, "dynamics")
        hair_map = self._marks_for_sources(mark_sources, "hairpins")
        kc_by_m = {int(kc[0]): kc for kc in (getattr(sc_marks, "key_changes", None) or [])}
        tc_by_m = {int(tc[0]): tc[1] for tc in (getattr(sc_marks, "tempo_changes", None) or [])}

        def _draw_repeat_start(xx: float):
            lw_thick = max(2.5, self.bar_w * 1.75)
            self._add(Item("line", x=xx, y=bar_top, x2=xx, y2=bar_bottom,
                           width=lw_thick, color=self.note_color, cap="flat"))
            x_thin = xx + max(3.4, 0.17 * S)
            self._add(Item("line", x=x_thin, y=bar_top, x2=x_thin, y2=bar_bottom,
                           width=self.bar_w, color=self.note_color, cap="flat"))
            ymid = (bar_top + bar_bottom) / 2.0
            dg = self.dot_d * 1.22
            for ddy in (-dg, dg):
                self._add(Item("circle", x=x_thin + self.dot_d * 1.15, y=ymid + ddy,
                               radius=self.dot_r * 0.95, color=self.note_color))

        def _draw_repeat_end(xx: float):
            lw_thick = max(2.5, self.bar_w * 1.75)
            self._add(Item("line", x=xx, y=bar_top, x2=xx, y2=bar_bottom,
                           width=lw_thick, color=self.note_color, cap="flat"))
            x_thin = xx - max(3.4, 0.17 * S)
            self._add(Item("line", x=x_thin, y=bar_top, x2=x_thin, y2=bar_bottom,
                           width=self.bar_w, color=self.note_color, cap="flat"))
            ymid = (bar_top + bar_bottom) / 2.0
            dg = self.dot_d * 1.22
            for ddy in (-dg, dg):
                self._add(Item("circle", x=x_thin - self.dot_d * 1.15, y=ymid + ddy,
                               radius=self.dot_r * 0.95, color=self.note_color))

        def _draw_measure_marks(mnum: int, x0: float, mwidth: float, draw_global: bool = True):
            if draw_global and mnum in kc_by_m:
                kc = kc_by_m[mnum]
                txt = str(kc[3] or "").strip() or "转调"
                self._add(Item("text", x=x0 + 0.04 * S, y=bar_top - 1.68 * S, text=txt,
                               size=self.small_px * 1.06, color=self.note_color,
                               family=self.ui_family, bold=True, align="left"))
            if draw_global and mnum in tc_by_m:
                yy_tc = bar_top - (1.46 * S if mnum in kc_by_m else 1.14 * S)
                self._add(Item("text", x=x0 + 0.04 * S, y=yy_tc, text=f"♩={float(tc_by_m[mnum]):g}",
                               size=self.small_px * 1.02, color=self.note_color,
                               family=self.ui_family, align="left"))
            if draw_global and mnum in volta_map:
                yv = bar_top - 1.00 * S
                self._add(Item("line", x=x0 + 0.06 * S, y=yv, x2=x0 + mwidth - 0.08 * S, y2=yv,
                               width=max(1.3, 0.070 * S), color=self.note_color, cap="flat"))
                self._add(Item("line", x=x0 + 0.06 * S, y=yv, x2=x0 + 0.06 * S, y2=yv + 0.26 * S,
                               width=max(1.3, 0.070 * S), color=self.note_color, cap="flat"))
                self._add(Item("text", x=x0 + 0.18 * S, y=yv - 0.10 * S, text=str(volta_map[mnum]),
                               size=self.small_px * 1.10, color=self.note_color,
                               family=self.ui_family, bold=True, align="left"))
            if mnum in dyn_map:
                self._add(Item("text", x=x0 + 0.10 * S, y=bar_top - 0.30 * S, text=str(dyn_map[mnum]),
                               size=max(11.0, S * 0.72), color=self.note_color,
                               family="Times New Roman", bold=True, italic=True, align="left"))
            if mnum in hair_map:
                ymid = bar_top - 0.54 * S
                # 同小节既有力度记号又有渐强/渐弱线时，把发夹线起点让到力度字母右侧，避免叠在一起
                x1 = x0 + (0.98 * S if mnum in dyn_map else 0.30 * S)
                x2 = x0 + max(0.8 * S, mwidth - 0.28 * S)
                op = 0.12 * S
                if hair_map[mnum] == "cresc":
                    segs = [(x1, ymid, x2, ymid - op), (x1, ymid, x2, ymid + op)]
                else:
                    segs = [(x1, ymid - op, x2, ymid), (x1, ymid + op, x2, ymid)]
                for xa, ya, xb, yb in segs:
                    self._add(Item("line", x=xa, y=ya, x2=xb, y2=yb,
                                   width=max(1.2, 0.060 * S), color=self.note_color, cap="round"))

        for mi, me in enumerate(system):
            m: JMeasure = me["measure"]
            # 当前小节按行缩放系数 gscale 伸缩间距后的绘制宽度（数字墨迹宽不参与缩放）
            m_ink = sum(e["ink_w"] for e in me["entries"])
            m_prot = ((self._paren_gap_protect(me, "lead") + self._paren_gap_protect(me, "trail"))
                      if keep_prot else 0.0)
            mw = m_ink + (me["width"] - m_ink - m_prot) * gscale + m_prot
            if me["has_final"]:
                mw += self.final_extra
            x_m0 = x
            # 小节起始线：每一小节（包括每行行首的小节）都画，换行后下一行行首小节线不会缺失
            if o.show_measure_numbers and mi == 0 and draw_numbers:
                self._add(Item("text", x=x_m0 + 0.10 * S, y=bar_top - 0.22 * S, text=str(m.number),
                               size=max(10.5, self.small_px * 1.16), color=self.note_color,
                               family=self.ui_family, align="left"))
            mnum_cur = int(m.number)
            prev_re = False
            if mi > 0:
                try:
                    prev_re = int(system[mi - 1]["measure"].number) in repeat_end_map
                except Exception:
                    prev_re = False
            is_rs = mnum_cur in repeat_start_set
            if prev_re:
                _draw_repeat_end(x_m0)
            elif is_rs:
                _draw_repeat_start(x_m0)
            else:
                self._add(Item("line", x=x_m0, y=bar_top, x2=x_m0, y2=bar_bottom, width=self.bar_w,
                               color=self.note_color, cap="flat"))
            cur_x = x_m0 + _gap_draw(me, "lead", gscale)
            run: list[dict] = []
            runs: list[list[dict]] = []
            run_beat = None
            for e in me["entries"]:
                sym: JSymbol = e["sym"]
                slot = e["ink_w"]
                cur_x += e.get("gap_before", 0.0) * gscale
                cx = cur_x + e.get("cx_off", slot / 2.0)
                e["cx"] = cx
                e["x_left"] = cx - e["digit_area_w"] / 2.0
                e["x_right"] = cx + e["digit_area_w"] / 2.0
                e["abs_left"] = cur_x
                e["measure_start_x"] = x_m0
                e["measure_bar_x"] = (x_m0 + mw - (self.final_extra if me["has_final"] else 0.0))
                if sym.kind == "dash":
                    # 增时线长度固定约 0.72 个字号（参考《红豆词》），不随长音周期被拉长；
                    # 和弦的增时线按前一和弦的每个音所在行分别绘制（每一行都有 —）
                    dh = slot / 2.0
                    n_rows = max(1, int(e.get("n_rows", 1)))
                    for rr_i in range(n_rows):
                        yy_d = y_base + rr_i * step - 0.345 * S
                        self._add(Item("line", x=cx - dh, y=yy_d,
                                       x2=cx + dh, y2=yy_d,
                                       width=max(1.6, S * 0.085), color=self.note_color, cap="round"))
                    self._add_box(gi, page, cx - dh - 0.12 * S, y_base - 0.62 * S, 2 * dh + 0.24 * S,
                                  (n_rows - 1) * step + 0.62 * S + 0.10 * S,
                                  sym.start, sym.start + 1, "dash")
                    if run:
                        runs.append(run)
                        run = []
                        run_beat = None
                    cur_x += slot
                    continue

                # 音符 / 休止符
                # 减时线按“拍”分组（每拍一组符杠，与常见简谱一致）；跨拍或遇到无减时线符号即断开
                try:
                    beat_idx = int(sym.start - m.start)
                except Exception:
                    beat_idx = 0
                _e_ul_tone = any((t.get("ul") or 0) > 0 for t in (e.get("tones") or []) if not t.get("hidden"))
                if (sym.underlines > 0 or _e_ul_tone) and sym.kind != "blank":
                    # 三连音组内保持连写；普通音符严格按拍分组（每满一拍断开）
                    tgroup = int(e.get("tgroup", 0) or 0)
                    gkey = ("t", tgroup) if tgroup else ("b", beat_idx)
                    if run and gkey != run_beat:
                        runs.append(run)
                        run = []
                    if not run:
                        run_beat = gkey
                    run.append(e)
                elif sym.kind != "blank" and run:
                    runs.append(run)
                    run = []
                    run_beat = None

                tones = e["tones"]
                vis_tones = [t for t in tones if not t.get("hidden")]
                e["tone_map"] = {}

                def _sustain_on_beat(src_list, sym_start):
                    """该持续音在当前拍位是否应画增时线“—”（每个整拍一条，与真实时值对应）。"""
                    try:
                        for _sg, _sni in (src_list or []):
                            if 0 <= _sg < len(self.score.tracks):
                                _snt = self.score.tracks[_sg].notes[_sni] if 0 <= _sni < len(self.score.tracks[_sg].notes) else None
                                if _snt is None or getattr(_snt, "grace", False) or _snt.dur <= 0:
                                    continue
                                if not (_snt.start <= sym_start < _snt.end):
                                    continue
                                if _snt.start.denominator == 1 and sym_start.denominator == 1:
                                    if _snt.dur == Fraction(3, 2):
                                        _ndash = 0
                                    else:
                                        _ndash = max(0, int(_snt.dur) - 1)
                                    _dbeat = int(sym_start - _snt.start)
                                    if 1 <= _dbeat <= _ndash:
                                        return True
                    except Exception:
                        return False
                    return False

                _prim_dash_done = False
                for ti, t in enumerate(tones):
                    if t.get("hidden"):
                        # 持续音：在应写增时线的整拍位置画“—”（与真实时值对应，不再重复数字和延音弧线）
                        _on_beat = _sustain_on_beat(t.get("src"), sym.start)
                        if _on_beat:
                            _lv_h = float(t.get("vlevel", t.get("level", 0)))
                            _off_h = row_offsets.get(round(_lv_h, 4))
                            _y_h = y_base + (float(_off_h) if _off_h is not None else _lv_h * step)
                            _dh_h = 0.31 * S
                            self._add(Item("line", x=cx - _dh_h, y=_y_h - 0.345 * S,
                                           x2=cx + _dh_h, y2=_y_h - 0.345 * S,
                                           width=max(1.6, S * 0.085), color=self.note_color, cap="round"))
                        continue
                    level = t["level"]
                    lv_draw = float(t.get("vlevel", level))
                    off_px = row_offsets.get(round(lv_draw, 4))
                    y_tone = y_base + (float(off_px) if off_px is not None else lv_draw * step)
                    # 单轨合并：主声部的长音在整拍处被其他声部同音重新起音合并到伴奏行显示时，
                    # 主旋律行仍须补画增时线“—”，否则旋律行看起来少了拍、时值与其它模式不一致。
                    if not _prim_dash_done and int(getattr(sym, "primary_idx", -1)) >= 0:
                        _pg0 = int(sym.primary_idx)
                        _psrc = [(g, n) for (g, n) in (t.get("src") or []) if int(g) == _pg0]
                        if _psrc and _sustain_on_beat(_psrc, sym.start):
                            _prim_dash_done = True
                            _off_0 = row_offsets.get(0.0)
                            _y_0 = y_base + (float(_off_0) if _off_0 is not None else 0.0)
                            _dh_0 = 0.31 * S
                            self._add(Item("line", x=cx - _dh_0, y=_y_0 - 0.345 * S,
                                           x2=cx + _dh_0, y2=_y_0 - 0.345 * S,
                                           width=max(1.6, S * 0.085), color=self.note_color, cap="round"))
                    dw = t["dw"]
                    total_tone_w = t["acc_w"] + dw
                    # 每个音（含和弦中的各音）各自以音符列中心对齐
                    digit_x = cx - total_tone_w / 2.0 + t["acc_w"]
                    t["digit_cx"] = digit_x + dw / 2.0
                    t["y"] = y_tone
                    t["idx"] = ti
                    t["digit_left"] = digit_x
                    t["digit_right"] = digit_x + dw
                    # 减时线按“视觉行”成组连接：单轨合并时主声部固定在 vlevel=0 的最上行，
                    # 但同一列合并进来的和弦音数量会随小节变化（隐藏音参与排序），
                    # 若仍用未移位的 level 下标作行键，旋律音在不同列的行键会 0/1/2 跳变，
                    # 导致同一拍内相邻八分音符的减时线被切成一段段短横线、无法连成一组。
                    if int(getattr(sym, "primary_idx", -1)) >= 0:
                        e["tone_map"][round(lv_draw, 4)] = t
                    else:
                        e["tone_map"][level] = t
                    if t["acc"]:
                        # 升降记号：专业 ♯ / ♭ 字形，缩小贴在数字左上角；零宽度，完全不占间距与音符空间
                        glyph = self.acc_glyph.get(t["acc"], t["acc"])
                        self._add(Item("text", x=digit_x + 0.015 * S, y=y_tone - self.acc_float_dy,
                                       text=glyph, size=self.acc_float_px, color=self.note_color,
                                       family=self.acc_family, align="center", bold=True))
                    self._add(Item("text", x=digit_x, y=y_tone, text=t["digit"], size=S, color=self.note_color,
                                   family=self.digit_family, align="left", bold=False))
                    # 八度点：逐个音符标在自己的正上方 / 正下方（低八度点在各自数字与减时线下方）
                    tp = t["pitch"]
                    if tp is not None and tp.octave != 0:
                        if tp.octave > 0:
                            fy = high_dot_y(y_tone)
                            for k in range(min(tp.octave, 4)):
                                self._add(Item("circle", x=t["digit_cx"], y=fy - k * self.dot_row,
                                               radius=self.dot_r, color=self.note_color))
                        else:
                            _ul_ld = t.get("ul")
                            fy = low_dot_y(y_tone, int(_ul_ld) if _ul_ld is not None else sym.underlines)
                            for k in range(min(-tp.octave, 4)):
                                self._add(Item("circle", x=t["digit_cx"], y=fy + k * self.dot_row,
                                               radius=self.dot_r, color=self.note_color))

                # 表情/演奏记号：重音 >、装饰音（波音/颤音/回音/滑音）、延长记号（弧+点）、换气记号
                orn_set = set(getattr(sym, "ornaments", None) or ()) if sym.kind == "note" else set()
                if vis_tones and (getattr(sym, "accent", False) or getattr(sym, "fermata", False)
                                  or getattr(sym, "breath", False) or orn_set):
                    top_t_mk = min(vis_tones, key=lambda tt: float(tt.get("y", y_base)))
                    top_y_mk = float(top_t_mk.get("y", y_base))
                    tp_mk = top_t_mk.get("pitch")
                    oct_mk = min(max(0, tp_mk.octave), 4) if tp_mk is not None else 0
                    oct_ext_mk = (0.07 * S + 2.0 * self.dot_r + (oct_mk - 1) * self.dot_row) if oct_mk > 0 else 0.0
                    top_clear_mk = top_y_mk - self.cap_h - oct_ext_mk
                    has_acc_mk = bool(getattr(sym, "accent", False))
                    if has_acc_mk:
                        self._add(Item("text", x=cx, y=top_clear_mk - 0.10 * S, text=">",
                                       size=max(11.0, S * 0.78), color=self.note_color,
                                       family=self.ui_family, bold=True, align="center"))
                    if orn_set:
                        orn_y = top_clear_mk - (0.80 * S if has_acc_mk else 0.42 * S)
                        for oid in ORNAMENT_ORDER:
                            if oid in orn_set:
                                self._draw_ornament(oid, cx, orn_y, S)
                    if getattr(sym, "fermata", False):
                        if orn_set:
                            fy = top_clear_mk - 1.04 * S
                        elif has_acc_mk:
                            fy = top_clear_mk - 0.62 * S
                        else:
                            fy = top_clear_mk - 0.20 * S
                        self._add(Item("arc", x=cx - 0.34 * S, y=fy, x2=cx + 0.34 * S, y2=fy,
                                       lift=0.26 * S, width=max(1.5, S * 0.070), color=self.note_color))
                        self._add(Item("circle", x=cx, y=fy - 0.085 * S,
                                       radius=max(1.7, self.dot_r * 0.95), color=self.note_color))
                    if getattr(sym, "breath", False):
                        self._draw_breath_mark(cx + e["digit_area_w"] / 2.0 + 0.13 * S,
                                               top_y_mk - 0.60 * S, S)

                # 倚音（小音符）：前倚音在主音左上方，后倚音在主音右上方；短倚音带斜线，长倚音不带
                if sym.kind == "note" and getattr(sym, "graces", None) and vis_tones:
                    pre_gs = [gp for gp in sym.graces if not getattr(gp, "after", False)]
                    post_gs = [gp for gp in sym.graces if getattr(gp, "after", False)]
                    gsz = max(10.5, S * 0.53)
                    gfam = self.digit_family
                    gfm = self._fm(gfam, gsz, False)
                    g_gap = 0.045 * S
                    grace_top_y = min(t["y"] for t in vis_tones)
                    gy = grace_top_y - 0.94 * S
                    gr = max(1.0, self.dot_r * 0.52)

                    def _grace_acc_w(gp) -> float:
                        return gsz * 0.34 if gp.acc else 0.0

                    def _draw_grace_digit(gp, x0: float):
                        if gp.acc:
                            gglyph = self.acc_glyph.get(gp.acc, gp.acc)
                            self._add(Item("text", x=x0, y=gy - 0.28 * S, text=gglyph,
                                           size=max(8.0, gsz * 0.62), color=self.note_color,
                                           family=self.acc_family, align="left", bold=True))
                        dx = x0 + _grace_acc_w(gp)
                        self._add(Item("text", x=dx, y=gy, text=str(gp.digit), size=gsz,
                                       color=self.note_color, family=gfam, align="left"))
                        dcx = dx + gfm.horizontalAdvance(str(gp.digit)) / 2.0
                        if gp.octave > 0:
                            for k in range(min(gp.octave, 2)):
                                self._add(Item("circle", x=dcx, y=gy - gsz * 0.82 - k * (self.dot_d * 0.62),
                                               radius=gr, color=self.note_color))
                        elif gp.octave < 0:
                            for k in range(min(-gp.octave, 2)):
                                self._add(Item("circle", x=dcx, y=gy + gsz * 0.26 + k * (self.dot_d * 0.62),
                                               radius=gr, color=self.note_color))

                    if pre_gs:
                        ws = [gfm.horizontalAdvance(str(gp.digit)) + g_gap + _grace_acc_w(gp) for gp in pre_gs]
                        anchor_x = min(t["digit_left"] for t in vis_tones)
                        gx = anchor_x - sum(ws) - 0.03 * S
                        g_start_x = gx
                        for gp, w in zip(pre_gs, ws):
                            _draw_grace_digit(gp, gx)
                            gx += w
                        if any(not getattr(gp, "long", False) for gp in pre_gs):
                            self._add(Item("line", x=g_start_x - 0.05 * S, y=gy + 0.16 * S,
                                           x2=anchor_x - 0.05 * S, y2=gy - 0.13 * S,
                                           width=max(1.15, S * 0.048), color=self.note_color, cap="round"))
                    if post_gs:
                        ws = [gfm.horizontalAdvance(str(gp.digit)) + g_gap + _grace_acc_w(gp) for gp in post_gs]
                        anchor_r = max(t["digit_right"] for t in vis_tones)
                        gx = anchor_r + 0.09 * S
                        g_start_x = gx
                        for gp, w in zip(post_gs, ws):
                            _draw_grace_digit(gp, gx)
                            gx += w
                        if any(not getattr(gp, "long", False) for gp in post_gs):
                            self._add(Item("line", x=g_start_x - 0.03 * S, y=gy + 0.16 * S,
                                           x2=gx - 0.04 * S, y2=gy - 0.13 * S,
                                           width=max(1.15, S * 0.048), color=self.note_color, cap="round"))

                # 附点：单轨合并逐音分别标在各自数字右侧（不同声部可有不同附点）；其余模式沿用整列一个附点
                _per_dot = any(t.get("dot") is not None for t in vis_tones)
                if _per_dot:
                    for t in vis_tones:
                        if t.get("dot"):
                            ax = t["digit_right"] + self._dot_gap_px() + self.dot_r
                            ay = t["y"] - 0.055 * S
                            self._add(Item("circle", x=ax, y=ay, radius=self.dot_r, color=self.note_color))
                elif sym.aug_dot:
                    # 附点位置靠下：类似中文句号“。”相对文字的位置（数字右下、贴近基线），并紧跟前音
                    ax = cx + e["digit_area_w"] / 2.0 + self._dot_gap_px() + self.dot_r
                    ay = (min(t["y"] for t in vis_tones) if vis_tones else y_base) - 0.055 * S
                    self._add(Item("circle", x=ax, y=ay, radius=self.dot_r, color=self.note_color))

                # 歌词：每条有歌词的音轨各占一段行；同一音轨多段歌词在该轨自己的行段内
                # 逐段纵向排列，始终紧跟在本音轨音符正下方（合唱总谱每轨一行，多段词上下对齐）。
                lyr_px = vm.get("lyric_px", max(12.0, S * 0.80))
                lyr_row_step = float(vm.get("lyric_row_step", lyr_px * 1.42) or (lyr_px * 1.42))
                lyr_gap = float(vm.get("lyric_gap_top", 0.68 * S))
                ly_y = (y_base + row_down_px + vm.get("below_tone", 0.0)
                        + lyr_gap + lyr_px * 0.86) if sym.kind == "note" else 0.0
                ly_map_box: dict[int, float] = {}
                if sym.kind == "note":
                    lyr_tracks = vm.get("lyric_tracks") or []
                    vcounts = vm.get("lyric_verse_counts") or {}
                    row_base: dict[int, int] = {}
                    cursor = 0
                    for lti in lyr_tracks:
                        row_base[int(lti)] = cursor
                        cursor += max(1, int(vcounts.get(int(lti), 1) or 1))
                    ly_map_box = {int(lti): ly_y + ri * lyr_row_step for lti, ri in row_base.items()}
                    def _fit_lyr_size(txt: str) -> float:
                        # 一音多字且文字宽于本音符槽宽时，略缩小字号以避免压到相邻歌词（不低于 0.68×）
                        if len(txt) <= 1:
                            return lyr_px
                        est = sum(0.58 if ord(ch) < 128 else 1.0 for ch in txt) * lyr_px
                        maxw = max(1.0, float(slot) * 0.98)
                        if est > maxw:
                            return max(lyr_px * 0.68, lyr_px * maxw / est)
                        return lyr_px
                    lbt = getattr(sym, "lyrics_by_track", None) or {}
                    lvt = getattr(sym, "verse_lyrics_by_track", None) or {}
                    if lbt and lyr_tracks:
                        for lti in lyr_tracks:
                            lti = int(lti)
                            ri0 = row_base.get(lti)
                            if ri0 is None:
                                continue
                            verses = lvt.get(lti) or lvt.get(str(lti)) or [lbt.get(lti, "")]
                            nv = max(1, int(vcounts.get(lti, len(verses) or 1) or 1))
                            for vv in range(nv):
                                ltxt = verses[vv] if vv < len(verses) else ""
                                if not ltxt:
                                    continue
                                yy = ly_y + (ri0 + vv) * lyr_row_step
                                lsz = _fit_lyr_size(ltxt)
                                self._add(Item("text", x=cx, y=yy, text=ltxt, size=lsz,
                                               color=self.note_color, family=self.ui_family, align="center"))
                                # v2.7.4：同一音轨多段歌词时，在每段首句首音左侧自动标注 “1.” “2.” 段号
                                if nv >= 2 and (lti, vv, sym.start) in self._verse_number_marks():
                                    n_px = max(10.5, lyr_px * 0.90)
                                    n_txt = f"{vv + 1}."
                                    nfm = self._fm(self.ui_family, n_px, False)
                                    lfm_w = self._fm(self.ui_family, lsz, False).horizontalAdvance(ltxt)
                                    x_num = cx - max(lfm_w, 0.9 * S) / 2.0 - 0.12 * S
                                    self._add(Item("text", x=x_num, y=yy, text=n_txt, size=n_px,
                                                   color=self.note_color, family=self.ui_family,
                                                   align="right"))
                    elif getattr(sym, "lyric", ""):
                        ltxt = sym.lyric
                        lsz = _fit_lyr_size(ltxt)
                        self._add(Item("text", x=cx, y=ly_y, text=ltxt, size=lsz,
                                       color=self.note_color, family=self.ui_family, align="center"))
                        if ((0, 0, sym.start) in self._verse_number_marks()):
                            n_px = max(10.5, lyr_px * 0.90)
                            nfm = self._fm(self.ui_family, n_px, False)
                            lfm_w = self._fm(self.ui_family, lsz, False).horizontalAdvance(ltxt)
                            self._add(Item("text", x=cx - max(lfm_w, 0.9 * S) / 2.0 - 0.12 * S,
                                           y=ly_y, text="1.", size=n_px,
                                           color=self.note_color, family=self.ui_family, align="right"))

                # 高亮框（空白占位不画框）
                if sym.kind != "blank":
                    _vbox = vis_tones if sym.kind == "note" else tones
                    top_t = _vbox[-1] if _vbox else None
                    bot_t = _vbox[0] if _vbox else None
                    top_oct = top_t["pitch"].octave if (top_t and top_t["pitch"] is not None) else 0
                    bot_oct = bot_t["pitch"].octave if (bot_t and bot_t["pitch"] is not None) else 0
                    up_ext = (0.07 * S + 2.0 * self.dot_r + (min(top_oct, 4) - 1) * self.dot_row) if top_oct > 0 else 0.0
                    box_top_tone_y = min(t["y"] for t in _vbox) if _vbox else y_base
                    box_bot_tone_y = max(t["y"] for t in _vbox) if _vbox else y_base
                    box_top = box_top_tone_y - self.cap_h - up_ext - (0.07 * S if up_ext else 0.10 * S)
                    _ul_box = min(sym.underlines, 4)
                    for _tv in vis_tones:
                        _bv = _tv.get("ul")
                        if _bv is not None:
                            _ul_box = max(_ul_box, min(int(_bv), 4))
                    bot_blk = (self.ul_first + (_ul_box - 1) * self.ul_gap + self.ul_thick) if _ul_box > 0 else 0.02 * S
                    down_ext = (0.07 * S + 2.0 * self.dot_r + (min(-bot_oct, 4) - 1) * self.dot_row) if bot_oct < 0 else 0.0
                    box_bottom = box_bot_tone_y + bot_blk + down_ext + 0.05 * S
                    box_w = max(e["content_w"] + 0.24 * S, e["digit_area_w"] + 0.36 * S)
                    if sym.aug_dot:
                        box_w += 0.30 * S + 2.0 * self.dot_r
                    box_w = min(box_w, max(e["content_w"] * 0.5, slot - 0.04 * S))
                    box_x = cx - box_w / 2.0
                    if sym.kind == "note" and getattr(sym, "graces", None):
                        gw = e.get("grace_w", 0.0)
                        box_x -= gw * 0.55
                        box_w += gw * 0.55
                        box_top = min(box_top, y_base - 1.32 * S)
                    self._add_box(gi, page, box_x, box_top, box_w, box_bottom - box_top, sym.start,
                                  sym.start + sym.dur, sym.kind, sym=sym,
                                  lyric_x=cx if sym.kind == "note" else None,
                                  lyric_y=ly_y if sym.kind == "note" else None,
                                  lyric_y_map=ly_map_box if sym.kind == "note" else None,
                                  lyric_row_step=lyr_row_step if sym.kind == "note" else 0.0)

                if sym.kind == "note":
                    tone_pos = {}
                    for t in vis_tones:
                        tp_o = t.get("pitch")
                        oct_up = min(max(0, tp_o.octave), 4) if tp_o is not None else 0
                        oct_ext = (0.07 * S + 2.0 * self.dot_r + (oct_up - 1) * self.dot_row) if oct_up > 0 else 0.0
                        tone_pos[t["idx"]] = (t["digit_left"], t["digit_right"],
                                              t["y"] - self.cap_h - oct_ext - 0.10 * S)
                    line_heads.append({"sym": sym, "gi": gi, "page": page, "sys": sys_index,
                                       "cx": cx, "slot": slot,
                                       "digit_right": cx + e["digit_area_w"] / 2.0,
                                       "digit_left": cx - e["digit_area_w"] / 2.0,
                                       "tie_base_y": tie_base_y,
                                       "tone_pos": tone_pos})
                cur_x += slot
            cur_x += _gap_draw(me, "trail", gscale)
            if run:
                runs.append(run)

            # 连音记号（三连音 3 / 五连音 5 / 七连音 7…）：上方圆滑连音弧 + 弧线正中数字；
            # 弧度加大，数字与弧线相交处用背景色留空（圆弧从数字背后穿过但不相交）
            k_tg = 0
            ents = me["entries"]
            while k_tg < len(ents):
                g_tg = int(ents[k_tg].get("tgroup", 0) or 0)
                if g_tg:
                    grp_tg = []
                    while k_tg < len(ents) and int(ents[k_tg].get("tgroup", 0) or 0) == g_tg:
                        grp_tg.append(ents[k_tg])
                        k_tg += 1
                    n_tup_draw = int(getattr(grp_tg[0]["sym"], "tuplet_num", 0) or 0) or len(grp_tg)
                    if len(grp_tg) >= 2 and n_tup_draw >= 2:
                        xs_t = [g_e["cx"] for g_e in grp_tg]
                        y_tl = y_base - self.cap_h - dot_up_ext - 0.15 * S
                        tx1 = xs_t[0] - S * 0.22
                        tx2 = xs_t[-1] + S * 0.22
                        lift_t = 0.48 * S
                        self._add(Item("arc", x=tx1, y=y_tl, x2=tx2, y2=y_tl, lift=lift_t,
                                       width=max(1.4, S * 0.062), color=self.note_color))
                        tup_txt = str(n_tup_draw)
                        tup_sz = max(11.0, S * 0.54)
                        tup_fm = self._fm(self.ui_family, tup_sz, True)
                        tup_w = tup_fm.horizontalAdvance(tup_txt)
                        tup_cx = (tx1 + tx2) / 2.0
                        y_apex = y_tl - lift_t * 0.75
                        # 留空（挖去背景）：让连音弧线在数字处断开，数字上下不被线穿过
                        clr_w = tup_w + 0.24 * S
                        clr_h = tup_sz * 1.04
                        self._add(Item("rect", x=tup_cx - clr_w / 2.0, y=y_apex - clr_h / 2.0,
                                       w=clr_w, h=clr_h, radius=2.5, color=self.page_bg))
                        self._add(Item("text", x=tup_cx, y=y_apex + tup_sz * 0.34, text=tup_txt,
                                       size=tup_sz, color=self.note_color,
                                       family=self.ui_family, bold=True, align="center"))
                else:
                    k_tg += 1

            # 减时线：同一拍内成组连画；和弦按各行分别画，每个音符的减时线都紧贴在自己的数字正下方；
            # 相邻两拍（两组）之间留出清晰可见的间隙，绝不连在一起。
            idx_map = {id(e): k for k, e in enumerate(ents)}
            ul_gap_x = max(2.2, 0.10 * S)
            def _e_has_underlines(ev):
                if ev is None or ev["sym"].kind in ("dash", "blank"):
                    return False
                if ev["sym"].underlines > 0:
                    return True
                return any((t.get("ul") or 0) > 0 for t in (ev.get("tones") or []) if not t.get("hidden"))
            def _ul_clamp(seg_x1, seg_x2, first_cx, last_cx, first_i, last_i):
                prev_e = ents[first_i - 1] if first_i > 0 else None
                if _e_has_underlines(prev_e):
                    pcx = prev_e.get("cx")
                    if pcx is not None:
                        seg_x1 = max(seg_x1, (pcx + first_cx) / 2.0 + ul_gap_x / 2.0)
                nxt_e = ents[last_i + 1] if last_i + 1 < len(ents) else None
                if _e_has_underlines(nxt_e):
                    ncx = nxt_e.get("cx")
                    if ncx is not None:
                        seg_x2 = min(seg_x2, (last_cx + ncx) / 2.0 - ul_gap_x / 2.0)
                if seg_x2 < seg_x1 + 1.0:
                    mid = (first_cx + last_cx) / 2.0
                    seg_x1, seg_x2 = mid - 0.6, mid + 0.6
                return seg_x1, seg_x2

            for rr in runs:
                max_ul = 0
                for e in rr:
                    for t in e["tone_map"].values():
                        _ut = t.get("ul")
                        max_ul = max(max_ul, int(_ut) if _ut is not None else e["sym"].underlines)
                row_keys = sorted({_rk for e in rr for _rk in (e.get("tone_map") or {}).keys()})
                first_i = idx_map.get(id(rr[0]), 0)
                last_i = idx_map.get(id(rr[-1]), len(ents) - 1)
                for row in row_keys:
                    for lev in range(1, min(max_ul, 4) + 1):
                        seg_x1 = None
                        seg_x2 = 0.0
                        seg_y = 0.0
                        first_cx = last_cx = None
                        for e in rr:
                            t = e["tone_map"].get(row)
                            _ut_e = t.get("ul") if t is not None else None
                            if t is None:
                                _ul_eff = 0      # 该行本列没有音符：不借列级减时线补画
                            else:
                                _ul_eff = int(_ut_e) if _ut_e is not None else e["sym"].underlines
                            if t is not None and _ul_eff >= lev:
                                half = t["dw"] / 2.0 + 0.045 * S
                                x1 = t["digit_cx"] - half
                                x2 = t["digit_cx"] + half
                                yy = t["y"] + self.ul_first + (lev - 1) * self.ul_gap
                                if seg_x1 is None:
                                    seg_x1, seg_x2, seg_y = x1, x2, yy
                                    first_cx = t["digit_cx"]
                                else:
                                    seg_x2 = x2
                                    seg_y = yy
                                last_cx = t["digit_cx"]
                            else:
                                if seg_x1 is not None:
                                    c1, c2 = _ul_clamp(seg_x1, seg_x2, first_cx, last_cx, first_i, last_i)
                                    draw_ul(c1, c2, seg_y)
                                    seg_x1 = None
                        if seg_x1 is not None:
                            c1, c2 = _ul_clamp(seg_x1, seg_x2, first_cx, last_cx, first_i, last_i)
                            draw_ul(c1, c2, seg_y)

            # 结构记号（反复/房子/转调/变速）只在主谱表画；力度与渐强线每个声部按本轨归属画
            if self._has_score_marks:
                _draw_measure_marks(mnum_cur, x_m0, mw, draw_global=draw_global_marks)
            _lead_draw = _gap_draw(me, "lead", gscale)
            _trail_draw = _gap_draw(me, "trail", gscale)
            _trail_edge = x_m0 + mw - (self.final_extra if me["has_final"] else 0.0)
            if record_handles:
                self.measure_handles.append({
                    "page": page, "measure": int(m.number), "x": x_m0 + mw,
                    "x0": x_m0, "y0": bar_top, "y1": bar_bottom, "outer_w": float(mw),
                    "final": bool(me["has_final"]),
                    "lead_px": float(_lead_draw), "trail_px": float(_trail_draw),
                    "note_x0": float(x_m0 + _lead_draw), "note_x1": float(_trail_edge - _trail_draw),
                    "manual": bool(me.get("manual_w")),
                })
            x = x_m0 + mw
            if me["has_final"]:
                final_bar_x = x_m0 + mw - self.final_extra
            end_bar_x = x_m0 + mw

        last_mnum_end = None
        try:
            last_mnum_end = int(system[-1]["measure"].number)
        except Exception:
            last_mnum_end = None
        if end_bar_x is not None and last_mnum_end in repeat_end_map:
            _draw_repeat_end(end_bar_x)
        elif final_bar_x is not None:
            # 终止线：参考简谱风格 —— 左细线比普通小节线略厚，右粗线约为左线 1.5 倍（不再过粗）
            gap_fb = self.final_gap
            thick_w = self.final_thick
            self._add(Item("line", x=final_bar_x, y=bar_top, x2=final_bar_x, y2=bar_bottom,
                           width=self.final_thin, color=self.note_color, cap="flat"))
            # 粗线中心：细线中心 + 细线半宽 + 白色间隙 + 粗线半宽
            xt = final_bar_x + self.final_thin / 2.0 + gap_fb + thick_w / 2.0
            self._add(Item("line", x=xt, y=bar_top, x2=xt, y2=bar_bottom,
                           width=thick_w, color=self.note_color, cap="flat"))
        elif end_bar_x is not None:
            # 行末小节线：每行最后一个小节结束时，在行末补上小节线（下一行行首小节线照常保留）
            if last_mnum_end in repeat_start_set:
                _draw_repeat_start(end_bar_x)
            else:
                self._add(Item("line", x=end_bar_x, y=bar_top, x2=end_bar_x, y2=bar_bottom,
                               width=self.bar_w, color=self.note_color, cap="flat"))

        # 前奏/片段无含义括号：跨小节/跨系统的大圆括号（纯视觉标记，不影响时值与播放）
        self._draw_phrase_parens(system, mark_sources or [], bar_top, bar_bottom)
        # 连音线
        self.y = y_base + vm["below"] + S * (0.50 + 1.05 * max(0.0, self.line_spacing))

    def _draw_phrase_paren(self, x_tip: float, y_top: float, y_bot: float, S: float, side: str = "open"):
        """绘制一个细长、尖端收锋的填充圆括号（open=“(”，close=“)”）。"""
        h = max(1.0, y_bot - y_top)
        w = max(2.2, 0.16 * S)
        if side == "open":
            cmds = [
                ("M", x_tip, y_top),
                ("C", x_tip - 1.30 * w, y_top + 0.16 * h, x_tip - 1.30 * w, y_bot - 0.16 * h, x_tip, y_bot),
                ("C", x_tip - 0.62 * w, y_bot - 0.20 * h, x_tip - 0.62 * w, y_top + 0.20 * h, x_tip, y_top),
                ("Z",),
            ]
        else:
            cmds = [
                ("M", x_tip, y_top),
                ("C", x_tip + 1.30 * w, y_top + 0.16 * h, x_tip + 1.30 * w, y_bot - 0.16 * h, x_tip, y_bot),
                ("C", x_tip + 0.62 * w, y_bot - 0.20 * h, x_tip + 0.62 * w, y_top + 0.20 * h, x_tip, y_top),
                ("Z",),
            ]
        self._add_path(cmds, fill=True)

    def _draw_phrase_parens(self, system: list[dict], mark_sources: list[int],
                            bar_top: float, bar_bottom: float):
        """按 Track.paren_ranges 在系统首尾绘制无含义前奏括号；跨系统时起始行只画左括号、
        结束行只画右括号（与参考谱图2一致）。"""
        if not mark_sources:
            return
        S = self.S
        ranges: list[tuple[Fraction, Fraction]] = []
        seen: set = set()
        for si in mark_sources:
            if not (0 <= si < len(self.score.tracks)):
                continue
            tr = self.score.tracks[si]
            for rng in (getattr(tr, "paren_ranges", None) or []):
                try:
                    rs, re = Fraction(rng[0]), Fraction(rng[1])
                except Exception:
                    continue
                if re > rs and (rs, re) not in seen:
                    seen.add((rs, re))
                    ranges.append((rs, re))
        if not ranges or not system:
            return
        try:
            m_first = int(system[0]["measure"].number)
            m_last = int(system[-1]["measure"].number)
            mlen = self.score.measure_len
            t_sys_start = Fraction(m_first - 1) * mlen
            t_sys_end = Fraction(m_last) * mlen
        except Exception:
            return
        ents: list[tuple[Fraction, Fraction, dict]] = []
        for me in system:
            for e in me.get("entries", []):
                sym = e.get("sym")
                if sym is None:
                    continue
                st = Fraction(sym.start)
                en = st + Fraction(sym.dur or 0)
                ents.append((st, en, e))
        ents.sort(key=lambda x: (x[0], x[1]))
        ents_x = sorted(ents, key=lambda x: (float(x[2].get("abs_left", x[2].get("x_left", 0.0))), x[0]))
        y_top = bar_top - 0.04 * S
        y_bot = bar_bottom + 0.04 * S
        content_l = self._content_left()
        content_r = self.W - self.margin
        pw = max(2.2, 0.16 * S)
        bulge = 1.30 * pw
        for rs, re in ranges:
            if not (re > t_sys_start and rs < t_sys_end):
                continue
            idx_in = [i for i, (st, en, _e) in enumerate(ents_x) if en > rs and st < re]
            if not idx_in:
                continue
            inside = [ents_x[i] for i in idx_in]
            draw_open = (t_sys_start <= rs < t_sys_end)
            draw_close = (t_sys_start < re <= t_sys_end)
            if not (draw_open or draw_close):
                continue
            if draw_open:
                st0, _en0, e0 = inside[0]
                x_first = float(e0.get("abs_left", e0.get("x_left", content_l)))
                bar_x0 = float(e0.get("measure_start_x", content_l) or content_l)
                m_open = int(rs // mlen) + 1 if mlen > 0 else 1
                clear_l = self._phrase_paren_clearances(m_open, True)
                # 括号曲线最外缘必须位于小节线/反复线右侧 clear_l 之外，绝不与小节线相交
                x_tip = max(x_first - 0.30 * S, bar_x0 + clear_l + bulge + 0.03 * S)
                self._draw_phrase_paren(x_tip, y_top, y_bot, S, side="open")
            if draw_close:
                # 括号终点：若结束音后紧跟增时线（"-"，可能恰在终点拍位），右括号放在增时线之后
                ci = idx_in[-1]
                j = ci + 1
                while j < len(ents_x):
                    stj, _enj, ej = ents_x[j]
                    syj = ej.get("sym")
                    if (syj is not None and getattr(syj, "kind", "") == "dash"
                            and stj <= re + Fraction(1, 1000)):
                        ci = j
                        j += 1
                        continue
                    break
                _st1, _en1, e1 = ents_x[ci]
                x_last = (float(e1.get("abs_left", e1.get("x_left", content_l)))
                          + float(e1.get("ink_w", 0.8 * S)))
                bar_x1 = float(e1.get("measure_bar_x", 0.0) or 0.0)
                m_close = (int(re // mlen) if mlen > 0 and re % mlen == 0
                           else (int(re // mlen) + 1 if mlen > 0 else 1))
                clear_r = self._phrase_paren_clearances(m_close, False)
                # 曲线最右缘必须收在小节线/反复线左侧 clear_r 之外，不贴线也不压线
                limit_tip = (bar_x1 - clear_r - bulge) if bar_x1 > 0.0 else (content_r - bulge)
                x_tip = min(x_last + 0.26 * S, limit_tip)
                x_tip = max(content_l, x_tip)
                self._draw_phrase_paren(x_tip, y_top, y_bot, S, side="close")

    def _add_box(self, gi: int, page: int, x: float, y: float, w: float, h: float,
                 beat_start: Fraction, beat_end: Fraction, kind: str, sym=None,
                 lyric_x=None, lyric_y=None, lyric_y_map=None, lyric_row_step: float = 0.0):
        self.symbols.append(SymBox(page=page, x=x, y=y, w=w, h=h, group=gi,
                                   beat_start=beat_start, beat_end=beat_end, kind=kind, sym=sym,
                                   lyric_x=float(lyric_x if lyric_x is not None else x + w / 2.0),
                                   lyric_y=float(lyric_y if lyric_y is not None else y + h),
                                   lyric_y_map=dict(lyric_y_map or {}),
                                   lyric_row_step=float(lyric_row_step or 0.0)))

    @staticmethod
    def _tie_idx(sym, flag: str) -> set:
        s = getattr(sym, flag + "_idx", None)
        if s:
            return set(s)
        if getattr(sym, flag, False):
            return set(range(len(sym.pitches)))
        return set()

    def _draw_ties(self, heads: list[dict]):
        """逐音绘制连音线：每个音轨各自调用（line_heads 按声部独立），和弦中每个音独立一条弧线。"""
        S = self.S
        for i, h in enumerate(heads):
            sym = h["sym"]
            hid1 = set(getattr(sym, "hidden_idx", None) or ())
            out_idx = self._tie_idx(sym, "tie_out") - hid1
            if not out_idx or i + 1 >= len(heads):
                continue
            nxt = heads[i + 1]
            nsym = nxt["sym"]
            hid2 = set(getattr(nsym, "hidden_idx", None) or ())
            in_idx = self._tie_idx(nsym, "tie_in") - hid2
            if not in_idx:
                continue
            tpos1 = h.get("tone_pos") or {}
            tpos2 = nxt.get("tone_pos") or {}
            for ti in sorted(out_idx):
                if ti not in tpos1:
                    continue
                p_midi = sym.pitches[ti].midi if ti < len(sym.pitches) else None
                tj = None
                if ti in in_idx and ti < len(nsym.pitches) and nsym.pitches[ti].midi == p_midi:
                    tj = ti
                else:
                    for cand in sorted(in_idx):
                        if cand < len(nsym.pitches) and nsym.pitches[cand].midi == p_midi:
                            tj = cand
                            break
                if tj is None or tj not in tpos2:
                    continue
                _l1, r1, y1 = tpos1[ti]
                l2, _r2, y2 = tpos2[tj]
                x1 = r1 + 0.06 * S
                x2 = l2 - 0.06 * S
                if nxt["page"] == h["page"] and nxt["sys"] == h["sys"] and x2 > x1 + 0.1 * S:
                    dist = x2 - x1
                    dy_t = abs(y2 - y1)
                    lift = min(max(0.16 * S + 0.075 * dist, 0.17 * S), 0.40 * S) + min(0.12 * S, dy_t * 0.18)
                    # 延音线分别落在前后两个同音的实际高度上：和弦叠写时某音换行后，
                    # 弧线应连到同音的新行（斜向弧），不能画成连向邻音高度的水平弧（看起来像连音线）
                    self.pages[h["page"]].append(Item("arc", x=x1, y=y1, x2=x2, y2=y2,
                                                      lift=lift, width=max(1.5, S * 0.072),
                                                      color=self.note_color))
                else:
                    # 跨行：行尾与下一行行首各画半截弧（每个音各自一条）
                    self.pages[h["page"]].append(Item("arc", x=x1, y=y1, x2=x1 + 0.48 * S, y2=y1 - 0.03 * S,
                                                      lift=0.24 * S, width=max(1.5, S * 0.072),
                                                      color=self.note_color))
                    self.pages[nxt["page"]].append(Item("arc", x=x2 - 0.48 * S, y=y2 + 0.03 * S, x2=x2, y2=y2,
                                                        lift=0.24 * S, width=max(1.5, S * 0.072),
                                                        color=self.note_color))

    def _draw_footers(self):
        if not self.o.show_page_numbers:
            return
        n = len(self.pages)
        for i in range(n):
            if i == 0 and len(self.pages[i]) == 0:
                continue
            txt = f"第 {i + 1} 页 · 共 {n} 页"
            fy = self.H - max(16.0, min(self.margin_bottom * 0.45, _mm_to_px(9.0)))
            self.pages[i].append(Item("text", x=self.W / 2.0, y=fy,
                                      text=txt, size=self.small_px, color=self.muted,
                                      family=self.ui_family, align="center"))


def layout_score(score: Score, opts: RenderOptions, mode: str = "multi",
                 lines: Optional[list[JLine]] = None) -> LayoutResult:
    # v2.8：第 5 种输出方式“五线谱总谱”走独立模块，原有 4 种简谱模式完全不变。
    if mode == "staff":
        from .staff_layout import layout_staff_score
        return layout_staff_score(score, opts)
    if lines is None:
        sel_n = len([t for t in score.tracks if t.selected and t.notes])
        pad_other = bool(mode in ("multi", "choir", "score") and getattr(opts, "pad_other_tracks", True) and sel_n > 1)
        blank = bool(getattr(opts, "other_track_rest", "zero") == "blank")
        lines = build_lines(score, mode, pad_other=pad_other, blank_rests=blank)
    engine = _LayoutEngine(score, lines, opts, mode=mode)
    return engine.run()