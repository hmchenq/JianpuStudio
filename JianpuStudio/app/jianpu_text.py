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

from .jianpu_line import (ORNAMENT_FROM_CODE, ORNAMENT_TO_CODE, build_line, build_lines,
                           tuplet_ratio_for_count)
from .model import TEMPO_TEXT_PRESETS, GM_NAMES_ZH, Note, Score, Track, gm_name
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
    "括号": "bracket", "系统括号": "bracket", "连谱号": "bracket", "bracket": "bracket",
    "小节": "min_measures", "小节数": "min_measures", "占位小节": "min_measures",
    "分组": "groups", "组别样式": "groups", "groups": "groups",
}

# 每组括号样式：规范值 square / brace / none；未指定时默认 none（不括，v2.7 起不再有“默认括号”兜底）。
# 注：解析阶段“未指定”保留空串 ""，由排版权在 opts.choir_bracket 的兜底值（默认/界面恒为 none）上解析。
BRACKET_STYLE_ALIASES = {
    "方括号": "square", "中括号": "square", "方": "square", "square": "square", "[]": "square",
    "花括号": "brace", "大括号": "brace", "花": "brace", "brace": "brace", "{}": "brace",
    "不括": "none", "无": "none", "none": "none", "off": "none", "不括入": "none",
}
BRACKET_STYLE_CN = {"square": "方括号", "brace": "花括号", "none": "不括", "": "不括"}
_VALID_BRACKET_STYLES = ("square", "brace", "none")


def parse_bracket_style(value: str) -> str | None:
    """把“方括号 / 花括号 / 不括 / square / brace / none”等写法解析为规范值；无法识别返回 None。"""
    s = (value or "").strip().lower()
    if s in BRACKET_STYLE_ALIASES:
        return BRACKET_STYLE_ALIASES[s]
    return None


def normalize_group_name(value) -> str:
    """规整组别名：去首尾空白；空串回退为默认数字组 “1”。"""
    s = str(value if value is not None else "").strip()
    return s or "1"


def group_is_text(value) -> bool:
    """组别是否为需要在谱面显示的文字（纯数字组名只在内部使用，不显示在谱面上）。"""
    s = normalize_group_name(value)
    return not s.isdigit()


def parse_group_styles(value: str, lineno: int = 0) -> dict:
    """解析“分组: 1=方括号; 女声=花括号; 2=不括”头，返回 {组名: 样式}。"""
    out: dict = {}
    s = (value or "").strip()
    if not s:
        return out
    for part in re.split(r"[;；,，]", s):
        item = part.strip()
        if not item:
            continue
        m = re.match(r"^(.*?)\s*[=＝]\s*(.+)$", item)
        if not m:
            raise JianpuParseError(f"分组格式应为 “组名=方括号/花括号/不括”（当前 “{item}”）", lineno)
        g = normalize_group_name(m.group(1))
        st = parse_bracket_style(m.group(2))
        if st is None:
            raise JianpuParseError(f"无法识别的括号样式 “{m.group(2)}”（可用：方括号 / 花括号 / 不括）", lineno)
        out[g] = st
    return out


class JianpuParseError(ValueError):
    def __init__(self, message: str, line: int = 0):
        self.line = line
        super().__init__(f"第 {line} 行：{message}" if line else message)


def _normalize(s: str) -> str:
    return (s.replace("：", ":").replace("｜", "|").replace("，", ",").replace("’", "'")
            .replace("‘", "'").replace("＇", "'").replace("＃", "#").replace("＿", "_")
            .replace("～", "~").replace("＝", "=").replace("　", " ").replace("\t", " ")
            .replace("＾", "^").replace("（", "(").replace("）", ")"))


def _parse_pitch_spec(sp: str, orig: str, lineno: int) -> tuple[str, int, int]:
    m = re.match(r"^([#b]?)([0-7])([',]*)$", sp)
    if not m:
        raise JianpuParseError(f"无法识别的音高 “{sp}”", lineno)
    digit = int(m.group(2))
    marks_oct = m.group(3)
    return m.group(1), digit, marks_oct.count("'") - marks_oct.count(",")


