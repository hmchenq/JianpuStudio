# -*- coding: utf-8 -*-
"""简谱预览画布：滚动显示 A4 页面，支持缩放、播放高亮与自动翻页。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from .layout import LayoutResult, RenderOptions
from .renderer import JianpuRenderer


class _LyricSlotEdit(QLineEdit):
    """行内歌词输入框：一个音符一个格子，输入一个字后自动跳到下一音；Tab 留空占位跳到下一音。"""

    def __init__(self, canvas, idx: int, text: str = ""):
        super().__init__(canvas)
        self._canvas = canvas
        self._idx = idx
        self._setting = False
        self.multi_mode = False
        self.setText(text or "")
        self.setAlignment(Qt.AlignCenter)
        self.setFrame(False)
        self._apply_style()
        self.textChanged.connect(self._on_text_changed)

    def _apply_style(self):
        tip = ("【一音多字模式】本格输入的所有文字都归属当前音，不会自动跳格；"
               "Tab / Shift+Tab 步进到下一音 / 上一音，Enter 完成，Esc 取消；再次双击可退出多字模式")
        if not self.multi_mode:
            tip = ("输入一个字自动跳到下一个音；Tab 留空占位并跳到下一音；Shift+Tab 回上一音；"
                   "Enter 完成，Esc 取消；双击本格可切换「一音多字」模式（一个音对应多个字，不再自动跳格）")
        self.setToolTip(tip)
        if self.multi_mode:
            self.setStyleSheet(
                "QLineEdit{background:#FDF2F8;color:#831843;border:1px solid #DB2777;border-radius:3px;"
                "padding:0px 2px;margin:0px;selection-background-color:#F9A8D4;selection-color:#111827;}"
                "QLineEdit:focus{border:2px solid #BE185D;background:#FCE7F3;}")
        else:
            self.setStyleSheet(
                "QLineEdit{background:#FFFFFF;color:#111827;border:1px solid #3B82F6;border-radius:3px;"
                "padding:0px 2px;margin:0px;selection-background-color:#93C5FD;selection-color:#111827;}"
                "QLineEdit:focus{border:2px solid #F59E0B;background:#FFFBEB;}")

    def set_multi_mode(self, on: bool):
        self.multi_mode = bool(on)
        self._apply_style()

    def mouseDoubleClickEvent(self, event):
        # 双击歌词格：切换「一音多字」模式（此后输入不再自动跳格/拆分），并全选当前文本方便整词改写
        if event.button() == Qt.LeftButton:
            self._canvas.toggle_lyric_multi_mode(self._idx, self)
            self.selectAll()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _set_text_silent(self, txt: str):
        self._setting = True
        try:
            self.setText(txt)
        finally:
            self._setting = False

    def _on_text_changed(self, txt: str):
        if self._setting or getattr(self._canvas, "_lyric_finishing", False):
            return
        self._canvas.on_lyric_slot_changed(self._idx, self, txt)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self.selectAll)

    def event(self, event):
        # Esc 被主窗口「停止播放」的 QAction 快捷键占用：先接收 ShortcutOverride，避免编辑歌词时被全局快捷键抢走
        if event.type() == QEvent.ShortcutOverride:
            if event.key() in (Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Return, Qt.Key_Enter):
                event.accept()
                return True
        # QLineEdit / QWidget 会在 event 层提前消费 Tab（焦点链）与 Esc，这里先于基类截获，保证按预期步进 / 取消
        if event.type() == QEvent.KeyPress:
            k = event.key()
            mods = event.modifiers()
            if k == Qt.Key_Escape:
                self._canvas.finish_lyric_edit(False)
                event.accept()
                return True
            if k == Qt.Key_Tab and not (mods & Qt.ShiftModifier):
                self._canvas.lyric_focus_step(self._idx, +1, finish_at_end=True)
                event.accept()
                return True
            if k == Qt.Key_Backtab or (k == Qt.Key_Tab and (mods & Qt.ShiftModifier)):
                self._canvas.lyric_focus_step(self._idx, -1)
                event.accept()
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._canvas.finish_lyric_edit(True)
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        k = event.key()
        mods = event.modifiers()
        if k == Qt.Key_Tab and not (mods & Qt.ShiftModifier):
            self._canvas.lyric_focus_step(self._idx, +1, finish_at_end=True)
            event.accept()
            return
        if k == Qt.Key_Backtab or (k == Qt.Key_Tab and (mods & Qt.ShiftModifier)):
            self._canvas.lyric_focus_step(self._idx, -1)
            event.accept()
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):
            self._canvas.finish_lyric_edit(True)
            event.accept()
            return
        if k == Qt.Key_Escape:
            self._canvas.finish_lyric_edit(False)
            event.accept()
            return
        if k == Qt.Key_Backspace and not self.text():
            if self._canvas.lyric_focus_step(self._idx, -1):
                event.accept()
                return
        if k == Qt.Key_Left and self.cursorPosition() == 0:
            if self._canvas.lyric_focus_step(self._idx, -1):
                event.accept()
                return
        if k == Qt.Key_Right and self.cursorPosition() >= len(self.text()):
            if self._canvas.lyric_focus_step(self._idx, +1):
                event.accept()
                return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._canvas._schedule_lyric_focus_check()


class PreviewCanvas(QWidget):
    scroll_requested = Signal(int)       # 希望滚动到的 y 像素（画布坐标，居中目标的顶部附近）
    page_changed = Signal(int, int)      # (当前页 1-based, 总页数)
    symbol_clicked = Signal(object)      # 点选音符/休止符/延长线，发出 SymBox
    symbol_context_menu = Signal(object, object)  # 右键音符：发出 (SymBox, 全局坐标)
    lyric_zone_context_menu = Signal(object, object)  # 右键音符下方歌词区：发出 (SymBox, 全局坐标)
    zoom_requested = Signal(float)       # 按住 Ctrl 滚轮请求缩放到新的倍率
    measure_resized = Signal(int, float) # 拖动小节线：手动拉伸小节长度 (小节号, 新外宽 px)
    measure_reset = Signal(int)          # 双击小节线：清除该小节的手动拉伸
    lyric_edit_committed = Signal(object)  # 行内歌词编辑完成：{"track": 音轨号, "items": [(onset, text), ...]}
    lyric_edit_cancelled = Signal()        # 行内歌词编辑取消

    PAGE_GAP = 22.0
    MARGIN = 26.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout: LayoutResult | None = None
        self.opts: RenderOptions | None = None
        self.renderer: JianpuRenderer | None = None
        self.zoom: float = 1.0
        self.beat = None
        self.active_sources: set[int] = set()
        self.selected = None
        self._last_page = -1
        self._drag_handle = None          # 拖动小节线时的状态
        self._hover_handle = None
        self._lyric_entries: list[dict] = []   # 行内歌词输入框条目
        self._lyric_ctx: dict = {}
        self._lyric_finishing = False
        self.setMouseTracking(True)
        # 允许画布获得键盘焦点：用于“键盘输入简谱”模式下直接按键输入
        self.setFocusPolicy(Qt.StrongFocus)

    # ------------------------------------------------------------------ 数据
    def set_layout(self, layout: LayoutResult | None, opts: RenderOptions | None):
        # 重排/换谱会重建符号框，先静默移除正在编辑的行内歌词输入框
        self._clear_lyric_editors()
        self.layout = layout
        self.opts = opts
        self.renderer = JianpuRenderer(layout, opts) if (layout is not None and opts is not None) else None
        self.beat = None
        self.selected = None
        self._last_page = -1
        self._drag_handle = None
        self._hover_handle = None
        self._resize_to_content()
        self.update()

    def set_selected(self, box):
        self.selected = box
        self.update()

    def set_zoom(self, zoom: float):
        self.zoom = max(0.25, min(4.0, float(zoom)))
        self._resize_to_content()
        self._position_lyric_editors()
        self.update()

    def set_beat(self, beat, active_sources: set[int] | None = None):
        self.beat = beat
        if active_sources is not None:
            self.active_sources = set(active_sources)
        self.update()

    def clear_beat(self):
        self.beat = None
        self.update()

    # ------------------------------------------------------------------ 几何
    def _page_w(self) -> float:
        return float(self.layout.page_w) if self.layout else 794.0

    def _page_h(self) -> float:
        return float(self.layout.page_h) if self.layout else 1123.0

    def _page_count(self) -> int:
        return len(self.layout.pages) if self.layout else 0

    def page_top(self, idx: int) -> float:
        return self.MARGIN + idx * (self._page_h() * self.zoom + self.PAGE_GAP)

    def page_left(self) -> float:
        return self.MARGIN

    def _resize_to_content(self):
        n = max(1, self._page_count())
        w = int(self.MARGIN * 2 + self._page_w() * self.zoom) + 1
        h = int(self.MARGIN * 2 + n * self._page_h() * self.zoom + (n - 1) * self.PAGE_GAP) + 1
        self.setFixedSize(max(w, 200), max(h, 200))

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.fillRect(self.rect(), QColor("#161616"))
        if self.layout is None or self.renderer is None or self.opts is None:
            p.setPen(QColor("#8A8A8A"))
            f = p.font()
            f.setPointSize(11)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, "暂无乐谱内容\n请打开 MIDI 文件、识别简谱图片，或编辑简谱文本")
            p.end()
            return
        z = self.zoom
        pw, ph = self._page_w(), self._page_h()
        x0 = self.page_left()
        n = self._page_count()
        view = self.rect()
        for i in range(n):
            y0 = self.page_top(i)
            rect = QRectF(x0, y0, pw * z, ph * z)
            if rect.bottom() < view.top() - 10 or rect.top() > view.bottom() + 10:
                continue
            # 柔和投影
            for k, alpha in ((4.0, 10), (2.5, 16), (1.0, 26)):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(24, 30, 56, alpha))
                p.drawRoundedRect(rect.adjusted(-k + 1.5, -k + 2.5, k + 1.5, k + 3.5), 4 + k, 4 + k)
            p.save()
            p.translate(x0, y0)
            p.scale(z, z)
            p.setClipRect(QRectF(0, 0, pw, ph))
            self.renderer.paint_background(p, i)
            self.renderer.paint_page(p, i)
            if self.beat is not None:
                try:
                    self.renderer.draw_highlight(p, i, self.beat, self.active_sources)
                except Exception:
                    pass
            if self.selected is not None and getattr(self.selected, "page", -1) == i:
                sel = self.selected
                p.setPen(QColor("#F59E0B"))
                p.setBrush(QColor(245, 158, 11, 46))
                pen = p.pen()
                pen.setWidthF(2.2)
                p.setPen(pen)
                p.drawRoundedRect(QRectF(sel.x - 3.0, sel.y - 2.0, sel.w + 6.0, sel.h + 4.0), 6.0, 6.0)
                p.setBrush(Qt.NoBrush)
            p.restore()
        # 交互提示：悬停/拖动小节线时画一条细竖线（仅预览，不进入导出图）
        hov = self._drag_handle or self._hover_handle
        if hov is not None and 0 <= int(hov.get("page", -1)) < n:
            z = self.zoom
            px_page = float(hov.get("cur_px", hov.get("x", 0.0)))
            sx = x0 + px_page * z
            sy0 = self.page_top(int(hov["page"])) + float(hov.get("y0", 0.0)) * z
            sy1 = self.page_top(int(hov["page"])) + float(hov.get("y1", 0.0)) * z
            if hov.get("_dragging"):
                p.setPen(QPen(QColor("#3B82F6"), 1.6, Qt.DashLine))
            else:
                p.setPen(QPen(QColor(59, 130, 246, 120), 1.2, Qt.DotLine))
            p.drawLine(QRectF(sx, sy0, 0.0, max(1.0, sy1 - sy0)).topLeft(),
                       QRectF(sx, sy1, 0.0, 0.0).topLeft())
            if hov.get("_dragging"):
                label = f"小节 {hov.get('measure')} · 宽 {float(hov.get('cur_w', hov.get('outer_w', 0.0))):.0f}px（拖动调整，双击清除）"
                p.setPen(QColor("#93C5FD"))
                p.drawText(QRectF(sx - 180.0, max(2.0, sy0 - 20.0), 360.0, 18.0), Qt.AlignCenter, label)
        p.end()

    # ------------------------------------------------------------------ 行内歌词输入
    def _lyric_font_px_page(self) -> float:
        fs_pt = float(getattr(self.opts, "font_size", 16.0) or 16.0) if self.opts is not None else 16.0
        S = float(round(fs_pt * 96.0 / 72.0))
        return max(11.0, S * 0.66), S

    def _clear_lyric_editors(self):
        """静默移除行内歌词输入框（不提交、不发信号）。"""
        self._lyric_finishing = True
        try:
            for ent in list(self._lyric_entries):
                ed = ent.get("edit")
                if ed is not None:
                    try:
                        ed.hide()
                        ed.deleteLater()
                    except Exception:
                        pass
            self._lyric_entries = []
            self._lyric_ctx = {}
        finally:
            self._lyric_finishing = False

    def lyric_editing(self) -> bool:
        return bool(self._lyric_entries)

    def start_lyric_edit(self, track: int, entries: list[dict], verse: int = 0):
        """进入行内歌词编辑：在每个旋律音符正下方放置一个输入框。
        entries: [{"sym": JSymbol, "box": SymBox, "onset": Fraction, "text": str}, ...]
        verse：歌词段号（0=第 1 段，1=第 2 段……），随提交信号回传以写回对应段。"""
        self._clear_lyric_editors()
        if not entries:
            return
        self._lyric_ctx = {"track": int(track), "verse": max(0, int(verse or 0))}
        self._lyric_entries = []
        for i, ent in enumerate(entries):
            ed = _LyricSlotEdit(self, i, ent.get("text", "") or "")
            ed.installEventFilter(self)
            ed.show()
            self._lyric_entries.append({
                "sym": ent.get("sym"), "box": ent.get("box"), "onset": ent.get("onset"),
                "text": ent.get("text", "") or "", "edit": ed, "idx": i,
                "ly_y": ent.get("ly_y"),
            })
        self._position_lyric_editors()
        first = next((i for i, e in enumerate(self._lyric_entries) if not e.get("text")), 0)
        QTimer.singleShot(0, lambda i=first: self._focus_lyric_slot(i))
        self.update()

    def _position_lyric_editors(self):
        if not self._lyric_entries or self.layout is None:
            return
        z = self.zoom
        lyr_px, S = self._lyric_font_px_page()
        w0 = max(20.0, 1.18 * S * z)
        h = max(17.0, 0.86 * S * z)
        fam = getattr(self.opts, "ui_family", "") if self.opts is not None else ""
        for ent in self._lyric_entries:
            box = ent.get("box")
            ed = ent.get("edit")
            if box is None or ed is None:
                continue
            x = self.page_left() + float(getattr(box, "lyric_x", box.x + box.w / 2.0)) * z
            ly_page = ent.get("ly_y")
            if ly_page is None:
                ly_page = getattr(box, "lyric_y", box.y + box.h)
            ybase = self.page_top(int(box.page)) + float(ly_page) * z
            f = QFont(fam) if fam else ed.font()
            f.setPixelSize(max(10, int(round(lyr_px * z))))
            ed.setFont(f)
            # 一音多字 / 粘贴多字时输入框随内容横向伸展，避免遮不住文字；其余保持原格宽
            txt_now = ed.text() or ""
            fm = QFontMetrics(f)
            tw = fm.horizontalAdvance(txt_now or "字") + 14.0
            w_use = max(w0, tw) if (getattr(ed, "multi_mode", False) or len(txt_now) > 1) else w0
            ed.setGeometry(int(round(x - w_use / 2.0)), int(round(ybase - h * 0.78)),
                           int(round(w_use)), int(round(h)))

    def _focus_lyric_slot(self, idx: int):
        if 0 <= idx < len(self._lyric_entries):
            ed = self._lyric_entries[idx].get("edit")
            if ed is not None:
                ed.setFocus(Qt.OtherFocusReason)
                ed.selectAll()

    def toggle_lyric_multi_mode(self, idx: int, edit: _LyricSlotEdit):
        if getattr(self, "_lyric_finishing", False):
            return
        if not (0 <= idx < len(self._lyric_entries)):
            return
        new_state = not bool(getattr(edit, "multi_mode", False))
        edit.set_multi_mode(new_state)
        self._position_lyric_editors()
        self._focus_lyric_slot(idx)

    def lyric_focus_step(self, idx: int, step: int, finish_at_end: bool = False) -> bool:
        ni = int(idx) + int(step)
        if ni < 0 or not self._lyric_entries:
            return False
        if ni >= len(self._lyric_entries):
            if finish_at_end:
                self.finish_lyric_edit(True)
            return True
        self._focus_lyric_slot(ni)
        return True

    def _set_slot_text(self, idx: int, txt: str):
        if not (0 <= idx < len(self._lyric_entries)):
            return
        ent = self._lyric_entries[idx]
        ed = ent.get("edit")
        ent["text"] = txt
        if ed is not None:
            ed._set_text_silent(txt)

    @staticmethod
    def _split_lyric_tokens(raw: str) -> list[str]:
        """把粘贴/多字文本拆成逐音词：中文按单字，英文按空白分词；空白或 _ 表示留空占一个音。"""
        out: list[str] = []
        buf = ""
        for ch in raw.replace("\u3000", " "):
            if ch.isspace() or ch in "_＿":
                if buf:
                    out.extend(list(buf) if not buf.isascii() else [buf])
                    buf = ""
                out.append("")
            else:
                buf += ch
        if buf:
            out.extend(list(buf) if not buf.isascii() else [buf])
        return out

    def on_lyric_slot_changed(self, idx: int, edit: _LyricSlotEdit, txt: str):
        if getattr(self, "_lyric_finishing", False) or not self._lyric_entries:
            return
        if not (0 <= idx < len(self._lyric_entries)):
            return
        if getattr(edit, "multi_mode", False):
            # 一音多字模式：当前格完整保留输入内容（可多字/带空格/标点），不拆分、不自动跳格
            self._lyric_entries[idx]["text"] = txt
            self._position_lyric_editors()
            if txt.endswith(" "):
                pass
            return
        if txt == "":
            self._lyric_entries[idx]["text"] = ""
            return
        if txt.isspace():
            self._set_slot_text(idx, "")
            self.lyric_focus_step(idx, +1, finish_at_end=True)
            return
        # 单字输入：汉字 / 单字符
        if len(txt) == 1:
            self._lyric_entries[idx]["text"] = txt
            # 输入框保持显示该字（若原格是旧字被替换，已由 selectAll 覆盖）
            if idx + 1 < len(self._lyric_entries):
                QTimer.singleShot(0, lambda n=idx + 1: self._focus_lyric_slot(n))
            else:
                QTimer.singleShot(0, lambda e=edit: e.selectAll())
            return
        # 多字符（粘贴一整句歌词）：从当前格开始逐音分配
        toks = self._split_lyric_tokens(txt)
        if not toks:
            self._set_slot_text(idx, "")
            return
        last = idx
        for k, tok in enumerate(toks):
            pos = idx + k
            if pos >= len(self._lyric_entries):
                break
            word = tok[0] if (tok and not tok.isascii()) else tok
            self._set_slot_text(pos, word)
            last = pos
        # 落在本次最后填入的格子；若后面还有空位则跳到下一个未填格
        nxt = last + 1
        if nxt < len(self._lyric_entries):
            QTimer.singleShot(0, lambda n=nxt: self._focus_lyric_slot(n))
        else:
            QTimer.singleShot(0, lambda e=edit: e.selectAll())

    def _schedule_lyric_focus_check(self):
        if not self._lyric_entries or getattr(self, "_lyric_finishing", False):
            return
        QTimer.singleShot(0, self._check_lyric_focus_lost)

    def _check_lyric_focus_lost(self):
        if not self._lyric_entries or getattr(self, "_lyric_finishing", False):
            return
        fw = QApplication.focusWidget()
        edits = [e.get("edit") for e in self._lyric_entries]
        if fw is not None and fw in edits:
            return
        # 焦点离开所有歌词格（点到页面外/其他控件）：自动提交
        self.finish_lyric_edit(True)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.FocusOut and isinstance(obj, _LyricSlotEdit):
            self._schedule_lyric_focus_check()
        return super().eventFilter(obj, event)

    def finish_lyric_edit(self, commit: bool = True):
        if not self._lyric_entries or getattr(self, "_lyric_finishing", False):
            return
        self._lyric_finishing = True
        items = []
        for ent in self._lyric_entries:
            ed = ent.get("edit")
            txt = ed.text().strip() if ed is not None else ""
            if txt in ("_", "＿"):
                txt = ""
            items.append((ent.get("onset"), txt))
        ctx = dict(self._lyric_ctx)
        editors = [e.get("edit") for e in self._lyric_entries if e.get("edit") is not None]
        self._lyric_entries = []
        self._lyric_ctx = {}
        for ed in editors:
            try:
                ed.hide()
                ed.deleteLater()
            except Exception:
                pass
        self._lyric_finishing = False
        if commit:
            self.lyric_edit_committed.emit({"track": int(ctx.get("track", -1)),
                                             "verse": int(ctx.get("verse", 0) or 0),
                                             "items": items})
        else:
            self.lyric_edit_cancelled.emit()

    # ------------------------------------------------------------------ 点选命中
    def hit_symbol(self, pos):
        """把控件坐标换算成页面坐标，返回命中的 SymBox（优先音符/休止符，其次延长线）。"""
        if self.layout is None or self.renderer is None:
            return None
        try:
            wx, wy = float(pos.x()), float(pos.y())
        except Exception:
            return None
        z = self.zoom
        x0 = self.page_left()
        rel_y = wy - self.MARGIN
        if rel_y < 0:
            return None
        stride = self._page_h() * z + self.PAGE_GAP
        idx = int(rel_y // stride)
        if idx < 0 or idx >= self._page_count():
            return None
        local_y = rel_y - idx * stride
        if local_y > self._page_h() * z + 0.5:
            return None
        px = (wx - x0) / z
        py = local_y / z
        if px < 0 or px > self._page_w():
            return None
        tol = 4.0
        cands = []
        for b in self.layout.symbols_by_page.get(idx, []):
            if b.kind == "blank":
                continue
            if b.x - tol <= px <= b.x + b.w + tol and b.y - tol <= py <= b.y + b.h + tol:
                cands.append(b)
        if not cands:
            return None
        cands.sort(key=lambda b: (0 if b.kind in ("note", "rest") else 1, b.w * b.h))
        return cands[0]

    def hit_lyric_zone(self, pos):
        """命中“音符正下方”的歌词区域：返回其正上方最近的那个音符 SymBox（用于右键插入歌词通道）。"""
        if self.layout is None or self.renderer is None:
            return None
        pg = self._pos_to_page(pos)
        if pg is None:
            return None
        idx, px, py = pg
        cands = []
        for b in self.layout.symbols_by_page.get(idx, []):
            if getattr(b, "kind", "") != "note":
                continue
            bottom = float(b.y + b.h)
            # 必须在音符盒子的下方（允许极小容差），最多延伸到其下方若干歌词行的高度
            if py < bottom - 2.0:
                continue
            row_step = float(getattr(b, "lyric_row_step", 0.0) or 0.0)
            max_down = max(5.2 * float(b.h), 5.0 * row_step)
            if py - bottom > max_down:
                continue
            cx = float(b.x + b.w / 2.0)
            tol = max(float(b.w) * 0.95, 0.58 * float(b.h))
            dx = abs(px - cx)
            if dx > tol:
                continue
            cands.append((dx / max(tol, 1.0), py - bottom, b))
        if not cands:
            return None
        cands.sort(key=lambda t: (t[0], t[1]))
        return cands[0][2]

    def _pos_to_page(self, pos):
        """控件坐标 -> (页索引, 页面 x, 页面 y)，无效时返回 None。"""
        if self.layout is None or self.renderer is None:
            return None
        try:
            wx, wy = float(pos.x()), float(pos.y())
        except Exception:
            return None
        z = self.zoom
        rel_y = wy - self.MARGIN
        if rel_y < 0:
            return None
        stride = self._page_h() * z + self.PAGE_GAP
        idx = int(rel_y // stride)
        if idx < 0 or idx >= self._page_count():
            return None
        local_y = rel_y - idx * stride
        if local_y > self._page_h() * z + 0.5:
            return None
        px = (wx - self.page_left()) / z
        py = local_y / z
        if px < -6.0 or px > self._page_w() + 6.0:
            return None
        return idx, px, py

    def hit_measure_handle(self, pos):
        """命中某小节右端的可拖动小节线（返回 measure_handles 里的字典）。"""
        if self.layout is None:
            return None
        pg = self._pos_to_page(pos)
        if pg is None:
            return None
        idx, px, py = pg
        cands = []
        for h in getattr(self.layout, "measure_handles", []) or []:
            if int(h.get("page", -1)) != idx:
                continue
            if abs(px - float(h.get("x", 0.0))) <= 6.0 and float(h.get("y0", 0.0)) - 6.0 <= py <= float(h.get("y1", 0.0)) + 6.0:
                cands.append(h)
        if not cands:
            return None
        cands.sort(key=lambda h: abs(px - float(h.get("x", 0.0))))
        return cands[0]

    def mousePressEvent(self, event):
        # 点击画布时把键盘焦点交给画布，便于直接键盘输入简谱（不抢占输入框/下拉框焦点）
        if event.button() in (Qt.LeftButton, Qt.RightButton):
            try:
                self.setFocus(Qt.MouseFocusReason)
            except Exception:
                pass
        if event.button() == Qt.RightButton:
            sb = self.hit_symbol(event.position())
            if sb is not None and getattr(sb, "kind", "") != "blank":
                self.symbol_context_menu.emit(sb, event.globalPosition().toPoint())
                event.accept()
                return
            zb = self.hit_lyric_zone(event.position())
            if zb is not None:
                self.lyric_zone_context_menu.emit(zb, event.globalPosition().toPoint())
                event.accept()
                return
        if event.button() == Qt.LeftButton:
            h = self.hit_measure_handle(event.position())
            if h is not None:
                pg = self._pos_to_page(event.position())
                if pg is not None:
                    idx, px, _py = pg
                    self._drag_handle = dict(h)
                    self._drag_handle.update({"_dragging": True, "_px0": px, "_w0": float(h.get("outer_w", 0.0)),
                                              "_pg": idx, "cur_px": float(h.get("x", 0.0)),
                                              "cur_w": float(h.get("outer_w", 0.0))})
                    self._hover_handle = self._drag_handle
                    self.setCursor(Qt.SplitHCursor)
                    self.update()
                    event.accept()
                    return
            sb = self.hit_symbol(event.position())
            if sb is not None:
                self.selected = sb
                self.update()
                self.symbol_clicked.emit(sb)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            h = self.hit_measure_handle(event.position())
            if h is not None:
                self.measure_reset.emit(int(h.get("measure", 0)))
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_handle is not None:
            pg = self._pos_to_page(event.position())
            if pg is not None:
                idx, px, _py = pg
                h = self._drag_handle
                h["cur_px"] = px
                h["cur_w"] = max(70.0, h.get("_w0", 0.0) + (px - h.get("_px0", px)))
                self.setCursor(Qt.SplitHCursor)
                self.update()
            event.accept()
            return
        h = self.hit_measure_handle(event.position())
        if h is not None:
            self._hover_handle = dict(h)
            self.setCursor(Qt.SplitHCursor)
            self.update()
            return
        if self._hover_handle is not None:
            self._hover_handle = None
            self.update()
        sb = self.hit_symbol(event.position())
        self.setCursor(Qt.PointingHandCursor if sb is not None else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_handle is not None:
            h = self._drag_handle
            pg = self._pos_to_page(event.position())
            if pg is not None:
                _idx, px, _py = pg
                new_w = max(70.0, float(h.get("_w0", 0.0)) + (px - float(h.get("_px0", px))))
            else:
                new_w = float(h.get("cur_w", h.get("_w0", 0.0)))
            measure_no = int(h.get("measure", 0))
            self._drag_handle = None
            self._hover_handle = None
            self.setCursor(Qt.ArrowCursor)
            self.update()
            if measure_no > 0 and new_w > 0:
                self.measure_resized.emit(measure_no, float(new_w))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        # Ctrl + 鼠标滚轮：缩放页面（不滚动页面）；普通滚轮交给外层滚动区
        if event.modifiers() & Qt.ControlModifier:
            dy = event.angleDelta().y()
            if dy != 0:
                steps = max(-3.0, min(3.0, dy / 120.0))
                z = max(0.25, min(4.0, self.zoom * (1.1 ** steps)))
                self.zoom_requested.emit(z)
                event.accept()
                return
        super().wheelEvent(event)

    # ------------------------------------------------------------------ 定位 / 滚动
    def _boxes_for_beat(self, beat):
        if not self.layout:
            return []
        try:
            b = float(beat)
        except Exception:
            return []
        out = []
        for sb in self.layout.symbols:
            try:
                bs, be = float(sb.beat_start), float(sb.beat_end)
            except Exception:
                continue
            if bs <= b < be:
                gi = sb.group
                srcs = self.layout.groups[gi].sources if gi < len(self.layout.groups) else []
                if self.active_sources and srcs and not any(s in self.active_sources for s in srcs):
                    continue
                out.append(sb)
        return out

    def scroll_target_for_beat(self, beat) -> int | None:
        """返回让当前小节滚动到视口上方约 42% 处的画布 y 坐标。"""
        boxes = self._boxes_for_beat(beat)
        if not boxes:
            return None
        sb = boxes[0]
        z = self.zoom
        y_top = self.page_top(sb.page) + sb.y * z
        y_bot = self.page_top(sb.page) + (sb.y + sb.h) * z
        return int(max(0, (y_top + y_bot) / 2.0))

    def page_at_y(self, y: float) -> int:
        if not self.layout:
            return 0
        ph = self._page_h() * self.zoom + self.PAGE_GAP
        idx = int((y - self.MARGIN) / ph) if ph > 0 else 0
        return max(0, min(self._page_count() - 1, idx))

    def notify_scroll(self, y: float):
        """由外层滚动区在滚动时调用，用于更新页码标签。"""
        if not self.layout:
            return
        pg = self.page_at_y(y)
        if pg != self._last_page:
            self._last_page = pg
            self.page_changed.emit(pg + 1, self._page_count())