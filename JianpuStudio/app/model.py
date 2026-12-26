# -*- coding: utf-8 -*-
"""核心数据模型：音符、音轨、乐谱。"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

# 曲速文字描述预设：选择文字描述时表头只显示文字（不显示 ♩=），播放按建议 BPM 进行。
TEMPO_TEXT_PRESETS = {
    "庄严的慢板": 54.0,
    "慢板": 56.0,
    "如歌的慢板": 60.0,
    "自由的散板": 60.0,
    "抒情的慢板": 63.0,
    "柔板": 66.0,
    "柔情的": 72.0,
    "行板": 76.0,
    "如歌的中板": 84.0,
    "小行板": 88.0,
    "中板": 96.0,
    "小快板": 112.0,
    "快板": 132.0,
    "活泼的快板": 144.0,
    "急板": 168.0,
}

GM_NAMES_ZH = [
    "大钢琴", "明亮钢琴", "电钢琴", "酒吧钢琴", "电钢琴1", "电钢琴2", "羽管键琴", "击弦古钢琴",
    "钢片琴", "钟琴", "八音盒", "颤音琴", "马林巴", "木琴", "管钟", "洋琴",
    "拉杆风琴", "打击风琴", "摇风琴", "教堂管风琴", "簧风琴", "手风琴", "口琴", "探戈手风琴",
    "尼龙吉他", "钢弦吉他", "爵士电吉他", "清音电吉他", "闷音电吉他", "过载吉他", "失真吉他", "吉他泛音",
    "原声贝斯", "指弹电贝斯", "拨片电贝斯", "无品贝斯", "击弦贝斯1", "击弦贝斯2", "合成贝斯1", "合成贝斯2",
    "小提琴", "中提琴", "大提琴", "低音提琴", "弦乐震音", "弦乐拨奏", "竖琴", "定音鼓",
    "弦乐合奏1", "弦乐合奏2", "合成弦乐1", "合成弦乐2", "人声“啊”", "人声“哦”", "合成人声", "管弦乐齐奏",
    "小号", "长号", "大号", "弱音小号", "圆号", "铜管乐组", "合成铜管1", "合成铜管2",
    "高音萨克斯", "中音萨克斯", "次中音萨克斯", "上低音萨克斯", "双簧管", "英国管", "巴松管", "单簧管",
    "短笛", "长笛", "竖笛", "排笛", "吹瓶声", "尺八", "口哨", "陶笛",
    "合成主音1（方波）", "合成主音2（锯齿波）", "合成主音3（风琴）", "合成主音4（吹管）",
    "合成主音5（吉他）", "合成主音6（人声）", "合成主音7（五度）", "合成主音8（贝斯+主音）",
    "合成效果1（雨）", "合成效果2（音轨）", "合成效果3（水晶）", "合成效果4（大气）",
    "合成效果5（明亮）", "合成效果6（鬼怪）", "合成效果7（回声）", "合成效果8（科幻）",
    "合成效果9（民谣）", "合成效果10（金属）", "合成效果11（光环）", "合成效果12（俯瞰）",
    "合成效果13（魔幻）", "合成效果14（恐怖）", "合成效果15（枪声）", "合成效果16（拨弦）",
    "合成效果17（回声）", "合成效果18（科幻）", "合成效果19（呼啸）", "合成效果20（星光）",
    "合成效果21（弹珠）", "合成效果22（泡泡）", "合成效果23（鸟鸣）", "合成效果24（电话）",
    "合成效果25（直升机）", "合成效果26（掌声）", "合成效果27（枪击）",
    "标准鼓组", "房间鼓组", "力量鼓组", "电子鼓组", "节奏组鼓", "爵士鼓组", "优雅鼓组", "合成鼓组",
    "效果鼓组", "合成军鼓", "合成底鼓", "合成嗵嗵鼓", "合成镲",
]


def gm_name(program: int) -> str:
    program = max(0, min(127, int(program)))
    return GM_NAMES_ZH[program]


@dataclass
class Note:
    pitch: int                 # MIDI 音高 0-127
    start: Fraction            # 起始拍（四分音符 = 1 拍）
    dur: Fraction              # 时值（拍）
    velocity: int = 80
    grace: bool = False        # 倚音（小音符，记在下一主音左上方；不占独立拍位，dur 为 0）
    grace_after: bool = False  # 后倚音：挂在前面主音的右上方（而不是下一主音左上）
    grace_long: bool = False   # 长倚音（无斜线）；False 为短倚音（带斜线）
    ornaments: set = field(default_factory=set)  # 装饰音集合：slide_up/slide_down/mordent/mordent_lower/mordent_double/trill/trill_long/turn/turn_inv
    lyric: str = ""            # 歌词（第一段；一个音符/和弦对应一个词，显示在音符下方；空串表示无歌词）
    verse_lyrics: list[str] = field(default_factory=list)  # 同音轨后续各段歌词（第 2 段起）
    accent: bool = False       # 重音记号 >
    fermata: bool = False      # 延长记号（弧形加圆点）
    breath: bool = False       # 呼吸记号（逗号状，写在音符右上方）

    @property
    def end(self) -> Fraction:
        return self.start + self.dur

    def lyric_for_verse(self, verse: int = 0) -> str:
        if verse <= 0:
            return self.lyric or ""
        k = verse - 1
        return self.verse_lyrics[k] if 0 <= k < len(self.verse_lyrics) else ""

    def set_lyric_for_verse(self, verse: int, text: str):
        if verse <= 0:
            self.lyric = text
            return
        k = verse - 1
        while len(self.verse_lyrics) <= k:
            self.verse_lyrics.append("")
        self.verse_lyrics[k] = text

    def all_lyrics(self) -> list[str]:
        out = [self.lyric or ""]
        for v in self.verse_lyrics:
            out.append(v or "")
        while len(out) > 1 and not out[-1]:
            out.pop()
        return out


@dataclass
class Track:
    name: str
    program: int = 0
    notes: list[Note] = field(default_factory=list)
    is_drum: bool = False
    muted: bool = False         # 播放静音
    selected: bool = True       # 是否输出 / 播放
    channel: int = 0            # 原始 MIDI 通道
    label: str = ""             # 合唱总谱声部缩写（如 S. / A. / T. / B.；为空时用 name）
    dynamics: dict = field(default_factory=dict)   # 本音轨力度记号：小节号 -> p/pp/mp/mf/f/ff/sfz...
    hairpins: dict = field(default_factory=dict)   # 本音轨渐强/渐弱：小节号 -> "cresc"/"dim"
    # 分组与系统括号：同一组（相邻音轨且组别相同）共用左侧括号；组别为纯数字时不显示在谱面，
    # 组别为文字（如“女声”“高声部”）时写在括号左侧。
    group: str = "1"            # 组别（胶囊标签点击编辑：默认 "1"、"2"…，也可手动输入文字）
    bracket_style: str = "none"  # 本组括号样式："square" 方括号｜"brace" 花括号｜"none" 不括（v2.7 起默认不括）
    # v2.7.4：每轨 MIDI 音色与输出设置（默认跟随当前音源，不改音轨/时间轴数据）
    instrument_mode: str = "auto"  # "auto"=跟随音源｜"gm"=指定 GM 128 音色｜"custom"=自定义音色库条目
    instrument_custom: str = ""    # 自定义音色库条目名（mode="custom" 时生效）
    midi_port: str = ""            # ""=跟随播放栏“音源”；否则为设置中指定的外部输出设备名称
    midi_channel: int = -1         # -1=自动分配通道；0-15=用户指定 MIDI 通道
    # 前奏/片段无含义括号（纯视觉标记，不参与节奏与播放）：[(start_beat, end_beat), ...]
    paren_ranges: list = field(default_factory=list)
    # v2.7.5：该轨的歌词通道数（第 1 段默认存在；右键“插入歌词”每次 +1，可保留空通道）
    lyric_channels: int = 1
    # v2.8：五线谱总谱设置（不影响简谱 4 种输出方式、演奏与 MIDI 导出）
    staff_clef: str = "auto"    # 五线谱谱号："auto"=按音域自动｜"treble"=高音谱号｜"bass"=低音谱号｜"alto"=中音谱号
    staff_part: str = ""        # 同谱表组：同一非空值的相邻音轨共用一张五线谱（多声部符干上下区分）
    grand_part: str = ""        # 大谱表组：同一非空值的相邻谱表组成高音+低音大谱表（钢琴左右手）

    @property
    def bracket(self) -> bool:
        """兼容旧接口：本轨是否有系统括号（仅显式选择方括号/花括号时为 True）。"""
        return str(getattr(self, "bracket_style", "") or "none") in ("square", "brace")

    @bracket.setter
    def bracket(self, checked: bool):
        self.bracket_style = "square" if bool(checked) else "none"

    @property
    def end(self) -> Fraction:
        return max((n.end for n in self.notes), default=Fraction(0))

    def lyric_verse_count(self) -> int:
        """歌词通道总数（至少 1，包含已插入但暂时为空的通道）。"""
        try:
            n = max(1, int(getattr(self, "lyric_channels", 1) or 1))
        except Exception:
            n = 1
        for nt in self.notes:
            try:
                n = max(n, len(nt.all_lyrics()))
            except Exception:
                pass
        return n

    @property
    def instrument_name(self) -> str:
        if self.is_drum:
            return "打击乐鼓组"
        mode = str(getattr(self, "instrument_mode", "auto") or "auto")
        if mode == "custom":
            return (str(getattr(self, "instrument_custom", "") or "").strip()
                    or gm_name(self.program))
        if mode == "gm":
            return gm_name(self.program)
        return "跟随音源"

    def set_instrument_auto(self):
        self.instrument_mode = "auto"
        self.instrument_custom = ""

    def set_instrument_gm(self, program: int):
        self.program = max(0, min(127, int(program)))
        self.instrument_mode = "gm"
        self.instrument_custom = ""

    def set_instrument_custom(self, name: str):
        self.instrument_mode = "custom"
        self.instrument_custom = str(name or "").strip()

    @property
    def instrument_label(self) -> str:
        """界面与谱面提示用：自定义音色带“自定义：”前缀，GM 音色带编号。"""
        if self.is_drum:
            return "打击乐鼓组"
        mode = str(getattr(self, "instrument_mode", "auto") or "auto")
        if mode == "gm":
            return f"{self.program + 1:03d} · {gm_name(self.program)}"
        if mode == "custom":
            nm = (str(getattr(self, "instrument_custom", "") or "").strip() or "未命名自定义音色")
            return f"自定义 · {nm}"
        return "跟随音源"


CUSTOM_INSTRUMENTS_KEY = "midi/custom_instruments"


def parse_custom_instruments(text: str) -> list[dict]:
    """解析自定义音色库文本：每行一个“名称 = 音色号 / BankMSB:Program / BankMSB:BankLSB:Program”。

    名称可含中文与空格；音色号 0-127（对应 GM 程序号的 1-128 显示请自行换算或使用 0 基编号，
    与 MIDI 标准一致）。返回 [{"name", "program", "bank_msb", "bank_lsb"}, ...]。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for lineno, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if "=" not in line:
            raise ValueError(f"第 {lineno} 行：应为 “名称 = 音色号”（例如：管弦乐弦乐 = 0:48）")
        name, val = line.split("=", 1)
        name = name.strip()
        val = val.strip().replace("：", ":")
        if not name:
            raise ValueError(f"第 {lineno} 行：音色名称不能为空")
        if name in seen:
            raise ValueError(f"第 {lineno} 行：音色名称 “{name}” 重复")
        parts = [p.strip() for p in val.split(":")]
        try:
            nums = [int(p) for p in parts]
        except Exception:
            raise ValueError(f"第 {lineno} 行：音色编号应为 0-127 的整数（当前 “{val}”）")
        if len(nums) == 1:
            bmsb, blsb, prog = -1, -1, nums[0]
        elif len(nums) == 2:
            bmsb, blsb, prog = nums[0], -1, nums[1]
        elif len(nums) == 3:
            bmsb, blsb, prog = nums[0], nums[1], nums[2]
        else:
            raise ValueError(f"第 {lineno} 行：音色编号最多三段（BankMSB:BankLSB:Program）")
        if not (0 <= prog <= 127):
            raise ValueError(f"第 {lineno} 行：音色号 {prog} 超出 0-127")
        if bmsb != -1 and not (0 <= bmsb <= 127):
            raise ValueError(f"第 {lineno} 行：Bank MSB {bmsb} 超出 0-127")
        if blsb != -1 and not (0 <= blsb <= 127):
            raise ValueError(f"第 {lineno} 行：Bank LSB {blsb} 超出 0-127")
        seen.add(name)
        out.append({"name": name, "program": prog, "bank_msb": bmsb, "bank_lsb": blsb})
    return out


