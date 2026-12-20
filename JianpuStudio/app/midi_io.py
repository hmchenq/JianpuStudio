# -*- coding: utf-8 -*-
"""MIDI 文件读写。"""
from __future__ import annotations

from fractions import Fraction

import mido

from .model import Note, Score, Track, resolve_instrument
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
                                selected=True, channel=ch,
                                instrument_mode=("gm" if has_program else "auto")))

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
    """给每个音轨分配通道：打击乐固定 9；指定了通道(0-15)的音轨优先使用指定值；
    其余音轨用尚未占用的非 9 通道轮转，避免互相抢占通道。"""
    explicit: dict[int, int] = {}
    used: set[int] = set()
    for i, t in enumerate(tracks):
        if t.is_drum:
            continue
        try:
            ch = int(getattr(t, "midi_channel", -1))
        except Exception:
            ch = -1
        if 0 <= ch <= 15:
            explicit[i] = ch
            used.add(ch)
    melodic = [c for c in range(16) if c != 9 and c not in used]
    out: list[int] = []
    k = 0
    for i, t in enumerate(tracks):
        if t.is_drum:
            out.append(9)
        elif i in explicit:
            out.append(explicit[i])
        else:
            if melodic:
                out.append(melodic[k % len(melodic)])
            else:
                out.append(i % 16)
            k += 1
    return out


def _append_bank_program(mt: mido.MidiTrack, ch: int, res: dict) -> None:
    """写入可选的 Bank Select（CC0/CC32）+ Program Change。"""
    if res.get("bank_msb", -1) is not None and int(res.get("bank_msb", -1)) >= 0:
        mt.append(mido.Message("control_change", channel=ch, control=0,
                               value=max(0, min(127, int(res["bank_msb"]))), time=0))
    if res.get("bank_lsb", -1) is not None and int(res.get("bank_lsb", -1)) >= 0:
        mt.append(mido.Message("control_change", channel=ch, control=32,
                               value=max(0, min(127, int(res["bank_lsb"]))), time=0))
    mt.append(mido.Message("program_change", channel=ch,
                           program=max(0, min(127, int(res.get("program", 0) or 0))), time=0))


def _track_events_from_plan(plan, ti: int, channel: int, include_lyrics: bool = True):
    """把 PerformancePlan 中某音轨的实际演奏音符与歌词转成 (tick, order, message) 事件。"""
    events: list[tuple[int, int, int, mido.Message]] = []
    seq = 0
    for pn in plan.notes_by_track.get(ti, []):
        st = max(0, int(pn["start"]))
        en = max(st + 1, int(pn["end"]))
        vel = max(1, min(127, int(pn["vel"] or 80)))
        events.append((st, 2, seq, mido.Message("note_on", channel=channel, note=int(pn["pitch"]) & 0x7F,
                                                velocity=vel))); seq += 1
        events.append((en, 0, seq, mido.Message("note_off", channel=channel, note=int(pn["pitch"]) & 0x7F,
                                                velocity=0))); seq += 1
    if include_lyrics:
        for tick, word, _verse in plan.lyrics_by_track.get(ti, []):
            if word:
                events.append((max(0, int(tick)), 1, seq,
                               mido.MetaMessage("lyrics", text=_to_gbk(word), time=0))); seq += 1
    events.sort(key=lambda e: (e[0], e[1], e[2]))
    return events


