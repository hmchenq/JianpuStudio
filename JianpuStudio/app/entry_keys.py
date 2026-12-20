# -*- coding: utf-8 -*-
"""预览中“键盘 / MIDI 键盘输入简谱”的按键映射与持久化。

默认键位（均可在“设置 → 简谱输入按键”中更改并保存）：
    -        半拍前缀：按 - 再按数字 1-7/0 → 八分音符（1 条减时线）
    =        四分之一拍前缀：按 = 再按数字 → 十六分音符（2 条减时线）
    空格      给前一个音增加“一个附点的时值”（该音基础时值的一半）；可连续按
    Ctrl+3   把刚输入的最近 3 个音包成三连音
    Ctrl+5   把刚输入的最近 5 个音包成五连音
    Ctrl+7   把刚输入的最近 7 个音包成七连音
    ' / ,    前音升高 / 降低八度
    # / b    升号 / 降号前缀（按后再按数字）
    Backspace 撤销上一步输入
数字 1-7 与休止符 0 为固定键；数字默认四分音符。
"""
from __future__ import annotations

import json

ENTRY_KEYS_SETTING = "entry/keys"

# (action, 界面名称, 说明, 默认键)
ENTRY_ACTION_SPECS = [
    ("half", "半拍（八分音符）", "先按此键，再按数字 1-7 或 0", "-"),
    ("quarter", "四分之一拍（十六分音符）", "先按此键，再按数字 1-7 或 0", "="),
    ("dot", "增附点时值", "每按一次，给前一个音增加该音基础时值的一半（一个附点的时值）", "Space"),
    ("triplet", "三连音", "把刚输入的最近 3 个音包成三连音", "Ctrl+3"),
    ("quintuplet", "五连音", "把刚输入的最近 5 个音包成五连音", "Ctrl+5"),
    ("septuplet", "七连音", "把刚输入的最近 7 个音包成七连音", "Ctrl+7"),
    ("octave_up", "升高八度", "把前一个音升高八度", "'"),
    ("octave_down", "降低八度", "把前一个音降低八度", ","),
    ("sharp", "升号前缀", "先按此键，再按数字 1-7", "#"),
    ("flat", "降号前缀", "先按此键，再按数字 1-7", "b"),
    ("undo", "撤销上一步", "撤销刚才输入的音符 / 附点 / 连音包裹", "Backspace"),
]

DEFAULT_ENTRY_KEYS = {a: k for a, _lab, _hint, k in ENTRY_ACTION_SPECS}
ENTRY_ACTION_ORDER = [a for a, _lab, _hint, _k in ENTRY_ACTION_SPECS]
ENTRY_ACTION_LABELS = {a: lab for a, lab, _hint, _k in ENTRY_ACTION_SPECS}
ENTRY_ACTION_HINTS = {a: hint for a, _lab, hint, _k in ENTRY_ACTION_SPECS}

# 固定键（不在设置中修改）
FIXED_DIGITS = "1234567"
FIXED_REST = "0"


def normalize_key_token(tok: str) -> str:
    """规整按键文本（去掉首尾空格；单独的 ' ' 视为 Space）。"""
    s = (tok or "").strip()
    if not s:
        return ""
    if s.lower() in ("space", "空格"):
        return "Space"
    if s.lower() in ("backspace", "退格"):
        return "Backspace"
    if len(s) == 1 and s.isalpha() and s.isascii() and s.islower():
        return s
    if s.isascii() and s.isalpha() and len(s) == 1:
        return s.lower()
    return s


def _defaults() -> dict:
    return dict(DEFAULT_ENTRY_KEYS)


