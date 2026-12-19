# -*- coding: utf-8 -*-
"""节奏模糊处理：对 MIDI / 不规范输入自动对齐与小节时值近似矫正。

思路：
  1. 起音吸附到量化网格（轻度=1/32 拍、标准=1/16 拍、强力=1/8 拍；若乐曲中本来就有更细的
     短音符，会自动改用更细的网格，避免破坏密集节奏；三连音等特殊律动会被保护、不参与吸附）。
  2. 时值吸附到常用音符时值（含附点），小到 1/32 的音符也会保留。
  3. 小节对齐：消除小于阈值（轻/标准/强力 = 1/8、1/4、1/2 拍）的细碎空拍与重叠：
        · 音符之间不小心多出的微小休止 → 延长前一个音吃掉空隙；
        · 音符之间多弹/多写的重叠 → 修剪到下一个音的起始；
        · 小节线前音符差一点点没到/超了一点点 → 补齐到小节线或修剪到小节线；
        · 小节开头漏掉一点点 → 把该音向前延展到小节线。
  强度可选，函数是幂等的（重复应用结果不变）。
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
from math import floor

from .model import Note, Score

FUZZY_CHOICES = [
    ("off", "关闭"),
    ("light", "轻度（≤ 三十二分音符 / 1/8 拍）"),
    ("normal", "标准（≤ 十六分音符 / 1/4 拍）"),
    ("strong", "强力（≤ 八分音符 / 1/2 拍）"),
]
FUZZY_DEFAULT = "normal"
FUZZY_KEYS = [k for k, _ in FUZZY_CHOICES]

# 强度 -> (起音量化网格, 可吸收的细碎空拍/误差上限)（单位：四分音符拍）
_PARAMS = {
    "light": (Fraction(1, 8), Fraction(1, 8)),
    "normal": (Fraction(1, 4), Fraction(1, 4)),
    "strong": (Fraction(1, 2), Fraction(1, 2)),
}

# 常用音符时值（拍）：全音符 4、附点二分 3、二分 2、附点四分 1.5、四分 1、附点八分 0.75、
# 八分 0.5、附点十六分 0.375、十六分 0.25、附点三十二分 0.1875、三十二分 0.125、六十四分 0.0625……
_CANON = sorted({
    Fraction(1, 16), Fraction(1, 8), Fraction(3, 16), Fraction(1, 4), Fraction(3, 8),
    Fraction(1, 2), Fraction(3, 4), Fraction(1), Fraction(3, 2), Fraction(2), Fraction(3),
    Fraction(4), Fraction(6), Fraction(8),
})


def _snap_grid(x: Fraction, grid: Fraction) -> Fraction:
    if x <= 0:
        return Fraction(0)
    k = floor(float(x) / float(grid) + 0.5)
    return Fraction(k) * grid


def _snap_dur(dur: Fraction, grid: Fraction) -> Fraction:
    if dur <= 0:
        return dur
    best = None
    best_d = None
    for c in _CANON:
        d = abs(c - dur)
        if best_d is None or d < best_d:
            best, best_d = c, d
    tol = min(grid * Fraction(1, 2), Fraction(1, 8))
    if best is not None and dur >= Fraction(1, 16) and best_d <= tol + Fraction(1, 1024):
        return best
    if dur < Fraction(1, 16):
        return max(dur, Fraction(1, 64))
    return dur


def _is_triplet(x: Fraction) -> bool:
    """是否落在三连音网格上：分数最简分母含因子 3（1/3、2/3、1/6、1/12 等）。"""
    try:
        f = Fraction(x).limit_denominator(100000)
    except Exception:
        return False
    if f <= 0:
        return False
    return f.denominator % 3 == 0


def _groups(recs: list[dict]) -> list[tuple[Fraction, list[dict]]]:
    d: dict[Fraction, list[dict]] = {}
    for r in recs:
        d.setdefault(r["start"], []).append(r)
    return sorted(d.items(), key=lambda kv: kv[0])


def _g_end(g: list[dict]) -> Fraction:
    return max(r["start"] + r["dur"] for r in g)


def _absorb_gaps(recs: list[dict], absorb: Fraction) -> list[dict]:
    """消除音符之间 <= absorb 的细碎空隙（延长前音）与重叠（修剪前音）。"""
    for _ in range(4):
        gs = _groups(recs)
        touched = False
        for i in range(len(gs) - 1):
            s1, g1 = gs[i]
            s2, g2 = gs[i + 1]
            if any(r["fixed"] for r in g1) or any(r["fixed"] for r in g2):
                continue
            end1 = _g_end(g1)
            gap = s2 - end1
            if Fraction(0) < gap <= absorb:
                for r in g1:
                    if r["start"] + r["dur"] == end1:
                        r["dur"] += gap
                touched = True
            elif Fraction(0) < -gap <= absorb:
                for r in g1:
                    if r["start"] + r["dur"] > s2:
                        nd = s2 - r["start"]
                        r["dur"] = nd if nd > 0 else Fraction(0)
                touched = True
        recs = [r for r in recs if r["dur"] > 0]
        if not touched:
            break
    return recs


def _fix_barlines(recs: list[dict], mlen: Fraction, absorb: Fraction) -> list[dict]:
    if not recs:
        return recs
    max_end = max(r["start"] + r["dur"] for r in recs)
    nm = int(float(max_end / mlen)) + 1
    for k in range(1, nm + 1):
        b = mlen * k
        gs = _groups(recs)
        if not gs:
            break
        crossing = [(s, g) for s, g in gs if s < b < _g_end(g)]
        if crossing:
            _s, g = crossing[-1]
            end_g = _g_end(g)
            over = end_g - b
            if Fraction(0) < over <= absorb and not any(r["fixed"] for r in g):
                for r in g:
                    if r["start"] + r["dur"] > b:
                        nd = b - r["start"]
                        r["dur"] = nd if nd > 0 else Fraction(0)
                recs = [r for r in recs if r["dur"] > 0]
        else:
            # 小节线前差一点点没到：补齐到小节线（只处理紧邻小节线的最后一个音）
            prev = None
            for s, g in gs:
                if s < b:
                    prev = (s, g)
            if prev is not None:
                end_prev = _g_end(prev[1])
                if (Fraction(0) < b - end_prev <= absorb
                        and not any(r["fixed"] for r in prev[1])):
                    for r in prev[1]:
                        if r["start"] + r["dur"] == end_prev:
                            r["dur"] += b - end_prev
    return recs


def _fix_leading(recs: list[dict], mlen: Fraction, absorb: Fraction) -> list[dict]:
    """小节开头多出 <= absorb 的小空隙：把该音起始向前延展到小节线。"""
    if not recs:
        return recs
    max_end = max(r["start"] + r["dur"] for r in recs)
    nm = int(float(max_end / mlen)) + 1
    for k in range(0, nm + 1):
        b = mlen * k
        gs = _groups(recs)
        if not gs:
            break
        covering = any(s < b < _g_end(g) for s, g in gs)
        if covering:
            continue
        nxt = None
        for s, g in gs:
            if s >= b:
                nxt = (s, g)
                break
        if nxt is None:
            continue
        s, g = nxt
        gap = s - b
        if not (Fraction(0) < gap <= absorb):
            continue
        if any(r["fixed"] for r in g):
            continue
        # 若前一个事件距离更近，直接把前一个事件延伸到 s 会吃掉整段空隙
        prev = None
        for ps, pg in gs:
            if ps < b:
                prev = (ps, pg)
        if prev is not None:
            pe = _g_end(prev[1])
            if pe <= b:
                # 前一个事件末尾到 s 的总空隙 <= absorb 则直接延长前音
                if 0 < s - pe <= absorb and not any(r["fixed"] for r in prev[1]):
                    for r in prev[1]:
                        if r["start"] + r["dur"] == pe:
                            r["dur"] += s - pe
                    continue
        # 否则把当前音起步向前延展到小节线（保持结束时刻不变）
        for r in g:
            r["start"] = b
            r["dur"] += gap
    return recs


def _merge_dups(recs: list[dict]) -> list[dict]:
    out: dict[tuple, dict] = {}
    for r in recs:
        key = (r["start"], r["pitch"])
        cur = out.get(key)
        if cur is None:
            out[key] = r
        else:
            if r["dur"] > cur["dur"]:
                cur["dur"] = r["dur"]
                cur["vel"] = r["vel"]
    return list(out.values())


def fuzzy_correct(score: Score, strength: str = FUZZY_DEFAULT) -> int:
    """对乐谱做节奏模糊矫正。strength: off | light | normal | strong。返回修正的音符数（近似）。"""
    strength = str(strength or "off")
    if strength not in _PARAMS:
        return 0
    grid_nom, absorb = _PARAMS[strength]
    mlen = score.measure_len
    total_changes = 0
    for tr in score.tracks:
        if not tr.notes:
            continue
        graces = [n for n in tr.notes if getattr(n, "grace", False)]
        orig = Counter((n.start, n.dur, n.pitch) for n in tr.notes if n.dur > 0 and not getattr(n, "grace", False))
        durs = [n.dur for n in tr.notes if n.dur > 0 and not getattr(n, "grace", False)]
        grid = grid_nom
        # 乐曲里本来就有更细的短音符时，用更细的网格，避免把 32 分/16 分音符吸附坏
        while grid > Fraction(1, 16) and any(d < grid * Fraction(3, 4) for d in durs):
            grid /= 2
        recs: list[dict] = []
        for n in tr.notes:
            if n.dur <= 0:
                continue
            st, du = Fraction(n.start), Fraction(n.dur)
            fixed = _is_triplet(st) or _is_triplet(du)
            if not fixed:
                st = _snap_grid(st, grid)
                du = _snap_dur(du, grid)
            recs.append({"pitch": int(n.pitch), "start": st, "dur": max(du, Fraction(1, 64)),
                         "vel": int(n.velocity or 80), "fixed": fixed})
        recs = _merge_dups(recs)
        for _ in range(2):
            recs = _absorb_gaps(recs, absorb)
            recs = _fix_barlines(recs, mlen, absorb)
            recs = _fix_leading(recs, mlen, absorb)
        recs = [r for r in recs if r["dur"] > 0 and r["start"] >= 0]
        recs.sort(key=lambda r: (r["start"], r["pitch"]))
        new_notes = [Note(r["pitch"], r["start"], r["dur"], r["vel"]) for r in recs]
        new_sig = Counter((n.start, n.dur, n.pitch) for n in new_notes)
        orig_main = [n for n in tr.notes if n.dur > 0 and not getattr(n, "grace", False)]
        total_changes += sum((orig - new_sig).values()) + sum((new_sig - orig).values())
        # 若节奏结构完全没变（干净乐谱的常见情形），保留原始音符对象：
        # 避免丢歌词、多段歌词、重音/延长/呼吸等附加记号，也避免无意义的整轨重建。
        if new_sig == orig and len(new_notes) == len(orig_main):
            new_notes = orig_main
        else:
            # 节奏有改动时，把原音符上的歌词与记号迁移到最接近的新音符上
            unused = list(orig_main)
            for nn in new_notes:
                best = None
                best_cost = None
                for o in unused:
                    if o.pitch != nn.pitch:
                        continue
                    cost = abs(float(o.start - nn.start)) + abs(float(o.dur - nn.dur)) * 0.25
                    if best_cost is None or cost < best_cost:
                        best, best_cost = o, cost
                if best is not None:
                    nn.lyric = best.lyric
                    nn.verse_lyrics = list(best.verse_lyrics)
                    nn.accent = best.accent
                    nn.fermata = best.fermata
                    nn.breath = best.breath
                    unused.remove(best)
        # 保留倚音（小音符不参与节奏矫正）；并把倚音起点重新对齐到其后主音
        if graces:
            main_starts = sorted(n.start for n in new_notes)
            for g in graces:
                if main_starts:
                    g.start = min(main_starts, key=lambda s: abs(float(s - g.start)))
            tr.notes = sorted(graces + new_notes, key=lambda n: (n.start, 0 if n.grace else 1, n.pitch))
        else:
            tr.notes = new_notes
    return total_changes