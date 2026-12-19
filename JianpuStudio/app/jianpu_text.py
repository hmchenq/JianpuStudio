# -*- coding: utf-8 -*-
"""简谱文本 DSL 的解析与生成。

格式说明：
    头部（可省略，放在最前）：
        标题: 小星星
        作者: 佚名
        调号: 1=C
        拍号: 4/4
        速度: 100
    正文（小节线用 | 分隔；多声部用 [音轨] 名称 分行）：
        1 1 5 5 | 6 6 5 - | 4 4 3 3 | 2 2 1 - |
    记号：
        音高       1-7，0 为休止；#1 / b7 为升降音
        八度       ' 高八度（可叠加）， , 低八度（可叠加），紧跟数字，如 1' 5,,
        时值       默认四分音符；_ 多一条减时线（_ 八分、__ 十六分、___ 三十二分）
        附点       . 紧跟数字（或减时线）之后
        延长       - 单独成记号或紧跟数字，每个加一拍
        连音线     ~ 写在音符末尾，表示与下一个同音相连（自动拆分的长音会用到）
        和弦       [1 3 5] 或 [1 3 5]_，方括号内为同时发声的各音
        倚音       ^5 / ^[1 3] 写在主音前面，渲染为小音符（不占独立拍位），如 ^5 3
        三连音     (5_ 6_ 7_) 括号内恰好 3 个音符/休止符，按三连音演奏（3 个占通常 2 个的时值），
                   如 (5_ 6_ 7_) 为三个八分三连音共 1 拍，(1 2 3) 为三个四分三连音共 2 拍
"""
from __future__ import annotations

import re
from fractions import Fraction

from .jianpu_line import build_line, build_lines, tuplet_ratio_for_count
from .model import Note, Score, Track
from .theory import KEY_CHOICES, jianpu_to_pitch, parse_key

DASH_TOKENS = {"-", "—", "–", "－", "−", "一"}
_HEADER_KEYS = {
    "标题": "title", "曲名": "title", "title": "title", "name": "title",
    "作者": "author", "author": "author", "作曲": "author", "作词": "author",
    "编曲": "author", "演唱": "author", "artist": "author",
    "调号": "key", "调": "key", "key": "key",
    "拍号": "time", "time": "time", "timesignature": "time",
    "速度": "bpm", "bpm": "bpm", "tempo": "bpm",
    "副标题": "subtitle", "subtitle": "subtitle",
}


class JianpuParseError(ValueError):
    def __init__(self, message: str, line: int = 0):
        self.line = line
        super().__init__(f"第 {line} 行：{message}" if line else message)


def _normalize(s: str) -> str:
    return (s.replace("：", ":").replace("｜", "|").replace("，", ",").replace("’", "'")
            .replace("‘", "'").replace("＇", "'").replace("＃", "#").replace("＿", "_")
            .replace("～", "~").replace("＝", "=").replace("　", " ").replace("\t", " ")
            .replace("＾", "^").replace("（", "(").replace("）", ")"))


def _parse_token(tok: str, lineno: int):
    """-> (is_rest, [(acc, digit, octave)], dur: Fraction, tie_out, is_grace, accent, fermata, breath)"""
    orig = tok
    is_grace = False
    if tok.startswith("^"):
        is_grace = True
        tok = tok[1:]
    if tok.startswith("["):
        end = tok.find("]")
        if end < 0:
            raise JianpuParseError(f"和弦记号 “{orig}” 缺少右括号 ]", lineno)
        inner, marks = tok[1:end], tok[end + 1:]
        specs = [x for x in re.split(r"[\s,]+", inner.strip()) if x]
        if not specs:
            raise JianpuParseError("空的和弦记号 []", lineno)
    else:
        m = re.match(r"^([#b]?)([0-7])([',]*)(.*)$", tok)
        if not m:
            raise JianpuParseError(f"无法识别的记号 “{orig}”", lineno)
        specs, marks = [m.group(1) + m.group(2) + m.group(3)], m.group(4)

    pitches: list[tuple[str, int, int]] = []
    is_rest = False
    for sp in specs:
        m = re.match(r"^([#b]?)([0-7])([',]*)$", sp)
        if not m:
            raise JianpuParseError(f"无法识别的音高 “{sp}”", lineno)
        digit = int(m.group(2))
        if digit == 0:
            is_rest = True
            continue
        marks_oct = m.group(3)
        pitches.append((m.group(1), digit, marks_oct.count("'") - marks_oct.count(",")))

    aug_dot = False
    underlines = 0
    tie_out = False
    extra = 0
    accent = False
    fermata = False
    breath = False
    for ch in marks:
        if ch == ".":
            aug_dot = True
        elif ch == "_":
            underlines += 1
        elif ch == "~":
            tie_out = True
        elif ch == ">":
            accent = True
        elif ch == "*":
            fermata = True
        elif ch == "!":
            breath = True
        elif ch in "-—–－−":
            extra += 1
        else:
            raise JianpuParseError(f"音符 “{orig}” 后面有无法识别的符号 “{ch}”", lineno)

    base = {0: Fraction(1), 1: Fraction(1, 2), 2: Fraction(1, 4), 3: Fraction(1, 8),
            4: Fraction(1, 16), 5: Fraction(1, 32)}[min(underlines, 5)]
    dur = base * (Fraction(3, 2) if aug_dot else Fraction(1)) + extra
    return is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath


