# -*- coding: utf-8 -*-
"""图片识谱的公共数据结构与工具。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RecognizeResult:
    title: str = ""
    author: str = ""
    key_text: str = "1=C"
    time_text: str = "4/4"
    bpm: float | None = None
    body_lines: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    raw_text: str = ""
    engine: str = "local"          # local | api
    debug: dict = field(default_factory=dict)

    def to_dsl(self) -> str:
        lines = []
        if self.title:
            lines.append(f"标题: {self.title}")
        if self.author:
            lines.append(f"作者: {self.author}")
        lines.append(f"调号: {self.key_text or '1=C'}")
        lines.append(f"拍号: {self.time_text or '4/4'}")
        if self.bpm:
            lines.append(f"速度: {self.bpm:g}")
        lines.append("")
        for ln in self.body_lines:
            ln = ln.strip()
            if ln:
                lines.append(ln)
        return "\n".join(lines).rstrip() + "\n"


# 简谱正文里允许出现的字符（用于区分“谱面行”和“文字行”）
_NOTATION_CHARS = set("0123456789#b ,'._~-|[]")


def looks_like_notation_text(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if any("\u4e00" <= ch <= "\u9fff" for ch in s):
        return False
    if any(ch in "=＝/／:：" for ch in s):
        return False
    return all(ch in _NOTATION_CHARS for ch in s)