def _parse_token(tok: str, lineno: int):
    """解析单个音符/休止/倚音记号。
    -> (is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath,
        ornaments:set, grace_long:bool, post_graces:list[(acc,digit,octv,long)])"""
    orig = tok
    is_grace = False
    grace_long = False
    if tok.startswith("^"):
        is_grace = True
        tok = tok[1:]
        if tok.startswith("l") or tok.startswith("L"):
            grace_long = True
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
        acc, digit, octv = _parse_pitch_spec(sp, orig, lineno)
        if digit == 0:
            is_rest = True
            continue
        pitches.append((acc, digit, octv))

    aug_dot = False
    underlines = 0
    tie_out = False
    extra = 0
    accent = False
    fermata = False
    breath = False
    ornaments: set[str] = set()
    post_graces: list[tuple[str, int, int, bool]] = []
    i = 0
    n = len(marks)
    while i < n:
        ch = marks[i]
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
        elif ch == "^":
            # 后倚音：^2、^l5'（写在主音之后，渲染在主音右上方）
            j = i + 1
            glong = False
            if j < n and marks[j] in ("l", "L"):
                glong = True
                j += 1
            gm = re.match(r"([#b]?)([1-7])([',]*)", marks[j:])
            if not gm:
                raise JianpuParseError(f"后倚音记号 “{orig}” 的 ^ 后面需要音高（如 1^2）", lineno)
            post_graces.append((gm.group(1), int(gm.group(2)),
                                gm.group(3).count("'") - gm.group(3).count(","), glong))
            i = j + gm.end() - 1
        elif ch == "↑" or ch == "↗":
            ornaments.add("slide_up")
        elif ch == "↓" or ch == "↘":
            ornaments.add("slide_down")
        elif ch == "/":
            ornaments.add("slide_up")
        elif ch == "\\":
            ornaments.add("slide_down")
        elif ch == "w":
            ornaments.add("mordent")
        elif ch == "W":
            ornaments.add("mordent_lower")
        elif ch == "x" or ch == "X":
            ornaments.add("mordent_double")
        elif ch == "t":
            ornaments.add("trill")
            if i + 1 < n and marks[i + 1] == "r":
                i += 1
        elif ch == "T":
            ornaments.add("trill_long")
        elif ch == "u":
            ornaments.add("turn")
        elif ch == "U":
            ornaments.add("turn_inv")
        else:
            raise JianpuParseError(f"音符 “{orig}” 后面有无法识别的符号 “{ch}”", lineno)
        i += 1

    if is_grace and (ornaments or post_graces):
        raise JianpuParseError(f"倚音记号 “{orig}” 不能再附加装饰音或后倚音", lineno)
    if is_rest and (post_graces or ornaments):
        raise JianpuParseError(f"休止符 “{orig}” 不能附加装饰音/倚音", lineno)

    base = {0: Fraction(1), 1: Fraction(1, 2), 2: Fraction(1, 4), 3: Fraction(1, 8),
            4: Fraction(1, 16), 5: Fraction(1, 32)}[min(underlines, 5)]
    dur = base * (Fraction(3, 2) if aug_dot else Fraction(1)) + extra
    return (is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath,
            ornaments, grace_long, post_graces)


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
            if s.startswith("((", i):
                flush(); tokens.append("(("); i += 2; continue
            if s.startswith("))", i):
                flush(); tokens.append("))"); i += 2; continue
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