def _tokenize_line(s: str) -> list[str]:
    """按空白切分，但方括号内的和弦 [1 3 5] 作为一个记号；小节线 | / 反复记号 ||: :|| / @记号 单独成词。"""
    tokens: list[str] = []
    buf = ""
    depth = 0
    i = 0
    n = len(s)
    def flush():
        nonlocal buf
        if buf:
            tokens.append(buf)
            buf = ""
    while i < n:
        ch = s[i]
        if depth == 0:
            if s.startswith("||:", i):
                flush(); tokens.append("||:"); i += 3; continue
            if s.startswith(":||", i):
                flush(); j = i + 3
                # 可选次数 :||x2 / :||×2
                m = re.match(r"[xX×]\s*(\d+)", s[j:])
                if m:
                    tokens.append(":||x" + m.group(1)); i = j + m.end(); continue
                tokens.append(":||"); i = j; continue
            if ch == "@":
                flush(); j = i + 1
                # @标记 一直读到空白为止（允许内部括号，如 @转1=G(前7=后2)）
                while j < n and not s[j].isspace():
                    j += 1
                tokens.append(s[i:j]); i = j; continue
        if ch == "[":
            depth += 1
            buf += ch
        elif ch == "]":
            depth = max(0, depth - 1)
            buf += ch
        elif ch in "|()" and depth == 0:
            flush(); tokens.append(ch)
        elif ch.isspace() and depth == 0:
            flush()
        else:
            buf += ch
        i += 1
    flush()
    return tokens


