# -*- coding: utf-8 -*-
"""核心数据模型：音符、音轨、乐谱。"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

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

    @property
    def end(self) -> Fraction:
        return max((n.end for n in self.notes), default=Fraction(0))

    @property
    def instrument_name(self) -> str:
        if self.is_drum:
            return "打击乐鼓组"
        return gm_name(self.program)


@dataclass
class Score:
    title: str = "未命名乐曲"
    author: str = ""
    tonic: int = 0              # 调号：1 = 该音级（0=C, 1=C#, 2=D ... 11=B）
    use_flats: bool = False     # 变音记号偏好（降号调使用 b）
    time_num: int = 4
    time_den: int = 4
    bpm: float = 96.0
    tracks: list[Track] = field(default_factory=list)
    subtitle: str = ""          # 副标题（如“合唱谱”）
    # ---- 专业简谱/合唱总谱记号（按小节号 1-based 记录，作用于所有声部） ----
    repeat_start: set = field(default_factory=set)       # 反复开始小节 ||:
    repeat_end: dict = field(default_factory=dict)        # 反复结束小节 :|| -> 次数（默认 2）
    voltas: dict = field(default_factory=dict)             # 房子标记：小节号 -> “1.” / “2.”
    dynamics: dict = field(default_factory=dict)           # 力度：小节号 -> p/mp/mf/f/ff/pp/sfz
    hairpins: dict = field(default_factory=dict)           # 渐强/渐弱：小节号 -> "cresc"/"dim"
    key_changes: list = field(default_factory=list)        # [(小节号, tonic, use_flats, 文本)]
    tempo_changes: list = field(default_factory=list)      # [(小节号, bpm)]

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
