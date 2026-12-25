# -*- coding: utf-8 -*-
"""五线谱总谱排版（v2.8 模块化增补，独立于简谱排版引擎）。

设计目标：
- 完全复用 `LayoutResult / Item / SymBox / RenderOptions`，因此预览、PNG/PDF/SVG 导出、
  逐音符播放高亮、点选音符修改与行内歌词编辑都沿用现有通道，不改原有 4 种简谱输出方式；
- 直接读取 Score / Track / Note 的音高、时值、歌词通道、力度/渐强渐弱/重音/延长/呼吸/装饰音、
  反复与房子、转调、逐小节变速等数据，保证五线谱显示与实际演奏/MIDI 导出使用同一份音轨数据；
- 所有音乐符号（谱号、升降号、休止符、符尾、括号、延长记号等）都用矢量图元绘制，
  不依赖系统是否安装音乐字体，离线/打包环境显示一致。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from PySide6.QtGui import QFont, QFontMetricsF

from .jianpu_line import (ORNAMENT_ORDER, decompose_duration, pitch_to_jianpu,
                          tuplet_info_for_dur)
from .layout import (A4_H_MM, A4_W_MM, GroupInfo, Item, LayoutResult, RenderOptions, SymBox,
                     _mm_to_px, mix)
from .model import Score, Track
from .theory import DEGREE_SEMITONE, KEY_CHOICES, _FLAT_MAP, _SHARP_MAP, key_label, tonic_base_midi


# ============================================================================= 音高/调号
_LETTERS = "CDEFGAB"
_NAT_PC = (0, 2, 4, 5, 7, 9, 11)
_SHARP_ORDER = "FCGDAEB"
_FLAT_ORDER = "BEADGCF"

# 调名 -> (主音字母, 主音变音) ；覆盖 KEY_CHOICES 中全部写法（含 #C/bD、#F/bG）
_TONIC_SPELL = {
    (0, False): ("C", 0), (1, False): ("C", 1), (2, False): ("D", 0), (3, False): ("D", 1),
    (4, False): ("E", 0), (5, False): ("F", 0), (6, False): ("F", 1), (7, False): ("G", 0),
    (8, False): ("G", 1), (9, False): ("A", 0), (10, False): ("A", 1), (11, False): ("B", 0),
    (0, True): ("C", 0), (1, True): ("D", -1), (2, True): ("D", 0), (3, True): ("E", -1),
    (4, True): ("E", 0), (5, True): ("F", 0), (6, True): ("G", -1), (7, True): ("G", 0),
    (8, True): ("A", -1), (9, True): ("A", 0), (10, True): ("B", -1), (11, True): ("B", 0),
}


@dataclass
class _KeySig:
    tonic: int
    use_flats: bool
    label: str
    tonic_letter: int
    scale_letters: list[int]          # 7 个音级对应字母（主音起）
    scale_alters: list[int]           # 7 个音级对应调号升降（-1/0/+1）
    alters: list[int]                 # 按字母 C..B 的调号升降
    sharps: int
    flats: int
    sig_letters: list[str]            # 按谱面顺序排列的升降号字母

    def key_alter(self, letter: int) -> int:
        return self.alters[int(letter) % 7]


def _key_sig(tonic: int, use_flats: bool) -> _KeySig:
    tonic = int(tonic) % 12
    use_flats = bool(use_flats)
    tl_s, t_alt = _TONIC_SPELL.get((tonic, use_flats), ("C", 0))
    tl = _LETTERS.index(tl_s)
    scale_letters: list[int] = []
    scale_alters: list[int] = []
    alters = [0] * 7
    for d in range(7):
        letter = (tl + d) % 7
        target_pc = (tonic + DEGREE_SEMITONE[d + 1]) % 12
        diff = (target_pc - _NAT_PC[letter]) % 12
        alter = diff if diff <= 6 else diff - 12
        if alter < -1 or alter > 1:
            alter = 0
        scale_letters.append(letter)
        scale_alters.append(alter)
        alters[letter] = alter
    sig_letters = [ch for ch in _SHARP_ORDER if alters[_LETTERS.index(ch)] > 0]
    sig_letters += [ch for ch in _FLAT_ORDER if alters[_LETTERS.index(ch)] < 0]
    return _KeySig(tonic=tonic, use_flats=use_flats, label=key_label(tonic, use_flats),
                   tonic_letter=tl, scale_letters=scale_letters, scale_alters=scale_alters,
                   alters=alters, sharps=len([a for a in alters if a > 0]),
                   flats=len([a for a in alters if a < 0]), sig_letters=sig_letters)


def _key_at_measure(score: Score, measure_no: int) -> _KeySig:
    """取某小节生效的调号（含 `转1=` 逐小节转调）。"""
    tonic, use_flats = int(score.tonic), bool(score.use_flats)
    best_m = -1
    for kc in (getattr(score, "key_changes", None) or []):
        try:
            km = int(kc[0])
            if km <= int(measure_no) and km >= best_m:
                best_m = km
                tonic, use_flats = int(kc[1]), bool(kc[2])
        except Exception:
            continue
    return _key_sig(tonic, use_flats)


@dataclass
class _Spell:
    step: int
    alter: int
    letter: int
    octave: int
    accidental: str = ""    # "#" / "b" / "n" / ""


def _spell_pitch(pitch: int, ks: _KeySig) -> tuple[int, int, int, int]:
    """MIDI 音高 -> (全音阶位置 step, 变音 alter, 字母 0..6, 八度)。
    拼写与简谱 1=… 的音级一致，C4=60 -> step 28。"""
    rel = (int(pitch) - tonic_base_midi(ks.tonic)) % 12
    acc_ch, digit = (_FLAT_MAP if ks.use_flats else _SHARP_MAP)[rel]
    deg = digit - 1
    letter = ks.scale_letters[deg]
    alter = ks.scale_alters[deg] + (1 if acc_ch == "#" else -1 if acc_ch == "b" else 0)
    natural_midi = int(pitch) - alter
    octave = int((natural_midi - _NAT_PC[letter]) // 12) - 1
    step = octave * 7 + letter
    return step, alter, letter, octave


# ============================================================================= 数据对象
@dataclass
class StaffSym:
    """兼容简谱 JSymbol 的最小接口，供预览点选修改/右键菜单/歌词编辑复用。"""
    kind: str = "note"
    pitches: list = field(default_factory=list)
    tone_src: list = field(default_factory=list)
    start: Fraction = Fraction(0)
    dur: Fraction = Fraction(1)
    measure: int = 0
    lyric: str = ""
    lyrics_by_track: dict = field(default_factory=dict)
    verse_lyrics_by_track: dict = field(default_factory=dict)
    accent: bool = False
    fermata: bool = False
    breath: bool = False
    ornaments: set = field(default_factory=set)
    graces: list = field(default_factory=list)
    tuplet: bool = False
    tuplet_group: int = 0
    tuplet_num: int = 0
    glyph_dur: Optional[Fraction] = None
    underlines: int = 0
    aug_dot: bool = False
    tie_in: bool = False
    tie_out: bool = False
    hidden_idx: set = field(default_factory=set)
    primary_idx: int = -1
    track_idx: int = 0
    # 额外给测试/调试使用的结构化信息（不影响既有逻辑）
    staff_clef: str = "treble"
    pitches_midi: list = field(default_factory=list)
    written_dur: Fraction = Fraction(1)
    stem_dir: int = 0          # 符干方向：+1 上 / -1 下 / 0 休止符
    voice_idx: int = 0         # 同谱表多声部声部序号（0 起；决定符干方向）
    full_measure_rest: bool = False


@dataclass
class _PitchToken:
    """极简 JPitch 兼容对象（供主窗口 _fmt_jp / MIDI 键盘替换音高使用）。"""
    acc: str
    digit: int
    octave: int
    midi: int


@dataclass
class _Event:
    kind: str                                 # note | rest
    track_idx: int
    stream_idx: int                           # 音轨内部的流序号（和声音符同流、不同时值分不同流）
    voice_idx: int = 0                        # 所在谱表内的声部序号（0 起；多声部时 0 符干上、1 符干下）
    start: Fraction = Fraction(0)             # 本绘制片段起始拍
    dur: Fraction = Fraction(0)               # 本绘制片段时值
    written_dur: Fraction = Fraction(1)       # 记谱时值（连音已还原）
    note_type: int = 2                        # 0 全音符 1 二分 2 四分 3 八分 4 十六分 5 三十二分 6 六十四分
    dots: int = 0
    tuplet_num: int = 0
    tuplet_group: int = 0
    pitches: list[int] = field(default_factory=list)
    source_idx: list[int] = field(default_factory=list)
    src_start: Fraction = Fraction(0)
    src_dur: Fraction = Fraction(0)
    tied_in: list[bool] = field(default_factory=list)
    tied_out: list[bool] = field(default_factory=list)
    accent: bool = False
    fermata: bool = False
    breath: bool = False
    ornaments: set = field(default_factory=set)
    lyric: str = ""
    verses: list[str] = field(default_factory=list)
    graces: list[dict] = field(default_factory=list)
    measure: int = 0
    full_measure_rest: bool = False
    # 拼写与版面
    spellings: list[_Spell] = field(default_factory=list)
    x: float = 0.0
    y: float = 0.0
    stem_dir: int = 0                         # +1 符干上 / -1 符干下
    stem_x: float = 0.0
    stem_tip_y: float = 0.0
    flags: int = 0
    beam_group: int = 0
    beam_y: float = 0.0
    page: int = -1
    line_idx: int = -1
    top_y: float = 0.0                        # 所属谱表五线顶部 y
    bottom_y: float = 0.0
    clef: str = "treble"
    sp: float = 9.0
    staff_idx: int = 0
    sym: Optional[StaffSym] = None
    tie_target: Optional["_Event"] = None


@dataclass
class _VoiceStream:
    track_idx: int
    stream_idx: int
    units: list[tuple[Fraction, Fraction, list[int], list[int]]]  # (start, end, pitches, note_indices)
    events: list[_Event] = field(default_factory=list)
    voice_idx: int = 0


@dataclass
class _Staff:
    tracks: list[int]
    staff_part: str = ""
    grand_part: str = ""
    clef: str = "treble"
    voices: list[_VoiceStream] = field(default_factory=list)
    events: list[_Event] = field(default_factory=list)
    events_by_measure: dict[int, list[_Event]] = field(default_factory=dict)
    dyn: dict[int, str] = field(default_factory=dict)
    hairpins: dict[int, str] = field(default_factory=dict)
    lyric_rows: list[tuple[int, int]] = field(default_factory=list)   # (track_idx, verse) 行顺序
    lyric_first_baseline: dict[int, float] = field(default_factory=dict)  # track_idx -> 第1段基线 y
    lyric_px: float = 13.0
    lyric_row_step: float = 16.0
    has_dyn: bool = False
    # 版面（每行系统重算）
    top_y: float = 0.0
    bottom_y: float = 0.0
    slot_top: float = 0.0
    slot_bottom: float = 0.0
    sp: float = 9.0
    h_above: float = 0.0
    h_below: float = 0.0


def _glyph_from_written(w: Fraction) -> tuple[int, int, Fraction]:
    """记谱时值 -> (note_type, dots, normalized_written)。"""
    w = Fraction(w)
    # 全音符（含附点全音符，常见 6 拍）
    table = {
        Fraction(4): (0, 0), Fraction(6): (0, 1),
        Fraction(2): (1, 0), Fraction(3): (1, 1),
        Fraction(1): (2, 0), Fraction(3, 2): (2, 1),
        Fraction(1, 2): (3, 0), Fraction(3, 4): (3, 1),
        Fraction(1, 4): (4, 0), Fraction(3, 8): (4, 1),
        Fraction(1, 8): (5, 0), Fraction(3, 16): (5, 1),
        Fraction(1, 16): (6, 0), Fraction(3, 32): (6, 1),
        Fraction(1, 32): (7, 0), Fraction(3, 64): (7, 1),
    }
    if w in table:
        t, d = table[w]
        return t, d, w
    # 超出常规范围的兜底：取最近的较长时值
    for cand, (t, d) in ((Fraction(4), (0, 0)), (Fraction(3), (1, 1)), (Fraction(2), (1, 0)),
                         (Fraction(3, 2), (2, 1)), (Fraction(1), (2, 0)), (Fraction(3, 4), (3, 1)),
                         (Fraction(1, 2), (3, 0)), (Fraction(1, 4), (4, 0)), (Fraction(1, 8), (5, 0)),
                         (Fraction(1, 16), (6, 0))):
        if w >= cand:
            return t, d, cand
    return 6, 0, Fraction(1, 16)


def _piece_durations(dur: Fraction) -> list[tuple[Fraction, Fraction]]:
    """把一段时值拆成可记谱的若干 (实际时值, 记谱时值)。"""
    if dur <= 0:
        return []
    info = tuplet_info_for_dur(dur)
    if info is not None:
        return [(dur, Fraction(info[2]))]
    parts = decompose_duration(dur, max_parts=8)
    out: list[tuple[Fraction, Fraction]] = []
    for p in parts:
        inf = tuplet_info_for_dur(p)
        if inf is not None:
            out.append((p, Fraction(inf[2])))
            continue
        _t, _d, w = _glyph_from_written(p)
        out.append((p, w))
    return out


# ============================================================================= 排版引擎
class _StaffEngine:
    def __init__(self, score: Score, opts: RenderOptions):
        self.score = score
        self.o = opts or RenderOptions()
        self.W = _mm_to_px(A4_W_MM)
        self.H = _mm_to_px(A4_H_MM)
        o = self.o
        self.margin = _mm_to_px(o.page_margin_mm if o.page_margin_on else 16.0)
        self.margin_top = _mm_to_px(o.page_margin_top_mm if o.page_margin_on else 16.0)
        self.margin_bottom = _mm_to_px(o.page_margin_bottom_mm if o.page_margin_on else 14.0)
        self.S = int(round(float(o.font_size or 16.0) * 96.0 / 72.0))
        self.sp = max(6.8, self.S * 0.44)
        self.note_color = o.note_color or "#1E2433"
        self.accent_color = o.accent_color or "#4F46E5"
        self.muted = mix(self.note_color, o.page_bg, 0.42)
        self.faint = mix(self.note_color, o.page_bg, 0.72)
        self.ui_family = o.font_family or "Microsoft YaHei"
        self.cn_family = "Microsoft YaHei"
        self.music_family = "Times New Roman"
        self.lyric_px = max(12.0, self.S * 0.68)
        self.small_px = max(10.0, self.S * 0.54)
        self.dyn_px = max(11.0, self.S * 0.66)
        self.lyric_row_step = self.lyric_px + 4.0
        self._fm_cache: dict[tuple, QFontMetricsF] = {}

        # 选中音轨（未勾选任何音轨时退回全部音轨）
        sel = [(i, t) for i, t in enumerate(score.tracks) if getattr(t, "selected", True)]
        if not sel:
            sel = list(enumerate(score.tracks))
        self.sel_tracks = sel
        self.track_to_group: dict[int, int] = {ti: gi for gi, (ti, _t) in enumerate(sel)}
        self.mlen = Fraction(getattr(score, "measure_len", Fraction(4)) or 4)
        if self.mlen <= 0:
            self.mlen = Fraction(4)
        max_end = Fraction(0)
        for _ti, tr in sel:
            for nt in tr.notes:
                if getattr(nt, "grace", False) or nt.dur <= 0:
                    continue
                if nt.end > max_end:
                    max_end = nt.end
        n_notes = int(math.ceil(float(max_end / self.mlen))) if max_end > 0 else 1
        try:
            min_m = int(getattr(score, "min_measures", 0) or 0)
        except Exception:
            min_m = 0
        self.n_measures = max(1, n_notes, min_m)

        # 所有小节调号 + 是否有转调
        base_ks = _key_sig(score.tonic, score.use_flats)
        kc_by_m = {}
        for kc in (getattr(score, "key_changes", None) or []):
            try:
                kc_by_m[int(kc[0])] = kc
            except Exception:
                continue
        self.key_sigs: dict[int, _KeySig] = {}
        for m in range(1, self.n_measures + 1):
            self.key_sigs[m] = _key_at_measure(score, m)
        self.key_change_measures = sorted(m for m in kc_by_m if 2 <= m <= self.n_measures
                                          and self.key_sigs.get(m) and self.key_sigs[m] != self.key_sigs.get(m - 1))

        # 全局记号
        self.repeat_start = set(int(x) for x in (getattr(score, "repeat_start", None) or []))
        self.repeat_end = {int(k): int(v) for k, v in (getattr(score, "repeat_end", None) or {}).items()}
        self.voltas = {int(k): str(v) for k, v in (getattr(score, "voltas", None) or {}).items()}
        self.tempo_changes = {}
        for tc in (getattr(score, "tempo_changes", None) or []):
            try:
                self.tempo_changes[int(tc[0])] = float(tc[1])
            except Exception:
                continue

        self.staves: list[_Staff] = []
        self._build_all()
        self.items_pages: list[list[Item]] = []
        self.symbols: list[SymBox] = []
        self.groups: list[GroupInfo] = []
        self.page_idx = 0
        self.y = self.margin_top
        self.line_idx = 0
        self._page_bottoms: list[float] = []
        self._line_geoms: list[dict] = []

    # ------------------------------------------------------------------ 度量文字宽度
    def _font(self, family: str, size: float, bold: bool = False, italic: bool = False) -> QFont:
        f = QFont(family or self.ui_family)
        f.setPixelSize(max(1, int(round(size))))
        f.setBold(bool(bold))
        f.setItalic(bool(italic))
        return f

    def _text_w(self, text: str, size: float, family: Optional[str] = None,
                bold: bool = False, italic: bool = False) -> float:
        key = (family or self.ui_family, int(round(size)), bool(bold), bool(italic))
        if key not in self._fm_cache:
            self._fm_cache[key] = QFontMetricsF(self._font(key[0], size, bold, italic))
        return float(self._fm_cache[key].horizontalAdvance(str(text or "")))

    # ------------------------------------------------------------------ 构建声部/事件
    def _marks_for(self, track_indices: list[int], attr: str) -> dict:
        """同 layout._marks_for_sources：按音轨分别记录，兼容旧的 Score 全局字典。"""
        tracks = getattr(self.score, "tracks", None) or []
        any_track = any(bool(getattr(t, attr, None)) for t in tracks)
        if not any_track:
            return dict(getattr(self.score, attr, None) or {})
        out: dict = {}
        for si in track_indices:
            if not (0 <= si < len(tracks)):
                continue
            tm = dict(getattr(tracks[si], attr, None) or {})
            if si == 0:
                for k, v in (getattr(self.score, attr, None) or {}).items():
                    tm.setdefault(k, v)
            for k, v in tm.items():
                out.setdefault(int(k), v)
        return out

    def _build_track_streams(self, track_idx: int, track: Track) -> list[_VoiceStream]:
        main_notes: list[tuple[int, object]] = []
        graces_all: list[dict] = []
        for ni, nt in enumerate(track.notes):
            try:
                if getattr(nt, "grace", False) or nt.dur <= 0:
                    graces_all.append({
                        "pitch": int(nt.pitch), "start": Fraction(nt.start),
                        "long": bool(getattr(nt, "grace_long", False)),
                        "after": bool(getattr(nt, "grace_after", False)),
                    })
                    continue
                main_notes.append((ni, nt))
            except Exception:
                continue

        # 同起止的和弦归成一个单元，再按时间不重叠贪心分配到流
        groups: dict[tuple, list[tuple[int, object]]] = {}
        for ni, nt in main_notes:
            groups.setdefault((Fraction(nt.start), Fraction(nt.end)), []).append((ni, nt))
        units_sorted = sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1]))
        streams_units: list[list[tuple[Fraction, Fraction, list[int], list[int]]]] = []
        stream_ends: list[Fraction] = []
        for (st, en), items in units_sorted:
            items.sort(key=lambda x: int(x[1].pitch))
            pitches = [int(nt.pitch) for _ni, nt in items]
            src_idx = [int(ni) for ni, _nt in items]
            slot = -1
            for k, last_end in enumerate(stream_ends):
                if last_end <= st:
                    slot = k
                    break
            if slot < 0:
                slot = len(streams_units)
                streams_units.append([])
                stream_ends.append(en)
            else:
                stream_ends[slot] = en
            streams_units[slot].append((st, en, pitches, src_idx))

        streams: list[_VoiceStream] = []
        for si, units in enumerate(streams_units):
            vs = _VoiceStream(track_idx=track_idx, stream_idx=si, units=units)
            vs.events = self._make_stream_events(track_idx, track, vs, graces_all)
            streams.append(vs)
        if not streams:
            vs = _VoiceStream(track_idx=track_idx, stream_idx=0, units=[])
            vs.events = self._make_empty_stream_events(track_idx)
            streams.append(vs)
        return streams

    def _make_stream_events(self, track_idx: int, track: Track, vs: _VoiceStream,
                            graces_all: list[dict]) -> list[_Event]:
        out: list[_Event] = []
        total_end = self.mlen * self.n_measures
        # 分配时值：先按绝对拍位排序生成，供后续休止填充
        raw_events: list[_Event] = []
        for st, en, pitches, src_idx in vs.units:
            cur = Fraction(st)
            end = min(Fraction(en), total_end)
            while cur < end:
                m_idx = int(cur // self.mlen)
                m_start = self.mlen * m_idx
                m_end = m_start + self.mlen
                seg_end = min(end, m_end)
                seg_dur = seg_end - cur
                pieces = _piece_durations(seg_dur)
                if not pieces:
                    break
                pos = cur
                for pi, (pd, pw) in enumerate(pieces):
                    first_src = (cur == st and pi == 0)
                    ntype, dots, wnorm = _glyph_from_written(pw)
                    tinfo = tuplet_info_for_dur(pd)
                    ev = _Event(
                        kind="note", track_idx=track_idx, stream_idx=vs.stream_idx,
                        start=pos, dur=pd, written_dur=pw, note_type=ntype, dots=dots,
                        tuplet_num=int(tinfo[0]) if tinfo else 0,
                        pitches=list(pitches), source_idx=list(src_idx),
                        src_start=Fraction(st), src_dur=Fraction(en - st),
                        tied_in=[bool((cur > st) or (pi > 0)) for _ in pitches],
                        tied_out=[bool((seg_end < en) or (pi < len(pieces) - 1)) for _ in pitches],
                        measure=m_idx + 1,
                    )
                    if first_src:
                        nt0 = track.notes[src_idx[0]] if 0 <= src_idx[0] < len(track.notes) else None
                        if nt0 is not None:
                            ev.accent = bool(getattr(nt0, "accent", False))
                            ev.fermata = bool(getattr(nt0, "fermata", False))
                            ev.breath = bool(getattr(nt0, "breath", False))
                            ev.ornaments = set(getattr(nt0, "ornaments", None) or ())
                            ev.lyric = str(getattr(nt0, "lyric", "") or "")
                            try:
                                ev.verses = list(nt0.all_lyrics())
                            except Exception:
                                ev.verses = [ev.lyric]
                        # 倚音：前倚音挂到其后第一个主音起音，后倚音挂到其前一个主音
                        for g in graces_all:
                            gs = g["start"]
                            if g["after"]:
                                if g["start"] == st or (gs <= st and abs(float(st - gs)) < 1e-6):
                                    ev.graces.append(dict(g))
                            else:
                                if gs <= st and abs(float(st - gs)) < 1e-6:
                                    ev.graces.append(dict(g))
                    pos += pd
                    raw_events.append(ev)
                cur = seg_end
        # 前倚音通常 start < 主音 start：按“之后第一个主音”归属
        pre_graces = [g for g in graces_all if not g["after"]]
        if pre_graces:
            note_events = sorted([e for e in raw_events if e.kind == "note"],
                                 key=lambda e: (e.src_start, e.start))
            for g in pre_graces:
                gs = g["start"]
                target = None
                for ev in note_events:
                    if ev.src_start >= gs:
                        target = ev
                        break
                if target is not None and not any(x["start"] == gs and x["pitch"] == g["pitch"]
                                                  for x in target.graces):
                    target.graces.append(dict(g))
        # 去除上面第一轮可能重复挂上的前倚音（仅保留正确挂接）
        # 简化：重新分配前倚音列表
        if pre_graces:
            for ev in raw_events:
                ev.graces = [g for g in ev.graces if g.get("after")]
            note_events = sorted([e for e in raw_events if e.kind == "note"],
                                 key=lambda e: (e.src_start, e.start))
            for g in pre_graces:
                gs = g["start"]
                for ev in note_events:
                    if ev.src_start >= gs:
                        ev.graces.append(dict(g))
                        break
        # 主声部（每条音轨的第 0 流）在空拍处补休止符；非主声部只在实际有音符处绘制
        prim_idx = 0 if vs.stream_idx == 0 else -1
        if prim_idx >= 0:
            by_m: dict[int, list[_Event]] = {}
            for ev in raw_events:
                by_m.setdefault(ev.measure, []).append(ev)
            filled: list[_Event] = []
            for m in range(1, self.n_measures + 1):
                m_start = self.mlen * (m - 1)
                m_end = m_start + self.mlen
                evs = sorted(by_m.get(m, []), key=lambda e: e.start)
                cur = m_start
                for ev in evs:
                    if ev.start > cur:
                        filled.extend(self._make_rests(track_idx, vs.stream_idx, m, cur, ev.start))
                    filled.append(ev)
                    cur = max(cur, ev.start + ev.dur)
                if cur < m_end:
                    filled.extend(self._make_rests(track_idx, vs.stream_idx, m, cur, m_end))
            out = sorted(filled, key=lambda e: (e.start, 0 if e.kind == "note" else 1))
        else:
            out = sorted(raw_events, key=lambda e: e.start)
        # 计算反复 / 移调 / 拼写（拼写依赖小节调号，且需要记录同小节临时升降号）
        for ev in out:
            if ev.kind == "rest" or not ev.pitches:
                continue
            ks = self._key_sig_for_event_measure(ev.measure)
            ev.spellings = [self._spell_for_pitch(p, ks) for p in ev.pitches]
        # 连续同类型连音组编号（每小节内每流，每 N 个成组）
        self._assign_tuplet_groups(out)
        return out

    def _make_empty_stream_events(self, track_idx: int) -> list[_Event]:
        out: list[_Event] = []
        for m in range(1, self.n_measures + 1):
            out.extend(self._make_rests(track_idx, 0, m, self.mlen * (m - 1), self.mlen * m))
        return out

    def _make_rests(self, track_idx: int, stream_idx: int, measure: int,
                    start: Fraction, end: Fraction) -> list[_Event]:
        dur = end - start
        if dur <= 0:
            return []
        out: list[_Event] = []
        if dur == self.mlen and start == self.mlen * (measure - 1):
            ev = _Event(kind="rest", track_idx=track_idx, stream_idx=stream_idx,
                        start=start, dur=dur, written_dur=self.mlen, note_type=0, dots=0,
                        measure=measure, full_measure_rest=True)
            return [ev]
        for pd, pw in _piece_durations(dur):
            ntype, dots, wnorm = _glyph_from_written(pw)
            tinfo = tuplet_info_for_dur(pd)
            out.append(_Event(kind="rest", track_idx=track_idx, stream_idx=stream_idx,
                              start=start, dur=pd, written_dur=pw, note_type=ntype, dots=dots,
                              tuplet_num=int(tinfo[0]) if tinfo else 0, measure=measure))
            start += pd
        return out

    def _key_sig_for_event_measure(self, measure: int) -> _KeySig:
        return self.key_sigs.get(int(measure), _key_sig(self.score.tonic, self.score.use_flats))

    def _spell_for_pitch(self, pitch: int, ks: _KeySig) -> _Spell:
        step, alter, letter, octave = _spell_pitch(pitch, ks)
        return _Spell(step=step, alter=alter, letter=letter, octave=octave, accidental="")

    @staticmethod
    def _assign_tuplet_groups(events: list[_Event]):
        tg_id = 0
        by_measure_stream: dict[tuple, list[_Event]] = {}
        for ev in events:
            if ev.tuplet_num >= 2:
                by_measure_stream.setdefault((ev.measure, ev.track_idx, ev.stream_idx), []).append(ev)
        for _key, seq in by_measure_stream.items():
            seq.sort(key=lambda e: e.start)
            k = 0
            while k < len(seq):
                n = seq[k].tuplet_num
                if n < 2:
                    k += 1
                    continue
                run = [seq[k]]
                j = k + 1
                while j < len(seq) and seq[j].tuplet_num == n and seq[j].start == seq[j - 1].start + seq[j - 1].dur:
                    run.append(seq[j])
                    j += 1
                pos = 0
                while pos + n <= len(run):
                    tg_id += 1
                    for s in run[pos:pos + n]:
                        s.tuplet_group = tg_id
                    pos += n
                k = j

    # ------------------------------------------------------------------ 建立谱表
    def _build_all(self):
        track_streams: dict[int, list[_VoiceStream]] = {}
        for ti, tr in self.sel_tracks:
            track_streams[ti] = self._build_track_streams(ti, tr)

        staves: list[_Staff] = []
        last_staff_by_part: dict[str, _Staff] = {}
        for ti, tr in self.sel_tracks:
            spart = str(getattr(tr, "staff_part", "") or "").strip()
            gpart = str(getattr(tr, "grand_part", "") or "").strip()
            target = last_staff_by_part.get(spart) if spart else None
            if target is not None and (not target.grand_part or not gpart or target.grand_part == gpart):
                staff = target
                staff.tracks.append(ti)
                staff.voices.extend(track_streams[ti])
                if not staff.grand_part and gpart:
                    staff.grand_part = gpart
            else:
                staff = _Staff(tracks=[ti], staff_part=spart, grand_part=gpart,
                               voices=list(track_streams[ti]))
                staves.append(staff)
                if spart:
                    last_staff_by_part[spart] = staff
        self.staves = staves

        # 谱号：显式指定优先；自动按音域中位音高（C4=60 为界）选择
        for staff in staves:
            clefs = [str(getattr(self.score.tracks[t], "staff_clef", "auto") or "auto") for t in staff.tracks]
            explicit = [c for c in clefs if c in ("treble", "bass")]
            if explicit:
                staff.clef = explicit[0]
            else:
                pitches = []
                for vs in staff.voices:
                    for st, en, ps, _src in vs.units:
                        pitches.extend(ps)
                if not pitches:
                    staff.clef = "treble"
                else:
                    pitches.sort()
                    med = pitches[len(pitches) // 2]
                    staff.clef = "bass" if med < 60 else "treble"

            # 事件列表 + 声部序号
            all_events: list[_Event] = []
            for vi, vs in enumerate(staff.voices):
                vs.voice_idx = vi
                for ev in vs.events:
                    ev.voice_idx = vi
                    ev.clef = staff.clef
                    ev.sp = self.sp
                    all_events.append(ev)
            all_events.sort(key=lambda e: (e.measure, e.start, 0 if e.kind == "note" else 1, e.voice_idx))
            staff.events = all_events
            by_m: dict[int, list[_Event]] = {}
            for ev in all_events:
                by_m.setdefault(ev.measure, []).append(ev)
            staff.events_by_measure = by_m
            staff.dyn = self._marks_for(staff.tracks, "dynamics")
            staff.hairpins = self._marks_for(staff.tracks, "hairpins")
            staff.has_dyn = bool(staff.dyn or staff.hairpins)
            # 歌词行：只给有歌词或显式多通道的音轨排歌词位
            rows: list[tuple[int, int]] = []
            for ti in staff.tracks:
                tr = self.score.tracks[ti]
                try:
                    nv = max(1, int(tr.lyric_verse_count()))
                except Exception:
                    nv = 1
                has_any = bool(getattr(tr, "lyric_channels", 1) > 1) or any(
                    (not getattr(nt, "grace", False)) and nt.dur > 0 and any(nt.all_lyrics())
                    for nt in tr.notes)
                if has_any:
                    for v in range(nv):
                        rows.append((ti, v))
            staff.lyric_rows = rows

        # 计算全曲密度，决定小节自然宽度
        self.measure_onsets: list[int] = []
        for m in range(1, self.n_measures + 1):
            mx = 1
            for ti, tr in self.sel_tracks:
                cnt = 0
                seen = set()
                for nt in tr.notes:
                    if getattr(nt, "grace", False) or nt.dur <= 0:
                        continue
                    if int(nt.start // self.mlen) + 1 == m:
                        key = (nt.start, nt.dur)
                        if key not in seen:
                            seen.add(key)
                            cnt += 1
                mx = max(mx, cnt)
            self.measure_onsets.append(mx)

    # ------------------------------------------------------------------ 谱面图元辅助
    def _new_page(self):
        self.page_idx = len(self.items_pages)
        self.items_pages.append([])
        self._page_bottoms.append(self.H - self.margin_bottom)

    def _items(self) -> list[Item]:
        return self.items_pages[self.page_idx]

    def _add(self, it: Item):
        self._items().append(it)

    def _line(self, x1, y1, x2, y2, w=1.0, color=None, cap="flat"):
        self._add(Item("line", x=float(x1), y=float(y1), x2=float(x2), y2=float(y2),
                       width=float(w), color=color or self.note_color, cap=cap))

    def _text(self, x, y, text, size, color=None, family=None, bold=False, italic=False, align="left"):
        self._add(Item("text", x=float(x), y=float(y), text=str(text), size=float(size),
                       color=color or self.note_color, family=family or self.ui_family,
                       bold=bool(bold), italic=bool(italic), align=align))

    def _rect(self, x, y, w, h, color=None, radius=0.0):
        self._add(Item("rect", x=float(x), y=float(y), w=float(w), h=float(h), radius=float(radius),
                       color=color or self.note_color))

    def _circle(self, x, y, r, color=None):
        self._add(Item("circle", x=float(x), y=float(y), radius=float(r), color=color or self.note_color))

    def _ellipse(self, x, y, w, h, color=None, rot=0.0):
        self._add(Item("ellipse", x=float(x), y=float(y), w=float(w), h=float(h), rot=float(rot),
                       color=color or self.note_color))

    def _path(self, cmds, fill=False, width=1.0, color=None, cap="round"):
        self._add(Item("path", path=cmds, fill=bool(fill), width=float(width),
                       color=color or self.note_color, cap=cap))

    def _arc(self, x1, y1, x2, y2, lift, width=1.2, color=None):
        self._add(Item("arc", x=float(x1), y=float(y1), x2=float(x2), y2=float(y2),
                       lift=float(lift), width=float(width), color=color or self.note_color))

    # ---- 音乐符号矢量绘制 -------------------------------------------------
    def _draw_sharp(self, x, y, sp, color=None):
        w = sp * 0.18
        self._line(x - 0.18 * sp, y - 0.95 * sp, x - 0.18 * sp, y + 0.55 * sp, w, color, cap="round")
        self._line(x + 0.18 * sp, y - 1.15 * sp, x + 0.18 * sp, y + 0.35 * sp, w, color, cap="round")
        self._line(x - 0.48 * sp, y - 0.35 * sp, x + 0.48 * sp, y - 0.60 * sp, w * 1.25, color, cap="round")
        self._line(x - 0.48 * sp, y + 0.30 * sp, x + 0.48 * sp, y + 0.05 * sp, w * 1.25, color, cap="round")

    def _draw_flat(self, x, y, sp, color=None):
        self._line(x - 0.28 * sp, y - 1.40 * sp, x - 0.28 * sp, y + 0.55 * sp, sp * 0.13, color, cap="round")
        cmds = [("M", x - 0.28 * sp, y + 0.55 * sp),
                ("C", x + 0.45 * sp, y + 0.10 * sp, x + 0.50 * sp, y - 0.55 * sp, x - 0.28 * sp, y - 0.30 * sp)]
        self._path(cmds, fill=False, width=sp * 0.12, color=color)

    def _draw_natural(self, x, y, sp, color=None):
        w = sp * 0.16
        self._line(x - 0.20 * sp, y - 1.10 * sp, x - 0.20 * sp, y + 0.55 * sp, w, color, cap="round")
        self._line(x + 0.20 * sp, y - 0.55 * sp, x + 0.20 * sp, y + 1.10 * sp, w, color, cap="round")
        self._line(x - 0.22 * sp, y - 0.30 * sp, x + 0.22 * sp, y - 0.50 * sp, w * 1.25, color, cap="round")
        self._line(x - 0.22 * sp, y + 0.45 * sp, x + 0.22 * sp, y + 0.25 * sp, w * 1.25, color, cap="round")

    def _draw_accidental(self, kind: str, x, y, sp, color=None):
        if kind == "#":
            self._draw_sharp(x, y, sp, color)
        elif kind == "b":
            self._draw_flat(x, y, sp, color)
        elif kind == "n":
            self._draw_natural(x, y, sp, color)

    def _clef_top_step(self, clef: str) -> int:
        return 38 if clef == "treble" else 26

    def _y_for_step(self, step: int, top_y: float, sp: float, clef: str) -> float:
        return top_y + (self._clef_top_step(clef) - int(step)) * sp / 2.0

    def _draw_treble_clef(self, cx: float, top_y: float, sp: float):
        col = self.note_color
        # 主曲线：绕 G4 线（第二线，top+3sp）螺旋并上下延伸
        lw = sp * 0.16
        cmds = [
            ("M", cx + 0.55 * sp, top_y - 1.35 * sp),
            ("C", cx + 1.25 * sp, top_y - 0.55 * sp, cx + 0.85 * sp, top_y + 0.45 * sp, cx + 0.15 * sp, top_y + 0.95 * sp),
            ("C", cx - 0.75 * sp, top_y + 1.55 * sp, cx - 1.10 * sp, top_y + 2.55 * sp, cx - 0.55 * sp, top_y + 3.25 * sp),
            ("C", cx - 0.10 * sp, top_y + 3.85 * sp, cx + 0.95 * sp, top_y + 3.80 * sp, cx + 1.15 * sp, top_y + 2.95 * sp),
            ("C", cx + 1.32 * sp, top_y + 2.15 * sp, cx + 0.45 * sp, top_y + 1.62 * sp, cx - 0.22 * sp, top_y + 2.02 * sp),
            ("C", cx - 0.88 * sp, top_y + 2.42 * sp, cx - 0.75 * sp, top_y + 3.42 * sp, cx + 0.20 * sp, top_y + 3.60 * sp),
        ]
        self._path(cmds, fill=False, width=lw, color=col)
        stem = [
            ("M", cx + 0.38 * sp, top_y - 0.15 * sp),
            ("C", cx + 0.58 * sp, top_y + 1.45 * sp, cx + 0.62 * sp, top_y + 3.20 * sp, cx + 0.42 * sp, top_y + 4.68 * sp),
            ("C", cx + 0.34 * sp, top_y + 5.20 * sp, cx - 0.10 * sp, top_y + 5.40 * sp, cx - 0.46 * sp, top_y + 5.02 * sp),
        ]
        self._path(stem, fill=False, width=lw, color=col)
        # 顶部小环
        loop = [
            ("M", cx + 0.55 * sp, top_y - 1.35 * sp),
            ("C", cx + 1.15 * sp, top_y - 1.65 * sp, cx + 1.12 * sp, top_y - 0.85 * sp, cx + 0.68 * sp, top_y - 0.42 * sp),
        ]
        self._path(loop, fill=False, width=lw * 0.9, color=col)

    def _draw_bass_clef(self, cx: float, top_y: float, sp: float):
        col = self.note_color
        lw = sp * 0.17
        cmds = [
            ("M", cx - 0.72 * sp, top_y + 0.24 * sp),
            ("C", cx + 0.25 * sp, top_y - 0.08 * sp, cx + 1.12 * sp, top_y + 0.70 * sp, cx + 0.98 * sp, top_y + 1.78 * sp),
            ("C", cx + 0.86 * sp, top_y + 2.78 * sp, cx + 0.05 * sp, top_y + 3.36 * sp, cx - 0.92 * sp, top_y + 3.62 * sp),
        ]
        self._path(cmds, fill=False, width=lw, color=col)
        self._circle(cx + 1.18 * sp, top_y + 0.52 * sp, 0.20 * sp, col)
        self._circle(cx + 1.18 * sp, top_y + 1.52 * sp, 0.20 * sp, col)

    def _draw_clef(self, clef: str, cx: float, top_y: float, sp: float):
        if clef == "bass":
            self._draw_bass_clef(cx, top_y, sp)
        else:
            self._draw_treble_clef(cx, top_y, sp)

    def _draw_key_signature(self, ks: _KeySig, clef: str, x0: float, top_y: float, sp: float) -> float:
        """在 x0 开始绘制调号，返回占用宽度。"""
        if clef == "treble":
            sh_pos = [("F", 5), ("C", 5), ("G", 5), ("D", 5), ("A", 4), ("E", 5), ("B", 4)]
            fl_pos = [("B", 4), ("E", 5), ("A", 4), ("D", 5), ("G", 4), ("C", 5), ("F", 4)]
        else:
            sh_pos = [("F", 3), ("C", 3), ("G", 3), ("D", 3), ("A", 2), ("E", 3), ("B", 2)]
            fl_pos = [("B", 2), ("E", 3), ("A", 2), ("D", 3), ("G", 2), ("C", 3), ("F", 2)]
        stepw = sp * 0.82
        x = x0
        if ks.sharps > 0:
            for i in range(min(ks.sharps, 7)):
                letter, octv = sh_pos[i]
                step = octv * 7 + _LETTERS.index(letter)
                y = self._y_for_step(step, top_y, sp, clef)
                self._draw_sharp(x, y, sp * 0.86)
                x += stepw
        elif ks.flats > 0:
            for i in range(min(ks.flats, 7)):
                letter, octv = fl_pos[i]
                step = octv * 7 + _LETTERS.index(letter)
                y = self._y_for_step(step, top_y, sp, clef)
                self._draw_flat(x, y, sp * 0.80)
                x += stepw
        return self._key_sig_advance(ks.sharps + ks.flats)

    def _draw_time_signature(self, num: int, den: int, cx: float, top_y: float, sp: float):
        fs = sp * 2.55
        self._text(cx, top_y + 1.78 * sp, str(num), fs, color=self.note_color,
                   family="Times New Roman", bold=True, align="center")
        self._text(cx, top_y + 3.78 * sp, str(den), fs, color=self.note_color,
                   family="Times New Roman", bold=True, align="center")

    def _draw_rest(self, ev: _Event, top_y: float, sp: float):
        x = ev.x
        col = self.note_color
        nt = ev.note_type
        if ev.full_measure_rest or nt == 0:
            # 全休止符/整小节休止：挂在第四线下方（top+sp）
            self._rect(x - 0.62 * sp, top_y + 1.05 * sp, 1.24 * sp, 0.48 * sp, col)
            return
        if nt == 1:
            # 二分休止符：坐在第三线上（top+2sp）
            self._rect(x - 0.62 * sp, top_y + 1.52 * sp, 1.24 * sp, 0.48 * sp, col)
            return
        if nt == 2:
            # 四分休止符：折线符号
            lw = sp * 0.23
            cmds = [
                ("M", x - 0.22 * sp, top_y + 0.60 * sp),
                ("L", x + 0.34 * sp, top_y + 1.42 * sp),
                ("L", x - 0.28 * sp, top_y + 2.16 * sp),
                ("L", x + 0.36 * sp, top_y + 3.08 * sp),
                ("C", x - 0.10 * sp, top_y + 2.74 * sp, x - 0.52 * sp, top_y + 2.52 * sp, x - 0.12 * sp, top_y + 2.20 * sp),
            ]
            self._path(cmds, fill=False, width=lw, color=col)
            self._line(x + 0.34 * sp, top_y + 1.42 * sp, x - 0.10 * sp, top_y + 2.66 * sp, lw * 0.80, col, cap="round")
            return
        # 八分及更短休止符：斜干 + 圆点/符钩
        lw = sp * 0.17
        self._line(x + 0.20 * sp, top_y + 0.80 * sp, x - 0.22 * sp, top_y + 3.20 * sp, lw, col, cap="round")
        hooks = max(1, nt - 2)
        for k in range(hooks):
            yy = top_y + (1.05 + k * 0.62) * sp
            self._circle(x + 0.26 * sp, yy, 0.20 * sp, col)
            self._line(x + 0.26 * sp, yy, x - 0.12 * sp, yy + 0.42 * sp, lw * 0.75, col, cap="round")

    def _draw_notehead(self, x, y, sp, hollow: bool, whole: bool = False, color=None):
        col = color or self.note_color
        if whole:
            w, h, rot = 1.58 * sp, 0.92 * sp, 0.0
        else:
            w, h, rot = 1.30 * sp, 0.88 * sp, -22.0
        self._ellipse(x, y, w, h, col, rot=rot)
        if hollow:
            self._ellipse(x, y, w * 0.60, h * 0.50, self.o.page_bg or "#FFFFFF", rot=rot)

    def _draw_flag(self, stem_x: float, stem_tip_y: float, sp: float, stem_up: bool, count: int):
        for k in range(count):
            off = k * sp * 0.55
            if stem_up:
                y0 = stem_tip_y + off
                cmds = [("M", stem_x, y0),
                        ("C", stem_x + 0.75 * sp, y0 + 0.35 * sp, stem_x + 1.00 * sp, y0 + 1.05 * sp,
                         stem_x + 0.62 * sp, y0 + 1.85 * sp),
                        ("C", stem_x + 0.86 * sp, y0 + 1.00 * sp, stem_x + 0.60 * sp, y0 + 0.48 * sp,
                         stem_x, y0 + 0.32 * sp)]
            else:
                y0 = stem_tip_y - off
                cmds = [("M", stem_x, y0),
                        ("C", stem_x + 0.75 * sp, y0 - 0.35 * sp, stem_x + 1.00 * sp, y0 - 1.05 * sp,
                         stem_x + 0.62 * sp, y0 - 1.85 * sp),
                        ("C", stem_x + 0.86 * sp, y0 - 1.00 * sp, stem_x + 0.60 * sp, y0 - 0.48 * sp,
                         stem_x, y0 - 0.32 * sp)]
            self._path(cmds, fill=False, width=sp * 0.14, color=self.note_color)

    def _draw_fermata(self, x: float, y: float, sp: float):
        """延长记号：上方弧线 + 下方圆点；y 为符号底边位置。"""
        w = 0.78 * sp
        cmds = [("M", x - w, y),
                ("C", x - w * 0.72, y - 0.78 * sp, x + w * 0.72, y - 0.78 * sp, x + w, y)]
        self._path(cmds, fill=False, width=sp * 0.14, color=self.note_color)
        self._circle(x, y - 0.14 * sp, 0.14 * sp, self.note_color)

    def _draw_breath(self, x: float, y: float, sp: float):
        # 逗号状换气记号
        cmds = [("M", x, y - 0.35 * sp),
                ("C", x + 0.38 * sp, y - 0.10 * sp, x + 0.18 * sp, y + 0.32 * sp, x - 0.22 * sp, y + 0.48 * sp)]
        self._path(cmds, fill=False, width=sp * 0.17, color=self.note_color)
        self._circle(x + 0.10 * sp, y - 0.32 * sp, 0.16 * sp, self.note_color)

    def _draw_brace(self, x: float, y_top: float, y_bot: float, width: float = 8.0):
        """左侧花括号（大谱表/组括号）：单笔曲线 + 中部尖角，粗细随谱距缩放。"""
        h = max(20.0, y_bot - y_top)
        ym = (y_top + y_bot) / 2.0
        w = max(4.0, min(width, 9.0))
        cmds = [
            ("M", x + w, y_top),
            ("C", x - w * 0.25, y_top + h * 0.10, x + w * 0.85, ym - h * 0.16, x + w * 0.30, ym),
            ("C", x + w * 0.85, ym + h * 0.16, x - w * 0.25, y_bot - h * 0.10, x + w, y_bot),
        ]
        self._path(cmds, fill=False, width=max(1.7, w * 0.28), color=self.note_color, cap="round")

    def _draw_square_bracket(self, x: float, y_top: float, y_bot: float, sp: float):
        w = max(1.6, sp * 0.16)
        self._line(x, y_top, x, y_bot, w, self.note_color, cap="flat")
        self._line(x, y_top, x + 0.45 * sp, y_top, w, self.note_color, cap="flat")
        self._line(x, y_bot, x + 0.45 * sp, y_bot, w, self.note_color, cap="flat")

    # ---- 反复 / 反复结尾 ------------------------------------------------
    def _draw_repeat_start(self, x: float, top: float, bottom: float, sp: float):
        thick = max(2.4, sp * 0.28)
        thin = max(1.1, sp * 0.11)
        self._line(x, top, x, bottom, thick, self.note_color, cap="flat")
        xt = x + max(4.0, sp * 0.45)
        self._line(xt, top, xt, bottom, thin, self.note_color, cap="flat")
        ymid = (top + bottom) / 2.0
        dg = sp * 0.62
        r = max(1.3, sp * 0.16)
        for dy in (-dg / 2.0, dg / 2.0):
            self._circle(xt + max(3.6, sp * 0.38), ymid + dy, r, self.note_color)

    def _draw_repeat_end(self, x: float, top: float, bottom: float, sp: float, times: int = 2):
        thick = max(2.4, sp * 0.28)
        thin = max(1.1, sp * 0.11)
        self._line(x, top, x, bottom, thick, self.note_color, cap="flat")
        xt = x - max(4.0, sp * 0.45)
        self._line(xt, top, xt, bottom, thin, self.note_color, cap="flat")
        ymid = (top + bottom) / 2.0
        dg = sp * 0.62
        r = max(1.3, sp * 0.16)
        for dy in (-dg / 2.0, dg / 2.0):
            self._circle(xt - max(3.6, sp * 0.38), ymid + dy, r, self.note_color)
        if times > 2:
            self._text(xt - sp * 0.8, top - sp * 0.35, f"×{times}", self.small_px * 0.95,
                       family=self.ui_family, bold=True, align="right")

    def _draw_final_bar(self, x: float, top: float, bottom: float, sp: float):
        thin = max(1.4, sp * 0.13)
        thick = max(2.8, sp * 0.34)
        gap = max(2.0, sp * 0.20)
        self._line(x, top, x, bottom, thin, self.note_color, cap="flat")
        self._line(x + gap + thick / 2.0, top, x + gap + thick / 2.0, bottom, thick, self.note_color, cap="flat")

    # ---- 小节宽度 --------------------------------------------------------
    def _measure_natural_width(self, mnum: int) -> float:
        dens = self.measure_onsets[mnum - 1] if 0 <= mnum - 1 < len(self.measure_onsets) else 4
        w = max(112.0, 21.0 * max(4, dens) + 34.0)
        if mnum in self.repeat_start or mnum in self.repeat_end:
            w += 16.0
        if mnum in self.key_change_measures:
            ks = self.key_sigs.get(mnum)
            cnt = max(1, (ks.sharps + ks.flats) if ks else 0)
            w += 14.0 + cnt * self.sp * 0.82
        if mnum in self.voltas:
            w = max(w, 150.0)
        return w

    def _pack_lines(self, usable: float, first_usable: float, label_prefix_w: float) -> list[list[dict]]:
        mpl = int(self.o.measures_per_line or 0)
        lines: list[list[dict]] = []
        cur: list[dict] = []
        cur_w = 0.0
        for m in range(1, self.n_measures + 1):
            if mpl > 0 and len(cur) >= mpl:
                lines.append(cur)
                cur, cur_w = [], 0.0
            nat = self._measure_natural_width(m)
            limit = (first_usable if not lines else usable) if not cur else (first_usable if not lines else usable)
            if cur and (cur_w + nat) > limit:
                lines.append(cur)
                cur, cur_w = [], 0.0
                limit = usable
            cur.append({"num": m, "nat_w": nat})
            cur_w += nat
        if cur:
            lines.append(cur)
        for li, ln in enumerate(lines):
            avail = first_usable if li == 0 else usable
            total = sum(x["nat_w"] for x in ln)
            if mpl > 0:
                # 固定小节数：每小节等宽
                per = avail / max(1, mpl)
                # 末行仍按每小节等宽左对齐/两端均分到行末（与简谱 justify 一致）
                n = len(ln)
                per = avail / max(1, n) if (self.o.justify or li < len(lines) - 1 or n < mpl) else per
                for x in ln:
                    x["w"] = max(48.0, per)
            else:
                if total <= avail and self.o.justify:
                    scale = avail / total if total > 0 else 1.0
                elif total > avail:
                    scale = avail / total
                elif li == len(lines) - 1 and not self.o.justify:
                    scale = 1.0
                else:
                    scale = avail / total if (total > 0 and self.o.justify) else 1.0
                for x in ln:
                    x["w"] = max(52.0, x["nat_w"] * scale)
        return lines

    # ------------------------------------------------------------------ 布局总入口
    def run(self) -> LayoutResult:
        self._new_page()
        # 标题区（第一页）
        self._draw_header()
        self._draw_system_brackets_note = None
        # 清空 group 列表并预先建立每个选中音轨的 GroupInfo（页码稍后填）
        self.groups = []
        for ti, tr in self.sel_tracks:
            self.groups.append(GroupInfo(name=tr.name or f"音轨 {ti + 1}", sources=[ti],
                                         start_page=0, end_page=0))
        # 标签宽度（不显示轨道名称时也保留为 0，避免标题关闭后仍然出现名字）
        self.has_grand_brace = self._any_grand_brace(self.staves)
        self._label_extra = 12.0 if self.has_grand_brace else 0.0
        label_w = 0.0
        if self.o.show_track_names:
            for st in self.staves:
                names = " / ".join((self.score.tracks[t].name or f"音轨 {t + 1}") for t in st.tracks)
                label_w = max(label_w, self._text_w(names, self.small_px, self.ui_family, False))
            if label_w > 0:
                label_w = min(150.0, max(34.0, label_w + 10.0 + self._label_extra))
        self.label_w = label_w
        # 谱表高度（含歌词/力度）
        for st in self.staves:
            self._measure_staff_band(st)
        # 判断是否需要按谱表分块（防止一页放不下）
        chunk_staves = self._split_staves_into_chunks()
        # 计算每行可用宽度并打包小节：后续行可能因中段转调出现更多升降号，按全曲最多调号数预留
        ks_first = self.key_sigs.get(1) or _key_sig(self.score.tonic, self.score.use_flats)
        max_kcnt = max([ks.sharps + ks.flats for ks in self.key_sigs.values()] or [0])
        line0_prefix = self._line_prefix_width(first_line=True, key_count=ks_first.sharps + ks_first.flats)
        lineN_prefix = self._line_prefix_width(first_line=False, key_count=max_kcnt)
        self._later_key_count = max_kcnt
        first_avail = max(160.0, self.W - self.margin - (self.margin + label_w + line0_prefix))
        later_avail = max(160.0, self.W - self.margin - (self.margin + label_w + lineN_prefix))
        lines = self._pack_lines(later_avail, first_avail, label_w)

        for chunk in chunk_staves:
            for li, line_measures in enumerate(lines):
                self._layout_line(chunk, line_measures, li)
        # 页码
        if self.o.show_page_numbers:
            for pi in range(len(self.items_pages)):
                if pi == 0 and len(self.items_pages) == 1 and not self.items_pages[pi]:
                    continue
                txt = f"第 {pi + 1} / {len(self.items_pages)} 页"
                fy = self.H - max(14.0, min(self.margin_bottom * 0.42, _mm_to_px(8.0)))
                self.items_pages[pi].append(Item("text", x=self.W / 2.0, y=fy, text=txt,
                                                 size=self.small_px, color=self.muted,
                                                 family=self.ui_family, align="center"))
        # 修正 group 页码：symbols 已完成
        if self.symbols:
            first_p = min(b.page for b in self.symbols)
            last_p = max(b.page for b in self.symbols)
            for g in self.groups:
                g.start_page = first_p
                g.end_page = last_p
        return LayoutResult(page_w=self.W, page_h=self.H, pages=self.items_pages,
                            symbols=self.symbols, groups=self.groups)

    def _measure_staff_band(self, st: _Staff):
        sp = self.sp
        above = 2.15 * sp + 5.0
        dyn_h = (2.25 * sp + 3.0) if st.has_dyn else 0.0
        n_l = len(st.lyric_rows)
        lyric_h = (self.lyric_px * 1.05 + max(0, n_l - 1) * self.lyric_row_step + 4.0) if n_l else 0.0
        below = 1.45 * sp + 4.0 + dyn_h + lyric_h
        st.sp = sp
        st.h_above = above
        st.h_below = below
        st.slot_h = above + 4.0 * sp + below

    def _split_staves_into_chunks(self) -> list[list[_Staff]]:
        avail = max(240.0, self.H - self.margin_top - self.margin_bottom - 120.0)
        total = sum(st.slot_h for st in self.staves) + max(0, len(self.staves) - 1) * 14.0 + 36.0
        if total <= avail or len(self.staves) <= 1:
            return [list(self.staves)]
        chunks: list[list[_Staff]] = []
        cur: list[_Staff] = []
        cur_h = 36.0
        for st in self.staves:
            add = st.slot_h + (14.0 if cur else 0.0)
            if cur and cur_h + add > avail:
                chunks.append(cur)
                cur, cur_h = [st], 36.0 + st.slot_h
            else:
                cur.append(st)
                cur_h += add
        if cur:
            chunks.append(cur)
        return chunks

    def _time_sig_width(self) -> float:
        return self.sp * 2.30

    @staticmethod
    def _any_grand_brace(staves: list[_Staff]) -> bool:
        """是否有相邻的两张及以上谱表组成大谱表（需要左侧花括号）。"""
        i = 0
        while i < len(staves):
            gp = staves[i].grand_part
            j = i + 1
            if gp:
                while j < len(staves) and staves[j].grand_part == gp:
                    j += 1
            if j - i >= 2:
                return True
            i = j
        return False

    def _key_sig_advance(self, kcnt: int) -> float:
        """调号从起始基线到最后一个符号右缘（含右侧安全留白）的横向占用。"""
        k = max(0, int(kcnt))
        if k == 0:
            return 0.0
        return self.sp * (0.82 * (k - 1) + 0.20 + 0.35)

    def _line_prefix_width(self, first_line: bool, key_count: int | None = None) -> float:
        """行首“谱号+调号(+拍号)”总宽，保证首个音符/倚音不压谱号、调号、拍号。"""
        if key_count is None:
            ks = self.key_sigs.get(1, _key_sig(self.score.tonic, self.score.use_flats))
            kcnt = max(0, ks.sharps + ks.flats)
        else:
            kcnt = max(0, int(key_count))
        # 谱号基点到调号起点：高音谱号曲线最右缘约在 2.37sp 处，调号升号半宽约 0.20sp
        clef_to_key = self.sp * 2.78
        key_w = self._key_sig_advance(kcnt)
        if first_line:
            # 拍号槽 + 首音前（含倚音）安全余量
            rest = self._time_sig_width() + self.sp * 1.25
        else:
            rest = self.sp * 0.75
        return clef_to_key + key_w + rest

    # ------------------------------------------------------------------ 标题区
    def _draw_header(self):
        o = self.o
        y = self.margin_top
        if not o.show_title_block:
            self.y = y
            return
        S = self.S
        title_px = max(20.0, S * 1.65)
        sub_px = max(11.0, S * 0.78)
        meta_px = max(10.0, S * 0.62)
        # 三行模式：标题 / 副标题 / 右侧作者与调号拍号速度；基线独立推进，长副标题不再压到元信息行
        title = (self.score.title or "未命名乐谱").strip()
        title_base = y + title_px * 0.95
        self._text(self.W / 2.0, title_base, title, title_px,
                   color=self.note_color, family=self.ui_family, bold=True, align="center")
        y = title_base + title_px * 0.30
        sub = (getattr(self.score, "subtitle", "") or "").strip()
        if sub:
            sub_base = y + sub_px * 0.95
            self._text(self.W / 2.0, sub_base, sub, sub_px,
                       color=self.muted, family=self.ui_family, align="center")
            y = sub_base + sub_px * 0.48
        author = (self.score.author or "").strip()
        meta_parts = []
        if o.show_meta:
            try:
                ks0 = _key_sig(self.score.tonic, self.score.use_flats)
                meta_parts.append(f"{ks0.label}（{ks0.sharps}♯）" if ks0.sharps else
                                  (f"{ks0.label}（{ks0.flats}♭）" if ks0.flats else ks0.label))
            except Exception:
                pass
            meta_parts.append(f"{int(self.score.time_num)}/{int(self.score.time_den)}")
            # 曲速由系统上方居中的速度记号单独绘制，谱头信息行只放调号与拍号，避免重复。
        if author or meta_parts:
            meta_base = y + meta_px * 0.88
            if author:
                self._text(self.W - self.margin, meta_base, author, meta_px,
                           color=self.muted, family=self.ui_family, align="right")
            if meta_parts:
                self._text(self.margin, meta_base, "  ·  ".join(meta_parts), meta_px,
                           color=self.muted, family=self.ui_family, align="left")
            y = meta_base + meta_px * 0.38
        self.y = y + S * 0.55

    # ------------------------------------------------------------------ 单行系统布局
    def _layout_line(self, staves: list[_Staff], measures: list[dict], line_idx_global: int):
        o = self.o
        S = self.S
        sp = self.sp
        first_line = (line_idx_global == 0)
        # 整组系统高度（含顶部速度/房子区与底部）
        top_reserve = 2.9 * sp + 10.0
        grand_gap = 8.0
        normal_gap = 14.0
        total_h = top_reserve
        for i, st in enumerate(staves):
            if i > 0:
                prev = staves[i - 1]
                total_h += grand_gap if (st.grand_part and prev.grand_part == st.grand_part) else normal_gap
            total_h += st.slot_h
        # 页面剩余空间不足 -> 换页
        content_bottom = self.H - self.margin_bottom
        if self.y + total_h > content_bottom and self.y > self.margin_top + 20.0:
            self._new_page()
            self.y = self.margin_top
        # 若当前页被标题区占用导致放不下整组，且是本页首个系统之外的场景，换页
        sys_top = self.y
        cursor = sys_top + top_reserve
        for i, st in enumerate(staves):
            if i > 0:
                prev = staves[i - 1]
                cursor += grand_gap if (st.grand_part and prev.grand_part == st.grand_part) else normal_gap
            st.slot_top = cursor
            st.top_y = cursor + st.h_above
            st.bottom_y = st.top_y + 4.0 * sp
            # 歌词基线
            ly_base = st.bottom_y + (2.25 * sp + 4.0 if st.has_dyn else 0.0) + self.lyric_px * 0.95 + 2.0
            st.lyric_first_baseline = {}
            rows_by_track: dict[int, list[int]] = {}
            for ri, (ti, verse) in enumerate(st.lyric_rows):
                rows_by_track.setdefault(ti, []).append(ri)
            for ti, ris in rows_by_track.items():
                st.lyric_first_baseline[ti] = ly_base + min(ris) * self.lyric_row_step
            st._lyric_base = ly_base
            cursor += st.slot_h
        sys_bottom = cursor

        # 左右布局参数
        sys_left = self.margin + 5.0
        staff_x0 = self.margin + self.label_w
        first_prefix = self._line_prefix_width(first_line=True)
        if first_line:
            prefix_w = first_prefix
        else:
            prefix_w = self._line_prefix_width(False, key_count=getattr(self, "_later_key_count", None))
        music_x0 = staff_x0 + prefix_w
        right_edge = self.W - self.margin
        # 按 line measures 的 w 放置小节；重新按可用宽缩放（保险）
        total_w = sum(m["w"] for m in measures)
        avail_music = max(80.0, right_edge - music_x0)
        if total_w > avail_music + 0.5 or (self.o.justify and total_w < avail_music and abs(total_w - avail_music) > 1.0):
            # 首行测量时已经扣除了首行前缀；这里按实际可用宽做精确适配
            scale = avail_music / total_w if total_w > 0 else 1.0
            if self.o.justify or total_w > avail_music + 0.5:
                for m in measures:
                    m["w"] = max(46.0, m["w"] * scale)
            total_w = sum(m["w"] for m in measures)
        xcur = music_x0
        for m in measures:
            m["x0"] = xcur
            m["x1"] = xcur + m["w"]
            xcur += m["w"]
        x_end = xcur
        # 若仍有细微未贴边，把最后一小节延伸到右边界（保持小节线对齐页边）
        if self.o.justify and measures and abs(x_end - right_edge) > 0.5:
            diff = right_edge - x_end
            if diff > -20.0:
                measures[-1]["x1"] += diff
                x_end = right_edge
        sys_right = x_end

        line_idx = len(self._line_geoms)
        self._line_geoms.append({"measures": measures, "sys_top": sys_top, "sys_bottom": sys_bottom})
        # 记录到事件以支持连音线跨行判断
        for st in staves:
            st._cur_line_idx = line_idx

        # ---------- 左端谱表线/括号/谱号/调号/拍号/名称
        top_staff = staves[0]
        bot_staff = staves[-1]
        y_system_top = top_staff.top_y
        y_system_bot = bot_staff.bottom_y
        # 系统左竖线（贯穿当前页所有谱表）
        bar_thin = max(1.2, sp * 0.12)
        self._line(staff_x0, y_system_top, staff_x0, y_system_bot, bar_thin, self.note_color, cap="flat")
        # 系统括号：按组（group + bracket_style）或大谱表
        self._draw_system_brackets(staves, staff_x0, sp)
        # 每谱表：名称、谱号、调号、拍号、五线、首小节线
        ks0 = self.key_sigs.get(1) or _key_sig(self.score.tonic, self.score.use_flats)
        # 每行显示本行起始小节生效的调号（含中段转调后的新调号）
        line_ks = self.key_sigs.get(measures[0]["num"]) if measures else ks0
        if line_ks is None:
            line_ks = ks0
        for si, st in enumerate(staves):
            top = st.top_y
            bottom = st.bottom_y
            # 五线
            for k in range(5):
                yy = top + k * sp
                self._line(staff_x0, yy, sys_right, yy, max(0.75, sp * 0.072),
                           mix(self.note_color, self.o.page_bg, 0.18), cap="flat")
            # 名称（必要时让开大谱表花括号）
            if self.label_w > 0:
                nm = " / ".join((self.score.tracks[t].name or f"音轨 {t + 1}") for t in st.tracks)
                label_x = staff_x0 - (20.0 if self.has_grand_brace else 8.0)
                self._text(label_x, (top + bottom) / 2.0 + self.small_px * 0.34, nm,
                           self.small_px, color=self.note_color, family=self.ui_family,
                           bold=False, align="right")
            # 谱号
            clef_cx = staff_x0 + sp * 1.05
            self._draw_clef(st.clef, clef_cx, top, sp)
            # 调号（在谱号右侧留出安全间距，避免升号压到高音谱号上端曲线）
            ks_x = staff_x0 + sp * 2.78
            ks_w = self._draw_key_signature(line_ks, st.clef, ks_x, top, sp)
            # 拍号（仅首行，或本行首小节拍号变化——目前拍号全曲不变）
            if first_line:
                time_cx = ks_x + ks_w + self._time_sig_width() * 0.5
                self._draw_time_signature(int(self.score.time_num), int(self.score.time_den),
                                          time_cx, top, sp)
            # 首小节起始竖线：重复/普通
            m0 = measures[0]["num"] if measures else 1
            if m0 in self.repeat_start:
                self._draw_repeat_start(staff_x0, top, bottom, sp)
            else:
                self._line(staff_x0, top, staff_x0, bottom, bar_thin, self.note_color, cap="flat")

        # ---------- 小节竖线（先画，保证贯穿整个系统）
        n_meas = len(measures)
        for mi, m in enumerate(measures):
            mnum = m["num"]
            x0, x1 = m["x0"], m["x1"]
            # 本小节起始处理（首小节已在左端画过谱线/反复）
            if mi > 0:
                prev_no = measures[mi - 1]["num"]
                if prev_no in self.repeat_end:
                    self._draw_repeat_end(x0, y_system_top, y_system_bot, sp, self.repeat_end[prev_no])
                elif mnum in self.repeat_start:
                    self._draw_repeat_start(x0, y_system_top, y_system_bot, sp)
                else:
                    self._line(x0, y_system_top, x0, y_system_bot, bar_thin, self.note_color, cap="flat")
            # 本小节结束（行末或普通）
            last_measure_of_piece = (mnum == self.n_measures)
            if mi < n_meas - 1:
                if last_measure_of_piece:
                    pass  # 下一行继续会处理；曲终放在最后
            else:
                if mnum in self.repeat_end:
                    self._draw_repeat_end(x1, y_system_top, y_system_bot, sp, self.repeat_end[mnum])
                elif last_measure_of_piece:
                    self._draw_final_bar(x1, y_system_top, y_system_bot, sp)
                else:
                    # 行末普通小节线：若下一小节（下一行首）是反复开始，反复记号画在下一行左端
                    self._line(x1, y_system_top, x1, y_system_bot, bar_thin, self.note_color, cap="flat")

        # ---------- 行内转调/变速/房子与力度/渐强渐弱
        self._draw_system_marks(staves, measures, sys_top, top_staff.top_y, sp, first_line, line_idx)

        # ---------- 每谱表逐小节绘制音符/休止/歌词/记号
        for st in staves:
            self._draw_staff_music(st, measures, line_idx, sys_top)
        # 记录本行底 y
        self.y = sys_bottom + 10.0

    # ------------------------------------------------------------------ 系统括号
    def _draw_system_brackets(self, staves: list[_Staff], staff_x0: float, sp: float):
        # 1) 大谱表：相邻且 grand_part 相同的谱表，用花括号连接
        i = 0
        while i < len(staves):
            gp = staves[i].grand_part
            j = i + 1
            if gp:
                while j < len(staves) and staves[j].grand_part == gp:
                    j += 1
            if j - i >= 2:
                yt = staves[i].top_y
                yb = staves[j - 1].bottom_y
                self._draw_brace(staff_x0 - sp * 0.92, yt, yb, width=max(7.0, sp * 0.90))
            i = j
        # 2) 系统括号：依据音轨 group 与 bracket_style（square/brace）跨相邻谱表
        i = 0
        while i < len(staves):
            tr0 = self.score.tracks[staves[i].tracks[0]]
            gname = str(getattr(tr0, "group", "1") or "1").strip() or "1"
            style = str(getattr(tr0, "bracket_style", "none") or "none").strip()
            j = i + 1
            if style in ("square", "brace"):
                while j < len(staves):
                    trj = self.score.tracks[staves[j].tracks[0]]
                    gj = str(getattr(trj, "group", "1") or "1").strip() or "1"
                    stj = str(getattr(trj, "bracket_style", "none") or "none").strip()
                    if gj == gname and stj == style:
                        j += 1
                    else:
                        break
            if style in ("square", "brace") and j - i >= 2:
                yt = staves[i].top_y - sp * 0.18
                yb = staves[j - 1].bottom_y + sp * 0.18
                xb = staff_x0 - sp * (1.75 if self.has_grand_brace else 0.55)
                if style == "brace":
                    self._draw_brace(xb - sp * 0.55, yt, yb, width=max(7.0, sp * 0.85))
                else:
                    self._draw_square_bracket(xb, yt, yb, sp)
                # 文字组别（纯数字不显示）
                if gname and not gname.isdigit():
                    self._text(xb - sp * 0.9, (yt + yb) / 2.0, gname, max(9.5, self.small_px * 0.9),
                               color=self.muted, family=self.ui_family, align="right")
            i = j

    # ------------------------------------------------------------------ 行内全局/谱表记号
    def _draw_system_marks(self, staves: list[_Staff], measures: list[dict],
                           sys_top: float, top_staff_top: float, sp: float,
                           first_line: bool, line_idx: int):
        top_area_y = sys_top + sp * 1.25
        # 速度：首行显示初始速度；任意行在变速小节显示 ♩=BPM
        if first_line:
            ttxt = (getattr(self.score, "tempo_text", "") or "").strip()
            if ttxt:
                self._text(measures[0]["x0"] if measures else self.margin, top_area_y, ttxt,
                           max(10.5, self.small_px * 1.0), family=self.ui_family, bold=False, align="left")
            else:
                x = measures[0]["x0"] if measures else self.margin
                self._draw_metronome_mark(x, top_area_y, float(self.score.bpm), sp)
        for m in measures:
            mnum = m["num"]
            if mnum in self.tempo_changes:
                if first_line and mnum == 1:
                    continue
                self._draw_metronome_mark(m["x0"] + 2.0, top_area_y,
                                          float(self.tempo_changes[mnum]), sp)
            if mnum in self.key_change_measures:
                ks = self.key_sigs[mnum]
                txt = ""
                for kc in (getattr(self.score, "key_changes", None) or []):
                    try:
                        if int(kc[0]) == mnum and len(kc) >= 4:
                            txt = str(kc[3] or "").strip()
                            break
                    except Exception:
                        continue
                if not txt:
                    txt = f"转 {key_label(ks.tonic, ks.use_flats)}"
                # 同一小节既有房子又有转调时：文字放在房子标签右侧（同一高度），避免与“1./2.”重叠
                k_x = m["x0"] + (sp * 2.25 if mnum in self.voltas else 3.0)
                k_y = top_staff_top - sp * 1.15
                self._text(k_x, k_y, txt,
                           max(10.0, self.small_px * 0.98), family=self.ui_family, bold=True, align="left")
        # 反复结尾（房子）：连续同标签小节连成一条括线
        vmap = self.voltas
        mnums = [m["num"] for m in measures]
        i = 0
        while i < len(measures):
            mn = mnums[i]
            if mn not in vmap:
                i += 1
                continue
            label = vmap[mn]
            j = i
            while j + 1 < len(measures) and mnums[j + 1] == mnums[j] + 1 and vmap.get(mnums[j + 1]) == label:
                j += 1
            x0 = measures[i]["x0"] + 2.0
            x1 = measures[j]["x1"] - 2.0
            yv = top_staff_top - sp * 0.78
            self._line(x0, yv, x1, yv, max(1.3, sp * 0.15), self.note_color, cap="flat")
            self._line(x0, yv, x0, yv + sp * 0.55, max(1.3, sp * 0.15), self.note_color, cap="flat")
            # 本行结束但房子在下一行继续时不封口；否则补右侧下垂短竖线
            continues_next_line = (j == len(measures) - 1 and
                                   vmap.get(mnums[j] + 1) == label)
            if not continues_next_line:
                self._line(x1, yv, x1, yv + sp * 0.55, max(1.3, sp * 0.15), self.note_color, cap="flat")
            self._text(x0 + sp * 0.35, yv - sp * 0.20, label, max(10.5, self.small_px * 1.05),
                       family=self.ui_family, bold=True, align="left")
            i = j + 1
        # 小节号
        if self.o.show_measure_numbers:
            for mi, m in enumerate(measures):
                if mi == 0 or m["num"] % 5 == 0 or m["num"] == 1:
                    self._text(m["x0"] + 2.0, top_staff_top - sp * 0.28, str(m["num"]),
                               max(9.5, self.small_px * 0.85), color=self.muted,
                               family=self.ui_family, align="left")

    def _draw_metronome_mark(self, x: float, y: float, bpm: float, sp: float):
        # 画一个小四分音符 + " = BPM"，不依赖音乐字体
        nx = x + sp * 0.55
        ny = y - sp * 0.10
        self._ellipse(nx, ny, sp * 0.95, sp * 0.65, self.note_color, rot=-20.0)
        self._line(nx + sp * 0.40, ny - sp * 0.08, nx + sp * 0.40, ny - sp * 2.0,
                   max(1.1, sp * 0.13), self.note_color, cap="round")
        self._text(nx + sp * 0.95, y, f"= {bpm:g}", max(10.5, self.small_px * 1.0),
                   family="Times New Roman", bold=False, align="left")

    # ------------------------------------------------------------------ 单谱表小节音符
    def _draw_staff_music(self, st: _Staff, measures: list[dict], line_idx: int, sys_top: float):
        sp = st.sp
        S = self.S
        line_first_mnum = measures[0]["num"] if measures else -1
        # 1) 逐小节分配事件 x / y / 临时升降号 / 符干
        ks_cache = {}
        for m in measures:
            mnum = m["num"]
            x0, x1 = m["x0"], m["x1"]
            ks = self.key_sigs.get(mnum) or _key_sig(self.score.tonic, self.score.use_flats)
            ks_cache[mnum] = ks
            # 小节开头转调时，谱表内在小节起点绘制新调号；若为行首小节，调号已在行首前缀中画过，不再重复
            note_left = x0 + max(9.0, sp * 0.9)
            if mnum in self.key_change_measures and mnum != line_first_mnum:
                kw = self._draw_key_signature(ks, st.clef, x0 + sp * 0.55, st.top_y, sp)
                note_left = x0 + sp * 0.55 + kw + sp * 0.95
            note_right = x1 - max(10.0, sp * 1.05)
            if note_right <= note_left:
                note_right = x1 - 3.0
            m_start = self.mlen * (mnum - 1)
            evs = st.events_by_measure.get(mnum, [])
            # 临时升降号状态：每小节重置为调号
            acc_state: dict[tuple[int, int], int] = {}
            # 按时间顺序处理临时记号（同一时刻不同声部共用状态）
            evs_sorted = sorted(evs, key=lambda e: (e.start, e.voice_idx))
            for ev in evs_sorted:
                frac = float((ev.start - m_start) / self.mlen) if self.mlen > 0 else 0.0
                frac = max(0.0, min(1.0, frac))
                ev.x = note_left + frac * (note_right - note_left)
                if ev.kind == "rest":
                    if ev.full_measure_rest:
                        ev.x = (x0 + x1) / 2.0 + sp * 0.2
                    continue
                # 还原拼写（调号可能与本小节起点一致；已在事件构建时按小节拼写）
                for i, pitch in enumerate(ev.pitches):
                    sp_info = ev.spellings[i] if i < len(ev.spellings) else self._spell_for_pitch(pitch, ks)
                    key_alter = ks.key_alter(sp_info.letter)
                    state_key = (sp_info.letter, sp_info.octave)
                    cur_alter = acc_state.get(state_key, key_alter)
                    if sp_info.alter != cur_alter:
                        sp_info.accidental = "#" if sp_info.alter > 0 else ("b" if sp_info.alter < 0 else "n")
                        acc_state[state_key] = sp_info.alter
                    else:
                        sp_info.accidental = ""
                    if sp_info.alter != key_alter:
                        acc_state[state_key] = sp_info.alter
                ys = [self._y_for_step(sp_i.step, st.top_y, sp, st.clef) for sp_i in ev.spellings]
                if ys:
                    ev.y = min(ys)
                    ev._note_ys = ys
                # 符干方向
                if len(st.voices) > 1:
                    ev.stem_dir = 1 if (ev.voice_idx % 2 == 0) else -1
                else:
                    mid_step = self._clef_top_step(st.clef) - 4
                    avg_step = sum(s.step for s in ev.spellings) / max(1, len(ev.spellings))
                    ev.stem_dir = 1 if avg_step < mid_step else -1
                ev.flags = max(0, ev.note_type - 2)
                ev.staff_idx = self.staves.index(st)
                ev.top_y = st.top_y
                ev.bottom_y = st.bottom_y
                ev.clef = st.clef
                ev.sp = sp
                ev.line_idx = line_idx

        # 2) 符杠/符尾分组（每谱表每小节每声部）
        beam_gid = 0
        for m in measures:
            mnum = m["num"]
            m_start = self.mlen * (mnum - 1)
            by_voice: dict[int, list[_Event]] = {}
            for ev in sorted(st.events_by_measure.get(mnum, []), key=lambda e: (e.start, e.voice_idx)):
                by_voice.setdefault(ev.voice_idx, []).append(ev)
            base_beat = Fraction(4, max(1, int(self.score.time_den)))
            comp = (3 if (int(self.score.time_num) % 3 == 0 and int(self.score.time_den) == 8) else 1)
            beam_span = base_beat * comp
            for vi, evs in by_voice.items():
                run: list[_Event] = []
                run_key = None

                def flush_run():
                    nonlocal run, beam_gid
                    if len(run) >= 2:
                        beam_gid += 1
                        for e in run:
                            e.beam_group = beam_gid
                        run = []
                    else:
                        run = []

                for ev in evs:
                    beamable = (ev.kind == "note" and ev.note_type >= 3 and ev.flags >= 1)
                    key = int((ev.start - m_start) // beam_span) if beam_span > 0 else 0
                    if beamable:
                        if run and (key != run_key or ev.start != run[-1].start + run[-1].dur):
                            flush_run()
                        if not run:
                            run_key = key
                        run.append(ev)
                    else:
                        flush_run()
                flush_run()
        # 当前行事件标记页码/行号（供连音线判断跨行）
        for m in measures:
            for ev in st.events_by_measure.get(m["num"], []):
                ev.page = self.page_idx
                ev.line_idx = line_idx
        # 3) 绘制事件（按声部顺序，符干分组后统一画符杠）
        # 同谱表多音轨时各轨都补了休止符：完全重合的休止只画一次，避免叠影
        seen_rests: set[tuple] = set()
        for m in measures:
            for ev in sorted(st.events_by_measure.get(m["num"], []), key=lambda e: (e.start, e.voice_idx, 0 if e.kind == "rest" else 1)):
                if ev.kind == "rest":
                    rkey = (ev.start, ev.dur, bool(ev.full_measure_rest))
                    if len(st.tracks) > 1 and rkey in seen_rests:
                        continue
                    seen_rests.add(rkey)
                    self._draw_rest(ev, st.top_y, sp)
                    ev.sym = self._event_sym(st, ev)
                    self._add_event_box(st, ev, line_idx)
                else:
                    self._draw_note_event(st, ev, line_idx, m)
        # 4) 符杠/符尾：按小节、声部组绘制
        for m in measures:
            evs_n = [e for e in st.events_by_measure.get(m["num"], [])
                     if e.kind == "note" and (e.beam_group or e.flags > 0)]
            groups: dict[int, list[_Event]] = {}
            singles: list[_Event] = []
            for e in evs_n:
                if e.beam_group:
                    groups.setdefault(e.beam_group, []).append(e)
                elif e.flags > 0:
                    singles.append(e)
            for ev in singles:
                self._draw_flag(ev.stem_x, ev.stem_tip_y, sp, ev.stem_dir > 0, ev.flags)
            for _gid, grp in groups.items():
                self._draw_beam_group(grp, sp)
        # 5) 每小节力度/渐强渐弱（谱表下方）
        if st.has_dyn:
            for m in measures:
                self._draw_staff_dynamics(st, m, sp)
        # 6) 歌词
        if st.lyric_rows:
            self._draw_staff_lyrics(st, measures, sp)
        # 7) 连音线（跨连音符/跨小节）：本谱表在当前行内的事件统一画
        self._draw_ties_for_staff_line(st, measures, line_idx, sp)
        # 8) 连音组括号与连音数（如三连音 3）：跟在符杠之后，按符干方向放在符杠外侧
        self._draw_tuplets_for_line(st, measures, sp)

    def _draw_tuplets_for_line(self, st: _Staff, measures: list[dict], sp: float):
        """为每个连音组绘制括线 + 连音数（3/5/6/7…）；同组只画一次。"""
        drawn: set[tuple] = set()
        for m in measures:
            by_grp: dict[tuple, list[_Event]] = {}
            for ev in st.events_by_measure.get(m["num"], []):
                if ev.kind != "note" or ev.tuplet_num < 2 or not ev.tuplet_group:
                    continue
                by_grp.setdefault((ev.voice_idx, ev.tuplet_group), []).append(ev)
            for (vi, gid), grp in sorted(by_grp.items()):
                key = (m["num"], vi, gid)
                if key in drawn or len(grp) < 2:
                    continue
                drawn.add(key)
                grp = sorted(grp, key=lambda e: e.start)
                num = int(grp[0].tuplet_num)
                if num < 2:
                    continue
                label = str(num)
                x1 = min(ev.x for ev in grp) - 0.62 * sp
                x2 = max(ev.x for ev in grp) + 0.62 * sp
                cx = (x1 + x2) * 0.5
                stem_up = grp[0].stem_dir > 0
                tips = [float(getattr(ev, "stem_tip_y", ev.y)) for ev in grp]
                lw = max(0.8, sp * 0.085)
                if stem_up:
                    by = min(tips) - 0.52 * sp
                    tip_dy = 0.34 * sp
                    ty = by - 0.22 * sp
                else:
                    by = max(tips) + 0.52 * sp
                    tip_dy = -0.34 * sp
                    ty = by + 0.94 * sp
                fs = max(8.5, sp * 1.12)
                tw = max(fs * 0.52, float(self._text_w(label, fs, "Times New Roman", True) or 0.0))
                gap_l = cx - tw * 0.5 - 0.16 * sp
                gap_r = cx + tw * 0.5 + 0.16 * sp
                # 两端短钩 + 中间为连音数留白的横括线
                self._line(x1, by, x1, by + tip_dy, lw, self.note_color, cap="round")
                self._line(x2, by, x2, by + tip_dy, lw, self.note_color, cap="round")
                if gap_l > x1 + 1.0:
                    self._line(x1, by, gap_l, by, lw, self.note_color, cap="round")
                if gap_r < x2 - 1.0:
                    self._line(gap_r, by, x2, by, lw, self.note_color, cap="round")
                self._text(cx, ty, label, fs, color=self.note_color,
                           family="Times New Roman", bold=True, align="center")

    def _add_event_box(self, st: _Staff, ev: _Event, line_idx: int):
        sp = ev.sp or st.sp
        gi = self.track_to_group.get(ev.track_idx, 0)
        if gi >= len(self.groups):
            gi = 0
        page = self.page_idx
        # 歌词定位信息
        ly_map = {}
        ly_first = None
        for ti in st.tracks:
            if ti in st.lyric_first_baseline:
                ly_map[ti] = st.lyric_first_baseline[ti]
        if ev.track_idx in ly_map:
            ly_first = ly_map[ev.track_idx]
        if ev.kind == "note":
            ys = getattr(ev, "_note_ys", None) or [ev.y]
            top_y = min(ys) - 0.75 * sp
            bot_y = max(ys) + 0.75 * sp
            box = SymBox(page=page, x=ev.x - 0.92 * sp, y=top_y, w=1.84 * sp, h=max(1.5 * sp, bot_y - top_y),
                         group=gi, beat_start=ev.start, beat_end=ev.start + ev.dur,
                         kind="note", sym=ev.sym,
                         lyric_x=ev.x,
                         lyric_y=ly_first if ly_first is not None else (st.bottom_y + 14.0),
                         lyric_y_map=ly_map, lyric_row_step=st.lyric_row_step)
        else:
            box = SymBox(page=page, x=ev.x - 0.65 * sp, y=st.top_y + 0.45 * sp, w=1.3 * sp, h=2.9 * sp,
                         group=gi, beat_start=ev.start, beat_end=ev.start + ev.dur,
                         kind="rest", sym=ev.sym, lyric_x=ev.x,
                         lyric_y=ly_first if ly_first is not None else (st.bottom_y + 14.0),
                         lyric_y_map=ly_map, lyric_row_step=st.lyric_row_step)
        self.symbols.append(box)

    def _event_sym(self, st: _Staff, ev: _Event) -> StaffSym:
        if ev.kind == "rest":
            ev.sym = StaffSym(kind="rest", start=ev.start, dur=ev.dur, measure=ev.measure,
                              track_idx=ev.track_idx, staff_clef=st.clef,
                              stem_dir=0, voice_idx=ev.voice_idx,
                              full_measure_rest=bool(ev.full_measure_rest))
            return ev.sym
        tr = self.score.tracks[ev.track_idx]
        ks = self.key_sigs.get(ev.measure) or _key_sig(self.score.tonic, self.score.use_flats)
        pitches = []
        for p in ev.pitches:
            acc, digit, octv = pitch_to_jianpu(int(p), ks.tonic, ks.use_flats)
            pitches.append(_PitchToken(acc=acc, digit=digit, octave=octv, midi=int(p)))
        tone_src = [[(ev.track_idx, int(si))] for si in ev.source_idx]
        src_start = ev.src_start
        src_dur = ev.src_dur
        sp_max = None
        el = []
        for ti in st.tracks:
            t = self.score.tracks[ti]
            nv = t.lyric_verse_count() if hasattr(t, "lyric_verse_count") else 1
            vers = [""] * max(1, nv)
            el.append(vers)
        verses_by_track = {}
        lyrics_by_track = {}
        if 0 <= ev.track_idx < len(self.score.tracks):
            trk = self.score.tracks[ev.track_idx]
            nv = max(1, trk.lyric_verse_count() if hasattr(trk, "lyric_verse_count") else 1)
            vers = [""] * nv
            for v in range(nv):
                vers[v] = trk.notes[ev.source_idx[0]].lyric_for_verse(v) if ev.source_idx and 0 <= ev.source_idx[0] < len(trk.notes) else ""
            lyrics_by_track[ev.track_idx] = vers[0] if vers else ""
            verses_by_track[ev.track_idx] = vers
        sym = StaffSym(kind="note", pitches=pitches, tone_src=tone_src,
                       start=src_start, dur=src_dur, measure=ev.measure,
                       lyric=ev.lyric, lyrics_by_track=lyrics_by_track,
                       verse_lyrics_by_track=verses_by_track,
                       accent=ev.accent, fermata=ev.fermata, breath=ev.breath,
                       ornaments=set(ev.ornaments or ()),
                       graces=list(ev.graces or []),
                       tuplet=bool(ev.tuplet_num), tuplet_group=ev.tuplet_group,
                       tuplet_num=ev.tuplet_num, glyph_dur=ev.written_dur,
                       tie_in=any(ev.tied_in), tie_out=any(ev.tied_out),
                       track_idx=ev.track_idx, staff_clef=st.clef,
                       pitches_midi=list(ev.pitches), written_dur=ev.written_dur,
                       stem_dir=int(ev.stem_dir), voice_idx=int(ev.voice_idx),
                       full_measure_rest=bool(ev.full_measure_rest))
        ev.sym = sym
        return sym

    # ---- 单个音符事件绘制 ------------------------------------------------
    def _draw_note_event(self, st: _Staff, ev: _Event, line_idx: int, measure: dict):
        sp = ev.sp or st.sp
        x = ev.x
        ys = getattr(ev, "_note_ys", None) or []
        if not ys:
            ys = [self._y_for_step(s.step, st.top_y, sp, st.clef) for s in ev.spellings]
        top_y = st.top_y
        clef = st.clef
        # 加线
        top_step = self._clef_top_step(clef)
        bot_step = top_step - 8
        for step_y, sp_i in zip(ys, ev.spellings):
            step = sp_i.step
            if step > top_step + 1:
                s = top_step + 2 if (step - top_step) % 2 == 0 else top_step + 3
                if s > step:
                    s = top_step + 2
                while s <= step:
                    yy = self._y_for_step(s, top_y, sp, clef)
                    self._line(x - 0.95 * sp, yy, x + 0.95 * sp, yy, max(1.1, sp * 0.13), cap="round")
                    s += 2
            elif step < bot_step - 1:
                s = bot_step - 2
                while s >= step:
                    yy = self._y_for_step(s, top_y, sp, clef)
                    self._line(x - 0.95 * sp, yy, x + 0.95 * sp, yy, max(1.1, sp * 0.13), cap="round")
                    s -= 2
        # 临时升降号（多个音上下排列，避免重叠时可分两列）
        acc_x = x - 1.52 * sp
        acc_used: list[float] = []
        for i, (sp_i, yy) in enumerate(zip(ev.spellings, ys)):
            if not sp_i.accidental:
                continue
            ax = acc_x
            if any(abs(ax - px) < 0.55 * sp and abs(yy - py) < 0.75 * sp for px, py in acc_used):
                ax -= 0.55 * sp
            self._draw_accidental(sp_i.accidental, ax, yy, sp * 0.88)
            acc_used.append((ax, yy))
        # 倚音
        if ev.graces:
            self._draw_graces(ev, st, sp)
        # 符头
        hollow = ev.note_type <= 1
        whole = ev.note_type == 0
        for yy in ys:
            self._draw_notehead(x, yy, sp, hollow, whole=whole)
        # 附点（每个音右侧；和弦有多个音时每个音各点；符头在线上时附点落在上方间内）
        if ev.dots:
            for i, yy in enumerate(ys):
                step_i = ev.spellings[i].step if i < len(ev.spellings) else 0
                ydot = yy - 0.5 * sp if (step_i % 2 == 0) else yy
                for k in range(ev.dots):
                    self._circle(x + (1.02 + k * 0.45) * sp, ydot, max(1.4, sp * 0.17), self.note_color)
        # 符干（全音符不画符干）
        if whole:
            ev.stem_x = x
            ev.stem_tip_y = ys[0]
        else:
            stem_len = 3.25 * sp
            if ev.stem_dir > 0:
                sx = max(x + 0.58 * sp, x + 0.58 * sp)
                y_low = max(ys)
                ev.stem_x = sx
                ev.stem_tip_y = y_low - stem_len
                # 若最高音高于普通符干长度，仍保持 3.25sp 从最低音起算
                self._line(sx, y_low + 0.08 * sp, sx, ev.stem_tip_y,
                           max(1.15, sp * 0.13), self.note_color, cap="round")
            else:
                sx = x - 0.58 * sp
                y_high = min(ys)
                ev.stem_x = sx
                ev.stem_tip_y = y_high + stem_len
                self._line(sx, y_high - 0.08 * sp, sx, ev.stem_tip_y,
                           max(1.15, sp * 0.13), self.note_color, cap="round")
        # 重音记号 >（放在符干反侧）
        if ev.accent:
            ay = (max(ys) + 1.25 * sp) if ev.stem_dir > 0 else (min(ys) - 0.85 * sp)
            self._text(x, ay + 0.22 * sp, ">", max(11.0, sp * 1.65), family="Times New Roman",
                       bold=True, align="center")
        # 延长记号
        if ev.fermata:
            fy = min(min(ys) - 0.95 * sp, top_y - 0.35 * sp)
            self._draw_fermata(x, fy, sp)
        # 呼吸记号
        if ev.breath:
            self._draw_breath(x + 0.98 * sp, min(ys) - 0.70 * sp, sp)
        # 装饰音文字（在音符上方/延长记号上方叠放）
        if ev.ornaments:
            oy = min(min(ys) - 1.15 * sp, top_y - 0.55 * sp)
            row = 0
            labels = self._ornament_labels(ev.ornaments)
            for lab in labels:
                self._text(x, oy - row * (self.small_px * 1.05), lab, self.small_px * 0.95,
                           family=self.cn_family, bold=(lab in ("tr", "tr~~~")), align="center")
                row += 1
        # 歌词/表情等用 StaffSym
        ev.sym = self._event_sym(st, ev)
        self._add_event_box(st, ev, line_idx)

    @staticmethod
    def _ornament_labels(orns: set) -> list[str]:
        mapping = {
            "slide_up": "↗", "slide_down": "↘", "mordent": "∿", "mordent_lower": "∿下",
            "mordent_double": "∿∿", "trill": "tr", "trill_long": "tr~~~",
            "turn": "回音", "turn_inv": "逆回音",
        }
        labels = []
        for oid in ORNAMENT_ORDER:
            if oid in orns:
                labels.append(mapping.get(oid, oid))
        return labels[:3]

    def _draw_graces(self, ev: _Event, st: _Staff, sp: float):
        gs = sorted(ev.graces, key=lambda g: (g["start"], g["pitch"]))
        pre = [g for g in gs if not g.get("after")]
        post = [g for g in gs if g.get("after")]
        small_sp = sp * 0.68
        # 前倚音从主音左侧依次排开
        for k, g in enumerate(pre):
            gx = ev.x - (1.75 + k * 0.95) * sp
            gy = ev.y - 0.2 * sp
            if ev.stem_dir < 0:
                gy = ev.y
            # 小符头
            self._ellipse(gx, gy, 0.95 * sp, 0.62 * sp, self.note_color, rot=-20.0)
            sxx = gx + 0.44 * sp
            self._line(sxx, gy, sxx, gy - 2.35 * sp, max(0.95, sp * 0.11), self.note_color, cap="round")
            if not g.get("long"):
                # 短倚音加斜线
                self._line(sxx - 0.55 * sp, gy - 0.70 * sp, sxx + 1.25 * sp, gy - 1.75 * sp,
                           max(0.95, sp * 0.11), self.note_color, cap="round")
            self._draw_flag(sxx, gy - 2.35 * sp, small_sp, True, 1)
        for k, g in enumerate(post):
            gx = ev.x + (1.75 + k * 0.95) * sp
            gy = ev.y + 0.2 * sp
            self._ellipse(gx, gy, 0.95 * sp, 0.62 * sp, self.note_color, rot=-20.0)
            sxx = gx + 0.44 * sp
            self._line(sxx, gy, sxx, gy - 2.35 * sp, max(0.95, sp * 0.11), self.note_color, cap="round")
            self._draw_flag(sxx, gy - 2.35 * sp, small_sp, True, 1)

    def _draw_beam_group(self, grp: list[_Event], sp: float):
        grp.sort(key=lambda e: e.x)
        if not grp:
            return
        stem_up = grp[0].stem_dir > 0
        # 统一符干长度：取组内最高/最低起点为基准，再拉齐到同一水平符杠
        lw = max(1.15, sp * 0.13)
        if stem_up:
            beam_y = min(e.stem_tip_y for e in grp)
            # 符杠尽量不低于各音最低符干尖
            for e in grp:
                sx = e.stem_x
                y_from = max(getattr(e, "_note_ys", [e.y])) + 0.08 * sp
                # 若当前符干尖比 beam_y 低，延长到 beam_y
                self._line(sx, y_from, sx, beam_y, lw, self.note_color, cap="round")
                e.stem_tip_y = beam_y
        else:
            beam_y = max(e.stem_tip_y for e in grp)
            for e in grp:
                sx = e.stem_x
                y_from = min(getattr(e, "_note_ys", [e.y])) - 0.08 * sp
                self._line(sx, y_from, sx, beam_y, lw, self.note_color, cap="round")
                e.stem_tip_y = beam_y
        max_flags = max(e.flags for e in grp)
        x_first = grp[0].stem_x
        x_last = grp[-1].stem_x
        thick = max(2.4, sp * 0.30)
        # 主符杠
        self._line(x_first, beam_y, x_last, beam_y, thick, self.note_color, cap="flat")
        # 次级符杠：按各 level 连续段绘制（符干向上时向下靠符头，向下时向上靠符头）
        for level in range(2, max_flags + 1):
            off = (level - 1) * sp * 0.42 * (1 if stem_up else -1)
            # 找连续拥有该级符尾的音符段
            seg: list[_Event] = []
            seg_pos: list[int] = []
            def _flush_seg(seg, seg_pos):
                if len(seg) >= 2:
                    self._line(seg[0].stem_x, beam_y + off, seg[-1].stem_x, beam_y + off,
                               thick * 0.85, self.note_color, cap="flat")
                elif len(seg) == 1:
                    sx = seg[0].stem_x
                    # 单符尾短杠指向相邻音符一侧：组首朝右，组末朝左
                    dx = -0.75 * sp if seg_pos[0] == len(grp) - 1 else 0.75 * sp
                    self._line(sx, beam_y + off, sx + dx, beam_y + off,
                               thick * 0.85, self.note_color, cap="flat")
            for gi, e in enumerate(grp):
                if e.flags >= level:
                    seg.append(e)
                    seg_pos.append(gi)
                else:
                    _flush_seg(seg, seg_pos)
                    seg, seg_pos = [], []
            _flush_seg(seg, seg_pos)

    # ---- 力度/渐强渐弱 ---------------------------------------------------
    def _draw_staff_dynamics(self, st: _Staff, m: dict, sp: float):
        mnum = m["num"]
        x0, x1 = m["x0"], m["x1"]
        yg = st.bottom_y + 1.45 * sp
        if mnum in st.dyn:
            self._text(x0 + sp * 0.55, yg, str(st.dyn[mnum]), self.dyn_px,
                       family="Times New Roman", bold=True, italic=True, align="left")
        if mnum in st.hairpins:
            x1a = x0 + (sp * 2.15 if mnum in st.dyn else sp * 0.75)
            x2a = max(x1a + sp * 2.5, x1 - sp * 0.65)
            ymid = yg + sp * 0.15
            op = sp * 0.42
            if st.hairpins[mnum] == "cresc":
                segs = [(x1a, ymid, x2a, ymid - op), (x1a, ymid, x2a, ymid + op)]
            else:
                segs = [(x1a, ymid - op, x2a, ymid), (x1a, ymid + op, x2a, ymid)]
            for xa, ya, xb, yb in segs:
                self._line(xa, ya, xb, yb, max(1.1, sp * 0.11), self.note_color, cap="round")

    # ---- 歌词 ------------------------------------------------------------
    def _draw_staff_lyrics(self, st: _Staff, measures: list[dict], sp: float):
        row_map: dict[tuple[int, int], int] = {}
        for ri, pair in enumerate(st.lyric_rows):
            row_map[pair] = ri
        base = getattr(st, "_lyric_base", st.bottom_y + 2.6 * sp)
        fs = self.lyric_px
        for m in measures:
            for ev in st.events_by_measure.get(m["num"], []):
                if ev.kind != "note" or not ev.verses:
                    continue
                # 只在音符起始小节第一段写歌词
                if ev.src_start // self.mlen + 1 != m["num"]:
                    continue
                if ev.src_start != ev.start:
                    continue
                for verse, txt in enumerate(ev.verses):
                    if not txt:
                        continue
                    ri = row_map.get((ev.track_idx, verse))
                    if ri is None:
                        continue
                    yy = base + ri * st.lyric_row_step
                    # 多字词自动缩小，避免压住相邻音符
                    size = fs
                    maxw = max(sp * 3.2, abs(ev.x - m["x0"]) * 1.6)
                    if len(txt) > 1 and self._text_w(txt, fs, self.ui_family) > maxw:
                        size = max(9.0, fs * maxw / max(1.0, self._text_w(txt, fs, self.ui_family)))
                    self._text(ev.x, yy, txt, size, family=self.ui_family, align="center")
        # 多段歌词段号（第 2 段起在行首标 1. 2.，与简谱一致）
        if len(st.lyric_rows) > 0:
            seen_vers: dict[int, float] = {}
            for ti, verse in st.lyric_rows:
                if verse >= 1 and (ti, verse) not in seen_vers:
                    seen_vers[(ti, verse)] = 0.0
            for (ti, verse) in seen_vers:
                ris = [ri for ri, p in enumerate(st.lyric_rows) if p == (ti, verse)]
                if ris:
                    yy = base + min(ris) * st.lyric_row_step
                    x_lab = self.margin + self.label_w + 2.0
                    self._text(x_lab, yy, f"{verse + 1}.", max(9.5, fs * 0.82),
                               color=self.muted, family=self.ui_family, align="left")

    # ---- 连音线 ----------------------------------------------------------
    def _draw_tie_arc(self, x1: float, y1: float, x2: float, y2: float,
                      sp: float, stem_dir: int, bend: float | None = None):
        """在两只音符（或半段延音线端点）之间画延音弧；符干向上放下方，向下放上方。"""
        above = stem_dir <= 0
        off = -0.95 * sp if above else 0.95 * sp
        yy1, yy2 = y1 + off, y2 + off
        bend = (0.55 * sp if bend is None else bend)
        ctrl_y = (min(yy1, yy2) - bend) if above else (max(yy1, yy2) + bend)
        dx = x2 - x1
        cmds = [("M", x1, yy1),
                ("C", x1 + dx * 0.26, ctrl_y, x2 - dx * 0.26, ctrl_y, x2, yy2)]
        self._add(Item("path", path=cmds, fill=False, width=max(1.2, sp * 0.12),
                       color=self.note_color, cap="round"))

    def _draw_ties_for_staff_line(self, st: _Staff, measures: list[dict], line_idx: int, sp: float):
        # 收集当前行可见的所有音符事件，按 (track, stream) 序列连接 tied_out -> 后续同音
        evs = []
        for m in measures:
            evs.extend([e for e in st.events_by_measure.get(m["num"], []) if e.kind == "note"])
        evs.sort(key=lambda e: (e.track_idx, e.stream_idx, e.start))
        all_sorted = sorted([e for e in st.events if e.kind == "note"],
                            key=lambda e: (e.track_idx, e.stream_idx, e.start))
        next_for: dict[int, _Event] = {}
        prev_for: dict[int, _Event] = {}
        for gi in range(len(all_sorted) - 1):
            a, b = all_sorted[gi], all_sorted[gi + 1]
            if a.track_idx == b.track_idx and a.stream_idx == b.stream_idx:
                next_for[id(a)] = b
                prev_for[id(b)] = a
        line_ids = {id(e) for e in evs}
        for ev in evs:
            ys = getattr(ev, "_note_ys", None) or [ev.y]
            # 跨行/跨页进入本行：在前一个音所在行已画了向右的半弧，这里在行首补向左的半弧
            prev = prev_for.get(id(ev))
            if prev is not None and id(prev) not in line_ids:
                for i, p in enumerate(ev.pitches):
                    if (i >= len(prev.pitches) or i >= len(prev.tied_out)
                            or not prev.tied_out[i] or prev.pitches[i] != p):
                        continue
                    y2 = ys[min(i, len(ys) - 1)]
                    x2 = ev.x - 0.72 * sp
                    self._draw_tie_arc(x2 - 1.25 * sp, y2, x2, y2, sp, ev.stem_dir, bend=0.45 * sp)
            if not any(ev.tied_out):
                continue
            nxt = next_for.get(id(ev))
            if nxt is None:
                continue
            for i, p in enumerate(ev.pitches):
                if i >= len(ev.tied_out) or not ev.tied_out[i]:
                    continue
                if p not in nxt.pitches:
                    continue
                j = nxt.pitches.index(p)
                y1 = ys[min(i, len(ys) - 1)]
                if id(nxt) in line_ids:
                    ys_n = getattr(nxt, "_note_ys", None) or [nxt.y]
                    y2 = ys_n[min(j, len(ys_n) - 1)]
                    x1 = ev.x + 0.72 * sp
                    x2 = nxt.x - 0.72 * sp
                    if x2 <= x1 + 0.35 * sp:
                        continue
                    self._draw_tie_arc(x1, y1, x2, y2, sp, ev.stem_dir)
                else:
                    # 跨行/跨页离开本行：只画向右的半段延音线，另一半在下一行行首补画
                    x1 = ev.x + 0.72 * sp
                    self._draw_tie_arc(x1, y1, x1 + 1.25 * sp, y1, sp, ev.stem_dir, bend=0.45 * sp)


def layout_staff_score(score: Score, opts: RenderOptions) -> LayoutResult:
    """第 5 种输出方式“五线谱总谱”的入口，返回与简谱一致的 LayoutResult。"""
    engine = _StaffEngine(score, opts)
    return engine.run()