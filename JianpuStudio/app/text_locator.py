# -*- coding: utf-8 -*-
"""把简谱预览中的音符位置映射回“简谱文本”里的记号片段。

解析器在解析文本时会给每个音符记下它来自第几个主音符记号（Note._tok_seq）。
本模块按同样的规则扫描文本，记录每个主音符记号（含休止符/和弦/连音组内音符）的字符区间，
供预览中右键插入装饰音、倚音、变音、奏法、力度等记号时直接改写对应记号。
"""
from __future__ import annotations

import re

from .jianpu_text import (DASH_TOKENS, _HEADER_KEYS, _normalize, _parse_token,
                           _tokenize_line)

# 与 jianpu_text._normalize 一一对应（均为单字符替换）
_CHAR_NORM = {
    "：": ":", "｜": "|", "，": ",", "’": "'", "‘": "'", "＇": "'", "＃": "#",
    "＿": "_", "～": "~", "＝": "=", "　": " ", "\t": " ", "＾": "^",
    "（": "(", "）": ")",
}
_DYN_TOKENS = {"ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sfz", "sf", "fp"}
_HAIR_TOKENS = {"cresc", "渐强", "<", "dim", "渐弱", "decresc", ">"}


def _norm_with_map(raw: str):
    chars: list[str] = []
    imap: list[int] = []
    for i, ch in enumerate(raw):
        chars.append(_CHAR_NORM.get(ch, ch))
        imap.append(i)
    return "".join(chars), imap


def scan_text_tokens(text: str) -> list[dict]:
    """按解析器的分节/记号规则扫描文本。

    返回值为“会生成音轨的分节”列表（顺序与 Score.tracks 对应），每项：
        {
          "tokens": [{"tok","start","end","kind","is_bar","mark_kind","seq"}...],
          "note_spans": {记号序号: (start, end, tok)},
        }
    start/end 为 text 中的绝对字符下标。
    """
    sections: list[dict] = []
    current: dict | None = None
    line_pos = 0
    for raw in text.split("\n"):
        stripped = raw.strip()
        lead = len(raw) - len(raw.lstrip())
        s = _normalize(stripped)
        base = line_pos + lead
        line_pos += len(raw) + 1
        if not s or s.startswith("//") or s in ("---", "==="):
            continue
        if re.match(r"^歌词\s*[:：]\s*(.*)$", s):
            if current is None:
                current = {"tokens": [], "note_spans": {}, "next_seq": 0, "has_body": False}
                sections.append(current)
            continue
        if re.match(r"^\[\s*(?:音轨|声部|track|trackname)\s*\]\s*(.*)$", s, re.I):
            current = {"tokens": [], "note_spans": {}, "next_seq": 0, "has_body": False}
            sections.append(current)
            continue
        mh = re.match(r"^([A-Za-z\u4e00-\u9fff]{1,8})\s*:\s*(.*)$", s)
        if mh and mh.group(1).strip().lower() in _HEADER_KEYS:
            continue
        if current is None:
            current = {"tokens": [], "note_spans": {}, "next_seq": 0, "has_body": False}
            sections.append(current)
        current["has_body"] = True
        norm_line, imap = _norm_with_map(stripped)
        cursor = 0
        for tok in _tokenize_line(norm_line):
            k = norm_line.find(tok, cursor)
            if k < 0:
                continue
            cursor = k + len(tok)
            a = base + imap[k]
            b = base + imap[k + len(tok) - 1] + 1
            info = {"tok": tok, "start": a, "end": b, "kind": "other",
                    "is_bar": False, "mark_kind": None, "seq": None}
            if tok in ("|", "||:") or tok == ":||" or tok.startswith(":||x"):
                info["is_bar"] = True
                info["kind"] = "bar"
            elif tok in ("(", ")"):
                info["kind"] = "paren"
            elif tok in DASH_TOKENS:
                info["kind"] = "dash"
            elif tok.startswith("@"):
                info["kind"] = "mark"
                low = tok[1:].strip().lower()
                if low in _DYN_TOKENS:
                    info["mark_kind"] = "dyn"
                elif low in _HAIR_TOKENS:
                    info["mark_kind"] = "hair"
                elif re.match(r"^[12]\.?$", tok[1:].strip()):
                    info["mark_kind"] = "volta"
            else:
                try:
                    parsed = _parse_token(tok, 0)
                    is_grace = bool(parsed[4])
                    is_rest = bool(parsed[0])
                except Exception:
                    is_grace, is_rest = False, False
                if is_grace:
                    info["kind"] = "grace"
                else:
                    seq = current["next_seq"]
                    current["next_seq"] += 1
                    info["kind"] = "rest" if is_rest else "note"
                    info["seq"] = seq
                    current["note_spans"][seq] = (a, b, tok)
            current["tokens"].append(info)
    return [sec for sec in sections if sec["has_body"]]


def measure_segment(tokens: list[dict], target_start: int):
    """返回 target_start 所在小节的记号片段（同一小节内、两条小节线之间，不含小节线）。
    若找不到目标记号返回 None。"""
    idx = None
    for i, t in enumerate(tokens):
        if t["start"] <= target_start < t["end"]:
            idx = i
            break
    if idx is None:
        return None
    left = idx
    while left > 0 and not tokens[left - 1]["is_bar"]:
        left -= 1
    right = idx
    while right + 1 < len(tokens) and not tokens[right + 1]["is_bar"]:
        right += 1
    seg = tokens[left:right + 1]
    return {"tokens": seg, "start": seg[0]["start"], "end": seg[-1]["end"]}