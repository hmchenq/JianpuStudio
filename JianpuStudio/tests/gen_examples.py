# -*- coding: utf-8 -*-
"""开发用：在项目“示例”目录生成示例 MIDI、简谱文本、示例图片与使用说明。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtGui import QGuiApplication

app = QGuiApplication(sys.argv)

from app.demo import DEMO_MOLI, DEMO_STARS
from app.jianpu_text import parse_jianpu_text, score_to_text
from app.layout import layout_score, options_from_preset
from app.midi_io import export_midi
from app.renderer import export_png

OUT = os.path.normpath(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "示例"))
os.makedirs(OUT, exist_ok=True)

USAGE = """简谱工坊（JianpuStudio）· 示例文件说明
================================================

本文件夹里的文件可以直接拖进“简谱工坊”窗口，或用工具栏按钮打开：

1. 示例乐谱_茉莉花片段.png
   用「经典」预设排版的成品图（旋律 + 和弦伴奏，多轨分行）。
   可在软件中打开“识别图片”选择它来体验本地识谱（会识别其中的旋律声部）。

2. 识别测试图_茉莉花_雅致.png
   「雅致」预设导出的单声部旋律图，适合用来测试“识别图片 → 本地模型”。

3. 示例MIDI_茉莉花片段.mid / 示例MIDI_小星星.mid
   用软件从简谱导出的多轨 MIDI，可用“打开 MIDI”重新载入，观察 MIDI → 简谱 的效果。

4. 示例简谱_茉莉花片段.txt
   标准简谱文本（含“旋律 + 和弦伴奏”两个声部），可用“打开简谱文本”打开，
   或把内容复制到软件中间的“简谱文本”标签页里编辑。

------------------------------------------------
简谱文本语法速查
------------------------------------------------
头部字段：标题: / 作者: / 调号: 1=bE / 拍号: 4/4 / 速度: 82
声部：    [音轨] 名称
音符：    1-7 数字（默认一拍），0 为休止符
八度：    1' 高八度、5, 低八度（可叠加两个）
升降：    #1、b7
减时线：  5_ 八分、6__ 十六分、6___ 三十二分（每多一个下划线多一条线）
附点：    6. 附点四分、5._ 附点八分、6.__ 附点十六分
延长：    - 每条一拍，如 1' - - - 共四拍
连音：    ~ 连接前后同音并合并时值
和弦：    [1 3 5] 一拍、[1 3 5]_ 八分、[1 3 5]._ 附点八分
小节：    | 分隔小节

------------------------------------------------
常用操作
------------------------------------------------
· 播放 / 暂停：F5        停止并回到开头：Esc
· 打开 MIDI：Ctrl+O      识别图片：Ctrl+I      导出 PNG：Ctrl+E      设置：Ctrl+,
· 左侧勾选音轨参与预览/播放/导出，并选择“多轨分行”或“单轨合并”（只有一个音轨时谱面不显示音轨名）
· 右侧可切换 5 套外观预设（经典/雅致/现代/简约/夜色），并继续微调字体、颜色等；“所有影响排版的选项”集中在“排版规则”一处：每行可勾选开关，按住 ≡ 拖动排序（越靠上优先级越高），排序与开关自动记忆
· “时值间距”只影响非标准音符（4/4 拍只影响四分音符以外的音符，3/8 拍只影响八分以外的音符）：100% 严格按拍成比例，0% 与标准拍等宽，最高 900%；附点音符在基础间距后再追加“前面音符间距的一半”
· “升降号浮标”：简谱里的 #、b 与调号格式一致，缩小写在音符左上方，写在间距里时不占长度
· “其他轨填充”：多轨分行时把各音轨补到相同时长，某音轨不发声而其他音轨在发声处可选“标 0”或“空白”
· 小节默认宽度参考《红豆词》简谱：每小节约占版心宽度 1/3，4/4 拍默认每行约排 3 小节；“两端对齐”再把行内音符间距等比微调到行尾贴齐页边
· “小节长度均衡”用于在非默认强度下把宽窄不一的小节拉齐，超宽小节优先压缩八分、十六分等短音符的间距
· 曲尾最后一个小节若时值不足，会自动用休止符“0”补足到完整小节长度
· “音符间距”可调 0.80×（紧凑）~ 4.20×（宽松）；“每行小节”为每行固定的小节数，音符多时会整行按比例收紧间距以适配页宽，不会超出页面
· “两端对齐”会把整行多余宽度平均摊到行内每个音符的间距上，每行行尾紧贴页边、排成一条直线
· 谱头遵循简谱规范：1=♭B 中降号为上标浮标、拍号写成上下分数、曲速在调号拍号下方、无分隔横线；每行首尾都有小节线，末尾为细+粗终止线
· 图片识别支持外接 OpenAI 兼容视觉模型：在“设置”里填写 Base URL、API Key、模型名
"""


def main():
    moli = parse_jianpu_text(DEMO_MOLI)
    stars = parse_jianpu_text(DEMO_STARS)

    with open(os.path.join(OUT, "示例简谱_茉莉花片段.txt"), "w", encoding="utf-8") as f:
        f.write(DEMO_MOLI)
    with open(os.path.join(OUT, "示例简谱_小星星.txt"), "w", encoding="utf-8") as f:
        f.write(DEMO_STARS)

    export_midi(moli, os.path.join(OUT, "示例MIDI_茉莉花片段.mid"), mode="multi", selected_only=True)
    export_midi(stars, os.path.join(OUT, "示例MIDI_小星星.mid"), mode="multi", selected_only=True)

    # 成品图：经典 + 多轨
    opts = options_from_preset("经典")
    lay = layout_score(moli, opts, "multi")
    files = export_png(lay, opts, os.path.join(OUT, "示例乐谱_茉莉花片段.png"), 2.0)

    # 小星星（雅致）
    opts2 = options_from_preset("雅致")
    lay2 = layout_score(stars, opts2, "multi")
    files2 = export_png(lay2, opts2, os.path.join(OUT, "示例乐谱_小星星_雅致.png"), 2.0)

    # 识别测试图：只取旋律轨 + 雅致
    mel = moli.clone()
    for t in mel.tracks:
        t.selected = (t.name == "旋律")
    lay3 = layout_score(mel, opts2, "single")
    files3 = export_png(lay3, opts2, os.path.join(OUT, "识别测试图_茉莉花_雅致.png"), 1.8)

    with open(os.path.join(OUT, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(USAGE)

    print("output ->", OUT)
    for x in files + files2 + files3:
        print("  ", os.path.basename(x), os.path.getsize(x))
    for n in sorted(os.listdir(OUT)):
        print("   *", n)


if __name__ == "__main__":
    main()