"""Opaque startup skeleton over the desktop WebEngine surface matching index.html."""

from PySide6 import QtCore, QtGui

from .loading_skeleton import ShimmerSurface, skeleton_tokens


class ClientLoadingOverlay(ShimmerSurface):
    def __init__(self, view, mode="terminal"):
        # A sibling of the WebEngine view keeps the cover above its render widget
        # while the underlying page continues measuring and preparing the chart.
        super().__init__(view.parentWidget())
        self.view = view
        self.mode = mode if mode in {"terminal", "chart"} else "terminal"
        self.setObjectName("clientLoading")
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        if self.mode == "chart":
            self.set_stage("正在加载全屏 K 线", "正在同步行情与图表，请稍候")
        else:
            self.set_stage("正在连接交易终端", "正在自动登录，请稍候")
        view.installEventFilter(self)
        self.setGeometry(view.geometry())
        self.show()
        self.raise_()

    def set_mode(self, mode):
        target = mode if mode in {"terminal", "chart"} else "terminal"
        if self.mode == target:
            return
        self.mode = target
        self.update()

    def eventFilter(self, watched, event):
        if watched is self.view and event.type() in (QtCore.QEvent.Type.Move, QtCore.QEvent.Type.Resize):
            self.setGeometry(self.view.geometry())
            if not self.isHidden():
                self.raise_()
        return super().eventFilter(watched, event)

    def set_stage(self, title, detail):
        self.setAccessibleName(title)
        self.setAccessibleDescription(detail)
        self.raise_()
        self.update()

    def finish(self):
        self.hide()

    def paintEvent(self, event):
        painter, palette = self.begin_paint()
        tokens = skeleton_tokens(palette)
        bones = QtGui.QPainterPath()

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

        width, height = float(self.width()), float(self.height())
        if self.mode == "chart":
            self._paint_chart(bone, hairline, width, height)
        else:
            self._paint_terminal(bone, hairline, width, height)

        self.paint_sheen(painter, palette, bones)

    def _paint_terminal(self, bone, hairline, width, height):
        # 1. Unified 54px topnav (brand mark + wordmark + 4 nav links + settings + theme + account pill)
        nav_h = 54.0
        bone(24.0, 15.0, 24.0, 24.0, "base", 6.0)
        bone(56.0, 20.0, 84.0, 14.0, "base", 4.0)
        nav_cursor = 174.0
        for label_w in (36.0, 56.0, 36.0, 56.0):
            if nav_cursor + 20.0 + label_w < width - 236.0:
                bone(nav_cursor, 20.0, 14.0, 14.0, "soft", 4.0)
                bone(nav_cursor + 20.0, 21.5, label_w, 11.0, "base", 4.0)
                nav_cursor += 20.0 + label_w + 24.0
        bone(width - 224.0, 10.0, 34.0, 34.0, "base", 17.0)
        bone(width - 178.0, 10.0, 34.0, 34.0, "base", 17.0)
        bone(width - 132.0, 11.0, 108.0, 32.0, "base", 16.0)
        hairline(0.0, nav_h - 1.0, width, 1.0)

        # 2. Main workspace split: market-column (left) + 312px side-panel (right)
        rail_w = 312.0 if width >= 920.0 else 0.0
        market_w = width - rail_w
        if rail_w:
            hairline(market_w, nav_h, 1.0, height - nav_h)

        # 3. Left column split: multi-coin markets table (top) + 242px bottom positions panel
        bottom_h = min(242.0, max(120.0, (height - nav_h) * 0.34))
        markets_h = max(160.0, height - nav_h - bottom_h)

        # 3a. Markets toolbar (62px): segmented tabs (全部/自选) + circle search icon
        tb_top = nav_h
        tb_h = 62.0
        bone(28.0, tb_top + 13.0, 134.0, 36.0, "soft", 8.0)
        bone(31.0, tb_top + 16.0, 64.0, 30.0, "strong", 6.0)
        bone(178.0, tb_top + 14.0, 34.0, 34.0, "base", 17.0)
        hairline(0.0, tb_top + tb_h - 1.0, market_w, 1.0)

        # 3b. Markets 8-column header (40px) & 58px coin rows
        table_x = 20.0
        table_w = max(240.0, market_w - 40.0)
        col_pcts = (0.23, 0.115, 0.095, 0.11, 0.11, 0.09, 0.125, 0.125)
        col_bounds = []
        cx = table_x
        for pct in col_pcts:
            cw = table_w * pct
            col_bounds.append((cx, cw))
            cx += cw

        head_top = tb_top + tb_h
        head_h = 40.0
        hairline(table_x, head_top + head_h - 1.0, table_w, 1.0)
        head_widths = (44.0, 42.0, 42.0, 42.0, 42.0, 42.0, 56.0, 32.0)
        for idx, ((x0, cw), hw) in enumerate(zip(col_bounds, head_widths)):
            w = min(hw, cw - 12.0)
            if idx == 0:
                hx = x0 + 18.0
            elif idx == 6:
                hx = x0 + (cw - w) * 0.5
            else:
                pad_r = 18.0 if idx == 7 else 14.0
                hx = x0 + cw - pad_r - w
            bone(hx, head_top + 15.0, w, 10.0, "soft", 3.0)

        row_top = head_top + head_h
        row_h = 58.0
        avail_rows_h = max(0.0, (nav_h + markets_h) - row_top)
        row_count = min(9, max(1, int(avail_rows_h // row_h)))
        sym_widths = (74.0, 62.0, 78.0, 86.0, 64.0, 72.0, 66.0, 80.0, 70.0)
        num_ratios = (0.64, 0.56, 0.62, 0.58)
        for r in range(row_count):
            ry = row_top + r * row_h
            hairline(table_x, ry + row_h - 1.0, table_w, 1.0)
            # Col 0: star + coin circle + symbol + perp tag
            x0, cw0 = col_bounds[0]
            bone(x0 + 18.0, ry + 22.0, 14.0, 14.0, "soft", 4.0)
            bone(x0 + 42.0, ry + 15.0, 28.0, 28.0, "base", 14.0)
            sw = min(sym_widths[r % len(sym_widths)], max(32.0, cw0 - 122.0))
            bone(x0 + 80.0, ry + 22.5, sw, 13.0, "base", 4.0)
            if x0 + 80.0 + sw + 38.0 < x0 + cw0:
                bone(x0 + 80.0 + sw + 7.0, ry + 20.0, 32.0, 18.0, "soft", 4.0)
            # Cols 1..5: right-aligned tabular numeric metrics
            for c_idx in range(1, 6):
                xc, cwc = col_bounds[c_idx]
                nw = min(66.0, max(24.0, (cwc - 24.0) * num_ratios[(r + c_idx) % 4]))
                bone(xc + cwc - 14.0 - nw, ry + 23.0, nw, 12.0, "base", 4.0)
            # Col 6: centered mini 24h sparkline placeholder
            x6, cw6 = col_bounds[6]
            sp_w = min(82.0, max(36.0, cw6 - 16.0))
            bone(x6 + (cw6 - sp_w) * 0.5, ry + 18.0, sp_w, 22.0, "soft", 5.0)
            # Col 7: right-aligned pill button ("展开 K 线")
            x7, cw7 = col_bounds[7]
            bw = min(76.0, max(44.0, cw7 - 22.0))
            bone(x7 + cw7 - 18.0 - bw, ry + 15.0, bw, 28.0, "base", 14.0)

        # 3c. Bottom 242px positions/orders panel
        bot_top = nav_h + markets_h
        hairline(0.0, bot_top, market_w, 1.0)
        tab_cursor = 18.0
        for idx, span in enumerate((52.0, 66.0, 54.0, 54.0, 54.0)):
            if tab_cursor + span < market_w - 120.0:
                bone(tab_cursor, bot_top + 16.0, span, 11.0, "strong" if idx == 0 else "base", 4.0)
                tab_cursor += span + 22.0
        if market_w > 380.0:
            bone(market_w - 110.0, bot_top + 16.0, 92.0, 11.0, "soft", 4.0)
        hairline(0.0, bot_top + 43.0, market_w, 1.0)

        pos_head_y = bot_top + 43.0
        hairline(0.0, pos_head_y + 32.0, market_w, 1.0)
        pos_cols = (0.18, 0.09, 0.10, 0.12, 0.12, 0.10, 0.10, 0.09, 0.10)
        usable_w = max(200.0, market_w - 28.0)
        px = 14.0
        pos_bounds = []
        for pct in pos_cols:
            pw = usable_w * pct
            pos_bounds.append((px, pw))
            px += pw
        for idx, (x0, pw) in enumerate(pos_bounds):
            hw = min(pw * 0.55, 68.0 if idx == 0 else 48.0)
            hx = x0 if idx == 0 else (x0 + pw - hw - 8.0)
            bone(hx, pos_head_y + 11.0, hw, 9.0, "soft", 3.0)

        pos_rows_y = pos_head_y + 32.0
        pos_row_h = 52.0
        pos_count = min(3, max(1, int(max(0.0, height - pos_rows_y) // pos_row_h)))
        for r in range(pos_count):
            ry = pos_rows_y + r * pos_row_h
            hairline(0.0, ry + pos_row_h - 1.0, market_w, 1.0)
            x0, pw0 = pos_bounds[0]
            bone(x0, ry + 12.0, min(92.0, pw0 - 12.0), 12.0, "base", 4.0)
            bone(x0, ry + 30.0, min(64.0, pw0 - 24.0), 9.0, "soft", 3.0)
            for c_idx in range(1, len(pos_bounds) - 1):
                xc, pwc = pos_bounds[c_idx]
                nw = min(64.0, max(24.0, pwc * 0.56))
                bone(xc + pwc - nw - 8.0, ry + 20.0, nw, 11.0, "base", 4.0)
            xl, pwl = pos_bounds[-1]
            if pwl >= 78.0:
                bone(xl + pwl - 80.0, ry + 15.0, 36.0, 22.0, "base", 4.0)
                bone(xl + pwl - 38.0, ry + 15.0, 36.0, 22.0, "base", 4.0)

        # 4. Right 312px side-panel (trade ticket + account summary)
        if rail_w:
            rx = market_w + 19.0
            rw = rail_w - 38.0
            bone(rx, nav_h + 18.0, 36.0, 14.0, "strong", 4.0)
            bone(rx + 60.0, nav_h + 18.0, 36.0, 14.0, "base", 4.0)
            hairline(market_w + 1.0, nav_h + 49.0, rail_w - 1.0, 1.0)

            fy = nav_h + 65.0
            bone(rx, fy, 52.0, 10.0, "soft", 3.0)
            bone(rx + rw - 78.0, fy - 1.0, 78.0, 12.0, "base", 4.0)

            bone(rx, fy + 22.0, rw, 37.0, "soft", 6.0)
            bone(rx + 3.0, fy + 25.0, (rw - 10.0) / 2.0, 31.0, "strong", 4.0)

            bone(rx, fy + 70.0, (rw - 6.0) / 2.0, 31.0, "base", 5.0)
            bone(rx + (rw + 6.0) / 2.0, fy + 70.0, (rw - 6.0) / 2.0, 31.0, "base", 5.0)

            bone(rx, fy + 114.0, 32.0, 11.0, "strong", 3.0)
            bone(rx + 48.0, fy + 114.0, 32.0, 11.0, "base", 3.0)
            bone(rx + rw - 72.0, fy + 114.0, 72.0, 10.0, "soft", 3.0)

            bone(rx, fy + 136.0, 36.0, 10.0, "soft", 3.0)
            bone(rx, fy + 153.0, rw, 42.0, "base", 6.0)
            bone(rx, fy + 206.0, 36.0, 10.0, "soft", 3.0)
            bone(rx, fy + 223.0, rw, 42.0, "base", 6.0)

            # Slider track with 5 small nodes
            sy = fy + 281.0
            hairline(rx, sy + 2.0, rw, 2.0)
            for idx in range(5):
                sx = rx + idx * (rw - 6.0) / 4.0
                bone(sx, sy, 6.0, 6.0, "strong", 3.0)

            bone(rx, fy + 301.0, 68.0, 10.0, "soft", 3.0)
            bone(rx + rw - 64.0, fy + 301.0, 64.0, 10.0, "base", 3.0)
            bone(rx, fy + 321.0, 78.0, 10.0, "soft", 3.0)
            bone(rx + rw - 84.0, fy + 321.0, 84.0, 10.0, "base", 3.0)

            cta_w = (rw - 8.0) / 2.0
            bone(rx, fy + 344.0, cta_w, 46.0, "base", 23.0)
            bone(rx + cta_w + 8.0, fy + 344.0, cta_w, 46.0, "base", 23.0)

            acc_y = max(fy + 410.0, height - 186.0)
            if acc_y + 72.0 < height:
                hairline(market_w + 1.0, acc_y, rail_w - 1.0, 1.0)
                bone(rx, acc_y + 16.0, 52.0, 13.0, "strong", 4.0)
                bone(rx + rw - 78.0, acc_y + 17.0, 44.0, 10.0, "soft", 3.0)
                bone(rx + rw - 26.0, acc_y + 17.0, 26.0, 10.0, "soft", 3.0)
                bone(rx, acc_y + 40.0, 48.0, 10.0, "soft", 3.0)
                bone(rx, acc_y + 58.0, 138.0, 24.0, "base", 5.0)
                for row_i, (lw, vw) in enumerate(((54.0, 76.0), (60.0, 68.0), (54.0, 72.0))):
                    ry = acc_y + 96.0 + row_i * 22.0
                    if ry + 12.0 < height - 6.0:
                        bone(rx, ry, lw, 10.0, "soft", 3.0)
                        bone(rx + rw - vw, ry, vw, 10.0, "base", 3.0)

    def _paint_chart(self, bone, hairline, width, height):
        # 1. 54px chart-only topnav
        nav_h = 54.0
        bone(22.0, 18.0, 96.0, 18.0, "base", 4.0)
        bone(126.0, 21.0, 34.0, 12.0, "soft", 4.0)
        bone(172.0, 17.0, 92.0, 20.0, "base", 4.0)
        bone(width - 178.0, 10.0, 34.0, 34.0, "base", 17.0)
        bone(width - 132.0, 11.0, 108.0, 32.0, "base", 16.0)
        hairline(0.0, nav_h - 1.0, width, 1.0)

        # 2. 42px chart toolbar
        toolbar_top = nav_h
        toolbar_h = 42.0
        for i in range(6):
            bone(14.0 + i * 38.0, toolbar_top + 9.0, 32.0, 24.0, "strong" if i == 2 else "base", 4.0)
        for i, span in enumerate((38.0, 46.0, 54.0)):
            tx = width - 166.0 + i * 54.0
            if tx > 260.0:
                bone(tx, toolbar_top + 14.0, span, 13.0, "soft", 4.0)
        hairline(0.0, toolbar_top + toolbar_h - 1.0, width, 1.0)

        # 3. 29px OHLC strip
        ohlc_top = toolbar_top + toolbar_h
        ohlc_h = 29.0
        bone(14.0, ohlc_top + 9.0, min(360.0, max(120.0, width - 100.0)), 10.0, "soft", 4.0)

        # 4. Main K-line candlestick + volume canvas with 65px right price axis and 30px footer
        canvas_top = ohlc_top + ohlc_h
        footer_h = 30.0
        canvas_h = max(140.0, height - canvas_top - footer_h)
        axis_w = 65.0
        left = 12.0
        right = max(left + 80.0, width - axis_w)
        plot_w = right - left
        time_axis_h = 22.0
        vol_h = max(54.0, canvas_h * 0.23)
        price_top = canvas_top + 12.0
        price_bottom = max(price_top + 60.0, canvas_top + canvas_h - time_axis_h - vol_h)
        price_h = price_bottom - price_top

        hairline(right, canvas_top, 1.0, canvas_h)
        for i in range(5):
            gy = price_top + price_h * i / 4.0
            hairline(left, gy, plot_w, 1.0)
            bone(right + 10.0, gy - 5.0, axis_w - 20.0, 10.0, "soft", 3.0)

        tick_count = max(4, min(8, int(plot_w // 150)))
        for i in range(tick_count):
            gx = left + (i + 0.5) * (plot_w / tick_count)
            hairline(gx, price_top, 1.0, canvas_h - time_axis_h - 12.0)
            bone(gx - 22.0, canvas_top + canvas_h - 15.0, 44.0, 9.0, "soft", 3.0)

        pattern = (
            (0.58, 0.72, 0.50, 0.78), (0.50, 0.63, 0.44, 0.70), (0.45, 0.56, 0.38, 0.62),
            (0.52, 0.66, 0.46, 0.72), (0.40, 0.55, 0.34, 0.62), (0.34, 0.47, 0.28, 0.54),
            (0.39, 0.51, 0.32, 0.58), (0.30, 0.44, 0.22, 0.50), (0.24, 0.37, 0.18, 0.43),
            (0.32, 0.45, 0.26, 0.51), (0.38, 0.52, 0.31, 0.59), (0.28, 0.41, 0.21, 0.48),
            (0.22, 0.34, 0.15, 0.40), (0.29, 0.42, 0.22, 0.49), (0.36, 0.49, 0.30, 0.55),
            (0.43, 0.58, 0.36, 0.64), (0.35, 0.47, 0.28, 0.54), (0.27, 0.40, 0.20, 0.46),
            (0.31, 0.43, 0.25, 0.49), (0.24, 0.36, 0.18, 0.42), (0.20, 0.33, 0.14, 0.39),
            (0.26, 0.39, 0.19, 0.45), (0.33, 0.46, 0.27, 0.53), (0.25, 0.37, 0.18, 0.43),
        )
        candle_count = max(16, min(48, int(plot_w // 26)))
        step = plot_w / candle_count
        body_w = max(5.0, min(13.0, step * 0.50))
        vol_top = price_bottom + 12.0
        vol_base = canvas_top + canvas_h - time_axis_h - 4.0
        vol_max_h = max(16.0, vol_base - vol_top - 16.0)
        hairline(left, vol_top, plot_w, 1.0)
        bone(left + 4.0, vol_top + 6.0, 68.0, 9.0, "soft", 3.0)

        for idx in range(candle_count):
            top_f, bot_f, hi_f, lo_f = pattern[idx % len(pattern)]
            cx = left + (idx + 0.5) * step
            wick_y = price_top + hi_f * price_h
            wick_h = max(6.0, (lo_f - hi_f) * price_h)
            body_y = price_top + top_f * price_h
            body_h = max(8.0, (bot_f - top_f) * price_h)
            bone(cx - 0.8, wick_y, 1.6, wick_h, "soft", 0.8)
            bone(cx - body_w / 2.0, body_y, body_w, body_h, "base", 2.5)
            vh = max(6.0, vol_max_h * (0.24 + ((idx * 37) % 70) / 100.0))
            bone(cx - body_w / 2.0, vol_base - vh, body_w, vh, "soft", 2.0)

        # 5. 30px chart footer
        footer_top = height - footer_h
        hairline(0.0, footer_top, width, 1.0)
        bone(14.0, footer_top + 10.0, 138.0, 10.0, "soft", 3.0)
        bone(width / 2.0 - 36.0, footer_top + 10.0, 72.0, 10.0, "soft", 3.0)
        bone(width - 96.0, footer_top + 10.0, 82.0, 10.0, "soft", 3.0)
