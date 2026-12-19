# -*- coding: utf-8 -*-
"""基于 Windows 内置 GS Wavetable 合成器（winmm midiOut）的播放引擎，无需任何额外音源文件。"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from fractions import Fraction
from typing import Optional

from .midi_io import _channel_plan
from .model import Score


class MIDIOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32), ("wTechnology", wintypes.WORD), ("wVoices", wintypes.WORD),
        ("wNotes", wintypes.WORD), ("wChannelMask", wintypes.WORD), ("dwSupport", wintypes.DWORD),
    ]


MIDI_MAPPER = 0xFFFFFFFF


class MidiOut:
    """对 winmm midiOut* 系列 API 的轻量封装。"""

    def __init__(self):
        self.winmm = ctypes.WinDLL("winmm")
        self.winmm.midiOutGetNumDevs.restype = wintypes.UINT
        self.winmm.midiOutOpen.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p,
                                           ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint]
        self.winmm.midiOutOpen.restype = wintypes.UINT
        self.winmm.midiOutClose.argtypes = [wintypes.HANDLE]
        self.winmm.midiOutClose.restype = wintypes.UINT
        self.winmm.midiOutShortMsg.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.winmm.midiOutShortMsg.restype = wintypes.UINT
        self.handle: Optional[int] = None
        self.device_id: int = -1
        self._timer_active = False

    # -------------------------------------------------------------- 设备
    def list_devices(self) -> list[tuple[int, str]]:
        """返回 [(设备号, 名称)]；设备号 -1 表示系统默认映射器。"""
        out: list[tuple[int, str]] = []
        try:
            caps = MIDIOUTCAPSW()
            if self.winmm.midiOutGetDevCapsW(ctypes.c_void_p(MIDI_MAPPER), ctypes.byref(caps),
                                             ctypes.sizeof(caps)) == 0:
                out.append((-1, f"系统默认 · {caps.szPname}"))
        except Exception:
            pass
        n = int(self.winmm.midiOutGetNumDevs())
        for i in range(n):
            caps = MIDIOUTCAPSW()
            if self.winmm.midiOutGetDevCapsW(ctypes.c_void_p(i), ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append((i, caps.szPname))
        return out

    def open(self, device_id: int = -1) -> None:
        self.close()
        handle = wintypes.HANDLE()
        dev = MIDI_MAPPER if device_id is None or device_id < 0 else device_id
        rc = self.winmm.midiOutOpen(ctypes.byref(handle), ctypes.c_void_p(dev), 0, 0, 0)
        if rc != 0:
            raise RuntimeError(f"无法打开 MIDI 输出设备（错误码 {rc}），请确认系统已启用 Microsoft GS Wavetable Synth。")
        self.handle = handle.value
        self.device_id = device_id
        # 提升定时器精度，让音符起落更跟手
        try:
            self.winmm.timeBeginPeriod(1)
            self._timer_active = True
        except Exception:
            pass
        # 初始化为 GM 状态：关闭延音、重置控制器
        for ch in range(16):
            self.raw(0xB0 | ch, 123, 0)
            self.raw(0xB0 | ch, 120, 0)
            self.raw(0xB0 | ch, 64, 0)
            self.raw(0xB0 | ch, 121, 0)
            self.raw(0xB0 | ch, 7, 110)
            self.raw(0xB0 | ch, 10, 64)
            self.raw(0xB0 | ch, 91, 36)

    def close(self) -> None:
        if self.handle is not None:
            try:
                self.silence()
                self.winmm.midiOutClose(wintypes.HANDLE(self.handle))
            except Exception:
                pass
            self.handle = None
        if self._timer_active:
            try:
                self.winmm.timeEndPeriod(1)
            except Exception:
                pass
            self._timer_active = False

    # -------------------------------------------------------------- 发送
    def raw(self, status: int, d1: int = 0, d2: int = 0) -> None:
        if self.handle is None:
            return
        msg = (status & 0xFF) | ((d1 & 0x7F) << 8) | ((d2 & 0x7F) << 16)
        self.winmm.midiOutShortMsg(wintypes.HANDLE(self.handle), wintypes.DWORD(msg))

    def silence(self) -> None:
        for ch in range(16):
            self.raw(0xB0 | ch, 64, 0)
            self.raw(0xB0 | ch, 123, 0)
            self.raw(0xB0 | ch, 120, 0)


class PlaybackEngine:
    """把 Score 编排成 MIDI 事件流，在后台线程里按时间发送到系统音源。"""

    def __init__(self):
        self.midi = MidiOut()
        self.device_id: int = -1
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._playing = False
        self._lock = threading.Lock()
        self.start_beat: float = 0.0
        self.bpm: float = 96.0
        self.total_beats: float = 0.0
        self._t0: float = 0.0
        self._channels: dict[int, int] = {}

    # -------------------------------------------------------------- 状态
    @property
    def playing(self) -> bool:
        return self._playing

    def current_beat(self) -> Optional[float]:
        if not self._playing:
            return None
        el = time.perf_counter() - self._t0
        return self.start_beat + el * self.bpm / 60.0

    # -------------------------------------------------------------- 事件编排
    def build_events(self, score: Score, from_beat: float = 0.0):
        """返回 (events, total_beats)。events: [(time_sec, order, status, d1, d2)]。"""
        tracks = [t for t in score.tracks if t.selected and not t.muted and t.notes]
        if not tracks:
            return [], 0.0
        channels = _channel_plan(tracks)
        self._channels = {id(t): ch for t, ch in zip(tracks, channels)}
        bpm = max(20.0, float(score.bpm or 96.0))
        spb = 60.0 / bpm
        fb = float(from_beat)
        setup: list[tuple[float, int, int, int, int]] = []
        notes_ev: list[tuple[float, int, int, int, int]] = []
        end_beat = fb
        for t, ch in zip(tracks, channels):
            if not t.is_drum:
                setup.append((0.0, 1, 0xC0 | ch, t.program & 0x7F, 0))
            for n in t.notes:
                if getattr(n, "grace", False):
                    # 倚音：紧贴主音之前的极短装饰音
                    main_b = float(n.start)
                    if main_b > 0.08:
                        st, en = main_b - 0.08, main_b
                    else:
                        st, en = 0.0, 0.08
                    end_beat = max(end_beat, main_b)
                else:
                    st = float(n.start)
                    en = float(n.end)
                if en <= fb:
                    continue
                if st < fb:
                    st = fb
                vel = max(1, min(127, int(n.velocity or 80)))
                t_on = max(0.0, (st - fb) * spb)
                t_off = max(t_on + 0.02, (en - fb) * spb)
                notes_ev.append((t_on, 2, 0x90 | ch, n.pitch & 0x7F, vel))
                notes_ev.append((t_off, 0, 0x80 | ch, n.pitch & 0x7F, 0))
                end_beat = max(end_beat, en)
        events = setup + notes_ev
        events.sort(key=lambda e: (e[0], e[1]))
        return events, float(end_beat)

    # -------------------------------------------------------------- 播放控制
    def _ensure_open(self):
        if self.midi.handle is None:
            self.midi.open(self.device_id)

    def play(self, score: Score, from_beat: float = 0.0) -> bool:
        self.stop()
        events, end_beat = self.build_events(score, from_beat)
        if not events:
            return False
        self._ensure_open()
        self.midi.silence()
        self.start_beat = float(from_beat)
        self.bpm = max(20.0, float(score.bpm or 96.0))
        self.total_beats = end_beat
        total_sec = max(0.05, (end_beat - self.start_beat) * 60.0 / self.bpm)
        self._stop.clear()
        self._t0 = time.perf_counter()
        self._playing = True
        self._thread = threading.Thread(target=self._run, args=(events, total_sec), daemon=True)
        self._thread.start()
        return True

    def _run(self, events, total_sec: float):
        t0 = self._t0
        idx = 0
        n = len(events)
        try:
            while not self._stop.is_set():
                now = time.perf_counter() - t0
                while idx < n and events[idx][0] <= now + 0.0005:
                    _t, _o, st, d1, d2 = events[idx]
                    self.midi.raw(st, d1, d2)
                    idx += 1
                if idx >= n and now >= total_sec:
                    break
                nxt = events[idx][0] if idx < n else total_sec
                wait = nxt - (time.perf_counter() - t0)
                if wait > 0.0015:
                    self._stop.wait(min(wait - 0.0005, 0.05))
                elif wait > 0:
                    time.sleep(0.0006)
        finally:
            try:
                self.midi.silence()
            except Exception:
                pass
            self._playing = False

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.8)
        self._thread = None
        self._playing = False
        try:
            if self.midi.handle is not None:
                self.midi.silence()
        except Exception:
            pass

    def close(self):
        self.stop()
        try:
            self.midi.close()
        except Exception:
            pass

    # -------------------------------------------------------------- 单音试听（界面点击音轨/音符时可用）
    def preview_note(self, program: int, pitch: int, velocity: int = 96, duration: float = 0.35,
                     is_drum: bool = False):
        try:
            self._ensure_open()
        except Exception:
            return
        ch = 9 if is_drum else 0
        if not is_drum:
            self.midi.raw(0xC0 | ch, program & 0x7F, 0)
        self.midi.raw(0x90 | ch, pitch, velocity)
        threading.Timer(duration, lambda: self.midi.raw(0x80 | ch, pitch, 0)).start()

    # -------------------------------------------------------------- 实时发声（MIDI 键盘监听/录制试听用）
    LIVE_CHANNEL = 15

    def live_note_on(self, pitch: int, velocity: int = 96, program: int = 0) -> None:
        try:
            self._ensure_open()
        except Exception:
            return
        ch = self.LIVE_CHANNEL
        self.midi.raw(0xC0 | ch, int(program or 0) & 0x7F, 0)
        self.midi.raw(0x90 | ch, int(pitch) & 0x7F, max(1, min(127, int(velocity or 96))))

    def live_note_off(self, pitch: int) -> None:
        try:
            if self.midi.handle is not None:
                self.midi.raw(0x80 | self.LIVE_CHANNEL, int(pitch) & 0x7F, 0)
        except Exception:
            pass


# ----------------------------------------------------------------------------- MIDI 输入（winmm midiIn）
class MIDIINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32), ("dwSupport", wintypes.DWORD),
    ]


class MidiIn:
    """Windows 内置 winmm midiIn 输入封装（无需额外驱动/依赖），用于监听 MIDI 键盘。"""

    CALLBACK_FUNCTION = 0x00030000

    def __init__(self):
        import queue
        self._queue: "queue.Queue" = queue.Queue()
        self.handle: Optional[int] = None
        self.winmm = None
        self._cb = None
        try:
            self.winmm = ctypes.WinDLL("winmm")
            self.winmm.midiInGetNumDevs.restype = wintypes.UINT
            self.winmm.midiInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_uint]
            self.winmm.midiInGetDevCapsW.restype = wintypes.UINT
            self.winmm.midiInOpen.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.c_uint, ctypes.c_void_p,
                                              ctypes.c_size_t, ctypes.c_uint]
            self.winmm.midiInOpen.restype = wintypes.UINT
            self.winmm.midiInStart.argtypes = [wintypes.HANDLE]
            self.winmm.midiInStart.restype = wintypes.UINT
            self.winmm.midiInStop.argtypes = [wintypes.HANDLE]
            self.winmm.midiInStop.restype = wintypes.UINT
            self.winmm.midiInClose.argtypes = [wintypes.HANDLE]
            self.winmm.midiInClose.restype = wintypes.UINT
            self.winmm.midiInReset.argtypes = [wintypes.HANDLE]
            self.winmm.midiInReset.restype = wintypes.UINT
        except Exception:
            self.winmm = None
        self._proc_type = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint,
                                             ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t)

    def list_devices(self) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        if self.winmm is None:
            return out
        try:
            n = int(self.winmm.midiInGetNumDevs())
            for i in range(n):
                caps = MIDIINCAPSW()
                if self.winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                    out.append((i, caps.szPname.strip() or f"MIDI 输入设备 {i + 1}"))
        except Exception:
            pass
        return out

    def _on_msg(self, _handle, _msg, _inst, param1, _param2):
        try:
            data = int(param1)
            status = data & 0xF0
            ch = data & 0x0F
            if status in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                d1 = (data >> 8) & 0x7F
                d2 = (data >> 16) & 0x7F
                if status == 0x90 and d2 > 0:
                    self._queue.put(("note_on", d1, d2, ch, time.perf_counter()))
                elif status == 0x80 or (status == 0x90 and d2 == 0):
                    self._queue.put(("note_off", d1, 0, ch, time.perf_counter()))
                elif status == 0xB0 and d1 == 123:
                    # 全部音符关闭
                    self._queue.put(("all_off", 0, 0, ch, time.perf_counter()))
        except Exception:
            pass

    def open(self, device_id: int) -> bool:
        self.close()
        if self.winmm is None:
            return False
        try:
            handle = wintypes.HANDLE()
            self._cb = self._proc_type(self._on_msg)
            rc = self.winmm.midiInOpen(ctypes.byref(handle), int(device_id),
                                       ctypes.cast(self._cb, ctypes.c_void_p), 0, self.CALLBACK_FUNCTION)
            if rc != 0:
                self._cb = None
                return False
            self.handle = handle.value
            rc = self.winmm.midiInStart(wintypes.HANDLE(self.handle))
            if rc != 0:
                self.close()
                return False
            return True
        except Exception:
            self._cb = None
            self.handle = None
            return False

    def close(self) -> None:
        if self.handle is not None and self.winmm is not None:
            try:
                self.winmm.midiInStop(wintypes.HANDLE(self.handle))
                self.winmm.midiInReset(wintypes.HANDLE(self.handle))
                self.winmm.midiInClose(wintypes.HANDLE(self.handle))
            except Exception:
                pass
        self.handle = None
        self._cb = None

    def poll(self) -> list[tuple]:
        out = []
        try:
            while True:
                out.append(self._queue.get_nowait())
        except Exception:
            pass
        return out