def export_midi(score: Score, path: str, mode: str = "multi", selected_only: bool = True,
                custom_library: list | None = None) -> None:
    """导出 MIDI。mode='multi' / 'choir' / 'score' 多轨（Type 1），mode='single' 合并单轨。

    v2.7.5：实际演奏计划（PerformancePlan）参与导出——反复/房子按实际演奏展开，
    逐小节速度变化与转调写入 meta 事件，力度/渐强渐弱/重音/延长/换气/装饰音体现在音符力度与时值；
    每轨全部歌词通道以标准 MIDI Lyric meta 事件写入对应音轨。仍遵循每轨 GM / 自定义音色库 / 通道设置。"""
    from .performance import build_performance
    tracks = [t for t in score.tracks if t.notes and (t.selected or not selected_only)]
    if selected_only:
        tracks = [t for t in tracks if t.selected]
    if not tracks:
        raise ValueError("没有可导出的音轨，请先勾选至少一条音轨。")

    plan = build_performance(score, tracks)
    def _si(tr):
        try:
            return next(k for k, x in enumerate(score.tracks) if x is tr)
        except StopIteration:
            return -1

    mid = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    meta = mido.MidiTrack()
    mid.tracks.append(meta)
    meta_events: list[tuple[int, int, mido.MetaMessage]] = [
        (0, 0, mido.MetaMessage("track_name", name=_to_gbk(score.title or "Score"), time=0)),
        (0, 1, mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(plan.initial_bpm), time=0)),
        (0, 2, mido.MetaMessage("time_signature", numerator=score.time_num,
                                denominator=score.time_den, time=0)),
        (0, 3, mido.MetaMessage("key_signature", key=midi_keysig_for(score.tonic, score.use_flats), time=0)),
    ]
    for tick, bpm in plan.tempo_marks:
        if int(tick) > 0:
            meta_events.append((int(tick), 1, mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(float(bpm)), time=0)))
    for tick, tonic, flats in plan.key_marks:
        meta_events.append((max(0, int(tick)), 3,
                            mido.MetaMessage("key_signature", key=midi_keysig_for(tonic, flats), time=0)))
    meta_events.sort(key=lambda e: (e[0], e[1]))
    last_tick = 0
    for tick, _ord, msg in meta_events:
        msg.time = max(0, tick - last_tick)
        meta.append(msg)
        last_tick = max(last_tick, tick)

    if mode == "single":
        first = tracks[0]
        ch = 9 if first.is_drum and all(t.is_drum for t in tracks) else 0
        res = resolve_instrument(first, custom_library)
        mt = mido.MidiTrack()
        mid.tracks.append(mt)
        mt.append(mido.MetaMessage("track_name", name=_to_gbk("合并声部"), time=0))
        if ch == 9:
            mt.append(mido.Message("program_change", channel=ch,
                                   program=max(0, min(127, int(first.program or 0))), time=0))
        elif res.get("send_program"):
            _append_bank_program(mt, ch, res)
        else:
            mt.append(mido.Message("program_change", channel=ch,
                                   program=max(0, min(127, int(first.program or 0))), time=0))
        combined = []
        for tr in tracks:
            combined.extend(_track_events_from_plan(plan, _si(tr), ch, include_lyrics=True))
        combined.sort(key=lambda e: (e[0], e[1], e[2]))
        last_tick = 0
        for tick, _order, _seq, msg in combined:
            msg.time = max(0, tick - last_tick)
            mt.append(msg)
            last_tick = max(last_tick, tick)
    else:
        channels = _channel_plan(tracks)
        for tr, ch in zip(tracks, channels):
            mt = mido.MidiTrack()
            mid.tracks.append(mt)
            mt.append(mido.MetaMessage("track_name", name=_to_gbk(tr.name), time=0))
            if tr.is_drum:
                mt.append(mido.Message("program_change", channel=9, program=0, time=0))
            else:
                res = resolve_instrument(tr, custom_library)
                if res.get("send_program"):
                    _append_bank_program(mt, ch, res)
                else:
                    # “跟随音源”：实时播放不发 Program Change；导出到通用 MIDI 文件时
                    # 沿用音轨的基准 program（新轨默认 0=钢琴）并省略 Bank Select，保证可直接播放。
                    mt.append(mido.Message("program_change", channel=ch,
                                           program=max(0, min(127, int(tr.program or 0))), time=0))
            last_tick = 0
            for tick, _order, _seq, msg in _track_events_from_plan(plan, _si(tr), ch, include_lyrics=True):
                msg.time = max(0, tick - last_tick)
                mt.append(msg)
                last_tick = max(last_tick, tick)

    mid.charset = "gbk"   # 让中文曲名/音轨名/歌词按 GBK 写出
    mid.save(path)