def format_custom_instruments(entries) -> str:
    lines: list[str] = []
    for ent in entries or []:
        if not isinstance(ent, dict):
            continue
        name = str(ent.get("name", "") or "").strip()
        if not name:
            continue
        prog = max(0, min(127, int(ent.get("program", 0) or 0)))
        bmsb = int(ent.get("bank_msb", -1))
        blsb = int(ent.get("bank_lsb", -1))
        if bmsb >= 0 and blsb >= 0:
            val = f"{bmsb}:{blsb}:{prog}"
        elif bmsb >= 0:
            val = f"{bmsb}:{prog}"
        else:
            val = str(prog)
        lines.append(f"{name} = {val}")
    return "\n".join(lines)


def load_custom_instruments(settings) -> list[dict]:
    import json
    if settings is None:
        return []
    try:
        raw = settings.value(CUSTOM_INSTRUMENTS_KEY, "")
    except Exception:
        raw = ""
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception:
            try:
                return parse_custom_instruments(raw)
            except Exception:
                return []
    else:
        data = raw
    out: list[dict] = []
    if isinstance(data, list):
        for ent in data:
            if not isinstance(ent, dict):
                continue
            name = str(ent.get("name", "") or "").strip()
            if not name:
                continue
            try:
                out.append({
                    "name": name,
                    "program": max(0, min(127, int(ent.get("program", 0) or 0))),
                    "bank_msb": int(ent.get("bank_msb", -1)),
                    "bank_lsb": int(ent.get("bank_lsb", -1)),
                })
            except Exception:
                continue
    return out