def _parse_section(score: Score, lines: list[tuple[int, str]]) -> list[Note]:
    notes: list[Note] = []
    pos = Fraction(0)
    bar_start = Fraction(0)
    mlen = score.measure_len
    last_notes: list[Note] | None = None
    has_last = False
    tie_pending: dict[int, Note] = {}
    cur_tonic = score.tonic
    cur_flats = bool(score.use_flats)

    def _mnum_now() -> int:
        try:
            return int(bar_start // mlen) + 1
        except Exception:
            return 1

    def _sync_key_for_measure(mnum: int):
        nonlocal cur_tonic, cur_flats
        if not score.key_changes:
            return
        best = None
        for kc in score.key_changes:
            try:
                km = int(kc[0])
            except Exception:
                continue
            if km <= mnum and (best is None or km >= int(best[0])):
                best = kc
        if best is not None:
            cur_tonic, cur_flats = int(best[1]), bool(best[2])

    def emit_event(pitches, dur, tie_out, is_rest, tok: str, lineno: int,
                   accent: bool = False, fermata: bool = False, breath: bool = False):
        """把单个音符/休止事件写入 notes 并推进拍位（dur 为实际时值）。"""
        nonlocal pos, last_notes, has_last, tie_pending
        if is_rest:
            pos += dur
            last_notes, has_last = None, True
            tie_pending = {}
            return
        created: list[Note] = []
        for acc, digit, octv in pitches:
            pitch = jianpu_to_pitch(acc, digit, octv, cur_tonic)
            if pitch < 0 or pitch > 127:
                raise JianpuParseError(f"音高超出 MIDI 范围（{tok}）", lineno)
            prev = tie_pending.pop(pitch, None)
            if prev is not None:
                # 与上一个带 ~ 的同音相连：合并为一个长音
                prev.dur += dur
                if accent:
                    prev.accent = True
                if fermata:
                    prev.fermata = True
                if breath:
                    prev.breath = True
                created.append(prev)
            else:
                n = Note(pitch=pitch, start=pos, dur=dur, accent=accent, fermata=fermata, breath=breath)
                notes.append(n)
                created.append(n)
        pos += dur
        tie_pending = {n.pitch: n for n in created} if tie_out else {}
        last_notes, has_last = created, True

    tokline = []
    for lineno, raw in lines:
        for tok in _tokenize_line(_normalize(raw)):
            tokline.append((lineno, tok))
    i = 0
    while i < len(tokline):
        lineno, tok = tokline[i]
        if tok == "||:":
            mnum = _mnum_now()
            if pos > bar_start:
                # 反复记号出现在小节内容之后：先按普通小节线推进
                grid_end = bar_start + mlen
                if pos < grid_end:
                    pos = grid_end
                    tie_pending = {}
                    last_notes = None
                    has_last = True
                bar_start += mlen
                mnum = _mnum_now()
            score.repeat_start.add(int(mnum))
            _sync_key_for_measure(int(mnum))
            i += 1
            continue
        if tok == ":||" or tok.startswith(":||x"):
            mnum = _mnum_now()
            times = 2
            if tok.startswith(":||x"):
                try:
                    times = max(2, int(tok[4:]))
                except Exception:
                    times = 2
            score.repeat_end[int(mnum)] = times
            if pos > bar_start:
                grid_end = bar_start + mlen
                if pos < grid_end:
                    pos = grid_end
                    tie_pending = {}
                    last_notes = None
                    has_last = True
                bar_start += mlen
                _sync_key_for_measure(_mnum_now())
            i += 1
            continue
        if tok.startswith("@"):
            mark = tok[1:].strip()
            mnum = _mnum_now()
            low = mark.lower()
            if re.match(r"^[12]\.?$", mark):
                score.voltas[int(mnum)] = mark.rstrip(".") + "."
            elif low in ("ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sfz", "sf", "fp"):
                score.dynamics[int(mnum)] = low
            elif low in ("cresc", "渐强", "<"):
                score.hairpins[int(mnum)] = "cresc"
            elif low in ("dim", "渐弱", "decresc", ">"):
                score.hairpins[int(mnum)] = "dim"
            elif re.match(r"^转\s*1\s*=", mark):
                mk = re.search(r"转\s*1\s*=\s*([#b]?[A-Ga-g][#b]?)", mark)
                if mk:
                    parsed = parse_key("1=" + mk.group(1))
                    if parsed:
                        cur_tonic, cur_flats = parsed
                        score.key_changes = [kc for kc in score.key_changes if int(kc[0]) != int(mnum)]
                        score.key_changes.append((int(mnum), int(parsed[0]), bool(parsed[1]), mark))
                        score.key_changes.sort(key=lambda kc: int(kc[0]))
            elif ("速度" in mark) or ("♩" in mark) or ("bpm" in low) or re.match(r"^=\s*\d", mark):
                bm = re.search(r"\d+(?:\.\d+)?", mark)
                if bm:
                    bpm = float(bm.group(0))
                    if 20 <= bpm <= 320:
                        score.tempo_changes = [tc for tc in score.tempo_changes if int(tc[0]) != int(mnum)]
                        score.tempo_changes.append((int(mnum), bpm))
                        score.tempo_changes.sort(key=lambda tc: int(tc[0]))
            i += 1
            continue
        if tok == "|":
            # 小节线：小节时值不足时在末尾补休止（0）到完整小节，使后续各小节继续对齐拍号网格；
            # 时值超出时保持原样（由排版按绝对拍位自然拆小节并以连音线相接）。
            if pos > bar_start:
                grid_end = bar_start + mlen
                if pos < grid_end:
                    pos = grid_end
                    tie_pending = {}
                    last_notes = None
                    has_last = True
                bar_start += mlen
                _sync_key_for_measure(_mnum_now())
            i += 1
            continue
        if tok in DASH_TOKENS:
            if not has_last:
                raise JianpuParseError("延长线 “-” 前面没有音符", lineno)
            pos += 1
            if last_notes:
                for n in last_notes:
                    n.dur += 1
            i += 1
            continue
        if tok == "(":
            # 连音组：( a b c d e ) — 括号内音符/休止符数量 N 即连音数（3=三连音、5=五连音、7=七连音…），
            # N 个音符合占 M 个同类音符时值（M 为小于 N 的最大 2 的幂），每个实际时值 = 记谱时值 × M/N
            j = i + 1
            inner: list[tuple[int, str]] = []
            while j < len(tokline) and tokline[j][1] != ")":
                if tokline[j][1] == "(":
                    raise JianpuParseError("连音括号不能嵌套", lineno)
                inner.append(tokline[j])
                j += 1
            if j >= len(tokline):
                raise JianpuParseError("连音 “(” 缺少右括号 )", lineno)
            n_tup = len(inner)
            try:
                _n, _m = tuplet_ratio_for_count(n_tup)
            except ValueError:
                raise JianpuParseError(
                    f"连音括号内的音符/休止符数量必须大于 1 且不是 2 的幂（当前 {n_tup} 个；三连音写 3 个、五连音写 5 个、七连音写 7 个）",
                    lineno)
            factor = Fraction(_m, _n)
            for ln2, t2 in inner:
                if t2 in DASH_TOKENS or t2 in ("|", ")"):
                    raise JianpuParseError(f"连音括号内不能出现 “{t2}”", ln2)
                is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath = _parse_token(t2, ln2)
                if is_grace:
                    raise JianpuParseError("连音括号内不支持倚音记号", ln2)
                emit_event(pitches, dur * factor, tie_out, is_rest, t2, ln2, accent, fermata, breath)
            i = j + 1
            continue
        if tok == ")":
            raise JianpuParseError("多余的右括号 )（前面没有对应的连音左括号）", lineno)
        is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath = _parse_token(tok, lineno)
        if is_grace:
            if is_rest:
                raise JianpuParseError(f"倚音记号 “{tok}” 不能是休止符", lineno)
            for acc, digit, octv in pitches:
                pitch = jianpu_to_pitch(acc, digit, octv, cur_tonic)
                if pitch < 0 or pitch > 127:
                    raise JianpuParseError(f"音高超出 MIDI 范围（{tok}）", lineno)
                notes.append(Note(pitch=pitch, start=pos, dur=Fraction(0), grace=True))
            i += 1
            continue
        emit_event(pitches, dur, tie_out, is_rest, tok, lineno, accent, fermata, breath)
        i += 1
    return notes


def parse_jianpu_text(text: str) -> Score:
    score = Score()
    sections: list[dict] = []
    current: dict | None = None
    saw_section = False

    for lineno, raw in enumerate(text.splitlines(), 1):
        s = _normalize(raw.strip())
        if not s or s.startswith("//"):
            continue
        if s in ("---", "==="):
            continue
        m = re.match(r"^歌词\s*[:：]\s*(.*)$", s)
        if m:
            if current is None:
                current = {"name": "旋律", "lines": [], "lyrics": []}
                sections.append(current)
            current.setdefault("lyrics", []).append(m.group(1).strip())
            continue
        m = re.match(r"^\[\s*(?:音轨|声部|track|trackname)\s*\]\s*(.*)$", s, re.I)
        if m:
            name = m.group(1).strip() or f"音轨 {len(sections) + 1}"
            current = {"name": name, "lines": [], "lyrics": []}
            sections.append(current)
            saw_section = True
            continue
        m = re.match(r"^([A-Za-z\u4e00-\u9fff]{1,8})\s*:\s*(.*)$", s)
        if m and m.group(1).strip().lower() in _HEADER_KEYS:
            key = _HEADER_KEYS[m.group(1).strip().lower()]
            val = m.group(2).strip()
            if key == "title":
                score.title = val or score.title
            elif key == "author":
                score.author = val
            elif key == "subtitle":
                score.subtitle = val
            elif key == "key":
                parsed = parse_key(val)
                if not parsed:
                    raise JianpuParseError(f"无法识别的调号 “{val}”，请写成 1=C、1=G、1=bB 之类", lineno)
                score.tonic, score.use_flats = parsed
            elif key == "time":
                tm = re.search(r"(\d+)\s*/\s*(\d+)", val)
                if not tm:
                    raise JianpuParseError(f"无法识别的拍号 “{val}”，请写成 4/4 之类", lineno)
                num, den = int(tm.group(1)), int(tm.group(2))
                if num < 1 or den not in (1, 2, 4, 8, 16):
                    raise JianpuParseError(f"拍号 “{val}” 超出支持范围", lineno)
                score.time_num, score.time_den = num, den
            elif key == "bpm":
                bm = re.search(r"\d+(?:\.\d+)?", val)
                if not bm:
                    raise JianpuParseError(f"无法识别的速度 “{val}”", lineno)
                bpm = float(bm.group(0))
                if not (20 <= bpm <= 320):
                    raise JianpuParseError(f"速度 {bpm} 超出范围（20-320）", lineno)
                score.bpm = bpm
            continue
        if current is None:
            current = {"name": "旋律", "lines": [], "lyrics": []}
            sections.append(current)
        current["lines"].append((lineno, s))

    if not sections or not any(sec["lines"] for sec in sections):
        raise JianpuParseError("没有找到可解析的简谱内容（正文示例：| 1 2 3 1 | 2 3 4 - |）")

    for sec in sections:
        if not sec["lines"]:
            continue
        notes = _parse_section(score, sec["lines"])
        # 歌词：按音符事件（同起点的和弦视为一个事件，跳过倚音）顺序逐个分配
        lyr_lines = [ln.strip() for ln in (sec.get("lyrics") or []) if ln.strip()]
        groups: dict = {}
        for nt in notes:
            if getattr(nt, "grace", False) or nt.dur <= 0:
                continue
            groups.setdefault(nt.start, []).append(nt)
        onset_list = sorted(groups)
        for verse_idx, raw_lyr in enumerate(lyr_lines):
            # 歌词记号：空白分隔；"_" 或 "＿" 表示这一音没有歌词（占位，防止后续歌词整体前移）；
            # "[多字词]" 表示一个音对应多个字（内部可含空格），普通连续中文仍兼容按字拆分。
            raw_toks = re.findall(r"\[[^\]]*\]|\S+", raw_lyr)
            toks_pairs: list[tuple[str, bool]] = []
            for rt in raw_toks:
                if rt.startswith("[") and rt.endswith("]"):
                    toks_pairs.append((rt[1:-1].strip(), True))
                else:
                    toks_pairs.append((rt, False))
            toks_pairs = [(t, k) for t, k in toks_pairs if t not in ("|", "｜")]
            if (len(toks_pairs) == 1 and not toks_pairs[0][1] and len(toks_pairs[0][0]) > 1
                    and not re.search(r"[A-Za-z0-9]", toks_pairs[0][0])):
                toks_pairs = [(ch, True) for ch in toks_pairs[0][0]]
            for k_on, onset in enumerate(onset_list):
                word = toks_pairs[k_on][0] if k_on < len(toks_pairs) else ""
                if word in ("_", "＿"):
                    word = ""
                for nt in groups[onset]:
                    nt.set_lyric_for_verse(verse_idx, word)
        track = Track(name=sec["name"], program=0, notes=notes, selected=True)
        score.tracks.append(track)
    if not score.tracks:
        raise JianpuParseError("没有找到可解析的简谱内容")
    return score


def score_to_text(score: Score, mode: str = "single") -> str:
    """把乐谱按当前输出模式序列化为可编辑的简谱文本。

    每行歌词逐音（含空词占位 “_” / 多字词 “[...]”）输出；同一音轨多段歌词写成多行“歌词:”。
    多轨乐谱（含单轨合并模式）仍按 [音轨] 分节保存，保留分轨、每轨歌词与各轨记号。
    """
    label = "1=C"
    for lab, t, f in KEY_CHOICES:
        if t == score.tonic % 12 and f == bool(score.use_flats):
            label = lab
            break
    lines = [f"标题: {score.title}", f"作者: {score.author}"]
    if getattr(score, "subtitle", ""):
        lines.append(f"副标题: {score.subtitle}")
    lines += [f"调号: {label}", f"拍号: {score.time_num}/{score.time_den}",
              f"速度: {score.bpm:g}", ""]
    sel_tracks = [(i, t) for i, t in enumerate(score.tracks) if t.notes and t.selected]
    if not sel_tracks:
        sel_tracks = [(i, t) for i, t in enumerate(score.tracks) if t.notes]
    use_sections = (mode in ("multi", "choir")) or (len(sel_tracks) > 1)

    def _lyric_token(txt: str) -> str:
        if not txt:
            return "_"
        if len(txt) > 1 and (not txt.isascii() or re.search(r"\s", txt) or any(c in txt for c in "[]|｜")):
            return "[" + txt + "]"
        if any(c in txt for c in "[]|｜"):
            return "_"
        return txt

    def _line_lyrics(ln, tr, verse: int = 0, force: bool = False) -> list[str]:
        """按简谱行里实际出现的音符符号，逐音取该音轨第 verse 段歌词（空音写 _）。"""
        note_at: dict = {}
        for nt in tr.notes:
            if getattr(nt, "grace", False) or nt.dur <= 0:
                continue
            note_at.setdefault(nt.start, nt)
        out: list[str] = []
        any_l = False
        for mm in ln.measures:
            for sy in mm.symbols:
                if sy.kind == "note":
                    nt = note_at.get(sy.start)
                    txt = nt.lyric_for_verse(verse) if nt is not None else ""
                    if txt:
                        any_l = True
                    out.append(txt)
        if not any_l and not force:
            return []
        return [_lyric_token(t) for t in out]

    def _emit(line_list: list[str], ln, tr, section: bool = False):
        if section:
            line_list.append(f"[音轨] {ln.name}")
        max_v = 1
        for nt in tr.notes:
            try:
                max_v = max(max_v, len(nt.all_lyrics()))
            except Exception:
                pass
        for v in range(max_v):
            _ly = _line_lyrics(ln, tr, v, force=(v < max_v - 1))
            if _ly:
                line_list.append("歌词: " + " ".join(_ly))
        kc_by_m = {int(kc[0]): kc for kc in (getattr(score, "key_changes", None) or [])}
        tc_by_m = {int(tc[0]): tc[1] for tc in (getattr(score, "tempo_changes", None) or [])}
        chunks: list[str] = []
        meas_seq = []
        for m in ln.measures:
            toks: list[str] = []
            syms = m.symbols
            k = 0
            while k < len(syms):
                g = getattr(syms[k], "tuplet_group", 0)
                if g:
                    grp = []
                    while k < len(syms) and getattr(syms[k], "tuplet_group", 0) == g:
                        grp.append(syms[k])
                        k += 1
                    if len(grp) >= 2:
                        toks.append("( " + " ".join(s.to_token() for s in grp) + " )")
                    else:
                        toks.extend(s.to_token() for s in grp)
                else:
                    toks.append(syms[k].to_token())
                    k += 1
            meas_seq.append((int(m.number), " ".join(toks)))
        for mi, (mnum, body) in enumerate(meas_seq):
            pre: list[str] = []
            kc = kc_by_m.get(mnum)
            if kc is not None:
                txt = str(kc[3] or "").strip()
                if not txt:
                    txt = f"转1={label}"
                txt = txt.replace("@", "").replace(" ", "")
                pre.append("@" + txt)
            if mnum in tc_by_m:
                pre.append(f"@♩={float(tc_by_m[mnum]):g}")
            if mnum in (getattr(score, "voltas", None) or {}):
                pre.append("@" + str(score.voltas[mnum]))
            if mnum in (getattr(score, "dynamics", None) or {}):
                pre.append("@" + str(score.dynamics[mnum]))
            if mnum in (getattr(score, "hairpins", None) or {}):
                pre.append("@cresc" if score.hairpins[mnum] == "cresc" else "@dim")
            if mnum in (getattr(score, "repeat_start", None) or set()):
                pre.append("||:")
            chunk = " ".join(pre + [body])
            re_map = getattr(score, "repeat_end", None) or {}
            if mnum in re_map:
                times = int(re_map[mnum] or 2)
                chunk += " :||" if times <= 2 else f" :||x{times}"
            chunks.append(chunk)
        # 每行 4 小节
        for i in range(0, len(chunks), 4):
            line_list.append("| " + " | ".join(chunks[i:i + 4]) + " |")
        line_list.append("")

    for idx, tr in sel_tracks:
        ln = build_line([tr], score, tr.name, [idx])
        _emit(lines, ln, tr, section=use_sections)
    return "\n".join(lines).rstrip() + "\n"
