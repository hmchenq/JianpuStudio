# -*- coding: utf-8 -*-
"""把排版结果绘制到 QPainter，并导出 PNG / PDF / SVG。"""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPageSize, QPainter,
                           QPainterPath, QPdfWriter, QPen, QPixmap)

from .layout import Item, LayoutResult, RenderOptions, SymBox, mix


class JianpuRenderer:
    """按 LayoutResult 绘制页面（可复用于屏幕缓存与导出）。"""

    def __init__(self, layout: LayoutResult, opts: RenderOptions):
        self.layout = layout
        self.opts = opts
        self._fonts: dict[tuple, QFont] = {}
        self._fm: dict[tuple, QFontMetricsF] = {}

    def _font(self, family: str, size: float, bold: bool, italic: bool = False) -> QFont:
        key = (family, int(round(size)), bold, italic)
        if key not in self._fonts:
            f = QFont(family or self.opts.font_family or "KaiTi")
            f.setPixelSize(max(1, int(round(size))))
            f.setBold(bold)
            f.setItalic(italic)
            f.setHintingPreference(QFont.PreferNoHinting)
            self._fonts[key] = f
            self._fm[key] = QFontMetricsF(f)
        return self._fonts[key]

    def _adv(self, family: str, size: float, bold: bool, text: str, italic: bool = False) -> float:
        key = (family, int(round(size)), bold, italic)
        if key not in self._fm:
            self._font(family, size, bold, italic)
        return self._fm[key].horizontalAdvance(text)

    # ------------------------------------------------------------------ 单页绘制
    def paint_page(self, painter: QPainter, page_idx: int, origin_x: float = 0.0, origin_y: float = 0.0,
                   items: Optional[list[Item]] = None):
        if page_idx < 0 or page_idx >= len(self.layout.pages):
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.translate(origin_x, origin_y)
        for it in (items if items is not None else self.layout.pages[page_idx]):
            k = it.kind
            if k == "text":
                f = self._font(it.family or self.opts.font_family, it.size, it.bold, it.italic)
                painter.setFont(f)
                painter.setPen(QPen(QColor(it.color)))
                x = it.x
                if it.align == "center":
                    x -= self._adv(it.family or self.opts.font_family, it.size, it.bold, it.text, it.italic) / 2.0
                elif it.align == "right":
                    x -= self._adv(it.family or self.opts.font_family, it.size, it.bold, it.text, it.italic)
                painter.drawText(QPointF(x, it.y), it.text)
            elif k == "line":
                pen = QPen(QColor(it.color), max(0.4, it.width))
                pen.setCapStyle(Qt.RoundCap if it.cap == "round" else Qt.FlatCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(it.x, it.y), QPointF(it.x2, it.y2))
            elif k == "circle":
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(it.color)))
                painter.drawEllipse(QPointF(it.x, it.y), it.radius, it.radius)
            elif k == "ellipse":
                painter.save()
                painter.translate(it.x, it.y)
                painter.rotate(it.rot)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(it.color)))
                painter.drawEllipse(QRectF(-it.w / 2.0, -it.h / 2.0, it.w, it.h))
                painter.restore()
            elif k == "rect":
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(it.color)))
                painter.drawRoundedRect(QRectF(it.x, it.y, it.w, it.h), it.radius, it.radius)
            elif k == "arc":
                pen = QPen(QColor(it.color), max(0.6, it.width))
                pen.setCapStyle(Qt.RoundCap)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                path = QPainterPath()
                path.moveTo(it.x, it.y)
                dx = it.x2 - it.x
                cy1 = min(it.y, it.y2) - it.lift
                path.cubicTo(it.x + dx * 0.26, cy1, it.x2 - dx * 0.26, cy1, it.x2, it.y2)
                painter.drawPath(path)
            elif k == "path":
                qp = QPainterPath()
                for cmd in (it.path or []):
                    if not cmd:
                        continue
                    op = cmd[0]
                    try:
                        if op == "M" and len(cmd) >= 3:
                            qp.moveTo(float(cmd[1]), float(cmd[2]))
                        elif op == "L" and len(cmd) >= 3:
                            qp.lineTo(float(cmd[1]), float(cmd[2]))
                        elif op == "C" and len(cmd) >= 7:
                            qp.cubicTo(float(cmd[1]), float(cmd[2]), float(cmd[3]),
                                       float(cmd[4]), float(cmd[5]), float(cmd[6]))
                        elif op == "Q" and len(cmd) >= 5:
                            qp.quadTo(float(cmd[1]), float(cmd[2]), float(cmd[3]), float(cmd[4]))
                        elif op == "Z":
                            qp.closeSubpath()
                    except Exception:
                        continue
                if it.fill:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(it.color)))
                else:
                    pen = QPen(QColor(it.color), max(0.5, it.width))
                    pen.setCapStyle(Qt.RoundCap if it.cap == "round" else Qt.FlatCap)
                    pen.setJoinStyle(Qt.RoundJoin if it.cap == "round" else Qt.MiterJoin)
                    painter.setPen(pen)
                    painter.setBrush(Qt.NoBrush)
                painter.drawPath(qp)
        painter.restore()

    def paint_background(self, painter: QPainter, page_idx: int, origin_x: float = 0.0,
                         origin_y: float = 0.0, radius: float = 0.0):
        bg = QColor(self.opts.page_bg)
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(bg))
        rect = QRectF(origin_x, origin_y, self.layout.page_w, self.layout.page_h)
        if radius > 0:
            painter.drawRoundedRect(rect, radius, radius)
        else:
            painter.drawRect(rect)
        painter.restore()

    def draw_highlight(self, painter: QPainter, page_idx: int, beat, active_sources: set[int],
                       origin_x: float = 0.0, origin_y: float = 0.0):
        """在指定页上为正在播放的音符画高亮底。beat 为拍位置（Fraction/float）。"""
        if beat is None:
            return
        boxes = self.layout.symbols_by_page.get(page_idx, [])
        if not boxes:
            return
        accent = QColor(self.opts.accent_color)
        fill = QColor(accent)
        fill.setAlpha(44)
        edge = QColor(accent)
        edge.setAlpha(150)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(origin_x, origin_y)
        for b in boxes:
            gi = b.group
            if gi >= len(self.layout.groups):
                continue
            srcs = self.layout.groups[gi].sources
            if not any(s in active_sources for s in srcs):
                continue
            if b.beat_start <= beat < b.beat_end:
                r = QRectF(b.x - 2.0, b.y - 1.0, b.w + 4.0, b.h + 2.0)
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(r, 6.0, 6.0)
                pen = QPen(edge, 1.4)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(r, 6.0, 6.0)
        painter.restore()

    # ------------------------------------------------------------------ 位图
    def render_page_image(self, page_idx: int, scale: float = 2.0, with_bg: bool = True) -> QImage:
        w = max(1, int(round(self.layout.page_w * scale)))
        h = max(1, int(round(self.layout.page_h * scale)))
        img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent if not with_bg else QColor(self.opts.page_bg))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.scale(scale, scale)
        if not with_bg:
            self.paint_background(p, page_idx)
        self.paint_page(p, page_idx)
        p.end()
        return img

    def render_page_pixmap(self, page_idx: int, scale: float = 2.0) -> QPixmap:
        img = self.render_page_image(page_idx, scale, True)
        return QPixmap.fromImage(img)


