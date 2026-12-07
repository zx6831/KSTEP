"""Layout-matched shimmer skeleton surfaces for Qt desktop views."""

from PySide6 import QtCore, QtGui, QtWidgets

from .appearance import colors


def _reduced_motion() -> bool:
    app = QtWidgets.QApplication.instance()
    return bool(app and app.property("terminalReducedMotion"))


_SHEEN_PERIOD_MS = 1850.0
_TILT_COS = 0.9510565  # cos(18 deg) -> matches CSS linear-gradient(108deg, ...)
_TILT_SIN = 0.3090170  # sin(18 deg)
_TILT_TAN = 0.3249197  # tan(18 deg)


def skeleton_tokens(palette):
    """Return soft neutral bone tokens and translucent sheen colors for the active theme."""
    bg = QtGui.QColor(palette["bg"])
    is_dark = bg.lightness() < 128
    if is_dark:
        return {
            "bg": bg,
            "base": QtGui.QColor("#202936"),
            "soft": QtGui.QColor("#1a222d"),
            "strong": QtGui.QColor("#283344"),
            "line": QtGui.QColor("#232d3b"),
            "sheen_peak": QtGui.QColor(255, 255, 255, 36),
            "sheen_edge": QtGui.QColor(255, 255, 255, 0),
        }
    return {
        "bg": bg,
        "base": QtGui.QColor("#e8ecf2"),
        "soft": QtGui.QColor("#f1f4f8"),
        "strong": QtGui.QColor("#dee4ec"),
        "line": QtGui.QColor("#ebeff4"),
        "sheen_peak": QtGui.QColor(255, 255, 255, 192),
        "sheen_edge": QtGui.QColor(255, 255, 255, 0),
    }


def _blend(base: QtGui.QColor, overlay: QtGui.QColor) -> QtGui.QColor:
    a = overlay.alphaF()
    return QtGui.QColor(
        int(round(base.red() * (1.0 - a) + overlay.red() * a)),
        int(round(base.green() * (1.0 - a) + overlay.green() * a)),
        int(round(base.blue() * (1.0 - a) + overlay.blue() * a)),
    )


