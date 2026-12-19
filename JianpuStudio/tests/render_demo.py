# -*- coding: utf-8 -*-
"""开发用：渲染若干效果图到临时目录，便于目检排版效果。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtGui import QGuiApplication

app = QGuiApplication(sys.argv)

from app.jianpu_text import parse_jianpu_text
from app.layout import layout_score, options_from_preset
from app.renderer import export_png

OUT = os.path.join(os.environ.get("TEMP", "."), "jp_build", "preview")
os.makedirs(OUT, exist_ok=True)

RICH = """标题: 茉莉花（片段）
作者: 江苏民歌
调号: 1=bE
拍号: 4/4
速度: 82

| 3 3 5_ 6_ 1' | 1' 6 5 5 | 6_ 5_ 5 3 5 | 6. 5_ 3 2_ 1_ | 1_ 2_ 3_ 2_ 3 5_ 6_ |
| 1' 1' 6_ 5_ 3_ 5_ | 6__ 6__ 6__ 6__ 5_ 3_ 2 3_ 5_ | 1' - - - | 5, 6, 1 3 |
| 5 1' 6 5 | 3. 5_ 2 1 - | 0 5_ 6_ 5 3 | 1'~ 1'_ 1'_ 6_ 5_ 3_ 5_ |
[音轨] 和弦伴奏
| [1 3 5] - - - | [1 3 5] - [4 6 1'] - | [1 3 5]_ [1 3 5]_ [4 6 1'] [5 7 2'] | [1 3 5] - - - |
| [1 3 5] - - - | [1 3 5] - [4 6 1'] - | [1 3 5] - [5 7 2'] - | [1 3 5] - - - |
| [1 3 5] - - - | [1 3 5] - [4 6 1'] - | [1 3 5] - [5 7 2'] - | [1 3 5] - - - |
"""

def main():
    score = parse_jianpu_text(RICH)
    for preset in ("经典", "雅致", "现代", "简约", "夜色"):
        opts = options_from_preset(preset)
        lay = layout_score(score, opts, "multi")
        p = os.path.join(OUT, f"rich_{preset}.png")
        print(preset, "pages", len(lay.pages), export_png(lay, opts, p, 1.6))
    opts = options_from_preset("经典")
    opts.measures_per_line = 4
    opts.show_measure_numbers = True
    lay = layout_score(score, opts, "single")
    p = os.path.join(OUT, "rich_fixed4.png")
    print("fixed4 pages", len(lay.pages), export_png(lay, opts, p, 1.6))

if __name__ == "__main__":
    main()