def load_entry_keys(settings) -> dict:
    """从 QSettings 读取按键映射；缺失/损坏的条目回退到默认值，并消除重复冲突。"""
    keys = _defaults()
    raw = ""
    try:
        raw = str(settings.value(ENTRY_KEYS_SETTING, "") or "")
    except Exception:
        raw = ""
    loaded: dict = {}
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                for a in ENTRY_ACTION_ORDER:
                    v = obj.get(a)
                    if isinstance(v, str) and normalize_key_token(v):
                        loaded[a] = normalize_key_token(v)
        except Exception:
            loaded = {}
    used: set[str] = set()
    for a in ENTRY_ACTION_ORDER:
        val = loaded.get(a, keys[a])
        # 同一按键只能对应一个动作：冲突时优先保留前面的动作，后者回退默认
        if val.lower() in used or not val:
            val = keys[a]
        if val.lower() in used:
            # 极端情况（两个默认值冲突）仍保留唯一字符串
            val = f"{val} ({a})"
        keys[a] = val
        used.add(val.lower())
    return keys


def save_entry_keys(settings, keys: dict) -> dict:
    """保存按键映射到 QSettings；返回规整后的完整字典。"""
    clean = _defaults()
    for a in ENTRY_ACTION_ORDER:
        v = normalize_key_token(str((keys or {}).get(a, "") or ""))
        if v:
            clean[a] = v
    try:
        settings.setValue(ENTRY_KEYS_SETTING, json.dumps(clean, ensure_ascii=False))
    except Exception:
        pass
    return clean


def key_event_token(event) -> str:
    """把 QKeyEvent 规整成与设置中保存格式一致的按键字符串（如 '3'、'-'、'Space'、'Ctrl+3'）。"""
    try:
        from PySide6.QtCore import Qt
    except Exception:  # pragma: no cover
        return ""
    key = int(event.key())
    mods = event.modifiers()
    ctrl = bool(mods & Qt.ControlModifier)
    alt = bool(mods & Qt.AltModifier)
    meta = bool(mods & Qt.MetaModifier)
    shift = bool(mods & Qt.ShiftModifier)
    special = {
        int(Qt.Key_Space): "Space",
        int(Qt.Key_Backspace): "Backspace",
        int(Qt.Key_Return): "Enter",
        int(Qt.Key_Enter): "Enter",
        int(Qt.Key_Escape): "Esc",
        int(Qt.Key_Tab): "Tab",
        int(Qt.Key_Delete): "Delete",
        int(Qt.Key_Insert): "Insert",
        int(Qt.Key_Home): "Home",
        int(Qt.Key_End): "End",
        int(Qt.Key_PageUp): "PageUp",
        int(Qt.Key_PageDown): "PageDown",
        int(Qt.Key_Up): "Up",
        int(Qt.Key_Down): "Down",
        int(Qt.Key_Left): "Left",
        int(Qt.Key_Right): "Right",
    }
    if not (ctrl or alt or meta):
        # 普通按键：可打印字符优先按实际文本匹配（这样 Shift+3 得到 '#'，Shift+Equals 得到 '+'）
        if key in special and key != int(Qt.Key_Space):
            return special[key]
        try:
            txt = event.text()
        except Exception:
            txt = ""
        if key == int(Qt.Key_Space) or txt == " ":
            return "Space"
        if txt and len(txt) == 1 and txt >= " ":
            if txt.isascii() and txt.isalpha():
                return txt.lower()
            return txt
        if key in special:
            return special[key]
        if 0x30 <= key <= 0x39:
            return chr(key)
        if 0x41 <= key <= 0x5A:
            return chr(key).lower()
        return ""
    # 带 Ctrl / Alt / Meta 的组合键
    parts = []
    if ctrl:
        parts.append("Ctrl")
    if alt:
        parts.append("Alt")
    if meta:
        parts.append("Meta")
    if shift:
        parts.append("Shift")
    name = ""
    if 0x30 <= key <= 0x39:
        name = chr(key)
    elif 0x41 <= key <= 0x5A:
        name = chr(key)
    elif key in special:
        name = special[key]
    else:
        try:
            txt = event.text()
        except Exception:
            txt = ""
        if txt and len(txt) == 1 and txt >= " ":
            name = txt.upper() if txt.isalpha() else txt
        else:
            name = f"Key{key}"
    parts.append(name)
    return "+".join(parts)


def pretty_key(token: str) -> str:
    """设置界面里更易读的按键名称。"""
    s = str(token or "")
    if s == "Space":
        return "空格"
    if s == "Backspace":
        return "退格"
    if s == "Esc":
        return "Esc"
    return s