# -*- coding: utf-8 -*-
"""演奏时间线：反复/房子展开、速度变化、力度/渐强、重音/延长/换气、装饰音与歌词事件。

播放引擎与 MIDI 导出共用这一份“实际演奏计划”，保证：
- 反复记号（||: :|| / :||xN）与第一/第二房子（@1. / @2.）在播放和导出中真正生效；
- 小节内的速度变化（@♩=...）按小节改变演奏速度；
- 力度（@p...@fff）、渐强/渐弱（@cresc/@dim）、重音（>）、延长记号（*）、
  换气（!）与装饰音（颤音/波音/回音/滑音）真正影响音高/时值/力度；
- 每轨所有歌词通道都生成可导出的歌词事件。
"""
from __future__ import annotations

import bisect
import re
from fractions import Fraction

from .model import Note, Score, Track
from .theory import DEGREE_SEMITONE, tonic_base_midi

TPB = 480
DEFAULT_VEL = 80
DYN_LEVELS = {
    "ppp": 24, "pp": 36, "p": 48, "mp": 60, "mf": 80,
    "f": 100, "ff": 114, "fff": 126,
}
SPECIAL_DYN = {"sfz", "sf", "fp"}


def _as_int(value, default=0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _as_frac(value) -> Fraction:
    try:
        return Fraction(value)
    except Exception:
        return Fraction(0)


def measure_count(score: Score, tracks: list[Track] | None = None) -> int:
    """按所选音轨的总拍数计算小节数（至少 1）。"""
    mlen = score.measure_len
    if mlen <= 0:
        return 1
    if tracks is None:
        tracks = [t for t in score.tracks if t.selected and not t.muted and t.notes]
    end = max([Fraction(0)] + [t.end for t in tracks])
    if end <= 0:
        return 1
    n = int((end + mlen - Fraction(1, 1000000)) // mlen)
    if n * mlen < end:
        n += 1
    return max(1, n)


# --------------------------------------------------------------------------- 反复 / 房子展开
def _make_sections(score: Score, nm: int) -> list[dict]:
    rs = sorted({_as_int(x) for x in (getattr(score, "repeat_start", None) or set())})
    re_map: dict[int, int] = {}
    for k, v in (getattr(score, "repeat_end", None) or {}).items():
        m = _as_int(k)
        if 1 <= m <= nm:
            try:
                times = int(v)
            except Exception:
                times = 2
            re_map[m] = max(2, min(32, times))
    sections: list[dict] = []
    prev_end = 0
    for e in sorted(re_map):
        if e <= prev_end:
            continue
        cands = [s for s in rs if prev_end < s <= e]
        start = max(cands) if cands else prev_end + 1
        sections.append({"idx": len(sections), "start": start, "end": e,
                         "times": re_map[e], "post_end": e})
        prev_end = e
    return sections


def _volta_map(score: Score, nm: int) -> dict[int, int]:
    out: dict[int, int] = {}
    for k, v in (getattr(score, "voltas", None) or {}).items():
        m = _as_int(k)
        if not (1 <= m <= nm):
            continue
        mt = re.match(r"\s*(\d+)", str(v or ""))
        if mt:
            L = int(mt.group(1))
            if 1 <= L <= 16:
                out[m] = L
    return out


def unfold_measures(score: Score, nm: int | None = None,
                    tracks: list[Track] | None = None) -> list[int]:
    """把乐谱按反复记号和房子展开成实际演奏的小节号序列（1-based）。

    标准写法：`||: A | @1. B :|| @2. C |` → A B A C；
    `||: A :||x3` → A A A；
    `||: A :|| @1. B | @2. C |`（房子紧跟在 :|| 之后）→ A B A C；
    `||: A | @1. B | C :|| @2. D |`（第一房子只标在小节 B、C 为公共小节）→ A B C A C D。
    """
    if nm is None:
        nm = measure_count(score, tracks)
    nm = max(1, int(nm))
    volts = _volta_map(score, nm)
    sections = _make_sections(score, nm)
    if not sections:
        return list(range(1, nm + 1))

    # 把房子小节归到反复段：段内的属于重复体；紧接重复结束后的连续房子属于尾随房子
    sec_volts: dict[int, dict[int, int]] = {s["idx"]: {} for s in sections}
    for m, L in sorted(volts.items()):
        sec = None
        for s in sections:
            if s["start"] <= m <= s["end"]:
                sec = s
                break
        if sec is None:
            for s in sections:
                if m > s["end"] and all(k in volts for k in range(s["end"] + 1, m + 1)):
                    if not any(s2["start"] <= m for s2 in sections if s2 is not s):
                        sec = s
                        break
        if sec is not None:
            sec_volts[sec["idx"]][m] = L

    def _matches(label: int, p: int, max_label: int) -> bool:
        return label == p or (label == max_label and p > label)

    out: list[int] = []
    pos = 1
    for s in sections:
        if s["start"] > pos:
            out.extend(range(pos, s["start"]))
        vmap = sec_volts[s["idx"]]
        max_label = max(vmap.values()) if vmap else 1
        # 重复体内部的房子块
        core_blocks: list[tuple[int, int, int]] = []
        m = s["start"]
        while m <= s["end"]:
            if m in vmap:
                L = vmap[m]
                b = m
                while b + 1 <= s["end"] and vmap.get(b + 1) == L:
                    b += 1
                core_blocks.append((m, b, L))
                m = b + 1
            else:
                m += 1
        # 尾随房子块（紧接在 :|| 之后）
        post_blocks: list[tuple[int, int, int]] = []
        m = s["end"] + 1
        post_end = s["end"]
        while m <= nm and vmap.get(m) is not None:
            L = vmap[m]
            b = m
            while b + 1 <= nm and vmap.get(b + 1) == L:
                b += 1
            post_blocks.append((m, b, L))
            post_end = b
            m = b + 1
        loop_end = s["end"]
        if not core_blocks and post_blocks:
            # 兼容 `||: A :|| @1. B | @2. C |` 写法：房子紧跟在 :|| 之后、重复体内没有房子，
            # 此时把 :|| 后的连续房子并入重复体按遍次挑选（A B A C），避免第一房子被跳过。
            core_blocks = post_blocks
            loop_end = post_blocks[-1][1]
            post_blocks = []
        block_at = {a: (a, b, L) for a, b, L in core_blocks}
        for p in range(1, s["times"] + 1):
            m = s["start"]
            while m <= loop_end:
                blk = block_at.get(m)
                if blk is not None:
                    a, b, L = blk
                    if _matches(L, p, max_label):
                        out.extend(range(a, b + 1))
                    m = b + 1
                else:
                    out.append(m)
                    m += 1
            # 尾随房子（写在 :|| 之后）按当前遍次挑选：标准 2 遍时只在第 2 遍响，
            # :||x3 等多遍反复时第 2、3 房子会分别在第 2、3 遍响。
            if post_blocks:
                for a, b, L in post_blocks:
                    if _matches(L, p, max_label):
                        out.extend(range(a, b + 1))
        pos = max(post_end, loop_end) + 1
    if pos <= nm:
        out.extend(range(pos, nm + 1))
    return out or list(range(1, nm + 1))


# --------------------------------------------------------------------------- 表情与演奏法
def _merged_marks(score: Score, tr: Track, attr: str) -> dict[int, str]:
    out: dict[int, str] = {}
    if tr is score.tracks[0]:
        for k, v in (getattr(score, attr, None) or {}).items():
            try:
                out[int(k)] = str(v)
            except Exception:
                continue
    for k, v in (getattr(tr, attr, None) or {}).items():
        try:
            out[int(k)] = str(v)
        except Exception:
            continue
    return out


def _dynamic_curve(score: Score, tr: Track, nm: int) -> tuple[dict[int, int], dict[int, str], dict[int, str], dict[int, int]]:
    """返回 (每小节基础力度值, 每小节特殊力度记号, 每小节发夹线, 每小节发夹线目标值)。"""
    dyn = _merged_marks(score, tr, "dynamics")
    hair = _merged_marks(score, tr, "hairpins")
    base_level: dict[int, int] = {}
    special: dict[int, str] = {}
    cur = DEFAULT_VEL
    for m in range(1, nm + 1):
        v = (dyn.get(m) or "").lower()
        if v in SPECIAL_DYN:
            special[m] = v
            base_level[m] = cur
        elif v in DYN_LEVELS:
            cur = DYN_LEVELS[v]
            base_level[m] = cur
        else:
            base_level[m] = cur
    # 下一个普通力度记号，用作渐强/渐弱目标
    normal_ms = sorted(m for m in dyn if (dyn[m] or "").lower() in DYN_LEVELS)
    hair_val: dict[int, str] = {}
    hair_target: dict[int, int] = {}
    for m in range(1, nm + 1):
        hv = (hair.get(m) or "").lower()
        if hv not in ("cresc", "dim"):
            continue
        hair_val[m] = hv
        start = base_level[m]
        nxt = next((k for k in normal_ms if k > m), None)
        if hv == "cresc":
            target = DYN_LEVELS[dyn[nxt].lower()] if nxt is not None else min(126, start + 30)
            if target <= start:
                target = min(126, start + 30)
        else:
            target = DYN_LEVELS[dyn[nxt].lower()] if nxt is not None else max(24, start - 30)
            if target >= start:
                target = max(24, start - 30)
        hair_target[m] = target
    return base_level, special, hair_val, hair_target


def _scale_pcs(tonic: int) -> set[int]:
    t = tonic % 12
    return {(t + DEGREE_SEMITONE[d]) % 12 for d in range(1, 8)}


def _neighbor_pitch(pitch: int, tonic: int, direction: int) -> int:
    pcs = _scale_pcs(tonic)
    step = 1 if direction > 0 else -1
    for k in range(1, 5):
        cand = pitch + step * k
        if 0 <= cand <= 127 and (cand % 12) in pcs:
            return cand
    return max(0, min(127, pitch + step * 2))


def _ornament_units(n: Note, tonic: int) -> list[tuple[int, Fraction, Fraction, float]]:
    """把带装饰音的音符展成 [(pitch, frac_start, frac_dur, vel_scale), ...]。"""
    orn = set(getattr(n, "ornaments", None) or ())
    if not orn or n.dur <= 0:
        return [(int(n.pitch), Fraction(0), Fraction(1), 1.0)]
    p = int(n.pitch)
    up = _neighbor_pitch(p, tonic, +1)
    dn = _neighbor_pitch(p, tonic, -1)
    seq: list[int] = []
    if "trill_long" in orn or "trill" in orn:
        cycles = 6 if "trill_long" in orn else 3
        seq = []
        for i in range(cycles):
            seq.append(p)
            seq.append(up)
        seq.append(p)
    elif "turn_inv" in orn:
        seq = [dn, p, up, p]
    elif "turn" in orn:
        seq = [up, p, dn, p]
    elif "mordent_double" in orn:
        seq = [p, up, p, up, p]
    elif "mordent_lower" in orn:
        seq = [p, dn, p]
    elif "mordent" in orn:
        seq = [p, up, p]
    elif "slide_up" in orn:
        seq = [dn, p]
    elif "slide_down" in orn:
        seq = [up, p]
    if not seq:
        return [(p, Fraction(0), Fraction(1), 1.0)]
    n_u = len(seq)
    if n_u == 2 and ("slide_up" in orn or "slide_down" in orn):
        # 滑音：前音短促、后音落在主音上
        return [(seq[0], Fraction(0), Fraction(1, 4), 0.85),
                (seq[1], Fraction(1, 4), Fraction(3, 4), 1.0)]
    out = []
    for i, pitch in enumerate(seq):
        fs = Fraction(i, n_u)
        fd = Fraction(1, n_u)
        # 回音/波音的第一个主音略微强调，其余稍轻，听感更接近真实奏法
        vs = 1.0 if i == 0 or (i == n_u - 1) else 0.88
        out.append((pitch, fs, fd, vs))
    return out


class PerformancePlan:
    """一次实际演奏（含反复展开）的时间线，单位同时提供 MIDI tick 与秒。"""

    def __init__(self, score: Score, tracks: list[Track] | None = None):
        self.score = score
        if tracks is None:
            tracks = [t for t in score.tracks if t.selected and not t.muted and t.notes]
        self.tracks = [t for t in tracks if t.notes]
        self.mlen = score.measure_len if score.measure_len > 0 else Fraction(4, 4)
        self.total_source_beats = max([Fraction(0)] + [t.end for t in self.tracks])
        self.nm = measure_count(score, self.tracks) if self.tracks else 1
        self.measures: list[dict] = []
        self.tempo_marks: list[tuple[int, float]] = []
        self.key_marks: list[tuple[int, int, bool]] = []
        self.notes_by_track: dict[int, list[dict]] = {}
        self.lyrics_by_track: dict[int, list[tuple[int, str, int]]] = {}
        self.total_ticks = 0
        self.total_sec = 0.0
        self.initial_bpm = max(20.0, float(score.bpm or 96.0))
        if not self.tracks:
            return
        self._build()

    # ------------------------------------------------------------------ 构建
    def _tempo_for(self, mnum: int) -> float:
        tcs = []
        for tc in (getattr(self.score, "tempo_changes", None) or []):
            try:
                tcs.append((int(tc[0]), float(tc[1])))
            except Exception:
                continue
        best = self.initial_bpm
        for km, bpm in tcs:
            if km <= mnum and 20.0 <= bpm <= 320.0:
                best = bpm
        return max(20.0, float(best))

    def _key_for(self, mnum: int) -> tuple[int, bool]:
        best = (int(self.score.tonic) % 12, bool(self.score.use_flats))
        kcs = []
        for kc in (getattr(self.score, "key_changes", None) or []):
            try:
                kcs.append((int(kc[0]), int(kc[1]) % 12, bool(kc[2])))
            except Exception:
                continue
        for km, tonic, flats in sorted(kcs):
            if km <= mnum:
                best = (tonic, flats)
        return best

    def _collect_holds(self) -> dict[int, dict[Fraction, Fraction]]:
        """每小节内所有选中音轨的延长记号（*）：返回 {小节: {小节内拍偏移: 延长拍数}}。"""
        holds: dict[int, dict[Fraction, Fraction]] = {}
        for tr in self.tracks:
            for n in tr.notes:
                if getattr(n, "grace", False) or n.dur <= 0 or not getattr(n, "fermata", False):
                    continue
                src_m = int(n.start // self.mlen) + 1
                off = n.start - Fraction(src_m - 1) * self.mlen
                hold = max(Fraction(1, 2), min(Fraction(3, 2), n.dur * Fraction(1, 2)))
                d = holds.setdefault(src_m, {})
                if off not in d or hold > d[off]:
                    d[off] = hold
        return holds

    def _build(self):
        seq = unfold_measures(self.score, self.nm, self.tracks)
        holds_map = self._collect_holds()
        prev_bpm = None
        prev_key = (int(self.score.tonic) % 12, bool(self.score.use_flats))
        tick = 0
        t_sec = 0.0
        for occ, mnum in enumerate(seq):
            src_len = self.mlen
            if mnum == self.nm:
                rem = self.total_source_beats - Fraction(mnum - 1) * self.mlen
                if 0 < rem < self.mlen:
                    src_len = rem
            bpm = self._tempo_for(mnum)
            key = self._key_for(mnum)
            if prev_bpm is None or abs(bpm - prev_bpm) > 1e-9:
                self.tempo_marks.append((tick, bpm))
                prev_bpm = bpm
            if key != prev_key:
                self.key_marks.append((tick, key[0], key[1]))
                prev_key = key
            holds = sorted((holds_map.get(mnum) or {}).items())
            base_ticks = max(1, int(round(float(src_len) * TPB)))
            hold_ticks = []
            for ho, hb in holds:
                hold_ticks.append((ho, max(1, int(round(float(hb) * TPB))), int(round(float(hb) * TPB))))
            len_ticks = base_ticks + sum(h[1] for h in hold_ticks)
            spb = 60.0 / bpm
            pm = {
                "mnum": mnum, "occ": occ, "src_start": Fraction(mnum - 1) * self.mlen,
                "src_len": src_len, "bpm": bpm, "spb": spb,
                "perf_start_tick": tick, "base_ticks": base_ticks,
                "holds": [(h[0], h[1]) for h in hold_ticks],
                "len_ticks": len_ticks, "t0_sec": t_sec,
                "t1_sec": t_sec + len_ticks / TPB * spb,
            }
            self.measures.append(pm)
            tick += len_ticks
            t_sec = pm["t1_sec"]
        self.total_ticks = tick
        self.total_sec = t_sec
        if self.tempo_marks:
            self.initial_bpm = self.tempo_marks[0][1]
        self._build_notes_and_lyrics()

    def _map_offset_ticks(self, pm: dict, off: Fraction) -> int:
        base = int(round(float(off) * TPB))
        extra = 0
        for ho, hticks in pm["holds"]:
            if off > ho:
                extra += hticks
        return int(pm["perf_start_tick"]) + base + extra

    # ------------------------------------------------------------------ 时间换算
    def tick_to_sec(self, tick: float) -> float:
        if not self.measures:
            return 0.0
        starts = [m["perf_start_tick"] for m in self.measures]
        i = bisect.bisect_right(starts, tick) - 1
        if i < 0:
            i = 0
        pm = self.measures[i]
        return float(pm["t0_sec"]) + max(0.0, float(tick) - float(pm["perf_start_tick"])) / TPB * float(pm["spb"])

    def beat_at_time(self, sec: float) -> float:
        """演奏秒数 → 当前所在源乐谱拍位（用于播放光标/滚动，反复时自动跳回）。"""
        if not self.measures:
            return 0.0
        sec = max(0.0, float(sec))
        pm = self.measures[-1]
        for cand in self.measures:
            if sec < float(cand["t1_sec"]) - 1e-9:
                pm = cand
                break
        elapsed_beats = max(0.0, (sec - float(pm["t0_sec"])) / float(pm["spb"]))
        # 反演小节内延长记号：落在延长段时停在延长音起点
        extra = 0.0
        for ho, hticks in pm["holds"]:
            h_beats = hticks / TPB
            h_off = float(ho)
            start_perf = h_off + extra
            if elapsed_beats < start_perf - 1e-9:
                break
            if elapsed_beats <= start_perf + h_beats:
                return float(pm["src_start"]) + h_off
            extra += h_beats
        off = max(0.0, min(float(pm["src_len"]), elapsed_beats - extra))
        return float(pm["src_start"]) + off

    def first_time_for_beat(self, beat: float) -> float:
        """源拍位 → 演奏时间（秒）：取该小节第一次出现的时刻。"""
        if not self.measures:
            return 0.0
        b = max(0.0, float(beat))
        mnum = int(b // float(self.mlen)) + 1
        off = Fraction(b - float(mnum - 1) * float(self.mlen)).limit_denominator(960)
        for pm in self.measures:
            if int(pm["mnum"]) == mnum:
                return self.tick_to_sec(self._map_offset_ticks(pm, off))
        return min(self.total_sec, b * 60.0 / self.initial_bpm)

    def note_tick_range(self, n: Note, pm: dict) -> tuple[int, int] | None:
        """把一个源音符映射到某个演奏小节里（不处理装饰音）。"""
        if getattr(n, "grace", False):
            return None
        off = n.start - pm["src_start"]
        dur = n.dur
        if dur <= 0 and not getattr(n, "grace", False):
            return None
        if getattr(n, "breath", False) and dur > 0:
            trim = min(dur * Fraction(1, 2), Fraction(1, 10))
            dur = max(Fraction(1, 24), dur - trim)
        st = self._map_offset_ticks(pm, off)
        en = self._map_offset_ticks(pm, off + dur)
        if en <= st:
            en = st + 1
        return st, en

    # ------------------------------------------------------------------ 生成演奏音符与歌词
    def _velocity_fn(self, tr: Track):
        base_level, special, hair_val, hair_target = _dynamic_curve(self.score, tr, self.nm)
        # 只有乐谱里真的写了力度/渐强渐弱记号时才重算力度；否则保留音符自身力度
        dyn_marks = _merged_marks(self.score, tr, "dynamics")
        hair_marks = _merged_marks(self.score, tr, "hairpins")
        has_marks = bool(dyn_marks) or bool(hair_marks)
        first_onsets: dict[int, list[Fraction]] = {}
        for n in tr.notes:
            if getattr(n, "grace", False) or n.dur <= 0:
                continue
            mnum = int(n.start // self.mlen) + 1
            first_onsets.setdefault(mnum, []).append(n.start)

        def velocity(n: Note) -> int:
            if not has_marks:
                v = float(n.velocity or DEFAULT_VEL)
            else:
                mnum = max(1, min(self.nm, int(n.start // self.mlen) + 1))
                lv = float(base_level.get(mnum, DEFAULT_VEL))
                sp = special.get(mnum)
                local_start = n.start - Fraction(mnum - 1) * self.mlen
                if sp in ("sfz", "sf"):
                    first = min(first_onsets.get(mnum) or [n.start])
                    v = float(max(lv, 116)) if n.start == first else lv
                elif sp == "fp":
                    first = min(first_onsets.get(mnum) or [n.start])
                    v = 112.0 if n.start == first else min(lv, 52.0)
                else:
                    v = lv
                    hv = hair_val.get(mnum)
                    if hv:
                        tgt = float(hair_target.get(mnum, lv))
                        p = max(0.0, min(1.0, float(local_start / self.mlen)))
                        v = lv + (tgt - lv) * p
            if getattr(n, "accent", False):
                v += 18.0
            return max(1, min(127, int(round(v))))
        return velocity

    def _build_notes_and_lyrics(self):
        occurrences: dict[int, list[dict]] = {}
        for pm in self.measures:
            occurrences.setdefault(int(pm["mnum"]), []).append(pm)
        for tr_min in range(len(self.tracks)):
            tr = self.tracks[tr_min]
            # 使用乐谱中的实际音轨号作为键，方便播放引擎 / MIDI 导出按轨查表
            ti = next((k for k, t in enumerate(self.score.tracks) if t is tr), tr_min)
            vel_fn = self._velocity_fn(tr)
            out_notes: list[dict] = []
            out_lyr: list[tuple[int, str, int]] = []
            verse_count = tr.lyric_verse_count() if hasattr(tr, "lyric_verse_count") else 1
            for n in tr.notes:
                src_m = int(n.start // self.mlen) + 1
                pms = occurrences.get(src_m, [])
                if not pms:
                    continue
                if getattr(n, "grace", False):
                    # 倚音：紧贴主音前极短发声（与旧版行为一致）
                    g_ticks = max(12, TPB // 32)
                    base_v = int(vel_fn(n))
                    for pm in pms:
                        main_tick = self._map_offset_ticks(pm, n.start - pm["src_start"])
                        st = max(0, main_tick - g_ticks)
                        en = max(st + 1, main_tick)
                        out_notes.append({"track": ti, "pitch": int(n.pitch), "start": st, "end": en,
                                          "vel": max(1, min(127, int(base_v * 0.9)))})
                    continue
                base_v = int(vel_fn(n))
                for pm in pms:
                    if n.dur <= 0:
                        continue
                    if getattr(n, "breath", False):
                        trim = min(n.dur * Fraction(1, 2), Fraction(1, 10))
                        dur_use = max(Fraction(1, 24), n.dur - trim)
                    else:
                        dur_use = n.dur
                    units = _ornament_units(n, int(self.score.tonic))
                    off0 = n.start - pm["src_start"]
                    for pitch, fs, fd, vscale in units:
                        u_st_off = off0 + fs * dur_use
                        u_en_off = off0 + (fs + fd) * dur_use
                        st = self._map_offset_ticks(pm, u_st_off)
                        en = self._map_offset_ticks(pm, u_en_off)
                        if en <= st:
                            en = st + 1
                        out_notes.append({"track": ti, "pitch": int(pitch), "start": st, "end": en,
                                          "vel": max(1, min(127, int(round(base_v * vscale))))})
            # 歌词事件：每个小节每次出现时，按起音拍列出每一段通道的歌词
            if verse_count > 0:
                seen: set[tuple[int, int]] = set()
                groups: dict[Fraction, Note] = {}
                for n in tr.notes:
                    if getattr(n, "grace", False) or n.dur <= 0:
                        continue
                    groups.setdefault(n.start, n)
                for n_start in sorted(groups):
                    src_m = int(n_start // self.mlen) + 1
                    off = n_start - Fraction(src_m - 1) * self.mlen
                    nt = groups[n_start]
                    for v in range(verse_count):
                        word = nt.lyric_for_verse(v).strip()
                        if not word:
                            continue
                        for pm in occurrences.get(src_m, []):
                            tick = self._map_offset_ticks(pm, off)
                            key = (tick, v)
                            if key in seen:
                                continue
                            seen.add(key)
                            out_lyr.append((tick, word, v))
            out_notes.sort(key=lambda d: (d["start"], d["end"], d["pitch"]))
            out_lyr.sort(key=lambda t: (t[0], t[2]))
            self.notes_by_track[ti] = out_notes
            self.lyrics_by_track[ti] = out_lyr


def build_performance(score: Score, tracks: list[Track] | None = None) -> PerformancePlan:
    return PerformancePlan(score, tracks)