def _parse_section(score: Score, lines: list[tuple[int, str]], track: Track | None = None) -> list[Note]:
    notes: list[Note] = []
    pos = Fraction(0)
    bar_start = Fraction(0)
    mlen = score.measure_len
    tok_seq = 0
    last_notes: list[Note] | None = None
    has_last = False
    tie_pending: dict[int, Note] = {}
    paren_stack: list[tuple[int, Fraction]] = []   # 前奏/片段无含义括号 (( ... )) 的起拍栈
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
                   accent: bool = False, fermata: bool = False, breath: bool = False,
                   ornaments=None, post_graces=None, seq: int = -1):
        """把单个音符/休止事件写入 notes 并推进拍位（dur 为实际时值）。"""
        nonlocal pos, last_notes, has_last, tie_pending
        if is_rest:
            pos += dur
            last_notes, has_last = None, True
            tie_pending = {}
            return
        orn_set = set(ornaments or ())
        event_start = pos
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
                if orn_set:
                    prev.ornaments |= orn_set
                if getattr(prev, "_tok_seq", -1) < 0:
                    setattr(prev, "_tok_seq", seq)
                created.append(prev)
            else:
                n = Note(pitch=pitch, start=pos, dur=dur, accent=accent, fermata=fermata, breath=breath,
                         ornaments=set(orn_set))
                setattr(n, "_tok_seq", seq)
                notes.append(n)
                created.append(n)
        # 后倚音：以主音的起始拍挂在主音右上方（dur=0，不占拍位）
        for accg, digitg, octg, glong in (post_graces or []):
            pg = jianpu_to_pitch(accg, digitg, octg, cur_tonic)
            if pg < 0 or pg > 127:
                raise JianpuParseError(f"倚音音高超出 MIDI 范围（{tok}）", lineno)
            pgn = Note(pitch=pg, start=event_start, dur=Fraction(0), grace=True,
                       grace_after=True, grace_long=bool(glong))
            setattr(pgn, "_tok_seq", seq)
            notes.append(pgn)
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
        # 前奏/片段无含义括号：(( ... )) —— 只作视觉标记，不参与节奏与播放；可跨小节、跨行。
        if tok == "((":
            paren_stack.append((lineno, pos))
            i += 1
            continue
        if tok == "))":
            if not paren_stack:
                raise JianpuParseError("多余的右括号 ))（前面没有对应的前奏括号 ((）", lineno)
            _l0, p_start = paren_stack.pop()
            if track is not None and pos > p_start:
                track.paren_ranges.append((p_start, pos))
            i += 1
            continue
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
            if re.match(r"^[1-9]\.?$", mark):
                score.voltas[int(mnum)] = mark.rstrip(".") + "."
            elif low in ("ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sfz", "sf", "fp"):
                if track is not None:
                    track.dynamics[int(mnum)] = low
                else:
                    score.dynamics[int(mnum)] = low
            elif low in ("cresc", "渐强", "<"):
                if track is not None:
                    track.hairpins[int(mnum)] = "cresc"
                else:
                    score.hairpins[int(mnum)] = "cresc"
            elif low in ("dim", "渐弱", "decresc", ">"):
                if track is not None:
                    track.hairpins[int(mnum)] = "dim"
                else:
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
            # 先判断是不是连音组：括号内恰好是 3/5/6/7… 个音符/休止符（不含小节线、延长线、嵌套括号）。
            # 若不符合连音形态，则作为“前奏/片段无含义括号”的左括号（与 ... ) 成对，纯视觉标记）。
            j = i + 1
            can_tup = True
            inner: list[tuple[int, str]] = []
            while j < len(tokline) and tokline[j][1] != ")":
                t2 = tokline[j][1]
                if t2 in ("(", "((", "))", "|") or t2 in DASH_TOKENS:
                    can_tup = False
                    break
                inner.append(tokline[j])
                j += 1
            parsed_inner = []
            if can_tup and j < len(tokline) and tokline[j][1] == ")":
                try:
                    _n, _m = tuplet_ratio_for_count(len(inner))
                    for ln2, t2 in inner:
                        row = _parse_token(t2, ln2)
                        if row[4]:
                            raise ValueError("连音括号内不支持倚音记号")
                        parsed_inner.append((ln2, t2, row))
                except Exception:
                    can_tup = False
            else:
                can_tup = False
            if not can_tup:
                paren_stack.append((lineno, pos))
                i += 1
                continue
            factor = Fraction(_m, _n)
            for ln2, t2, row in parsed_inner:
                (is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath,
                 ornaments, _glong, post_graces) = row
                emit_event(pitches, dur * factor, tie_out, is_rest, t2, ln2, accent, fermata, breath,
                           ornaments, post_graces, seq=tok_seq)
                tok_seq += 1
            i = j + 1
            continue
        if tok == ")":
            if paren_stack:
                _l0, p_start = paren_stack.pop()
                if track is not None and pos > p_start:
                    track.paren_ranges.append((p_start, pos))
                i += 1
                continue
            raise JianpuParseError("多余的右括号 )（前面没有对应的连音左括号或前奏左括号）", lineno)
        (is_rest, pitches, dur, tie_out, is_grace, accent, fermata, breath,
         ornaments, grace_long, post_graces) = _parse_token(tok, lineno)
        if is_grace:
            if is_rest:
                raise JianpuParseError(f"倚音记号 “{tok}” 不能是休止符", lineno)
            for acc, digit, octv in pitches:
                pitch = jianpu_to_pitch(acc, digit, octv, cur_tonic)
                if pitch < 0 or pitch > 127:
                    raise JianpuParseError(f"音高超出 MIDI 范围（{tok}）", lineno)
                notes.append(Note(pitch=pitch, start=pos, dur=Fraction(0), grace=True,
                                  grace_long=bool(grace_long)))
            i += 1
            continue
        emit_event(pitches, dur, tie_out, is_rest, tok, lineno, accent, fermata, breath,
                   ornaments, post_graces, seq=tok_seq)
        tok_seq += 1
        i += 1
    if paren_stack:
        _l0, _p0 = paren_stack[-1]
        raise JianpuParseError("前奏/片段左括号 “((” 缺少右括号 ))", _l0)
    return notes