# ----------------------------------------------------------------------------- 导出函数
def export_png(layout: LayoutResult, opts: RenderOptions, path: str, scale: float = 2.0) -> list[str]:
    """导出 PNG。多页时自动命名为 xxx_1.png、xxx_2.png…；返回写出的文件列表。"""
    r = JianpuRenderer(layout, opts)
    base, ext = os.path.splitext(path)
    ext = ext or ".png"
    written: list[str] = []
    n = len(layout.pages)
    for i in range(n):
        out = path if n == 1 else f"{base}_{i + 1}{ext}"
        img = r.render_page_image(i, scale, True)
        if not img.save(out, "PNG"):
            raise IOError(f"无法写入图片：{out}")
        written.append(out)
    return written


def export_pdf(layout: LayoutResult, opts: RenderOptions, path: str) -> str:
    """导出 A4 PDF（矢量文字）。"""
    r = JianpuRenderer(layout, opts)
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(300)
    writer.setTitle(getattr(layout, "title", "") or "简谱")
    writer.setCreator("简谱工坊 JianpuStudio")
    painter = QPainter()
    if not painter.begin(writer):
        raise IOError(f"无法写入 PDF：{path}")
    try:
        for i in range(len(layout.pages)):
            if i > 0:
                writer.newPage()
            vp = painter.viewport()
            sx = vp.width() / layout.page_w
            sy = vp.height() / layout.page_h
            painter.save()
            painter.scale(sx, sy)
            painter.fillRect(QRectF(0, 0, layout.page_w, layout.page_h), QColor(opts.page_bg))
            r.paint_page(painter, i)
            painter.restore()
    finally:
        painter.end()
    return path


def export_svg(layout: LayoutResult, opts: RenderOptions, path: str) -> list[str]:
    """导出 SVG（多页拆分为多个文件）。"""
    from PySide6.QtSvg import QSvgGenerator
    r = JianpuRenderer(layout, opts)
    base, ext = os.path.splitext(path)
    ext = ext or ".svg"
    written: list[str] = []
    n = len(layout.pages)
    for i in range(n):
        out = path if n == 1 else f"{base}_{i + 1}{ext}"
        gen = QSvgGenerator()
        gen.setFileName(out)
        gen.setSize(QSizeInt(int(round(layout.page_w)), int(round(layout.page_h))))
        gen.setViewBox(QRectF(0, 0, layout.page_w, layout.page_h))
        gen.setTitle("简谱")
        gen.setDescription("Generated by JianpuStudio")
        p = QPainter()
        if not p.begin(gen):
            raise IOError(f"无法写入 SVG：{out}")
        p.fillRect(QRectF(0, 0, layout.page_w, layout.page_h), QColor(opts.page_bg))
        r.paint_page(p, i)
        p.end()
        written.append(out)
    return written


from PySide6.QtCore import QSize as QSizeInt  # noqa: E402