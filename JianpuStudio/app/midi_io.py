# -*- coding: utf-8 -*-
"""MIDI 文件读写。"""
from __future__ import annotations

from fractions import Fraction

import mido

from .model import Note, Score, Track
from .theory import midi_keysig_for, tonic_from_midi_keysig

TICKS_PER_BEAT = 480


def _fix_name(name: str) -> str:
    """mido 用 latin-1 解码文本；若内容是 GBK 中文则尝试还原。"""
    if not name:
        return name
    try:
        raw = name.encode("latin-1")
    except UnicodeEncodeError:
        return name
    for enc in ("gbk", "utf-8"):
        try:
            fixed = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if any("\u4e00" <= ch <= "\u9fff" for ch in fixed):
            return fixed
    return name


def _to_gbk(name: str) -> str:
    """把文本转成 GBK 可编码的字符（供 meta_charset('gbk') 写出）。"""
    return (name or "").encode("gbk", "replace").decode("gbk")


def load_midi(path: str) -> Score:
    """读取标准 MIDI 文件（Type 0/1），返回 Score。"""
    mid = mido.MidiFile(path)
    tpb = mid.ticks_per_beat or 480
    bpm = None
    ts = None
    keysig = None
    raw_tracks: list[Track] = []

    for tr in mid.tracks:
        name = ""
        program = 0
        channel = None
        has_program = False
        t = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[Note] = []
        for msg in tr:
            t += msg.time
            if msg.type == "track_name":
                if not name:
                    name = _fix_name(msg.name.strip())
            elif msg.type == "set_tempo" and bpm is None:
                bpm = 60_000_000 / msg.tempo
            elif msg.type == "time_signature" and ts is None:
                ts = (msg.numerator, msg.denominator)
            elif msg.type == "key_signature" and keysig is None:
                keysig = msg.key
            elif msg.type == "program_change" and not has_program:
                program = msg.program
                has_program = True
                if channel is None:
                    channel = msg.channel
            elif msg.type == "note_on" and msg.velocity > 0:
                active.setdefault((msg.channel, msg.note), []).append((t, msg.velocity))
                if channel is None:
                    channel = msg.channel
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                lst = active.get((msg.channel, msg.note))
                if lst:
                    st, vel = lst.pop(0)
                    if t > st:
                        notes.append(Note(msg.note, Fraction(st, tpb), Fraction(t - st, tpb), vel))
        if not notes:
            continue
        ch = channel if channel is not None else 0
        is_drum = (ch == 9) or (tr.name and "drum" in tr.name.lower())
        notes.sort(key=lambda n: (n.start, n.pitch))
        if not name:
            name = "鼓组" if is_drum else f"音轨 {len(raw_tracks) + 1}"
        raw_tracks.append(Track(name=name, program=program, notes=notes, is_drum=is_drum,
                                selected=True, channel=ch))

    score = Score()
    if bpm:
        score.bpm = round(float(bpm), 2)
    if ts:
        score.time_num, score.time_den = ts[0], ts[1]
    if keysig:
        score.tonic, score.use_flats = tonic_from_midi_keysig(keysig)
    score.tracks = raw_tracks
    import os
    score.title = os.path.splitext(os.path.basename(path))[0]
    score.author = ""
    return score


def _events_for_notes(notes: list[Note], channel: int) -> list[tuple[int, int, mido.Message]]:
    """生成 (tick, order, message)；同一时刻 note_off 先于 note_on。"""
    events: list[tuple[int, int, mido.Message]] = []
    for n in notes:
        if getattr(n, "grace", False):
            # 倚音：作为紧贴主音之前的极短装饰音演奏（不改变主音拍位）
            main_tick = max(0, int(round(n.start * TICKS_PER_BEAT)))
            gdur = max(12, TICKS_PER_BEAT // 32)
            if main_tick > 0:
                st = max(0, main_tick - gdur)
                en = max(st + 1, main_tick)
            else:
                st, en = 0, gdur
        else:
            st = max(0, int(round(n.start * TICKS_PER_BEAT)))
            en = max(st + 1, int(round(n.end * TICKS_PER_BEAT)))
        vel = max(1, min(127, int(n.velocity or 80)))
        events.append((en, 0, mido.Message("note_off", channel=channel, note=n.pitch, velocity=0)))
        events.append((st, 1, mido.Message("note_on", channel=channel, note=n.pitch, velocity=vel)))
    events.sort(key=lambda e: (e[0], e[1]))
    return events


def _channel_plan(tracks: list[Track]) -> list[int]:
    """给每个音轨分配通道：打击乐固定 9，其余用 0-15 中非 9 的通道轮转。"""
    melodic = [c for c in range(16) if c != 9]
    out, k = [], 0
    for t in tracks:
        if t.is_drum:
            out.append(9)
        else:
            out.append(melodic[k % len(melodic)])
            k += 1
    return out


def export_midi(score: Score, path: str, mode: str = "multi", selected_only: bool = True) -> None:
    """导出 MIDI。mode='multi' 多轨（Type 1），mode='single' 合并单轨（Type 0 风格）。"""
    tracks = [t for t in score.tracks if t.notes and (t.selected or not selected_only)]
    if selected_only:
        tracks = [t for t in tracks if t.selected]
    if not tracks:
        raise ValueError("没有可导出的音轨，请先勾选至少一条音轨。")

    mid = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    meta = mido.MidiTrack()
    mid.tracks.append(meta)
    meta.append(mido.MetaMessage("track_name", name=_to_gbk(score.title or "Score"), time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(score.bpm), time=0))
    meta.append(mido.MetaMessage("time_signature", numerator=score.time_num,
                                 denominator=score.time_den, time=0))
    meta.append(mido.MetaMessage("key_signature", key=midi_keysig_for(score.tonic, score.use_flats), time=0))

    if mode == "single":
        notes: list[Note] = []
        for t in tracks:
            notes.extend(t.notes)
        first = tracks[0]
        ch = 9 if first.is_drum and all(t.is_drum for t in tracks) else 0
        mt = mido.MidiTrack()
        mid.tracks.append(mt)
        mt.append(mido.MetaMessage("track_name", name=_to_gbk("合并声部"), time=0))
        mt.append(mido.Message("program_change", channel=ch, program=first.program, time=0))
        last_tick = 0
        for tick, _order, msg in _events_for_notes(notes, ch):
            msg.time = tick - last_tick
            mt.append(msg)
            last_tick = tick
    else:
        channels = _channel_plan(tracks)
        for tr, ch in zip(tracks, channels):
            mt = mido.MidiTrack()
            mid.tracks.append(mt)
            mt.append(mido.MetaMessage("track_name", name=_to_gbk(tr.name), time=0))
            mt.append(mido.Message("program_change", channel=ch, program=0 if tr.is_drum else tr.program, time=0))
            last_tick = 0
            for tick, _order, msg in _events_for_notes(tr.notes, ch):
                msg.time = tick - last_tick
                mt.append(msg)
                last_tick = tick

    mid.charset = "gbk"   # 让中文曲名/音轨名按 GBK 写出
    mid.save(path)