def parse_jianpu_text(text: str) -> Score:
    score = Score()
    sections: list[dict] = []
    current: dict | None = None
    bracket_spec: str | None = None
    group_style_specs: dict = {}
    saw_group_meta = False

    def _new_section(name: str) -> dict:
        return {"name": name, "lines": [], "lyrics": [], "group": None, "bracket_style": None,
                "instrument": None, "port": None, "channel": -1}

    for lineno, raw in enumerate(text.splitlines(), 1):
        s = _normalize(raw.strip())
        if not s or s.startswith("//"):
            continue
        if s in ("---", "==="):
            continue
        m = re.match(r"^歌词\s*[:：]\s*(.*)$", s)
        if m:
            if current is None:
                current = _new_section("旋律")
                sections.append(current)
            current.setdefault("lyrics", []).append(m.group(1).strip())
            continue
        m = re.match(r"^\[\s*(?:音轨|声部|track|trackname)\s*\]\s*(.*)$", s, re.I)
        if m:
            name = m.group(1).strip() or f"音轨 {len(sections) + 1}"
            current = _new_section(name)
            sections.append(current)
            continue
        # 分节内元数据：组别 / 组括号样式（可写在 [音轨] 标题之后、正文之前）
        m = re.match(r"^(?:组别|分组|group)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            current["group"] = normalize_group_name(m.group(1))
            saw_group_meta = True
            continue
        m = re.match(r"^(?:括号|bracket)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            st = parse_bracket_style(m.group(1))
            if st is None:
                raise JianpuParseError(f"无法识别的括号样式 “{m.group(1).strip()}”（可用：方括号 / 花括号 / 不括）", lineno)
            current["bracket_style"] = st
            saw_group_meta = True
            continue
        # v2.7.4 分节内 MIDI 演奏设置：音色 / 输出端口 / 通道（可写在 [音轨] 后、正文前）
        m = re.match(r"^(?:音色|乐器|instrument|program)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            current["instrument"] = m.group(1).strip()
            continue
        m = re.match(r"^(?:端口|输出端口|midi端口|port)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            current["port"] = m.group(1).strip()
            continue
        m = re.match(r"^(?:通道|midi通道|channel)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            chv = m.group(1).strip()
            if chv.lower() in ("", "自动", "auto", "跟随", "跟随音源", "default", "默认"):
                current["channel"] = -1
            else:
                cm = re.search(r"\d+", chv)
                if not cm or not (1 <= int(cm.group(0)) <= 16):
                    raise JianpuParseError(f"无法识别的 MIDI 通道 “{chv}”（应为 1-16 或“自动”）", lineno)
                current["channel"] = int(cm.group(0)) - 1
            continue
        # v2.8 五线谱设置：谱号 / 同谱表组 / 大谱表组（只影响五线谱输出，不改变音轨数据）
        m = re.match(r"^(?:谱号|clef)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            cv = m.group(1).strip().lower()
            if cv in ("", "auto", "自动", "按音域", "自动选"):
                current["staff_clef"] = "auto"
            elif cv in ("treble", "高音", "高音谱号", "g", "g谱号"):
                current["staff_clef"] = "treble"
            elif cv in ("bass", "低音", "低音谱号", "f", "f谱号"):
                current["staff_clef"] = "bass"
            elif cv in ("alto", "c", "中音", "中音谱号", "c谱号"):
                current["staff_clef"] = "alto"
            else:
                raise JianpuParseError(f"无法识别的谱号 “{m.group(1).strip()}”（可用：自动 / 高音 / 低音 / 中音）", lineno)
            continue
        m = re.match(r"^(?:同谱表|共用谱表|staffpart)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            sv = m.group(1).strip()
            if sv.lower() in ("", "无", "none", "独立", "独立谱表"):
                current["staff_part"] = ""
            else:
                current["staff_part"] = sv
            continue
        m = re.match(r"^(?:大谱表|grandstaff|grandpart)\s*[:：]\s*(.*)$", s, re.I)
        if m and current is not None:
            gv = m.group(1).strip()
            if gv.lower() in ("", "无", "none", "独立", "不合并"):
                current["grand_part"] = ""
            else:
                current["grand_part"] = gv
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
            elif key == "bracket":
                bracket_spec = val
            elif key == "groups":
                group_style_specs.update(parse_group_styles(val, lineno))
                saw_group_meta = True
            elif key == "min_measures":
                mm = re.search(r"\d+", val)
                if not mm or int(mm.group(0)) < 1:
                    raise JianpuParseError(f"无法识别的小节数 “{val}”，请写成 小节: 4 之类", lineno)
                score.min_measures = max(1, min(999, int(mm.group(0))))
            elif key == "time":
                tm = re.search(r"(\d+)\s*/\s*(\d+)", val)
                if not tm:
                    raise JianpuParseError(f"无法识别的拍号 “{val}”，请写成 4/4 之类", lineno)
                num, den = int(tm.group(1)), int(tm.group(2))
                if num < 1 or den not in (1, 2, 4, 8, 16):
                    raise JianpuParseError(f"拍号 “{val}” 超出支持范围", lineno)
                score.time_num, score.time_den = num, den
            elif key == "bpm":
                raw_val = val.strip()
                bm = re.fullmatch(r"[♩=＝\s]*(\d+(?:\.\d+)?)\s*(?:bpm|拍/分)?\s*", raw_val, re.I)
                if bm:
                    bpm = float(bm.group(1))
                    if not (20 <= bpm <= 320):
                        raise JianpuParseError(f"速度 {bpm} 超出范围（20-320）", lineno)
                    score.bpm = bpm
                    score.tempo_text = ""
                elif raw_val:
                    # 文字速度描述（如“柔情的”“如歌的慢板”）：表头只显示文字，不显示 ♩=
                    score.tempo_text = raw_val
                    if raw_val in TEMPO_TEXT_PRESETS:
                        score.bpm = float(TEMPO_TEXT_PRESETS[raw_val])
                else:
                    raise JianpuParseError(f"无法识别的速度 “{val}”", lineno)
            continue
        if current is None:
            current = _new_section("旋律")
            sections.append(current)
        current["lines"].append((lineno, s))

    if not sections:
        raise JianpuParseError("没有找到可解析的简谱内容（正文示例：| 1 2 3 1 | 2 3 4 - |）")

    for sec in sections:
        group = normalize_group_name(sec.get("group"))
        style = sec.get("bracket_style")
        if style is None:
            style = group_style_specs.get(group)  # 未指定分组括号样式时保留 ""（排版权兜底默认不括）
        inst_raw = str(sec.get("instrument") or "").strip()
        inst_mode, inst_custom, program = "auto", "", 0
        if inst_raw:
            low_inst = inst_raw.lower()
            if low_inst in ("跟随音源", "跟随", "自动", "默认", "auto", "follow", "default"):
                inst_mode, inst_custom = "auto", ""
            elif inst_raw.startswith("@"):
                nm = inst_raw[1:].strip()
                if nm:
                    inst_mode, inst_custom = "custom", nm
            elif inst_raw in GM_NAMES_ZH:
                inst_mode, program = "gm", GM_NAMES_ZH.index(inst_raw)
            elif inst_raw == "钢琴":
                inst_mode, program = "gm", 0
            elif re.fullmatch(r"\d+", inst_raw):
                pv = int(inst_raw)
                if not (0 <= pv <= 127):
                    raise JianpuParseError(f"GM 音色号 {pv} 超出 0-127（0=大钢琴）")
                inst_mode, program = "gm", pv
            else:
                inst_mode, inst_custom = "custom", inst_raw
        port_raw = str(sec.get("port") or "").strip()
        if port_raw.lower() in ("", "跟随音源", "跟随", "自动", "默认", "auto", "default"):
            midi_port = ""
        else:
            midi_port = port_raw
        try:
            midi_channel = int(sec.get("channel", -1))
        except Exception:
            midi_channel = -1
        track = Track(name=sec["name"], program=program, notes=[], selected=True,
                      group=group, bracket_style=style if style in _VALID_BRACKET_STYLES else "",
                      instrument_mode=inst_mode, instrument_custom=inst_custom,
                      midi_port=midi_port, midi_channel=midi_channel,
                      staff_clef=str(sec.get("staff_clef") or "auto"),
                      staff_part=str(sec.get("staff_part") or ""),
                      grand_part=str(sec.get("grand_part") or ""))
        notes = _parse_section(score, sec["lines"], track) if sec["lines"] else []
        track.notes = notes
        # 歌词：按音符事件（同起点的和弦视为一个事件，跳过倚音）顺序逐个分配
        lyr_lines = [ln.strip() for ln in (sec.get("lyrics") or []) if ln.strip()]
        # v2.7.5：歌词行数即该轨歌词通道数（保留已插入但暂时为空/全占位的通道）
        track.lyric_channels = max(1, len(lyr_lines))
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
        score.tracks.append(track)
    if not score.tracks:
        raise JianpuParseError("没有找到可解析的简谱内容")
    # 兼容旧接口：Score.dynamics / hairpins 镜像第一音轨（多轨请读 Track 上的字段）
    score.dynamics = dict(score.tracks[0].dynamics)
    score.hairpins = dict(score.tracks[0].hairpins)
    # 同组音轨共用一种括号样式：若组内某轨显式指定了样式，则同组其余音轨同步（第一个显式值优先）
    group_explicit: dict = {}
    for tr in score.tracks:
        if tr.bracket_style in _VALID_BRACKET_STYLES:
            group_explicit.setdefault(tr.group, tr.bracket_style)
    for tr in score.tracks:
        if tr.group in group_explicit:
            tr.bracket_style = group_explicit[tr.group]
    # 兼容旧版 “括号: 1 3” / “括号: 无” 头：仅在文本没有使用新的分组元数据时生效
    if bracket_spec is not None and not saw_group_meta:
        txt = bracket_spec.strip()
        all_on = False
        if txt in ("", "无", "none", "None", "0"):
            nums: set[int] = set()
        else:
            nums = {int(x) for x in re.findall(r"\d+", txt)}
            all_on = bool(score.tracks) and all((ti + 1) in nums for ti in range(len(score.tracks)))
        if all_on:
            for tr in score.tracks:
                tr.group = "1"
                tr.bracket_style = "square"
        else:
            run_id = 0
            prev_inc = False
            cur_group = "1"
            for ti, tr in enumerate(score.tracks):
                inc = (ti + 1) in nums
                if inc:
                    if not prev_inc:
                        run_id += 1
                        cur_group = str(run_id)
                    tr.group = cur_group
                    tr.bracket_style = "square"
                else:
                    run_id += 1
                    tr.group = str(run_id)
                    tr.bracket_style = "none"
                prev_inc = inc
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
    tempo_txt = (getattr(score, "tempo_text", "") or "").strip()
    lines += [f"调号: {label}", f"拍号: {score.time_num}/{score.time_den}",
              f"速度: {tempo_txt if tempo_txt else format(score.bpm, 'g')}"]
    if int(getattr(score, "min_measures", 0) or 0) > 0:
        lines.append(f"小节: {int(score.min_measures)}")
    sel_tracks = [(i, t) for i, t in enumerate(score.tracks) if t.selected]
    if not sel_tracks:
        sel_tracks = list(enumerate(score.tracks))

    def _style_of(tr) -> str:
        st = str(getattr(tr, "bracket_style", "") or "none")
        return st if st in _VALID_BRACKET_STYLES else "none"

    # 尽量沿用旧版 “括号: 1 3 / 无” 头（纯数字组、每段方括号/不括且相邻方括音轨同组时），
    # 使旧文本与旧测试保持稳定；只要出现文字组名、花括号或相邻不同组，就输出新的“分组/组别”格式。
    legacy_ok = True
    _prev_on = False
    _prev_g = None
    for _i, _t in sel_tracks:
        _g = normalize_group_name(getattr(_t, "group", "1"))
        _st = _style_of(_t)
        if group_is_text(_g) or _st == "brace":
            legacy_ok = False
            break
        _on = (_st != "none")
        if _on and _prev_on and _g != _prev_g:
            legacy_ok = False
            break
        _prev_on = _on
        _prev_g = _g
    if legacy_ok and sel_tracks:
        _all_on = all(_style_of(_t) != "none" for _i, _t in sel_tracks)
        if _all_on and any(normalize_group_name(getattr(_t, "group", "1")) != "1" for _i, _t in sel_tracks):
            legacy_ok = False
    if legacy_ok:
        if sel_tracks and any(_style_of(_t) == "none" for _i, _t in sel_tracks):
            kept = [str(k + 1) for k, (_i, _t) in enumerate(sel_tracks) if _style_of(_t) != "none"]
            lines.append("括号: " + (" ".join(kept) if kept else "无"))
        group_style_order: dict = {}
    else:
        group_style_order = {}
        for _i, _t in sel_tracks:
            _g = normalize_group_name(getattr(_t, "group", "1"))
            if _g not in group_style_order:
                group_style_order[_g] = _style_of(_t)
        if group_style_order:
            lines.append("分组: " + "; ".join(f"{g}={BRACKET_STYLE_CN[st]}" for g, st in group_style_order.items()))
    lines.append("")
    use_sections = ((mode in ("multi", "choir", "score", "staff")) or (len(sel_tracks) > 1) or (not legacy_ok)
                    or any(not _t.notes for _i, _t in sel_tracks)
                    or any(getattr(_t, "name", "旋律") != "旋律" for _i, _t in sel_tracks)
                    or any(str(getattr(_t, "instrument_mode", "auto") or "auto") != "auto"
                           or getattr(_t, "instrument_custom", "")
                           or getattr(_t, "midi_port", "")
                           or int(getattr(_t, "midi_channel", -1) or -1) >= 0
                           or str(getattr(_t, "staff_clef", "auto") or "auto") != "auto"
                           or bool(getattr(_t, "staff_part", "") or "")
                           or bool(getattr(_t, "grand_part", "") or "")
                           for _i, _t in sel_tracks))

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
            if not legacy_ok:
                _g = normalize_group_name(getattr(tr, "group", "1"))
                if _g != "1":
                    line_list.append(f"组别: {_g}")
            _im = str(getattr(tr, "instrument_mode", "auto") or "auto")
            if _im == "gm":
                line_list.append(f"音色: {gm_name(int(getattr(tr, 'program', 0) or 0))}")
            elif _im == "custom":
                _cn = str(getattr(tr, "instrument_custom", "") or "").strip()
                if _cn:
                    line_list.append(f"音色: @{_cn}")
            _mp = str(getattr(tr, "midi_port", "") or "").strip()
            if _mp:
                line_list.append(f"端口: {_mp}")
            try:
                _mc = int(getattr(tr, "midi_channel", -1))
            except Exception:
                _mc = -1
            if 0 <= _mc <= 15:
                line_list.append(f"通道: {_mc + 1}")
            _clef = str(getattr(tr, "staff_clef", "auto") or "auto")
            if _clef in ("treble", "bass", "alto"):
                line_list.append("谱号: " + {"treble": "高音", "bass": "低音", "alto": "中音"}[_clef])
            _sp = str(getattr(tr, "staff_part", "") or "").strip()
            if _sp:
                line_list.append(f"同谱表: {_sp}")
            _gp = str(getattr(tr, "grand_part", "") or "").strip()
            if _gp:
                line_list.append(f"大谱表: {_gp}")
        try:
            max_v = max(1, tr.lyric_verse_count())
        except Exception:
            max_v = 1
        for v in range(max_v):
            # 多通道时即使某通道暂时为空也输出一行占位，保证文本往返后通道数不丢
            _ly = _line_lyrics(ln, tr, v, force=(max_v > 1))
            if _ly:
                line_list.append("歌词: " + " ".join(_ly))
        kc_by_m = {int(kc[0]): kc for kc in (getattr(score, "key_changes", None) or [])}
        tc_by_m = {int(tc[0]): tc[1] for tc in (getattr(score, "tempo_changes", None) or [])}
        any_track_marks = any(getattr(t_, "dynamics", None) or getattr(t_, "hairpins", None)
                              for t_ in score.tracks)
        if any_track_marks:
            dyn_by_m = dict(getattr(tr, "dynamics", {}) or {})
            hair_by_m = dict(getattr(tr, "hairpins", {}) or {})
            if tr is score.tracks[0]:
                for k_, v_ in (getattr(score, "dynamics", None) or {}).items():
                    dyn_by_m.setdefault(k_, v_)
                for k_, v_ in (getattr(score, "hairpins", None) or {}).items():
                    hair_by_m.setdefault(k_, v_)
        else:
            dyn_by_m = dict(getattr(score, "dynamics", None) or {})
            hair_by_m = dict(getattr(score, "hairpins", None) or {})
        chunks: list[str] = []
        # 先把每个小节拆成可加括号标记的绘制单元（连音组整体一个单元），
        # 再把该轨的 paren_ranges 映射到第一个/最后一个重叠单元上输出 (( ... ))。
        meas_units: list[tuple[int, list[dict]]] = []
        for m in ln.measures:
            units: list[dict] = []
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
                        txt = "( " + " ".join(s.to_token() for s in grp) + " )"
                        st_u = grp[0].start
                        en_u = max(s.start + s.dur for s in grp)
                    else:
                        txt = grp[0].to_token()
                        st_u, en_u = grp[0].start, grp[0].start + grp[0].dur
                    units.append({"start": Fraction(st_u), "end": Fraction(en_u), "text": txt,
                                  "opens": 0, "closes": 0, "is_dash": False})
                else:
                    sy = syms[k]
                    dur_sy = sy.dur if sy.kind == "dash" else sy.dur
                    units.append({"start": Fraction(sy.start), "end": Fraction(sy.start) + Fraction(dur_sy or 0),
                                  "text": sy.to_token(), "opens": 0, "closes": 0,
                                  "is_dash": (getattr(sy, "kind", "") == "dash")})
                    k += 1
            meas_units.append((int(m.number), units))
        _ranges: list[tuple[Fraction, Fraction]] = []
        for _rng in (getattr(tr, "paren_ranges", None) or []):
            try:
                _rs, _re = Fraction(_rng[0]), Fraction(_rng[1])
            except Exception:
                continue
            if _re > _rs:
                _ranges.append((_rs, _re))
        for _rs, _re in sorted(set(_ranges)):
            inside = []
            for _mi, (_mn, _units) in enumerate(meas_units):
                for _ui, _u in enumerate(_units):
                    if _u["end"] > _rs and _u["start"] < _re:
                        inside.append((_mi, _ui, _u["start"], _u["end"]))
            if not inside:
                continue
            inside.sort(key=lambda x: (x[2], x[3]))
            meas_units[inside[0][0]][1][inside[0][1]]["opens"] += 1
            _lmi, _lui = inside[-1][0], inside[-1][1]
            # 若结束音后面紧跟增时线（"-"），右括号必须放在增时线之后，
            # 否则 “2 - ))” 变成 “2 )) -”，重新解析时括号终点会少算增时线时值。
            _lunits = meas_units[_lmi][1]
            while _lui + 1 < len(_lunits) and _lunits[_lui + 1].get("is_dash"):
                _lui += 1
            meas_units[_lmi][1][_lui]["closes"] += 1
        meas_seq = []
        for _mn, _units in meas_units:
            toks: list[str] = []
            for _u in _units:
                _txt = _u["text"]
                if _u["opens"]:
                    _txt = ("(( " * _u["opens"]) + _txt
                if _u["closes"]:
                    _txt = _txt + (" ))" * _u["closes"])
                toks.append(_txt)
            meas_seq.append((_mn, " ".join(toks)))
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
            if mnum in dyn_by_m:
                pre.append("@" + str(dyn_by_m[mnum]))
            if mnum in hair_by_m:
                pre.append("@cresc" if hair_by_m[mnum] == "cresc" else "@dim")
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