class ShimmerSurface(QtWidgets.QWidget):
    """Base widget providing a constant-speed, slightly tilted translucent shimmer sweep."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._phase = 0.0
        self._clock = QtCore.QElapsedTimer()
        self._animation = QtCore.QTimer(self)
        self._animation.setInterval(33)
        self._animation.timeout.connect(self._tick)

    def _tick(self):
        if not self._clock.isValid():
            self._clock.start()
        self._phase = (self._clock.elapsed() % int(_SHEEN_PERIOD_MS)) / _SHEEN_PERIOD_MS
        self.update()

    def _sync_animation(self):
        if self.isVisible() and not _reduced_motion():
            if not self._clock.isValid():
                self._clock.start()
            if not self._animation.isActive():
                self._animation.start()
        else:
            self._animation.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._animation.stop()

    def _sheen_geometry(self):
        width = max(1.0, float(self.width()))
        height = max(1.0, float(self.height()))
        band = max(110.0, width * 0.24)
        tilt_pad = height * _TILT_TAN * 0.55
        travel = width + 2.0 * (band + tilt_pad)
        cx = -band - tilt_pad + self._phase * travel
        cy = height * 0.5
        dx = band * _TILT_COS
        dy = band * _TILT_SIN
        return cx - dx, cy - dy, cx + dx, cy + dy

    def brush(self, palette):
        """Return a tilted linear shimmer brush (used directly or inspected by tests)."""
        tokens = skeleton_tokens(palette)
        base = tokens["base"]
        if not self._animation.isActive():
            return QtGui.QBrush(base)
        x0, y0, x1, y1 = self._sheen_geometry()
        peak = _blend(base, tokens["sheen_peak"])
        gradient = QtGui.QLinearGradient(x0, y0, x1, y1)
        gradient.setColorAt(0.0, base)
        gradient.setColorAt(0.5, peak)
        gradient.setColorAt(1.0, base)
        return QtGui.QBrush(gradient)

    def paint_sheen(self, painter, palette, clip_path=None):
        """Paint one unified translucent, slightly tilted light ribbon sweeping left to right."""
        if not self._animation.isActive():
            return
        tokens = skeleton_tokens(palette)
        x0, y0, x1, y1 = self._sheen_geometry()
        gradient = QtGui.QLinearGradient(x0, y0, x1, y1)
        gradient.setColorAt(0.0, tokens["sheen_edge"])
        gradient.setColorAt(0.32, tokens["sheen_edge"])
        gradient.setColorAt(0.50, tokens["sheen_peak"])
        gradient.setColorAt(0.68, tokens["sheen_edge"])
        gradient.setColorAt(1.0, tokens["sheen_edge"])
        painter.save()
        if clip_path is not None:
            painter.setClipPath(clip_path)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.fillRect(self.rect(), QtGui.QBrush(gradient))
        painter.restore()

    def begin_paint(self):
        palette = colors()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QtGui.QColor(palette["bg"]))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        return painter, palette


class LoadingSkeleton(ShimmerSurface):
    """Layout-matched loading skeleton for native Qt tables, logs, fills, and charts."""

    def __init__(self, layout_kind="table", parent=None):
        super().__init__(parent)
        self.layout_kind = layout_kind
        self.setObjectName(f"loadingSkeleton_{layout_kind}")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (
            QtCore.QEvent.Type.Resize,
            QtCore.QEvent.Type.Show,
        ):
            self.setGeometry(watched.rect())
            if not self.isHidden():
                self.raise_()
        return super().eventFilter(watched, event)

    def set_loading(self, active: bool):
        parent = self.parentWidget()
        if active:
            if parent is not None:
                self.setGeometry(parent.rect())
            self.show()
            self.raise_()
        else:
            self.hide()

    def paintEvent(self, event):
        painter, palette = self.begin_paint()
        tokens = skeleton_tokens(palette)
        bones = QtGui.QPainterPath()
        width, height = self.width(), self.height()

        def bone(x, y, w, h, tone="base", radius=4.0):
            if w <= 0 or h <= 0:
                return
            rect = QtCore.QRectF(x, y, w, h)
            painter.setBrush(tokens[tone])
            painter.drawRoundedRect(rect, radius, radius)
            bones.addRoundedRect(rect, radius, radius)

        def hairline(x, y, w, h):
            if w <= 0 or h <= 0:
                return
            painter.setBrush(tokens["line"])
            painter.drawRect(QtCore.QRectF(x, y, w, h))

        if self.layout_kind == "chart":
            pad_x, pad_top, pad_bot = 16.0, 14.0, 26.0
            axis_w = 50.0
            plot_w = max(80.0, width - pad_x * 2.0 - axis_w)
            plot_h = max(60.0, height - pad_top - pad_bot)
            # Horizontal gridlines + right axis ticks
            for idx in range(4):
                gy = pad_top + plot_h * idx / 3.0
                hairline(pad_x, gy, plot_w, 1.0)
                bone(pad_x + plot_w + 10.0, gy - 4.0, axis_w - 14.0, 9.0, "soft", 3.0)
            # Gentle equity curve area silhouette
            pts = (
                (0.00, 0.78), (0.12, 0.66), (0.24, 0.71), (0.36, 0.50),
                (0.48, 0.56), (0.60, 0.34), (0.72, 0.40), (0.86, 0.22), (1.00, 0.14),
            )
            wave = QtGui.QPainterPath()
            wave.moveTo(pad_x, pad_top + plot_h)
            for fx, fy in pts:
                wave.lineTo(pad_x + fx * plot_w, pad_top + fy * plot_h)
            wave.lineTo(pad_x + plot_w, pad_top + plot_h)
            wave.closeSubpath()
            painter.setBrush(tokens["soft"])
            painter.drawPath(wave)
            bones.addPath(wave)
            # Bottom time ticks
            for idx in range(5):
                tx = pad_x + idx * (plot_w - 44.0) / 4.0
                bone(tx, height - 16.0, 44.0, 8.0, "soft", 3.0)
            self.paint_sheen(painter, palette, bones)
            return

        if self.layout_kind == "logs":
            row_h = 34.0
            max_rows = min(10, max(1, (height - 16) // int(row_h)))
            for r in range(max_rows):
                ry = 12.0 + r * row_h
                bone(14.0, ry + 11.0, 74.0, 10.0, "soft", 4.0)
                bone(102.0, ry + 9.0, 46.0, 14.0, "base", 4.0)
                msg_w = max(80.0, (width - 178.0) * (0.76, 0.58, 0.84, 0.66)[r % 4])
                bone(164.0, ry + 11.0, msg_w, 10.0, "base", 4.0)
                hairline(12.0, ry + row_h - 1.0, width - 24.0, 1.0)
            self.paint_sheen(painter, palette, bones)
            return

        # Table / Fills layout
        header_h = 34.0
        row_h = 40.0
        hairline(0.0, header_h - 1.0, width, 1.0)
        if self.layout_kind == "fills":
            weights = (14, 12, 10, 9, 11, 10, 10, 12, 12)
        else:
            weights = (18, 13, 13, 14, 14, 14, 14)

        total_w = float(sum(weights))
        pad = 12.0
        usable = max(60.0, width - 2.0 * pad)
        cols = []
        cursor = pad
        for idx, w in enumerate(weights):
            col_w = usable * (w / total_w)
            right_align = (self.layout_kind == "fills" and 3 <= idx <= 8) or (self.layout_kind != "fills" and idx >= 2)
            cols.append((cursor + 6.0, max(16.0, col_w - 14.0), right_align))
            cursor += col_w

        for cx, cw, right_align in cols:
            hw = min(cw * 0.58, 56.0)
            hx = (cx + cw - hw) if right_align else cx
            bone(hx, 12.0, hw, 9.0, "soft", 3.0)

        max_rows = min(8, max(1, (height - int(header_h) - 8) // int(row_h)))
        for r in range(max_rows):
            ry = header_h + r * row_h
            hairline(0.0, ry + row_h - 1.0, width, 1.0)
            for c_idx, (cx, cw, right_align) in enumerate(cols):
                ratio = (0.76, 0.54, 0.68, 0.60)[(r + c_idx) % 4]
                rw = max(16.0, cw * ratio)
                rx = (cx + cw - rw) if right_align else cx
                tone = "strong" if c_idx == 0 else ("soft" if c_idx == len(cols) - 1 else "base")
                bone(rx, ry + (row_h - 11.0) / 2.0, rw, 11.0, tone, 4.0)

        self.paint_sheen(painter, palette, bones)


class AccountAnalysisSkeleton(ShimmerSurface):
    """Full-window layout-matched skeleton covering AccountAnalysisWidget until views render."""

    def __init__(self, parent, *, real=False):
        super().__init__(parent)
        self.real = bool(real)
        self.setObjectName("accountAnalysisSkeleton")
        self.setAccessibleName("正在加载账户分析")
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (
            QtCore.QEvent.Type.Resize,
            QtCore.QEvent.Type.Show,
        ):
            self.setGeometry(watched.rect())
            if not self.isHidden():
                self.raise_()
        return super().eventFilter(watched, event)

    def finish(self):
        self.hide()

    def paintEvent(self, event):
        painter, palette = self.begin_paint()
        tokens = skeleton_tokens(palette)
        bones = QtGui.QPainterPath()
        width, height = float(self.width()), float(self.height())

        def bone(x, y, w, h, tone="base", radius=4.5):
            if w <= 0 or h <= 0:
                return
            rect = QtCore.QRectF(x, y, w, h)
            painter.setBrush(tokens[tone])
            painter.drawRoundedRect(rect, radius, radius)
            bones.addRoundedRect(rect, radius, radius)

        def hairline(x, y, w, h):
            if w <= 0 or h <= 0:
                return
            painter.setBrush(tokens["line"])
            painter.drawRect(QtCore.QRectF(x, y, w, h))

        # Match AccountAnalysisWidget board frame (12px outer + 16px/12px inner padding)
        left = 28.0
        right = max(left + 240.0, width - 28.0)
        inner_w = right - left
        y = 24.0

        # 1. Heading row: title + pill account capsule + optional right settings button
        bone(left, y + 4.0, 88.0, 22.0, "strong", 5.0)
        bone(left + 100.0, y, 108.0, 30.0, "base", 15.0)
        if not self.real:
            bone(right - 64.0, y, 64.0, 30.0, "base", 6.0)
        y += 46.0

        # 2. Headline KPI row: 3 equal columns with 1px dividers + right period combo & export button
        ctrl_w = 186.0
        kpi_w = max(240.0, inner_w - ctrl_w - 16.0)
        col_w = kpi_w / 3.0
        for idx in range(3):
            cx = left + idx * col_w
            if idx > 0:
                hairline(cx - 8.0, y + 2.0, 1.0, 44.0)
            bone(cx, y, min(96.0, col_w - 24.0), 11.0, "soft", 3.5)
            bone(cx, y + 20.0, min(144.0 if idx == 0 else 118.0, col_w - 24.0), 24.0, "base", 5.0)
        bone(right - ctrl_w, y + 8.0, 106.0, 32.0, "base", 6.0)
        bone(right - 70.0, y + 8.0, 70.0, 32.0, "base", 6.0)
        y += 60.0

        # 3. Secondary KPI row: 5 (real) or 6 (paper) equal metric columns
        sec_count = 5 if self.real else 6
        sec_w = inner_w / sec_count
        for idx in range(sec_count):
            sx = left + idx * sec_w
            bone(sx, y, min(84.0, sec_w - 20.0), 10.0, "soft", 3.5)
            bone(sx, y + 18.0, min(92.0, sec_w - 24.0), 14.0, "base", 4.0)
        y += 46.0

        # 4. Tabs row (盈亏曲线 / 日历 / 成交) + bottom divider
        tab_cursor = left
        for idx, tw in enumerate((62.0, 42.0, 42.0)):
            bone(tab_cursor, y + 6.0, tw, 12.0, "strong" if idx == 0 else "base", 4.0)
            tab_cursor += tw + 24.0
        y += 30.0
        hairline(left, y, inner_w, 1.0)
        y += 12.0

        # 5. Main horizontal split: 70% left (chart + fills table) / 30% right (calendar)
        body_h = max(180.0, height - y - 24.0)
        cal_w = max(280.0, min(410.0, inner_w * 0.30))
        left_w = max(240.0, inner_w - cal_w - 16.0)
        cal_x = left + left_w + 16.0

        # 5a. Left top: Equity & Drawdown dual-axis chart (~60% of body_h)
        chart_h = max(130.0, body_h * 0.58)
        # Legend strip
        bone(left, y + 2.0, 124.0, 10.0, "soft", 3.5)
        bone(left + 144.0, y + 2.0, 96.0, 10.0, "soft", 3.5)
        bone(left + left_w - 132.0, y - 2.0, 60.0, 22.0, "base", 11.0)
        bone(left + left_w - 64.0, y - 2.0, 60.0, 22.0, "base", 11.0)

        plot_top = y + 30.0
        plot_x = left + 46.0
        plot_w = max(120.0, left_w - 92.0)
        plot_h = max(70.0, chart_h - 58.0)
        for idx in range(4):
            gy = plot_top + plot_h * idx / 3.0
            hairline(plot_x, gy, plot_w, 1.0)
            bone(left, gy - 4.0, 36.0, 9.0, "soft", 3.0)
            bone(plot_x + plot_w + 10.0, gy - 4.0, 34.0, 9.0, "soft", 3.0)
        wave_pts = (
            (0.00, 0.78), (0.12, 0.64), (0.24, 0.70), (0.36, 0.48),
            (0.48, 0.54), (0.60, 0.32), (0.72, 0.38), (0.86, 0.20), (1.00, 0.14),
        )
        wave = QtGui.QPainterPath()
        wave.moveTo(plot_x, plot_top + plot_h)
        for fx, fy in wave_pts:
            wave.lineTo(plot_x + fx * plot_w, plot_top + fy * plot_h)
        wave.lineTo(plot_x + plot_w, plot_top + plot_h)
        wave.closeSubpath()
        painter.setBrush(tokens["soft"])
        painter.drawPath(wave)
        bones.addPath(wave)
        for idx in range(5):
            tx = plot_x + idx * (plot_w - 48.0) / 4.0
            bone(tx, plot_top + plot_h + 10.0, 48.0, 8.0, "soft", 3.0)

        # 5b. Left bottom: Fills / Daily table (~40% of body_h)
        tbl_top = y + chart_h + 10.0
        tbl_h = max(80.0, body_h - chart_h - 10.0)
        hairline(left, tbl_top, left_w, 1.0)
        hairline(left, tbl_top + 32.0, left_w, 1.0)
        t_weights = (20, 14, 10, 14, 14, 14, 14)
        t_total = float(sum(t_weights))
        tx = left
        t_cols = []
        for idx, tw in enumerate(t_weights):
            cw = left_w * (tw / t_total)
            t_cols.append((tx + 6.0, max(16.0, cw - 12.0), idx >= 3))
            tx += cw
        for cx, cw, right_align in t_cols:
            hw = min(cw * 0.56, 54.0)
            hx = (cx + cw - hw) if right_align else cx
            bone(hx, tbl_top + 11.0, hw, 9.0, "soft", 3.0)
        row_h = 33.0
        max_rows = min(6, max(1, int(max(0.0, tbl_h - 34.0) // row_h)))
        for r in range(max_rows):
            ry = tbl_top + 34.0 + r * row_h
            hairline(left, ry + row_h - 1.0, left_w, 1.0)
            for c_idx, (cx, cw, right_align) in enumerate(t_cols):
                rw = max(16.0, cw * (0.74, 0.56, 0.66, 0.60)[(r + c_idx) % 4])
                rx = (cx + cw - rw) if right_align else cx
                bone(rx, ry + (row_h - 10.0) / 2.0, rw, 10.0, "base", 3.5)

        # 5c. Right: PnL Calendar skeleton
        hairline(cal_x - 8.0, y, 1.0, body_h)
        cal_mid = cal_x + cal_w * 0.5
        bone(cal_mid - 78.0, y + 4.0, 26.0, 26.0, "base", 13.0)
        bone(cal_mid - 42.0, y + 9.0, 84.0, 16.0, "strong", 4.5)
        bone(cal_mid + 52.0, y + 4.0, 26.0, 26.0, "base", 13.0)

        leg_y = y + 42.0
        for idx in range(3):
            lx = cal_mid - 88.0 + idx * 64.0
            bone(lx, leg_y, 46.0, 9.0, "soft", 3.0)

        gap = 6.0
        cell_w = (cal_w - gap * 6.0) / 7.0
        wk_y = y + 64.0
        for c in range(7):
            wx = cal_x + c * (cell_w + gap)
            bone(wx + cell_w * 0.2, wk_y, cell_w * 0.6, 9.0, "soft", 3.0)

        grid_y = wk_y + 20.0
        cell_h = max(32.0, min(46.0, (body_h - 210.0) / 5.0))
        for r in range(5):
            for c in range(7):
                cx = cal_x + c * (cell_w + gap)
                cy = grid_y + r * (cell_h + gap)
                bone(cx, cy, cell_w, cell_h, "soft", 6.5)
                bone(cx + 6.0, cy + 6.0, min(16.0, cell_w - 12.0), 8.0, "base", 3.0)
                if c < 5 and not (r == 4 and c > 2):
                    bone(cx + 6.0, cy + cell_h - 14.0, max(12.0, (cell_w - 12.0) * 0.7), 7.5, "strong", 3.0)

        sum_y = grid_y + 5.0 * (cell_h + gap) + 12.0
        if sum_y + 60.0 < y + body_h:
            hairline(cal_x, sum_y, cal_w, 1.0)
            bone(cal_x, sum_y + 14.0, 104.0, 13.0, "strong", 4.0)
            for row_i, (lw, vw) in enumerate(((64.0, 82.0), (84.0, 74.0), (72.0, 88.0))):
                ry = sum_y + 42.0 + row_i * 24.0
                if ry + 12.0 < y + body_h:
                    bone(cal_x, ry, lw, 10.0, "soft", 3.5)
                    bone(cal_x + cal_w - vw, ry, vw, 11.0, "base", 3.5)

        self.paint_sheen(painter, palette, bones)


class WebPageLoadingOverlay(ShimmerSurface):
    """Opaque layout-matched skeleton covering Backtest or Data QWebEngineView during boot."""

    def __init__(self, view, mode="backtest"):
        super().__init__(view.parentWidget())
        self.view = view
        self.mode = mode if mode in {"backtest", "data"} else "backtest"
        self.setObjectName(f"webPageLoading_{self.mode}")
        view.installEventFilter(self)
        if view.parentWidget() is not None:
            view.parentWidget().installEventFilter(self)
        self._sync_geometry()
        self.show()
        self.raise_()

    def _sync_geometry(self):
        parent = self.parentWidget()
        rect = self.view.geometry()
        if rect.width() <= 100 or rect.height() <= 40:
            if parent is not None and parent.width() > 0 and parent.height() > 54:
                rect = QtCore.QRect(0, 54, parent.width(), parent.height() - 54)
        self.setGeometry(rect)

    def eventFilter(self, watched, event):
        if watched in (self.view, self.parentWidget()) and event.type() in (
            QtCore.QEvent.Type.Move,
            QtCore.QEvent.Type.Resize,
            QtCore.QEvent.Type.Show,
        ):
            self._sync_geometry()
            if not self.isHidden():
                self.raise_()
        return super().eventFilter(watched, event)

    def finish(self):
        self.hide()

    def paintEvent(self, event):
        painter, palette = self.begin_paint()
        tokens = skeleton_tokens(palette)
        bones = QtGui.QPainterPath()
        width, height = float(self.width()), float(self.height())
        if width <= 0 or height <= 0:
            return

        def bone(x, y, w, h, tone="base", radius=5.0):
            if w <= 0 or h <= 0:
                return
            rect = QtCore.QRectF(x, y, w, h)
            painter.setBrush(tokens[tone])
            painter.drawRoundedRect(rect, radius, radius)
            bones.addRoundedRect(rect, radius, radius)

        def hairline(x, y, w, h):
            if w <= 0 or h <= 0:
                return
            painter.setBrush(tokens["line"])
            painter.drawRect(QtCore.QRectF(x, y, w, h))

        def card_outline(x, y, w, h, radius=8.0):
            if w <= 0 or h <= 0:
                return
            painter.save()
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.setPen(QtGui.QPen(tokens["line"], 1.0))
            painter.drawRoundedRect(QtCore.QRectF(x + 0.5, y + 0.5, w - 1.0, h - 1.0), radius, radius)
            painter.restore()

        pad_x = 28.0
        max_w = min(1700.0, width) - pad_x * 2.0
        left = max(pad_x, (width - max_w) * 0.5)
        right = left + max(280.0, max_w)
        inner_w = right - left
        y = 24.0

        if self.mode == "backtest":
            # Page head: title + 2 outline buttons on right
            bone(left, y + 4.0, 184.0, 22.0, "strong", 5.0)
            bone(right - 224.0, y, 118.0, 34.0, "base", 6.0)
            bone(right - 98.0, y, 98.0, 34.0, "base", 6.0)
            y += 54.0

            # Major grid: left main report panel + right 340px params panel
            rail_w = 340.0 if inner_w >= 860.0 else 0.0
            gap = 16.0 if rail_w else 0.0
            main_w = inner_w - rail_w - gap
            major_h = min(492.0, max(320.0, height - y - 130.0))

            # Left panel (chart / report canvas)
            card_outline(left, y, main_w, major_h)
            bone(left + 20.0, y + 18.0, 128.0, 15.0, "strong", 4.0)
            bone(left + main_w - 146.0, y + 14.0, 126.0, 24.0, "soft", 5.0)
            plot_x = left + 54.0
            plot_w = max(120.0, main_w - 108.0)
            plot_y = y + 66.0
            plot_h = max(100.0, major_h - 130.0)
            for idx in range(4):
                gy = plot_y + plot_h * idx / 3.0
                hairline(plot_x, gy, plot_w, 1.0)
                bone(left + 14.0, gy - 4.0, 32.0, 8.0, "soft", 3.0)
                bone(plot_x + plot_w + 10.0, gy - 4.0, 32.0, 8.0, "soft", 3.0)
            wave_pts = (
                (0.00, 0.78), (0.14, 0.66), (0.28, 0.70), (0.42, 0.46),
                (0.56, 0.52), (0.72, 0.28), (0.86, 0.34), (1.00, 0.16),
            )
            wave = QtGui.QPainterPath()
            wave.moveTo(plot_x, plot_y + plot_h)
            for fx, fy in wave_pts:
                wave.lineTo(plot_x + fx * plot_w, plot_y + fy * plot_h)
            wave.lineTo(plot_x + plot_w, plot_y + plot_h)
            wave.closeSubpath()
            painter.setBrush(tokens["soft"])
            painter.drawPath(wave)
            bones.addPath(wave)
            hairline(left + 1.0, y + major_h - 46.0, main_w - 2.0, 1.0)
            for idx in range(3):
                bone(left + 20.0 + idx * 136.0, y + major_h - 28.0, 108.0, 11.0, "base", 3.5)

            # Right 340px params panel
            if rail_w:
                rx = left + main_w + gap
                card_outline(rx, y, rail_w, major_h)
                bone(rx + 20.0, y + 18.0, 74.0, 15.0, "strong", 4.0)
                fy = y + 52.0
                fw = rail_w - 40.0
                for _ in range(3):
                    bone(rx + 20.0, fy, 46.0, 10.0, "soft", 3.0)
                    bone(rx + 20.0, fy + 16.0, fw, 32.0, "base", 6.0)
                    fy += 60.0
                # Date pair row
                half = (fw - 12.0) * 0.5
                bone(rx + 20.0, fy, 52.0, 10.0, "soft", 3.0)
                bone(rx + 20.0 + half + 12.0, fy, 52.0, 10.0, "soft", 3.0)
                bone(rx + 20.0, fy + 16.0, half, 32.0, "base", 6.0)
                bone(rx + 20.0 + half + 12.0, fy + 16.0, half, 32.0, "base", 6.0)
                fy += 60.0
                # Capital + cost accordion
                bone(rx + 20.0, fy, 52.0, 10.0, "soft", 3.0)
                bone(rx + 20.0, fy + 16.0, fw, 32.0, "base", 6.0)
                fy += 62.0
                if fy + 40.0 < y + major_h - 56.0:
                    bone(rx + 20.0, fy, fw, 38.0, "soft", 6.0)
                bone(rx + 20.0, y + major_h - 54.0, fw, 36.0, "strong", 18.0)

            # Bottom history panel
            hist_y = y + major_h + 16.0
            hist_h = max(92.0, height - hist_y - 24.0)
            if hist_h >= 72.0:
                card_outline(left, hist_y, inner_w, hist_h)
                bone(left + 20.0, hist_y + 18.0, 112.0, 14.0, "strong", 4.0)
                for r in range(min(3, max(1, int((hist_h - 48.0) // 36.0)))):
                    ry = hist_y + 48.0 + r * 36.0
                    hairline(left + 20.0, ry + 32.0, inner_w - 40.0, 1.0)
                    bone(left + 20.0, ry + 8.0, 160.0, 11.0, "base", 4.0)
                    bone(left + 220.0, ry + 8.0, 110.0, 11.0, "soft", 4.0)
                    bone(right - 120.0, ry + 8.0, 96.0, 11.0, "base", 4.0)
        else:
            # Data Management page layout
            # Page head: title + contract pill + tz pill + right actions
            bone(left, y + 4.0, 136.0, 22.0, "strong", 5.0)
            bone(left + 148.0, y + 4.0, 102.0, 24.0, "base", 4.0)
            bone(left + 260.0, y + 4.0, 72.0, 24.0, "soft", 4.0)
            bone(right - 294.0, y, 88.0, 34.0, "base", 6.0)
            bone(right - 198.0, y, 92.0, 34.0, "base", 6.0)
            bone(right - 98.0, y, 98.0, 34.0, "strong", 6.0)
            y += 54.0

            # Inventory panel (top)
            inv_h = min(296.0, max(210.0, (height - y - 40.0) * 0.42))
            card_outline(left, y, inner_w, inv_h)
            # Source tabs + coverage rail
            bone(left + 20.0, y + 16.0, 224.0, 32.0, "soft", 7.0)
            bone(left + 24.0, y + 20.0, 108.0, 24.0, "strong", 5.0)
            bone(left + 20.0, y + 64.0, inner_w - 40.0, 24.0, "soft", 5.0)
            hairline(left + 1.0, y + 104.0, inner_w - 2.0, 1.0)
            # Inventory table rows
            inv_weights = (15, 10, 14, 19, 19, 23)
            inv_total = float(sum(inv_weights))
            row_y = y + 114.0
            max_inv = min(4, max(1, int((y + inv_h - row_y - 8.0) // 42.0)))
            for r in range(max_inv):
                ry = row_y + r * 42.0
                hairline(left + 16.0, ry + 41.0, inner_w - 32.0, 1.0)
                cx = left + 20.0
                usable = inner_w - 40.0
                for c_idx, w in enumerate(inv_weights):
                    cw = usable * (w / inv_total)
                    if c_idx == 5:
                        bone(cx + cw - 116.0, ry + 8.0, 52.0, 24.0, "base", 5.0)
                        bone(cx + cw - 56.0, ry + 8.0, 52.0, 24.0, "base", 5.0)
                    else:
                        bw = max(24.0, (cw - 18.0) * 0.68)
                        bx = (cx + cw - bw - 8.0) if c_idx == 2 else cx
                        bone(bx, ry + 14.0, bw, 11.0, "base" if c_idx in (0, 2) else "soft", 4.0)
                    cx += cw

            # Detail panel (bottom: K-line preview / logs)
            det_y = y + inv_h + 16.0
            det_h = max(180.0, height - det_y - 24.0)
            card_outline(left, det_y, inner_w, det_h)
            bone(left + 20.0, det_y + 16.0, 96.0, 16.0, "strong", 4.0)
            bone(left + 136.0, det_y + 16.0, 84.0, 16.0, "base", 4.0)
            bone(right - 220.0, det_y + 12.0, 200.0, 28.0, "soft", 6.0)
            hairline(left + 1.0, det_y + 52.0, inner_w - 2.0, 1.0)
            c_weights = (19, 11.5, 11.5, 11.5, 11.5, 11.5, 11.5, 12)
            c_total = float(sum(c_weights))
            c_row_y = det_y + 62.0
            max_c = min(8, max(1, int((det_y + det_h - c_row_y - 8.0) // 38.0)))
            for r in range(max_c):
                ry = c_row_y + r * 38.0
                hairline(left + 16.0, ry + 37.0, inner_w - 32.0, 1.0)
                cx = left + 20.0
                usable = inner_w - 40.0
                for c_idx, w in enumerate(c_weights):
                    cw = usable * (w / c_total)
                    bw = max(20.0, (cw - 14.0) * (0.76 if c_idx == 0 else 0.62))
                    bx = cx if c_idx == 0 else (cx + cw - bw - 6.0)
                    bone(bx, ry + 13.0, bw, 10.0, "soft" if c_idx in (0, 6, 7) else "base", 3.5)
                    cx += cw

        self.paint_sheen(painter, palette, bones)
