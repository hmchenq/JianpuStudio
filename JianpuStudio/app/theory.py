# -*- coding: utf-8 -*-
"""乐理换算：音高 <-> 简谱数字、调号、MIDI 调号。"""
from __future__ import annotations

from typing import Optional

# (显示名, 主音音级, 是否使用降号)
KEY_CHOICES = [
    ("1=C", 0, False),
    ("1=#C", 1, False),
    ("1=bD", 1, True),
    ("1=D", 2, False),
    ("1=bE", 3, True),
    ("1=E", 4, False),
    ("1=F", 5, True),
    ("1=#F", 6, False),
    ("1=bG", 6, True),
    ("1=G", 7, False),
    ("1=bA", 8, True),
    ("1=A", 9, False),
    ("1=bB", 10, True),
    ("1=B", 11, False),
]

# 相对主音的半音数 -> (变音记号, 数字)
_SHARP_MAP = {0: ("", 1), 1: ("#", 1), 2: ("", 2), 3: ("#", 2), 4: ("", 3), 5: ("", 4),
              6: ("#", 4), 7: ("", 5), 8: ("#", 5), 9: ("", 6), 10: ("#", 6), 11: ("", 7)}
_FLAT_MAP = {0: ("", 1), 1: ("b", 2), 2: ("", 2), 3: ("b", 3), 4: ("", 3), 5: ("", 4),
             6: ("b", 5), 7: ("", 5), 8: ("b", 6), 9: ("", 6), 10: ("b", 7), 11: ("", 7)}

DEGREE_SEMITONE = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}

# 主音音级 -> (MIDI 调号升降数, mido key_signature 字符串)
_MAJOR_KEYSIG = {
    0: (0, "C"), 7: (1, "G"), 2: (2, "D"), 9: (3, "A"), 4: (4, "E"), 11: (5, "B"),
    6: (6, "F#"), 1: (-5, "Db"), 5: (-1, "F"), 10: (-2, "Bb"), 3: (-3, "Eb"), 8: (-4, "Ab"),
}
_FLAT_KEYS = {5, 10, 3, 8, 1, 6}


def tonic_base_midi(tonic: int) -> int:
    """中音区 1 对应的 MIDI 音高（C4=60 起）。"""
    return 60 + (tonic % 12)


def pitch_to_jianpu(pitch: int, tonic: int, use_flats: Optional[bool] = None) -> tuple[str, int, int]:
    """MIDI 音高 -> (变音记号, 简谱数字 1-7, 八度偏移)。八度 0 为中音区。"""
    tonic = tonic % 12
    if use_flats is None:
        use_flats = tonic in _FLAT_KEYS
    rel = pitch - tonic_base_midi(tonic)
    octave = rel // 12
    semi = rel % 12
    acc, digit = (_FLAT_MAP if use_flats else _SHARP_MAP)[semi]
    return acc, digit, octave


def jianpu_to_pitch(acc: str, digit: int, octave: int, tonic: int) -> int:
    """(变音记号, 简谱数字, 八度偏移) -> MIDI 音高。"""
    if digit == 0:
        return -1
    semi = DEGREE_SEMITONE[digit]
    if acc == "#":
        semi += 1
    elif acc == "b":
        semi -= 1
    return tonic_base_midi(tonic) + octave * 12 + semi


def key_label(tonic: int, use_flats: bool) -> str:
    for label, t, f in KEY_CHOICES:
        if t == tonic % 12 and f == bool(use_flats):
            return label
    return f"1={'b' if use_flats else '#'}{['C','C','D','D','E','F','F','G','G','A','A','B'][tonic % 12]}"


def parse_key(text: str) -> Optional[tuple[int, bool]]:
    """解析 '1=C' / '1=bB' / 'Bb' / 'F#' / 'bE大调' 等写法 -> (tonic, use_flats)。"""
    if not text:
        return None
    import re
    s = text.strip().replace("＝", "=").replace("♯", "#").replace("♭", "b").replace("＃", "#")
    if "=" in s:
        s = s.split("=", 1)[1].strip()
    for suffix in ("大调", "小调", "调"):
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
    m = re.match(r"^([#b]?)([A-Ga-g])([#b]?)$", s)
    if not m:
        return None
    pre, letter, post = m.group(1), m.group(2).upper(), m.group(3)
    acc = pre or post
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    pc = base[letter]
    flat = acc == "b"
    if acc == "#":
        pc = (pc + 1) % 12
    elif flat:
        pc = (pc - 1) % 12
    return pc, flat


def tonic_from_midi_keysig(key_sig: str) -> tuple[int, bool]:
    """mido 的调号名称（如 'Bb', 'F#'）-> (tonic, use_flats)。"""
    table = {v[1]: (k, k in _FLAT_KEYS) for k, v in _MAJOR_KEYSIG.items()}
    if key_sig in table:
        return table[key_sig]
    parsed = parse_key(key_sig or "C")
    if parsed:
        return parsed
    return 0, False


def midi_keysig_for(tonic: int, use_flats: bool) -> str:
    tonic = tonic % 12
    if tonic == 1 and use_flats:
        return "Db"
    if tonic == 6 and use_flats:
        return "Gb"
    return _MAJOR_KEYSIG.get(tonic, (0, "C"))[1]