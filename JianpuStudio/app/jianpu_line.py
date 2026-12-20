# -*- coding: utf-8 -*-
"""把音符流整理成可排版的简谱行（小节、减时线、附点、连线、休止符、和弦）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import ceil

from .model import Score, Track
from .theory import pitch_to_jianpu

# 允许拆分的时值（拍），从大到小
_DOTTED = [Fraction(4), Fraction(3), Fraction(2), Fraction(3, 2), Fraction(1), Fraction(3, 4),
           Fraction(1, 2), Fraction(3, 8), Fraction(1, 4), Fraction(3, 16), Fraction(1, 8),
           Fraction(3, 32), Fraction(1, 16)]
_PLAIN_LONG = [Fraction(4), Fraction(3), Fraction(2), Fraction(1), Fraction(1, 2),
               Fraction(1, 4), Fraction(1, 8), Fraction(1, 16)]

# 连音符（三连音/五连音/六连音/七连音/九连音…）：N 个音符占 M 个同类音符的时值，
# 其中 M 取小于 N 的最大 2 的幂（3→2、5→4、6→4、7→4、9→8…）；实际时值 = 记谱时值 × M/N。
_GLYPH_OK = {Fraction(1), Fraction(3, 4), Fraction(1, 2), Fraction(3, 8),
             Fraction(1, 4), Fraction(3, 16), Fraction(1, 8), Fraction(3, 32), Fraction(1, 16)}
_TUPLET_RATIOS = ((3, 2), (5, 4), (6, 4), (7, 4), (9, 8), (10, 8), (11, 8), (12, 8),
                  (13, 16), (14, 16), (15, 16))


def tuplet_ratio_for_count(n: int) -> tuple[int, int]:
    """返回 N 连音的 (N, M)：N 个音占 M 个同类音符时值（M 为小于 N 的最大 2 的幂）。"""
    n = int(n)
    if n < 2 or (n & (n - 1)) == 0:
        raise ValueError("连音数量必须大于 1 且不是 2 的幂")
    m = 1 << ((n - 1).bit_length() - 1)
    return n, m


def _is_conventional_dur(v: Fraction) -> bool:
    """是否本身就是常规简谱时值（整数拍、附点值或常规符形）；这类时值不应被误判为连音符。"""
    if v.denominator == 1:
        return True
    if v in _GLYPH_OK:
        return True
    if v == Fraction(3, 2):
        return True
    return False


def tuplet_info_for_dur(v: Fraction):
    """若 v 是可由常规符形表示的连音时值，返回 (N, M, 记谱时值 written)，否则 None。
    先匹配分母最小/最简的连音（三连音优先），再依次匹配 5/6/7/9… 连音；
    常规时值（如 1/2、3/4、1、3/2）本身直接可写，不当成连音符。"""
    try:
        v = Fraction(v)
    except Exception:
        return None
    if v <= 0 or _is_conventional_dur(v):
        return None
    for n, m in _TUPLET_RATIOS:
        w = v * Fraction(n, m)
        if w in _GLYPH_OK:
            return n, m, w
    return None


def _triplet_written(v: Fraction):
    """若 v 是可用常规符形表示的三连音时值，返回其记谱时值（v × 3/2），否则 None（兼容旧接口）。"""
    try:
        v = Fraction(v)
    except Exception:
        return None
    if v <= 0 or v.denominator % 3 != 0:
        return None
    w = v * Fraction(3, 2)
    return w if w in _GLYPH_OK else None


def is_triplet_dur(v: Fraction) -> bool:
    return _triplet_written(v) is not None


def is_tuplet_dur(v: Fraction) -> bool:
    return tuplet_info_for_dur(v) is not None


# 时值 -> (减时线条数, 是否有附点, 后续需追加的横线数量)
def value_to_glyph(v: Fraction) -> tuple[int, bool, int]:
    info = tuplet_info_for_dur(v)
    if info is not None:
        v = info[2]
    if v >= 1:
        if v == Fraction(3, 2):
            return 0, True, 0
        if v.denominator == 2 and v > Fraction(3, 2):
            # 2.5 拍 = 附点四分（1.5）+ 1 条增时线；3.5 拍 = 附点 + 2 条增时线……
            return 0, True, int(v) - 1
        return 0, False, int(v) - 1
    table = {
        Fraction(3, 4): (1, True, 0), Fraction(1, 2): (1, False, 0),
        Fraction(3, 8): (2, True, 0), Fraction(1, 4): (2, False, 0),
        Fraction(3, 16): (3, True, 0), Fraction(1, 8): (3, False, 0),
        Fraction(3, 32): (4, True, 0), Fraction(1, 16): (4, False, 0),
    }
    return table.get(v, (0, False, 0))


def decompose_duration(dur: Fraction, max_parts: int = 6, dotted_long: bool = False) -> list[Fraction]:
    """把任意时值拆分为可用单个简谱符号表示的若干段（用连线相接）。
    dotted_long=True 时，2.5/3.5/… 拍优先写成“附点 + 增时线”（如 5. -），排版更接近专业简谱。"""
    if dur <= 0:
        return []
    # 单个连音时值（如三连音 1/3、五连音 2/5、七连音 2/7）直接作为一段，使用其记谱符形
    if is_tuplet_dur(dur):
        return [dur]
    if dotted_long and Fraction(3, 2) < dur <= Fraction(13, 2) and dur.denominator == 2:
        return [dur]
    pool = _DOTTED if dur <= Fraction(3, 2) else _PLAIN_LONG
    parts: list[Fraction] = []
    rem = dur
    for _ in range(max_parts):
        if rem <= 0:
            break
        picked = None
        for v in pool:
            if v <= rem:
                picked = v
                break
        if picked is None:
            # 小于最小单位，并入上一段
            if parts:
                parts[-1] += rem
            else:
                parts.append(rem)
            rem = 0
            break
        parts.append(picked)
        rem -= picked
    if rem > 0 and parts:
        parts[-1] += rem
    return parts


# 装饰音记号编码（用于简谱文本 DSL；调色板/帮助中给出中文名）
ORNAMENT_CODES = [
    ("slide_up", "↑"),        # 上滑音
    ("slide_down", "↓"),      # 下滑音
    ("mordent", "w"),         # 波音（上波音 / 单波音）
    ("mordent_lower", "W"),   # 下波音
    ("mordent_double", "x"),  # 复波音
    ("trill", "t"),           # 短颤音 tr
    ("trill_long", "T"),      # 长颤音 tr~~~~
    ("turn", "u"),            # 顺回音
    ("turn_inv", "U"),        # 逆回音
]
ORNAMENT_TO_CODE = {k: v for k, v in ORNAMENT_CODES}
ORNAMENT_FROM_CODE = {v: k for k, v in ORNAMENT_CODES}
ORNAMENT_ORDER = [k for k, _ in ORNAMENT_CODES]


@dataclass
class JPitch:
    acc: str
    digit: int
    octave: int
    midi: int
    after: bool = False        # 后倚音（挂在前一主音右上方）
    long: bool = False         # 长倚音（无斜线）


@dataclass
class JSymbol:
    kind: str = "note"          # note | rest | dash | blank
    pitches: list[JPitch] = field(default_factory=list)
    underlines: int = 0
    aug_dot: bool = False
    tie_in: bool = False
    tie_out: bool = False
    # 逐音（按 pitches 顺序）记录连音线，确保多音/多轨叠写时每个音单独标识自己的连线
    tie_in_idx: set = field(default_factory=set)
    tie_out_idx: set = field(default_factory=set)
    # 单轨合并时，纯延续（本列没有新起音）的持续音只作为竖向行位锚点，不再重复画数字/描延音线
    hidden_idx: set = field(default_factory=set)
    # 单轨合并时的主声部（第一所选音轨）全局音轨号：主声部始终排在最上行，其余声部作为伴奏叠在下方
    primary_idx: int = -1
    # 单轨合并：被其他音轨起音截断的新起音符号，其记谱符形（减时线/附点）按真实时值计算，
    # 但显式增时线由后续整拍处的“延续增时线”绘制，避免打断时间顺序。
    glyph_dur: Fraction | None = None
    # 与 pitches 对齐：每个音来自哪些原始音符 [(全局音轨号, 音符下标)]（用于点选修改）
    tone_src: list = field(default_factory=list)
    # 单轨合并：逐音（按 pitches 下标）记录该音自身的符形 (underlines, aug_dot)。
    # 同一列里旋律可能是十六分音符而伴奏是持续二分/四分音符，减时线与附点必须按各声部自身时值分开画，
    # 不能整列共用主声部的减时线（否则持续和弦会被误画成双下划线）。
    tone_glyph: dict = field(default_factory=dict)
    # 倚音（小音符，写在主音左上方；不占独立拍位）
    graces: list = field(default_factory=list)
    # 连音符：tuplet=True 表示该符使用连音时值；tuplet_group>0 表示属于同一组（N 个）需标连音弧线与数字；
    # tuplet_num = N（三连音 3、五连音 5、七连音 7…）
    tuplet: bool = False
    tuplet_group: int = 0
    tuplet_num: int = 0
    # 歌词（写在音符下方；空串表示无歌词）
    lyric: str = ""
    # 多轨合并单行时按音轨保存各自歌词（音轨号 -> 文本），多轨各自成行时也保留该映射
    lyrics_by_track: dict = field(default_factory=dict)
    # 每音轨多段歌词：音轨号 -> [第1段, 第2段, ...]（下标 0 为第一段，与 lyrics_by_track 对应）
    verse_lyrics_by_track: dict = field(default_factory=dict)
    # 专业表情/演奏记号
    accent: bool = False
    fermata: bool = False
    breath: bool = False
    ornaments: set = field(default_factory=set)   # 装饰音集合（见 ORNAMENT_CODES）
    start: Fraction = Fraction(0)
    dur: Fraction = Fraction(1)
    measure: int = 0

    def to_token(self) -> str:
        if self.kind == "dash":
            return "-"
        if self.kind in ("rest", "blank"):
            base = "0"
        elif len(self.pitches) == 1:
            p = self.pitches[0]
            base = p.acc + str(p.digit) + ("'" * p.octave if p.octave > 0 else "," * (-p.octave))
        else:
            parts = []
            for p in self.pitches:
                parts.append(p.acc + str(p.digit) + ("'" * p.octave if p.octave > 0 else "," * (-p.octave)))
            base = "[" + " ".join(parts) + "]"
        prefix = ""
        post_gs = []
        if self.kind == "note" and self.graces:
            gt = []
            for p in self.graces:
                g = p.acc + str(p.digit) + ("'" * p.octave if p.octave > 0 else "," * (-p.octave))
                if getattr(p, "after", False):
                    post_gs.append("^" + ("l" if getattr(p, "long", False) else "") + g)
                else:
                    gt.append("^" + ("l" if getattr(p, "long", False) else "") + g)
            if gt:
                prefix = " ".join(gt) + " "
        suffix = ""
        if self.aug_dot:
            suffix += "."
        suffix += "_" * self.underlines
        if self.tie_out:
            suffix += "~"
        orns = set(getattr(self, "ornaments", None) or ())
        for oid in ORNAMENT_ORDER:
            if oid in orns:
                suffix += ORNAMENT_TO_CODE[oid]
        if getattr(self, "accent", False):
            suffix += ">"
        if getattr(self, "fermata", False):
            suffix += "*"
        if getattr(self, "breath", False):
            suffix += "!"
        if post_gs:
            suffix += "".join(post_gs)
        return prefix + base + suffix


@dataclass
class JMeasure:
    number: int
    start: Fraction
    duration: Fraction
    symbols: list[JSymbol] = field(default_factory=list)


@dataclass
class JLine:
    """一个输出声部（一个音轨，或若干音轨合并后的单行）。"""
    name: str
    source_indices: list[int]
    measures: list[JMeasure] = field(default_factory=list)


def _build_items(tracks: list[Track], source_indices: list[int] | None = None,
                 extend_end: Fraction | None = None,
                 others: list[Track] | None = None,
                 blank_rests: bool = False,
                 split_voices: bool = False) -> list[tuple[Fraction, Fraction, list | None, bool]]:
    """生成连续的音符/休止片段：[(start, end, tones|None, is_blank)]。

    每个事件 onsets 包含：从该时刻起仍在发声的所有音（跨过其他音轨/声部起始点的长音会被
    截断成片段，并给该音单独记录 carried / end，用于逐音绘制连音线）。
    tones = [{"pitch": int, "end": Fraction, "src": [(全局音轨号, 音符下标)...], "carried": bool}, ...]
    extend_end：把片段延伸到该时刻（尾部补休止 / 空白）；
    others + blank_rests：落在其他音轨发声区间内的休止显示为空白（不写 0）。"""
    if source_indices is None:
        source_indices = list(range(len(tracks)))
    all_notes: list[tuple[Fraction, Fraction, int, int, int]] = []
    for k, tr in enumerate(tracks):
        gidx = source_indices[k] if k < len(source_indices) else k
        for ni, n in enumerate(tr.notes):
            if n.dur > 0 and not getattr(n, "grace", False):
                all_notes.append((n.start, n.end, n.pitch, gidx, ni))
    if not all_notes and extend_end is None:
        return []
    # 其他音轨的发声区间（合并后的区间表，用于快速判断某段休止里其他音轨是否在发声）
    other_iv: list[tuple[Fraction, Fraction]] = []
    if blank_rests and others:
        raw = sorted((n.start, n.end) for tr in others for n in tr.notes if n.dur > 0)
        for s, e in raw:
            if other_iv and s <= other_iv[-1][1]:
                if e > other_iv[-1][1]:
                    other_iv[-1] = (other_iv[-1][0], e)
            else:
                other_iv.append((s, e))
        other_iv.sort()

    def blank_at(s: Fraction, e: Fraction) -> bool:
        if not other_iv or e <= s:
            return False
        for os_, oe_ in other_iv:
            if os_ >= e:
                break
            if oe_ > s:
                return True
        return False

    items: list[tuple[Fraction, Fraction, list | None, bool]] = []
    onsets = sorted({nt[0] for nt in all_notes})
    cursor = Fraction(0)
    for oi, onset in enumerate(onsets):
        if onset > cursor:
            items.append((cursor, onset, None, blank_at(cursor, onset)))          # 休止（或空白）
            cursor = onset
        elif onset < cursor:
            continue
        active = [nt for nt in all_notes if nt[0] <= onset < nt[1]]
        if not active:
            continue
        next_onset = onsets[oi + 1] if oi + 1 < len(onsets) else None
        natural_end = max(nt[1] for nt in active)
        end = min(natural_end, next_onset) if next_onset is not None else natural_end
        if end <= cursor:
            continue
        # 同一音高去重：默认（多轨同行/和弦）保留全部来源并取最长结束时刻；
        # 单轨合并（split_voices=True）时不同音轨各自是独立声部行，同音高也必须按音轨分开保留，
        # 否则齐唱/同度叠写（如女高音 3 与女低音 3_）会合并成一个数字，吞掉其中一条音轨的时值。
        by_pitch: dict = {}
        for st, en, p, gidx, nidx in active:
            key = (gidx, p) if split_voices else p
            d = by_pitch.get(key)
            if d is None:
                by_pitch[key] = {"pitch": p, "end": en, "src": [(gidx, nidx)], "carried": st < onset}
            else:
                d["end"] = max(d["end"], en)
                d["src"].append((gidx, nidx))
                d["carried"] = bool(d["carried"] or (st < onset))
        if split_voices:
            tones = [by_pitch[k] for k in sorted(by_pitch, key=lambda k: (k[1], k[0]))][:12]
        else:
            tones = [by_pitch[p] for p in sorted(by_pitch)][:6]
        items.append((onset, end, tones, False))
        cursor = end
    if extend_end is not None and cursor < extend_end:
        items.append((cursor, extend_end, None, blank_at(cursor, extend_end)))
    return items


def build_line(tracks: list[Track], score: Score, name: str, source_indices: list[int],
               extend_end: Fraction | None = None, others: list[Track] | None = None,
               blank_rests: bool = False) -> JLine:
    """把音轨整理为带小节的简谱行。"""
    mlen = score.measure_len
    merge_voices = len(tracks) > 1
    primary_g = int(source_indices[0]) if (merge_voices and source_indices) else -1
    items = _build_items(tracks, source_indices, extend_end=extend_end, others=others,
                         blank_rests=blank_rests, split_voices=merge_voices)
    line = JLine(name=name, source_indices=list(source_indices))
    if not items:
        return line

    cur: list[JSymbol] = []
    m_idx = 0
    measure_start = Fraction(0)

    key_changes = sorted(getattr(score, "key_changes", None) or [], key=lambda kc: int(kc[0]))

    def key_at(time_val: Fraction):
        """返回 time_val 所在位置生效的 (tonic, use_flats)：曲中转调按小节号切换。"""
        tonic, flats = score.tonic, bool(score.use_flats)
        if mlen > 0:
            try:
                meas = int(time_val // mlen) + 1
            except Exception:
                meas = 1
            for kc in key_changes:
                try:
                    km = int(kc[0])
                except Exception:
                    continue
                if km <= meas:
                    tonic, flats = int(kc[1]), bool(kc[2])
        return tonic, flats

    def close_measure():
        nonlocal cur, m_idx, measure_start
        line.measures.append(JMeasure(number=m_idx + 1, start=measure_start, duration=mlen, symbols=cur))
        cur = []
        m_idx += 1
        measure_start = m_idx * mlen

    for (s, e, tones, is_blank) in items:
        kind = "blank" if (tones is None and is_blank) else ("rest" if tones is None else "note")
        t = s
        first_piece = True
        while t < e:
            boundary = (m_idx + 1) * mlen
            seg_end = min(e, boundary)
            seg_dur = seg_end - t
            parts = decompose_duration(seg_dur, dotted_long=True)
            consumed = Fraction(0)
            for j, v in enumerate(parts):
                if kind == "blank":
                    # 空白占位：不写 0、不画延长线，仅按时值占位——整拍拆成每拍一个空白单位，与标准拍等宽
                    if v >= 1:
                        whole = int(v)
                        rem_v = v - whole
                        tt = t + consumed
                        for _k in range(whole):
                            cur.append(JSymbol(kind="blank", start=tt, dur=Fraction(1), measure=m_idx))
                            tt += 1
                        if rem_v > 0:
                            ul_b, dot_b, _d = value_to_glyph(rem_v)
                            cur.append(JSymbol(kind="blank", underlines=ul_b, aug_dot=dot_b, start=tt, dur=rem_v, measure=m_idx))
                    else:
                        ul_b, dot_b, _d = value_to_glyph(v)
                        cur.append(JSymbol(kind="blank", underlines=ul_b, aug_dot=dot_b, start=t + consumed, dur=v, measure=m_idx))
                    consumed += v
                    continue
                ul, dot, dashes = value_to_glyph(v)
                _glyph_v = None
                if merge_voices and kind == "note" and first_piece and j == 0 and tones:
                    _new_d, _new_prim = [], []
                    for _tone in tones:
                        for _g, _ni in (_tone.get("src") or []):
                            if 0 <= _g < len(score.tracks):
                                _nt = score.tracks[_g].notes[_ni] if 0 <= _ni < len(score.tracks[_g].notes) else None
                                if _nt is not None and not getattr(_nt, "grace", False) and _nt.dur > 0 and _nt.start == s:
                                    _new_d.append(_nt.dur)
                                    if int(_g) == primary_g:
                                        _new_prim.append(_nt.dur)
                    if _new_d and e < boundary and any(_tone.get("end", 0) > e for _tone in tones):
                        _glyph_v = max(_new_prim) if _new_prim else max(_new_d)
                        ul, dot, _gd = value_to_glyph(_glyph_v)
                        dashes = 0
                sym = JSymbol(kind=kind, underlines=ul, aug_dot=dot,
                              start=t + consumed, dur=v, measure=m_idx)
                if _glyph_v is not None:
                    sym.glyph_dur = _glyph_v
                tinfo = tuplet_info_for_dur(v)
                sym.tuplet = tinfo is not None
                sym.tuplet_num = int(tinfo[0]) if tinfo is not None else 0
                if kind == "note":
                    sym.primary_idx = primary_g
                    sym_start0 = t + consumed
                    tonic_now, flats_now = key_at(sym_start0)
                    for ti, tone in enumerate(tones):  # type: ignore[union-attr]
                        acc, digit, octv = pitch_to_jianpu(tone["pitch"], tonic_now, flats_now)
                        sym.pitches.append(JPitch(acc, digit, octv, tone["pitch"]))
                        sym.tone_src.append(list(tone.get("src") or []))
                        # 该列同音高是否有“新起音”（如旋律再次唱出 3，而和弦 3 仍在延续）：
                        # 合并单行里这个数字代表新起音，不能再画延音线连到上一列，
                        # 否则会把重复的旋律音误画成延音（弧线看起来连错音/连错行）。
                        rearticulated = False
                        for gidx0, nidx0 in (tone.get("src") or []):
                            if 0 <= gidx0 < len(score.tracks):
                                tr0 = score.tracks[gidx0]
                                if 0 <= nidx0 < len(tr0.notes):
                                    nt0 = tr0.notes[nidx0]
                                    if (not getattr(nt0, "grace", False) and nt0.dur > 0
                                            and nt0.start == sym_start0):
                                        rearticulated = True
                                        break
                        if ((not first_piece) or (j > 0) or tone.get("carried")) and not rearticulated:
                            sym.tie_in_idx.add(ti)
                        if (j < len(parts) - 1) or (seg_end < tone["end"]):
                            sym.tie_out_idx.add(ti)
                        # 单轨合并：本列没有新起音的纯延续音（不论主声部还是伴奏）不再因为其他音轨的起音
                        # 被拆成一串重复数字 + 延音弧线；隐藏重复数字，改在整拍处画增时线“—”。
                        # 同小节内的长音因此显示为“数字 — —”（专业简谱写法）；
                        # 跨小节的延续仍保留延音线，重新起音（旋律重复音）不带延音线。
                        if merge_voices and tone.get("carried") and not rearticulated:
                            sym.hidden_idx.add(ti)
                        elif merge_voices:
                            # 逐音独立符形：新起音按该音自身时值（截到本小节末），跨小节延续按小节内剩余时值。
                            # 同一音高同时来自主声部（旋律）与伴奏（如旋律 6_ 正好叠在伴奏和弦 6 上）时，
                            # 这一列的数字代表主声部的新起音，符形必须优先取主声部来源的时值；
                            # 若直接用所有来源的最长时值，伴奏的长音会把旋律八分/十六分的减时线吞掉。
                            _cand_prim, _cand_other = [], []
                            for _g1, _n1 in (tone.get("src") or []):
                                if 0 <= _g1 < len(score.tracks):
                                    _nt1 = (score.tracks[_g1].notes[_n1]
                                            if 0 <= _n1 < len(score.tracks[_g1].notes) else None)
                                    if (_nt1 is not None and not getattr(_nt1, "grace", False)
                                            and _nt1.dur > 0 and _nt1.start == sym_start0):
                                        _d1 = min(_nt1.dur, boundary - sym_start0)
                                        if int(_g1) == primary_g:
                                            _cand_prim.append(_d1)
                                        else:
                                            _cand_other.append(_d1)
                            _cand_d = _cand_prim or _cand_other
                            if not _cand_d:
                                try:
                                    _rem1 = min(tone.get("end", sym_start0), boundary) - sym_start0
                                except Exception:
                                    _rem1 = Fraction(0)
                                if _rem1 > 0:
                                    _cand_d.append(_rem1)
                            if _cand_d:
                                try:
                                    _ul_t, _dot_t, _ = value_to_glyph(max(_cand_d))
                                    sym.tone_glyph[ti] = (int(_ul_t), bool(_dot_t))
                                except Exception:
                                    pass
                    sym.tie_in = bool(sym.tie_in_idx)
                    sym.tie_out = bool(sym.tie_out_idx)
                    # 歌词：只在音符事件的第一段（非延音续段）取一次，写在简谱数字下方。
                    # 单行合并多轨时同音高可能并进已延续的和弦声部（carried），因此不跳过 carried，
                    # 而是直接按来源音符的起始拍 == 当前符号起始拍来找该拍新起音的歌词。
                    if first_piece:
                        sym_start = sym.start
                        found: dict[int, str] = {}
                        found_v: dict[int, list[str]] = {}
                        for tone in tones:
                            for gidx, nidx in (tone.get("src") or []):
                                if gidx in found:
                                    continue
                                if 0 <= gidx < len(score.tracks):
                                    tr_src = score.tracks[gidx]
                                    if 0 <= nidx < len(tr_src.notes):
                                        nt_src = tr_src.notes[nidx]
                                        if getattr(nt_src, "grace", False) or nt_src.dur <= 0:
                                            continue
                                        if nt_src.start != sym_start:
                                            continue
                                        # 表情记号（重音/延长/呼吸）
                                        if getattr(nt_src, "accent", False):
                                            sym.accent = True
                                        if getattr(nt_src, "fermata", False):
                                            sym.fermata = True
                                        if getattr(nt_src, "breath", False):
                                            sym.breath = True
                                        _orns = getattr(nt_src, "ornaments", None)
                                        if _orns:
                                            sym.ornaments |= set(_orns)
                                        lyr = getattr(nt_src, "lyric", "")
                                        try:
                                            verses = nt_src.all_lyrics()
                                        except Exception:
                                            verses = [lyr]
                                        if lyr or any(v for v in verses[1:]):
                                            found[gidx] = lyr
                                            found_v[gidx] = list(verses)
                        order = [g for g in (source_indices or []) if g in found]
                        for g in sorted(found):
                            if g not in order:
                                order.append(g)
                        if order:
                            sym.lyrics_by_track = {g: found[g] for g in order}
                            sym.verse_lyrics_by_track = {g: found_v.get(g, [found[g]]) for g in order}
                            sym.lyric = found[order[0]]
                cur.append(sym)
                consumed += v
                for k in range(dashes):
                    cur.append(JSymbol(kind="dash", start=t + consumed + k, dur=Fraction(1), measure=m_idx))
            t = seg_end
            first_piece = False
            if t == boundary:
                close_measure()

    if cur:
        # 末尾不足一小节的残段：补齐为完整小节时长以便排版
        line.measures.append(JMeasure(number=m_idx + 1, start=measure_start, duration=mlen, symbols=cur))
        cur = []
    # 去掉空小节
    line.measures = [m for m in line.measures if m.symbols]
    if not line.measures:
        # 全是休止：至少给一小节 0
        line.measures.append(JMeasure(number=1, start=Fraction(0), duration=mlen, symbols=[
            JSymbol(kind="rest", start=Fraction(0), dur=mlen)]))
    for i, m in enumerate(line.measures):
        m.number = i + 1
    # 连音符分组：每小节内连续、同类型（同 N）的连音符号每 N 个分为一组
    # （标记上方连音弧线 + 数字 N，并把组内减时线连在一起）
    tg_id = 0
    for m in line.measures:
        syms = m.symbols
        k = 0
        while k < len(syms):
            if syms[k].tuplet and syms[k].kind in ("note", "rest", "blank"):
                n_tup = int(getattr(syms[k], "tuplet_num", 0) or 3)
                if n_tup < 2:
                    n_tup = 3
                j = k
                while (j < len(syms) and syms[j].tuplet and syms[j].kind in ("note", "rest", "blank")
                       and int(getattr(syms[j], "tuplet_num", 0) or 3) == n_tup):
                    j += 1
                run = syms[k:j]
                pos = 0
                while pos + n_tup <= len(run):
                    tg_id += 1
                    for s in run[pos:pos + n_tup]:
                        s.tuplet_group = tg_id
                        s.tuplet_num = n_tup
                    pos += n_tup
                k = j
            else:
                k += 1
    # 倚音：前倚音挂到其后第一个主音的左上（g < 主音）；后倚音挂到其前一主音的右上（g <= 前一主音）
    graces: list[tuple] = []
    for k, tr in enumerate(tracks):
        for n in tr.notes:
            if getattr(n, "grace", False):
                graces.append((n.start, n.pitch, bool(getattr(n, "grace_after", False)),
                               bool(getattr(n, "grace_long", False))))
    if graces:
        note_syms = sorted(
            [(m.start, sym.start, sym) for m in line.measures for sym in m.symbols if sym.kind == "note"],
            key=lambda x: x[1])
        if note_syms:
            for gs, gp, gafter, glong in sorted(graces, key=lambda x: (x[0], x[3], x[2], x[1])):
                target = None
                if gafter:
                    for ms, st, sym in note_syms:
                        if st <= gs:
                            target = sym
                        else:
                            break
                    if target is None:
                        target = note_syms[0][2]
                else:
                    for ms, st, sym in note_syms:
                        if st >= gs:
                            target = sym
                            break
                    if target is None:
                        target = note_syms[-1][2]
                tonic_g, flats_g = key_at(gs)
                acc, digit, octv = pitch_to_jianpu(gp, tonic_g, flats_g)
                target.graces.append(JPitch(acc, digit, octv, gp, after=gafter, long=glong))
            for m in line.measures:
                for sym in m.symbols:
                    if sym.graces:
                        sym.graces.sort(key=lambda p: (bool(getattr(p, "after", False)), p.midi))
    return line


def convert_notes_to_grace(track: Track, targets: list[Note]) -> int:
    """把选中的（过短）音符改为倚音：小音符挂到后面第一个主音左上方，原拍位并回前音 / 主音，保持小节总时值。"""
    target_ids = {id(n) for n in targets if not getattr(n, "grace", False) and n.dur > 0}
    if not target_ids:
        return 0
    cand = sorted([n for n in track.notes if id(n) in target_ids], key=lambda n: (n.start, n.pitch))
    if not cand:
        return 0
    # 时间上首尾相接的目标音归为一组，整组作为倚音挂到同一主音
    runs: list[list[Note]] = []
    for n in cand:
        if runs and n.start == runs[-1][-1].end:
            runs[-1].append(n)
        else:
            runs.append([n])
    converted = 0
    for run in runs:
        rs = run[0].start
        re_ = max(n.end for n in run)
        run_ids = {id(n) for n in run}
        others = [m for m in track.notes if id(m) not in run_ids and not getattr(m, "grace", False) and m.dur > 0]
        mains = [m for m in others if m.start >= re_]
        if not mains:
            mains = [m for m in others if m.start > rs]
        if not mains:
            continue  # 后面没有主音，无法作为倚音
        main_onset = min(m.start for m in mains)
        prevs = [m for m in others if m.end == rs]
        if prevs:
            for p in prevs:
                p.dur += (re_ - rs)          # 并回紧邻的前音
        elif main_onset == re_:
            for m in mains:
                if m.start == main_onset:
                    m.start = rs             # 并回紧随的主音（整体提前、时值加长，结束时刻不变）
                    m.dur += (re_ - rs)
        # 其他情况（周围有空隙 / 休止）：原拍位留空，自然并入休止
        final_onset = min(m.start for m in mains)
        for n in run:
            n.grace = True
            n.dur = Fraction(0)
            n.start = final_onset
        converted += len(run)
    track.notes.sort(key=lambda n: (n.start, n.pitch, 0 if getattr(n, "grace", False) else 1))
    return converted


def build_lines(score: Score, mode: str, pad_other: bool = False, blank_rests: bool = False) -> list[JLine]:
    """根据输出模式（'multi' 多轨 | 'single' 合并单轨）生成简谱行列表。
    pad_other：多轨分行时把所有音轨补到相同的总时长——某音轨不发音处按 blank_rests 显示为空白（True）或 0（False）。
    score.min_measures：新建空白简谱预置的空白小节数；音符不足时自动用休止符补足到该小节数。"""
    mm = max(0, int(getattr(score, "min_measures", 0) or 0))
    mlen = score.measure_len
    min_end = mlen * mm
    all_sel = [(i, t) for i, t in enumerate(score.tracks) if t.selected]
    sel = [(i, t) for i, t in all_sel if t.notes]
    if not sel:
        if mm <= 0 or not all_sel:
            return []
        sel = all_sel
    elif any(not t.notes for _, t in all_sel):
        # 有空白音轨混在多轨里（如右键插入的新音轨）时，也把它排成整小节休止的空白行
        sel = all_sel
    has_empty = any(not t.notes for _, t in sel)
    lines: list[JLine] = []
    if mode == "single":
        idxs = [i for i, _ in sel]
        name = "合并声部" if len(sel) > 1 else sel[0][1].name
        total_end = max([t.end for _, t in sel] + ([min_end] if mm > 0 else [Fraction(0)]))
        lines.append(build_line([t for _, t in sel], score, name, idxs,
                                extend_end=total_end if (mm > 0 or has_empty) else None))
    else:
        total_end = max([t.end for _, t in sel] + ([min_end] if mm > 0 else [Fraction(0)]))
        if mm <= 0 and has_empty:
            # 没有预置小节数但存在空白音轨：把总时长向上取整到整小节，让空轨显示完整休止小节
            if total_end > 0 and mlen > 0:
                total_end = ((total_end + mlen - 1) // mlen) * mlen
            elif mlen > 0:
                total_end = mlen
        for i, t in sel:
            others = [ot for j, ot in sel if j != i]
            need_min_pad = (mm > 0 or has_empty) and t.end < total_end
            pad_multi = pad_other and len(sel) > 1
            lines.append(build_line([t], score, t.name, [i],
                                    extend_end=(total_end if (pad_multi or need_min_pad or not t.notes or has_empty) else None),
                                    others=others if pad_multi else None,
                                    blank_rests=bool(blank_rests and pad_multi)))
    return lines