def resolve_instrument(track: Track, custom_instruments=None) -> dict:
    """解析音轨实际播放/导出音色。

    auto 模式返回 send_program=False（播放时不发 Program Change，直接跟随当前音源）；
    gm 模式发送 GM 音色号；custom 模式在自定义音色库中查表，缺失时退回跟随音源。
    """
    if track.is_drum:
        return {"send_program": False, "program": 0, "bank_msb": -1, "bank_lsb": -1,
                "label": "打击乐鼓组", "mode": "drum"}
    mode = str(getattr(track, "instrument_mode", "auto") or "auto")
    if mode == "gm":
        p = max(0, min(127, int(track.program or 0)))
        return {"send_program": True, "program": p, "bank_msb": -1, "bank_lsb": -1,
                "label": gm_name(p), "mode": "gm"}
    if mode == "custom":
        nm = str(getattr(track, "instrument_custom", "") or "").strip()
        for ent in (custom_instruments or []):
            if str(ent.get("name", "")).strip() == nm:
                return {"send_program": True,
                        "program": max(0, min(127, int(ent.get("program", 0) or 0))),
                        "bank_msb": int(ent.get("bank_msb", -1)),
                        "bank_lsb": int(ent.get("bank_lsb", -1)),
                        "label": nm or "自定义音色", "mode": "custom"}
        return {"send_program": False, "program": max(0, min(127, int(track.program or 0))),
                "bank_msb": -1, "bank_lsb": -1, "label": nm or "自定义音色", "mode": "custom_missing"}
    return {"send_program": False, "program": max(0, min(127, int(track.program or 0))),
            "bank_msb": -1, "bank_lsb": -1, "label": "跟随音源", "mode": "auto"}


