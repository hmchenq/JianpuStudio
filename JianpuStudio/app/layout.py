# -*- coding: utf-8 -*-
"""简谱排版引擎：把简谱行计算为可绘制的图元（页/文本/线/圆/弧），不依赖窗口。"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from PySide6.QtGui import QFont, QFontMetricsF

from .jianpu_line import JLine, JMeasure, JSymbol, build_lines, value_to_glyph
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
    "acc_float",    # 升降号浮标（缩小写在音符左上、不占长度）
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
    accidental_float: bool = True      # 升降号浮标：缩小写在音符左上方，写在间距中不占长度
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
    kind: str                      # text | line | circle | arc | rect
    x: float = 0.0
    y: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    text: str = ""
    size: float = 0.0
    color: str = "#000000"
    family: str = ""
    bold: bool = False
    align: str = "left"            # left | center | right（x 为左端/中心/右端）
    width: float = 1.0             # 线宽
    w: float = 0.0                 # rect 宽 / ellipse 直径
    h: float = 0.0                 # rect 高 / ellipse 直径
    radius: float = 0.0            # 圆角 / 圆半径
    lift: float = 0.0              # 弧的拱高
    cap: str = "round"             # 线端样式 round | flat
    rot: float = 0.0               # ellipse 旋转角度（度）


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
        self.choir = (self.mode == "choir")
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
                                     or getattr(sc, "tempo_changes", None))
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
        # 浮标式升降号（像调号 1=♭B 那样：缩小、加粗、写在音符左上方；写在间距中，不占音符长度）
        self.acc_float_px = max(8, int(round(S * 0.52)))
        self.acc_float_dy = 0.46 * S
        ffm = self._fm(self.ui_family, self.acc_float_px, True)
        self._acc_fw = {"": 0.0}
        for a in ("#", "b"):
            self._acc_fw[a] = ffm.horizontalAdvance(a)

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
            acc_w = self._fm(self.ui_family, acc_px, True).horizontalAdvance(acc)
            self._add(Item("text", x=x, y=y0 - mp * 0.46, text=acc, size=acc_px,
                           color=self.note_color, family=self.ui_family, bold=True, align="left"))
            x += acc_w + mp * 0.015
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

        # ---- 第二行：曲速记号 ♩ = 82（紧跟在调号/拍号正下方）
        y_tempo = y0 + mp * 1.52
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
                        acc_w = 0.0 if o.accidental_float else self._acc_w.get(p.acc, 0.0)
                        dw = self._dw.get(str(p.digit), self._dw["0"])
                        _is_prim = bool(_pg >= 0 and i < len(_srcs)
                                        and any(int(g) == _pg for g, _n in (_srcs[i] or [])))
                        _tg_i = _tg_all.get(i)
                        tones.append({"pitch": p, "digit": str(p.digit), "acc": p.acc, "acc_w": acc_w,
                                      "dw": dw, "level": n - 1 - i, "hidden": i in _hid,
                                      "primary": _is_prim, "src": list(_srcs[i]) if i < len(_srcs) else [],
                                      "ul": (int(_tg_i[0]) if _tg_i else None),
                                      "dot": (bool(_tg_i[1]) if _tg_i else None)})
                content_w = max((t["acc_w"] + t["dw"]) for t in tones)
                digit_area_w = max(t["dw"] for t in tones)
                # 浮标式升降号：写在音符左上方、优先落在间距里；间距过窄时略撑开墨迹宽
                acc_overhang = 0.0
                if o.accidental_float:
                    for t in tones:
                        if t["acc"]:
                            acc_overhang = max(acc_overhang, max(0.0, self._acc_fw.get(t["acc"], 0.0) - 0.10 * S))
                if acc_overhang > 0:
                    content_w = max(content_w, digit_area_w + 2.0 * acc_overhang + 0.02 * S)
                _gv_sym = getattr(sym, "glyph_dur", None)
                d = float(_gv_sym if _gv_sym is not None else (sym.dur if sym.dur and sym.dur > 0 else 1.0))
                fd = 0
                j = idx + 1
                while j < nsym and syms[j].kind == "dash":
                    fd += 1
                    j += 1
                if sym.aug_dot and fd > 0 and d - fd < d / 1.5:
                    fd = 0
                d = max(0.0625, d - fd)
                base_d = (d / 1.5) if sym.aug_dot else d
                grace_w = (len(sym.graces) * S * 0.46 + S * 0.12) if (sym.kind == "note" and sym.graces) else 0.0
                e["ink_w"] = content_w + grace_w
                e["cx_off"] = grace_w + content_w / 2.0
                e["content_w"] = content_w
                e["digit_area_w"] = digit_area_w
                e["grace_w"] = grace_w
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
                    # 单轨合并：主声部（第一所选音轨）固定在最上行（保持旋律行连续），
                    # 其余声部的音按音高从高到低叠在主声部下方，不再随和弦延续上下漂移。
                    prim = [i for i, t in enumerate(tones) if t.get("primary")]
                    other = [i for i, t in enumerate(tones) if not t.get("primary")]
                    prim.sort(key=lambda i: -tones[i].get("pitch").midi)
                    other.sort(key=lambda i: -tones[i].get("pitch").midi)
                    levels = [0.0] * n
                    for k, i in enumerate(prim):
                        levels[i] = float(k)
                    for k, i in enumerate(other):
                        levels[i] = float(len(prim) + k)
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
                if getattr(sym, "tuplet_group", 0):
                    has_tuplet = True
                if sym.kind != "blank":
                    rows_ul = max(rows_ul, min(sym.underlines, 4))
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
            top_ext = max(top_ext, 1.36 * S)   # 给主音左上方的倚音（小音符）留出空间
        if lm.get("has_tuplet"):
            top_ext += 1.06 * S                # 连音弧线（弧度加大、数字居中穿弧）标在音符/八度点上方
        if lm.get("has_accent"):
            top_ext += 0.42 * S
        if lm.get("has_fermata"):
            top_ext += 0.72 * S
        if lm.get("has_breath"):
            top_ext += 0.08 * S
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
        lyric_px = max(11.0, S * 0.66)
        lyric_row_step = lyric_px * 1.28
        lyr_rows = max(1, int(lm.get("lyric_row_count", 1) or 1))
        lyric_space = (0.28 * S + lyric_px * 0.86 + (lyr_rows - 1) * lyric_row_step + 0.24 * lyric_px) if lm.get("has_lyric") else 0.0
        below = row_down_px + below_tone + lyric_space + 0.05 * S
        return dict(above=above, below=below, ul_block=ul_block, dot_up_ext=dot_up_ext,
                    dot_down_tail=dot_down_tail, chord_step=chord_step, top_ext=top_ext,
                    below_tone=below_tone, tie_space=tie_space, lyric_px=lyric_px,
                    lyric_space=lyric_space, chord_up=chord_up, chord_depth=chord_depth,
                    lyric_tracks=list(lm.get("lyric_tracks") or []),
                    lyric_verse_counts=dict(lm.get("lyric_verse_counts") or {}),
                    lyric_row_count=lyr_rows, lyric_row_step=lyric_row_step,
                    row_offsets=dict(lm.get("row_offsets") or {}),
                    row_up_px=row_up_px, row_down_px=row_down_px)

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
            self._place_system(gi, system, is_last_system, si, line_heads, lm, vm)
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

    def _layout_choir(self):
        o = self.o
        S = self.S
        nst = len(self.jlines)
        # 声部组信息（每条音轨一个组，供点选/播放高亮使用）
        for li, jline in enumerate(self.jlines):
            self.groups.append(GroupInfo(name=jline.name, sources=list(jline.source_indices),
                                         start_page=self.page_idx, end_page=self.page_idx))
        # 左侧括号 + 声部标签占用的缩进
        label_px = max(12, int(round(S * 0.62)))
        labels = [self._choir_voice_label(jl.name, li) for li, jl in enumerate(self.jlines)]
        lfm = self._fm(self.ui_family, label_px, True)
        max_lw = max([lfm.horizontalAdvance(t) for t in labels] or [0.0])
        indent = max(2.15 * S, max_lw + 1.30 * S)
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
            # 2) 对齐小节宽度：同一小节号在所有音轨取最大固有宽度，保证小节线纵向对齐
            target_w = [0.0] * nm
            for li in range(nst):
                for mi in range(nm):
                    me = all_entries[li][mi]
                    w_out = float(me.get("outer_w", me.get("width", 0.0)))
                    if w_out > target_w[mi]:
                        target_w[mi] = w_out
            for li in range(nst):
                for mi in range(nm):
                    me = all_entries[li][mi]
                    extra = self.final_extra if me.get("has_final") else 0.0
                    self._set_measure_width(me, max(self.pad_m * 2.0 + 1.0, target_w[mi] - extra))
            # 3) 用同一套小节宽度划分系统（所有音轨共享同一换行/小节列位置）
            skeleton = all_entries[0]
            for me in skeleton:
                me["outer_w"] = me["width"] + (self.final_extra if me.get("has_final") else 0.0)
            systems = self._group_systems(skeleton)
            heads_by_staff: list[list[dict]] = [[] for _ in range(nst)]
            for si, sys_skel in enumerate(systems):
                mnums = [int(me["measure"].number) for me in sys_skel]
                mset = set(mnums)
                is_last = (si == len(systems) - 1)
                staff_entries: list[list[dict]] = []
                staff_lm: list[dict] = []
                staff_vm: list[dict] = []
                staff_need: list[float] = []
                for li in range(nst):
                    ents = [me for me in all_entries[li] if int(me["measure"].number) in mset]
                    self._assign_vertical_shifts(ents)
                    lm = self._line_metrics(ents)
                    vm = self._vertical_metrics(lm)
                    staff_entries.append(ents)
                    staff_lm.append(lm)
                    staff_vm.append(vm)
                    staff_need.append(float(vm["above"]) + float(vm["below"]))
                gap_staff = S * 0.62
                bottom_after = S * (0.62 + 0.85 * max(0.0, self.line_spacing))
                total_h = sum(staff_need) + gap_staff * max(0, nst - 1) + bottom_after
                _page_top = float(getattr(self, "_page_content_top", self.margin_top))
                if self.y + total_h > self._content_bottom() and self.y > _page_top + 1.0:
                    self._new_page()
                    for grp in self.groups:
                        grp.end_page = max(grp.end_page, self.page_idx)
                cur_top = self.y
                bounds: list[tuple[float, float]] = []
                for li in range(nst):
                    ents = staff_entries[li]
                    lm = staff_lm[li]
                    vm = staff_vm[li]
                    self.y = cur_top
                    heads: list[dict] = []
                    self._place_system(li, ents, is_last, si, heads, lm, vm,
                                       draw_numbers=(li == 0),
                                       record_handles=(li == 0),
                                       draw_global_marks=(li == 0))
                    heads_by_staff[li].extend(heads)
                    y_base_i = cur_top + float(vm["above"])
                    rows_up_i = lm.get("rows_up", 0)
                    bar_top_i = (y_base_i - float(vm.get("row_up_px", 0.0) or 0.0) - self.cap_h
                                 - (vm.get("dot_up_ext", 0.0) + 0.02 * S if rows_up_i else 0.03 * S))
                    bar_bottom_i = (y_base_i + float(vm.get("row_down_px", 0.0) or 0.0)
                                    + float(vm.get("below_tone", 0.0)) + 0.02 * S)
                    bounds.append((bar_top_i, bar_bottom_i))
                    # 声部标签（位于总括号右侧、本声部音符左侧，垂直居中）
                    lbl = labels[li]
                    y_lbl = (bar_top_i + bar_bottom_i) / 2.0 + label_px * 0.34
                    x_lbl = self.margin + indent - 0.42 * S
                    self._add(Item("text", x=x_lbl, y=y_lbl, text=lbl, size=label_px,
                                   color=self.note_color, family=self.ui_family, bold=True, align="right"))
                    cur_top += staff_need[li] + gap_staff
                # 左侧连括号（把本系统所有声部括在一起）
                if bounds:
                    bx = self.margin + 0.08 * S
                    y_top_b = bounds[0][0]
                    y_bot_b = bounds[-1][1]
                    bw = max(2.0, 0.095 * S)
                    arm = max(0.28 * S, label_px * 0.42)
                    self._add(Item("line", x=bx, y=y_top_b, x2=bx, y2=y_bot_b,
                                   width=bw, color=self.note_color, cap="flat"))
                    self._add(Item("line", x=bx, y=y_top_b, x2=bx + arm, y2=y_top_b,
                                   width=bw, color=self.note_color, cap="flat"))
                    self._add(Item("line", x=bx, y=y_bot_b, x2=bx + arm, y2=y_bot_b,
                                   width=bw, color=self.note_color, cap="flat"))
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

    def _place_system(self, gi: int, system: list[dict], is_last_system: bool, sys_index: int,
                      line_heads: list[dict], lm: dict, vm: dict,
                      draw_numbers: bool = True, record_handles: bool = True,
                      draw_global_marks: bool = True):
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
        if abs(target - total_w) > 1e-6 and total_gaps > 1e-6:
            budget = target - total_ink - total_extra
            gscale = max(0.0, budget / total_gaps) if budget > 1e-6 else 0.0

        page = self.page_idx
        y_base = self.y + vm["above"]
        tie_base_y = y_base - vm["top_ext"] - 0.015 * S
        chord_up = float(lm.get("chord_up", 0) or 0)
        row_up_px = float(vm.get("row_up_px", 0.0) or 0.0)
        row_down_px = float(vm.get("row_down_px", chord_depth * step) or 0.0)
        row_offsets = vm.get("row_offsets") or lm.get("row_offsets") or {}
        bar_top = y_base - row_up_px - self.cap_h - (dot_up_ext + 0.02 * S if rows_up else 0.03 * S)
        bar_bottom = y_base + row_down_px + vm["below_tone"] + 0.02 * S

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
        dyn_map = dict(getattr(sc_marks, "dynamics", None) or {})
        hair_map = dict(getattr(sc_marks, "hairpins", None) or {})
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

        def _draw_measure_marks(mnum: int, x0: float, mwidth: float):
            if mnum in kc_by_m:
                kc = kc_by_m[mnum]
                txt = str(kc[3] or "").strip() or "转调"
                self._add(Item("text", x=x0 + 0.04 * S, y=bar_top - 1.68 * S, text=txt,
                               size=self.small_px * 1.06, color=self.note_color,
                               family=self.ui_family, bold=True, align="left"))
            if mnum in tc_by_m:
                yy_tc = bar_top - (1.46 * S if mnum in kc_by_m else 1.14 * S)
                self._add(Item("text", x=x0 + 0.04 * S, y=yy_tc, text=f"♩={float(tc_by_m[mnum]):g}",
                               size=self.small_px * 1.02, color=self.note_color,
                               family=self.ui_family, align="left"))
            if mnum in volta_map:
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
                               size=max(11.0, S * 0.64), color=self.note_color,
                               family=self.ui_family, bold=True, align="left"))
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
            mw = m_ink + (me["width"] - m_ink) * gscale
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
            cur_x = x_m0 + me.get("lead_gap", self.pad_m) * gscale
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
                if sym.underlines > 0 and sym.kind != "blank":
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
                for ti, t in enumerate(tones):
                    if t.get("hidden"):
                        # 持续音：在应写增时线的整拍位置画“—”（与真实时值对应，不再重复数字和延音弧线）
                        _on_beat = False
                        try:
                            for _sg, _sni in (t.get("src") or []):
                                if 0 <= _sg < len(self.score.tracks):
                                    _snt = self.score.tracks[_sg].notes[_sni] if 0 <= _sni < len(self.score.tracks[_sg].notes) else None
                                    if _snt is None or getattr(_snt, "grace", False) or _snt.dur <= 0:
                                        continue
                                    if not (_snt.start <= sym.start < _snt.end):
                                        continue
                                    if _snt.start.denominator == 1 and sym.start.denominator == 1:
                                        if _snt.dur == Fraction(3, 2):
                                            _ndash = 0
                                        else:
                                            _ndash = max(0, int(_snt.dur) - 1)
                                        _dbeat = int(sym.start - _snt.start)
                                        if 1 <= _dbeat <= _ndash:
                                            _on_beat = True
                                            break
                        except Exception:
                            _on_beat = False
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
                        if o.accidental_float:
                            # 浮标式变音记号：像调号一样缩小、加粗，写在音符左上方，落在音符间距里，不占音符长度
                            self._add(Item("text", x=digit_x + 0.10 * S, y=y_tone - self.acc_float_dy, text=t["acc"],
                                           size=self.acc_float_px, color=self.note_color, family=self.ui_family,
                                           align="right", bold=True))
                        else:
                            self._add(Item("text", x=digit_x, y=y_tone - 0.045 * S, text=t["acc"], size=self.acc_px,
                                           color=self.note_color, family=self.digit_family, align="right", bold=False))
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

                # 表情/演奏记号：重音 >、延长记号（弧+点）、呼吸记号
                if vis_tones and (getattr(sym, "accent", False) or getattr(sym, "fermata", False)
                                  or getattr(sym, "breath", False)):
                    top_t_mk = min(vis_tones, key=lambda tt: float(tt.get("y", y_base)))
                    top_y_mk = float(top_t_mk.get("y", y_base))
                    tp_mk = top_t_mk.get("pitch")
                    oct_mk = min(max(0, tp_mk.octave), 4) if tp_mk is not None else 0
                    oct_ext_mk = (0.07 * S + 2.0 * self.dot_r + (oct_mk - 1) * self.dot_row) if oct_mk > 0 else 0.0
                    top_clear_mk = top_y_mk - self.cap_h - oct_ext_mk
                    if getattr(sym, "accent", False):
                        self._add(Item("text", x=cx, y=top_clear_mk - 0.10 * S, text=">",
                                       size=max(11.0, S * 0.78), color=self.note_color,
                                       family=self.ui_family, bold=True, align="center"))
                    if getattr(sym, "fermata", False):
                        fy = top_clear_mk - 0.20 * S
                        self._add(Item("arc", x=cx - 0.34 * S, y=fy, x2=cx + 0.34 * S, y2=fy,
                                       lift=0.26 * S, width=max(1.5, S * 0.070), color=self.note_color))
                        self._add(Item("circle", x=cx, y=fy - 0.085 * S,
                                       radius=max(1.7, self.dot_r * 0.95), color=self.note_color))
                    if getattr(sym, "breath", False):
                        self._add(Item("text", x=cx + e["digit_area_w"] / 2.0 + 0.22 * S,
                                       y=top_y_mk - 0.20 * S, text=",",
                                       size=max(11.0, S * 0.74), color=self.note_color,
                                       family=self.ui_family, bold=True, align="center"))

                # 倚音（小音符）：写在主音左上方，带一条小斜线，不占独立拍位
                if sym.kind == "note" and getattr(sym, "graces", None) and vis_tones:
                    gsz = max(11.0, S * 0.55)
                    gfam = self.digit_family
                    gfm = self._fm(gfam, gsz, False)
                    g_gap = 0.05 * S
                    ws = []
                    for gp in sym.graces:
                        w = gfm.horizontalAdvance(str(gp.digit)) + g_gap
                        if gp.acc:
                            w += gfm.horizontalAdvance(gp.acc) * 0.72 + 0.02 * S
                        ws.append(w)
                    anchor_x = min(t["digit_left"] for t in vis_tones)
                    gx = anchor_x - sum(ws) - 0.03 * S
                    g_start_x = gx
                    grace_top_y = min(t["y"] for t in vis_tones) if vis_tones else y_base
                    gy = grace_top_y - 0.94 * S
                    for gp, w in zip(sym.graces, ws):
                        if gp.acc:
                            self._add(Item("text", x=gx + 0.05 * S, y=gy - 0.34 * S, text=gp.acc, size=gsz * 0.78,
                                           color=self.note_color, family=self.ui_family, bold=True, align="left"))
                        dx = gx + ((gfm.horizontalAdvance(gp.acc) * 0.72 + 0.03 * S) if gp.acc else 0.0)
                        self._add(Item("text", x=dx, y=gy, text=str(gp.digit), size=gsz, color=self.note_color,
                                       family=gfam, align="left"))
                        dcx = dx + gfm.horizontalAdvance(str(gp.digit)) / 2.0
                        gr = max(1.1, self.dot_r * 0.55)
                        if gp.octave > 0:
                            for k in range(min(gp.octave, 2)):
                                self._add(Item("circle", x=dcx, y=gy - gsz * 0.84 - k * (self.dot_d * 0.62),
                                               radius=gr, color=self.note_color))
                        elif gp.octave < 0:
                            for k in range(min(-gp.octave, 2)):
                                self._add(Item("circle", x=dcx, y=gy + gsz * 0.26 + k * (self.dot_d * 0.62),
                                               radius=gr, color=self.note_color))
                        gx += w
                    self._add(Item("line", x=g_start_x - 0.02 * S, y=gy + 0.16 * S,
                                   x2=anchor_x - 0.05 * S, y2=gy - 0.14 * S,
                                   width=max(1.2, S * 0.052), color=self.note_color, cap="round"))

                # 附点：单轨合并逐音分别标在各自数字右侧（不同声部可有不同附点）；其余模式沿用整列一个附点
                _per_dot = any(t.get("dot") is not None for t in vis_tones)
                if _per_dot:
                    for t in vis_tones:
                        if t.get("dot"):
                            ax = t["digit_right"] + 0.10 * S + self.dot_r
                            ay = t["y"] - 0.055 * S
                            self._add(Item("circle", x=ax, y=ay, radius=self.dot_r, color=self.note_color))
                elif sym.aug_dot:
                    # 附点位置靠下：类似中文句号“。”相对文字的位置（数字右下、贴近基线）
                    ax = cx + e["digit_area_w"] / 2.0 + 0.15 * S + self.dot_r
                    ay = (min(t["y"] for t in vis_tones) if vis_tones else y_base) - 0.055 * S
                    self._add(Item("circle", x=ax, y=ay, radius=self.dot_r, color=self.note_color))

                # 歌词：每条有歌词的音轨各占一段行；同一音轨多段歌词在该轨自己的行段内
                # 逐段纵向排列，始终紧跟在本音轨音符正下方（合唱总谱每轨一行，多段词上下对齐）。
                lyr_px = vm.get("lyric_px", max(11.0, S * 0.66))
                lyr_row_step = float(vm.get("lyric_row_step", lyr_px * 1.28) or (lyr_px * 1.28))
                ly_y = (y_base + row_down_px + vm.get("below_tone", 0.0)
                        + 0.28 * S + lyr_px * 0.86) if sym.kind == "note" else 0.0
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
                                self._add(Item("text", x=cx, y=yy, text=ltxt, size=_fit_lyr_size(ltxt),
                                               color=self.note_color, family=self.ui_family, align="center"))
                    elif getattr(sym, "lyric", ""):
                        self._add(Item("text", x=cx, y=ly_y, text=sym.lyric, size=_fit_lyr_size(sym.lyric),
                                       color=self.note_color, family=self.ui_family, align="center"))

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
                    bot_blk = (self.ul_first + (min(sym.underlines, 4) - 1) * self.ul_gap + self.ul_thick) if sym.underlines > 0 else 0.02 * S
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
            cur_x += me.get("trail_gap", self.pad_m) * gscale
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
            def _ul_clamp(seg_x1, seg_x2, first_cx, last_cx, first_i, last_i):
                prev_e = ents[first_i - 1] if first_i > 0 else None
                if prev_e is not None and prev_e["sym"].kind not in ("dash", "blank") and prev_e["sym"].underlines > 0:
                    pcx = prev_e.get("cx")
                    if pcx is not None:
                        seg_x1 = max(seg_x1, (pcx + first_cx) / 2.0 + ul_gap_x / 2.0)
                nxt_e = ents[last_i + 1] if last_i + 1 < len(ents) else None
                if nxt_e is not None and nxt_e["sym"].kind not in ("dash", "blank") and nxt_e["sym"].underlines > 0:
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

            if draw_global_marks and self._has_score_marks:
                _draw_measure_marks(mnum_cur, x_m0, mw)
            _lead_draw = me.get("lead_gap", self.pad_m) * gscale
            _trail_draw = me.get("trail_gap", self.pad_m) * gscale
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

        # 连音线
        self.y = y_base + vm["below"] + S * (0.50 + 1.05 * max(0.0, self.line_spacing))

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
    if lines is None:
        sel_n = len([t for t in score.tracks if t.selected and t.notes])
        pad_other = bool(mode in ("multi", "choir") and getattr(opts, "pad_other_tracks", True) and sel_n > 1)
        blank = bool(getattr(opts, "other_track_rest", "zero") == "blank")
        lines = build_lines(score, mode, pad_other=pad_other, blank_rests=blank)
    engine = _LayoutEngine(score, lines, opts, mode=mode)
    return engine.run()