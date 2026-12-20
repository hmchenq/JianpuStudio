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
from .model import Score, resolve_instrument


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
        # v2.7.4：按音轨“端口”设置打开的额外 MIDI 输出设备（默认端口复用 self.midi）；
        # 自定义音色库由主窗口在启动/保存设置时同步到这里，供播放/试听/导出解析音色。
        self._extra_midis: dict[str, MidiOut] = {}
        self._port_handles: dict[str, MidiOut] = {}
        self.custom_instruments: list = []
        self.port_warnings: list[str] = []

    # -------------------------------------------------------------- 状态
    @property
    def playing(self) -> bool:
        return self._playing

    def current_elapsed(self) -> Optional[float]:
        """当前演奏时间（秒，从 0 起计）。"""
        if not self._playing:
            return None
        return float(getattr(self, "_play_base_sec", 0.0)) + (time.perf_counter() - self._t0)

    def current_beat(self) -> Optional[float]:
        if not self._playing:
            return None
        plan = getattr(self, "plan", None)
        el = self.current_elapsed()
        if plan is not None and getattr(plan, "measures", None):
            return plan.beat_at_time(el)
        return self.start_beat + (el or 0.0) * self.bpm / 60.0

    # -------------------------------------------------------------- 事件编排
    @staticmethod
    def _channel_mapping(tracks):
        ports = [str(getattr(t, "midi_port", "") or "").strip() for t in tracks]
        channel_by_id: dict[int, int] = {}
        for pk in dict.fromkeys(ports):
            idxs = [i for i, p in enumerate(ports) if p == pk]
            sub = [tracks[i] for i in idxs]
            chans = _channel_plan(sub)
            for i, ch in zip(idxs, chans):
                channel_by_id[id(tracks[i])] = ch
        return ports, channel_by_id

    def _setup_events(self, tracks, ports, channel_by_id):
        setup: list[tuple] = []
        for t, port in zip(tracks, ports):
            ch = channel_by_id.get(id(t), 0)
            if not t.is_drum:
                res = resolve_instrument(t, self.custom_instruments)
                if res.get("send_program"):
                    bmsb = int(res.get("bank_msb", -1))
                    blsb = int(res.get("bank_lsb", -1))
                    if bmsb >= 0:
                        setup.append((0.0, 1, port, 0xB0 | ch, 0, max(0, min(127, bmsb))))
                    if blsb >= 0:
                        setup.append((0.0, 1, port, 0xB0 | ch, 32, max(0, min(127, blsb))))
                    setup.append((0.0, 1, port, 0xC0 | ch,
                                  max(0, min(127, int(res.get("program", 0) or 0))), 0))
        return setup

    def _events_from_plan(self, score: Score, plan, tracks, ports, channel_by_id, from_sec: float = 0.0):
        """把演奏计划（含反复展开、装饰音、力度/延长/换气）转成相对 from_sec 的 MIDI 事件。"""
        setup = self._setup_events(tracks, ports, channel_by_id)
        notes_ev: list[tuple] = []
        for t, port in zip(tracks, ports):
            try:
                ti = next(k for k, x in enumerate(score.tracks) if x is t)
            except StopIteration:
                ti = -1
            ch = channel_by_id.get(id(t), 0)
            for pn in plan.notes_by_track.get(ti, []):
                st_sec = plan.tick_to_sec(pn["start"])
                en_sec = plan.tick_to_sec(pn["end"])
                if en_sec <= from_sec + 1e-6:
                    continue
                if st_sec < from_sec:
                    st_sec = from_sec
                t_on = max(0.0, st_sec - from_sec)
                t_off = max(t_on + 0.015, en_sec - from_sec)
                pitch = int(pn["pitch"]) & 0x7F
                vel = max(1, min(127, int(pn["vel"] or 80)))
                notes_ev.append((t_on, 2, port, 0x90 | ch, pitch, vel))
                notes_ev.append((t_off, 0, port, 0x80 | ch, pitch, 0))
        events = setup + notes_ev
        events.sort(key=lambda e: (e[0], e[1]))
        return events

    def build_events(self, score: Score, from_beat: float = 0.0):
        """返回 (events, total_beats)。events: [(time_sec, order, port, status, d1, d2)]。

        v2.7.5：事件由 PerformancePlan 生成——反复/房子已展开，速度变化按小节生效，
        力度/渐强渐弱、重音、延长记号、换气与装饰音均作用于实际发声；
        每个音轨仍支持独立端口、显式通道、GM/自定义音色。"""
        from .performance import build_performance
        tracks = [t for t in score.tracks if t.selected and not t.muted and t.notes]
        if not tracks:
            return [], 0.0
        ports, channel_by_id = self._channel_mapping(tracks)
        self._channels = {id(t): channel_by_id.get(id(t), 0) for t in tracks}
        plan = build_performance(score, tracks)
        self.plan = plan
        from_sec = 0.0
        if from_beat and from_beat > 0 and plan.measures:
            from_sec = plan.first_time_for_beat(float(from_beat))
        events = self._events_from_plan(score, plan, tracks, ports, channel_by_id, from_sec)
        return events, float(score.total_beats)

    # -------------------------------------------------------------- 多端口辅助
    @staticmethod
    def _match_device(port: str, devs: list[tuple[int, str]]) -> Optional[int]:
        key = str(port or "").strip()
        if not key:
            return None
        for did, name in devs:
            if name == key:
                return did
        for did, name in devs:
            base = name.split(" · ")[-1].strip()
            if base == key or name.endswith(key):
                return did
        return None

    def _close_extra_ports(self) -> None:
        handles = list(self._extra_midis.values())
        self._extra_midis.clear()
        self._port_handles.clear()
        for mo in handles:
            try:
                mo.close()
            except Exception:
                pass

    def _open_port(self, port: str) -> MidiOut:
        """解析并打开指定名称的 MIDI 输出端口；空名/找不到/打开失败时回退到主输出。"""
        key = str(port or "").strip()
        if not key:
            return self.midi
        if key in self._port_handles:
            return self._port_handles[key]
        try:
            devs = self.midi.list_devices()
        except Exception:
            devs = []
        did = self._match_device(key, devs)
        if did is None or int(did) == int(self.device_id):
            if key not in self.port_warnings and did is None:
                self.port_warnings.append(f"未找到 MIDI 端口「{key}」，已改用当前默认输出")
            self._port_handles[key] = self.midi
            return self.midi
        mo = MidiOut()
        try:
            mo.open(int(did))
        except Exception:
            if key not in self.port_warnings:
                self.port_warnings.append(f"无法打开 MIDI 端口「{key}」，已改用当前默认输出")
            self._port_handles[key] = self.midi
            return self.midi
        self._extra_midis[key] = mo
        self._port_handles[key] = mo
        return mo

    def _prepare_ports(self, events) -> None:
        self._close_extra_ports()
        self.port_warnings = []
        for e in events:
            port = e[2] if len(e) > 2 else ""
            if port and port not in self._port_handles:
                self._open_port(port)

    # -------------------------------------------------------------- 播放控制
    def _ensure_open(self):
        if self.midi.handle is None:
            self.midi.open(self.device_id)

    def play(self, score: Score, from_beat: float = 0.0, from_sec: Optional[float] = None) -> bool:
        """从指定演奏时间（秒）或源拍位开始播放（含反复展开/变速/装饰音/力度）。"""
        from .performance import build_performance
        self.stop()
        tracks = [t for t in score.tracks if t.selected and not t.muted and t.notes]
        if not tracks:
            return False
        ports, channel_by_id = self._channel_mapping(tracks)
        self._channels = {id(t): channel_by_id.get(id(t), 0) for t in tracks}
        plan = build_performance(score, tracks)
        self.plan = plan
        if not plan.measures:
            return False
        if from_sec is None:
            from_sec = plan.first_time_for_beat(float(from_beat)) if from_beat and from_beat > 0 else 0.0
        from_sec = max(0.0, min(float(from_sec), plan.total_sec))
        events = self._events_from_plan(score, plan, tracks, ports, channel_by_id, from_sec)
        if not any((e[3] & 0xF0) == 0x90 for e in events):
            return False
        self._ensure_open()
        self.midi.silence()
        self._prepare_ports(events)
        for mo in self._extra_midis.values():
            try:
                mo.silence()
            except Exception:
                pass
        self.start_beat = 0.0
        self.bpm = plan.initial_bpm
        self.total_beats = float(score.total_beats)
        self._play_base_sec = from_sec
        self._total_sec = plan.total_sec
        total_sec = max(0.05, plan.total_sec - from_sec)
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
                    _t, _o, port, st, d1, d2 = events[idx]
                    out = self._port_handles.get(port, self.midi) if port else self.midi
                    out.raw(st, d1, d2)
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
            for mo in list(self._extra_midis.values()):
                try:
                    mo.silence()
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
        for mo in list(self._extra_midis.values()):
            try:
                mo.silence()
            except Exception:
                pass

    def close(self):
        self.stop()
        self._close_extra_ports()
        try:
            self.midi.close()
        except Exception:
            pass

    # -------------------------------------------------------------- 单音试听（界面点击音轨/音符时可用）
    def preview_note(self, program: int, pitch: int, velocity: int = 96, duration: float = 0.35,
                     is_drum: bool = False, *, send_program: bool = True,
                     bank_msb: int = -1, bank_lsb: int = -1, port: str = "",
                     channel: Optional[int] = None):
        try:
            self._ensure_open()
        except Exception:
            return
        out = self._open_port(port)
        ch = (9 if is_drum else 0) if channel is None else max(0, min(15, int(channel)))
        if not is_drum and send_program:
            if int(bank_msb) >= 0:
                out.raw(0xB0 | ch, 0, max(0, min(127, int(bank_msb))))
            if int(bank_lsb) >= 0:
                out.raw(0xB0 | ch, 32, max(0, min(127, int(bank_lsb))))
            out.raw(0xC0 | ch, int(program or 0) & 0x7F, 0)
        out.raw(0x90 | ch, int(pitch) & 0x7F, max(1, min(127, int(velocity or 96))))
        threading.Timer(duration, lambda: out.raw(0x80 | ch, int(pitch) & 0x7F, 0)).start()

    # -------------------------------------------------------------- 实时发声（MIDI 键盘监听/录制试听用）
    LIVE_CHANNEL = 15

    def live_note_on(self, pitch: int, velocity: int = 96, program: int = 0, *,
                     send_program: bool = True, bank_msb: int = -1, bank_lsb: int = -1,
                     port: str = "", channel: Optional[int] = None) -> None:
        try:
            self._ensure_open()
        except Exception:
            return
        out = self._open_port(port)
        ch = self.LIVE_CHANNEL if channel is None else max(0, min(15, int(channel)))
        if send_program:
            if int(bank_msb) >= 0:
                out.raw(0xB0 | ch, 0, max(0, min(127, int(bank_msb))))
            if int(bank_lsb) >= 0:
                out.raw(0xB0 | ch, 32, max(0, min(127, int(bank_lsb))))
            out.raw(0xC0 | ch, int(program or 0) & 0x7F, 0)
        out.raw(0x90 | ch, int(pitch) & 0x7F, max(1, min(127, int(velocity or 96))))
        self._live_ch = ch
        self._live_port = str(port or "")

    def live_note_off(self, pitch: int) -> None:
        try:
            ch = int(getattr(self, "_live_ch", self.LIVE_CHANNEL))
            port = getattr(self, "_live_port", "")
            out = self._port_handles.get(port, self.midi) if port else self.midi
            if out.handle is not None:
                out.raw(0x80 | ch, int(pitch) & 0x7F, 0)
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