@dataclass
class Score:
    title: str = "未命名乐曲"
    author: str = ""
    tonic: int = 0              # 调号：1 = 该音级（0=C, 1=C#, 2=D ... 11=B）
    use_flats: bool = False     # 变音记号偏好（降号调使用 b）
    time_num: int = 4
    time_den: int = 4
    bpm: float = 96.0
    tempo_text: str = ""        # 曲速文字描述（如“柔情的”“如歌的慢板”）；非空时表头只显示文字，不显示 ♩=
    tracks: list[Track] = field(default_factory=list)
    subtitle: str = ""          # 副标题（如“合唱谱”）
    # ---- 专业简谱/合唱总谱记号（按小节号 1-based 记录，作用于所有声部） ----
    repeat_start: set = field(default_factory=set)       # 反复开始小节 ||:
    repeat_end: dict = field(default_factory=dict)        # 反复结束小节 :|| -> 次数（默认 2）
    voltas: dict = field(default_factory=dict)             # 房子标记：小节号 -> “1.” / “2.”
    # 兼容旧数据：单轨乐谱的力度/渐强也镜像在这里；多轨请读取各 Track.dynamics / Track.hairpins
    dynamics: dict = field(default_factory=dict)           # 力度：小节号 -> p/mp/mf/f/ff/pp/sfz...
    hairpins: dict = field(default_factory=dict)           # 渐强/渐弱：小节号 -> "cresc"/"dim"
    key_changes: list = field(default_factory=list)        # [(小节号, tonic, use_flats, 文本)]
    tempo_changes: list = field(default_factory=list)      # [(小节号, bpm)]
    # 最少排版小节数：新建空白简谱预置 4 个带全小节休止的空白小节；音符不足时以休止补齐，
    # 0 表示不额外补小节（普通乐谱默认）。
    min_measures: int = 0

    @property
    def measure_len(self) -> Fraction:
        """每小节拍数（四分音符为一拍）。"""
        return Fraction(self.time_num * 4, self.time_den)

    @property
    def total_beats(self) -> Fraction:
        return max((t.end for t in self.tracks if t.selected), default=Fraction(0))

    def selected_tracks(self) -> list[Track]:
        return [t for t in self.tracks if t.selected and t.notes]

    def clone(self) -> "Score":
        """深拷贝整份乐谱（含歌词/多段歌词、声部标签与反复、房子、力度、转调等专业记号）。"""
        import copy as _copy
        return _copy.deepcopy(self)


def make_blank_score() -> Score:
    """新建空白简谱：1 条空“旋律”音轨、1=C、4/4、速度 90，预置 4 个全小节休止空白小节。"""
    sc = Score(title="未命名简谱", author="", subtitle="", tonic=0, use_flats=False,
               time_num=4, time_den=4, bpm=90.0, tempo_text="", min_measures=4)
    sc.tracks.append(Track(name="旋律", program=0, notes=[], selected=True, group="1",
                           bracket_style="none"))
    return sc
