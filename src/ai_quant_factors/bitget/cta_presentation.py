"""Design tokens, HiDPI vector icons, delegates, and QSS for the CTA workbench."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .appearance import NUMERIC_FONT, colors


_NUMERIC_FAMILIES = [NUMERIC_FONT, "Consolas", "monospace"]
_NUMERIC_QSS = ", ".join(f"'{family}'" for family in _NUMERIC_FAMILIES)
_CHEVRON_PATH = (Path(__file__).resolve().parent / "assets" / "chevron.svg").as_posix()


def cta_numeric_font(point_size: int = -1) -> QtGui.QFont:
    font = QtGui.QFont(NUMERIC_FONT, point_size)
    font.setFamilies(_NUMERIC_FAMILIES)
    return font


def _rgb(hex_color: str) -> str:
    """Format hex as rgb(...) so appearance.translate_style never remaps light surfaces."""
    r, g, b = QtGui.QColor(hex_color).getRgb()[:3]
    return f"rgb({r},{g},{b})"


def _rgba(hex_color: str, alpha: float) -> str:
    r, g, b = QtGui.QColor(hex_color).getRgb()[:3]
    return f"rgba({r},{g},{b},{alpha:.3f})"


def cta_tokens(palette: dict | None = None) -> dict[str, str]:
    """Unified CTA token set aligned with the Backtest and Home workbenches."""
    pal = palette or colors()
    light = pal["bg"] == "#FFFFFF"
    if light:
        return {
            "light": "1",
            "canvas": "#F7F9FA",
            "panel": "#FFFFFF",
            "surface": "#ECF0F2",
            "surface_soft": "#F3F7F8",
            "surface_hover": "#EFF4F6",
            "stroke": "#D7E1E6",
            "stroke_soft": "#E5ECEF",
            "stroke_strong": "#BBCBD2",
            "text": "#1F3038",
            "text2": "#334850",
            "muted": "#5D6B72",
            "subtle": "#76868F",
            "accent": "#007F69",
            "primary": "#007F69",
            "tab_indicator": "#00BE91",
            "accent_hover": "#006957",
            "accent_ink": "#FFFFFF",
            "accent_pale": "#E8F6F3",
            "accent_line": "#B5DDD4",
            "card_hi": "#EEF8F6",
            "up": "#008565",
            "up_bg": "#E9F7F1",
            "up_border": "#B7E2CF",
            "down": "#D92D48",
            "down_bg": "#FFF1F3",
            "down_border": "#F2BCC5",
            "warning": "#9A6700",
            "warning_bg": "#FFF8E6",
            "warning_border": "#EAD08C",
            "info": "#2C63B8",
            "info_bg": "#EEF4FD",
            "info_border": "#C5DAF7",
            "table_head": "#F2F5F7",
            "table_hover": "#F5F9FA",
            "selected_row": "#EAF5F3",
            "scrollbar": "#697586",
            "focus": "#3E6CCC",
        }
    return {
        "light": "0",
        "canvas": "#131820",
        "panel": "#181F29",
        "surface": "#202833",
        "surface_soft": "#1C2430",
        "surface_hover": "#252F3D",
        "stroke": "#2B3543",
        "stroke_soft": "#222C39",
        "stroke_strong": "#415166",
        "text": "#E7EDF5",
        "text2": "#C5D0DE",
        "muted": "#8895A6",
        "subtle": "#6E7D90",
        "accent": "#44D5AE",
        "primary": "#00BE91",
        "tab_indicator": "#44D5AE",
        "accent_hover": "#44D5AE",
        "accent_ink": "#071A15",
        "accent_pale": "#15302B",
        "accent_line": "#275347",
        "card_hi": "#142925",
        "up": "#00BE91",
        "up_bg": "#132E28",
        "up_border": "#245448",
        "down": "#F05C6B",
        "down_bg": "#311C22",
        "down_border": "#5D303B",
        "warning": "#E2B95F",
        "warning_bg": "#2E2718",
        "warning_border": "#5B4B2A",
        "info": "#8CA6F2",
        "info_bg": "#1C273B",
        "info_border": "#314468",
        "table_head": "#1B232E",
        "table_hover": "#202A38",
        "selected_row": "#17302C",
        "scrollbar": "#8C9AAF",
        "focus": "#8CA6F2",
    }


def cta_icon(name: str, color: str, size: int = 16) -> QtGui.QIcon:
    """Draw crisp HiDPI vector icons via QPainter — zero font-glyph dependency."""
    dpr = 2
    px = size * dpr
    pixmap = QtGui.QPixmap(px, px)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)

    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    col = QtGui.QColor(color)
    pen = QtGui.QPen(col, 1.6, QtCore.Qt.PenStyle.SolidLine,
                     QtCore.Qt.PenCapStyle.RoundCap, QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    painter.scale(size / 16.0, size / 16.0)

    if name == "plus":
        painter.drawLine(QtCore.QPointF(8, 3.2), QtCore.QPointF(8, 12.8))
        painter.drawLine(QtCore.QPointF(3.2, 8), QtCore.QPointF(12.8, 8))
    elif name == "search":
        painter.drawEllipse(QtCore.QPointF(7.0, 7.0), 4.3, 4.3)
        painter.drawLine(QtCore.QPointF(10.3, 10.3), QtCore.QPointF(13.4, 13.4))
    elif name == "more":
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        for cx in (3.5, 8.0, 12.5):
            painter.drawEllipse(QtCore.QPointF(cx, 8.0), 1.35, 1.35)
    elif name == "play":
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        poly = QtGui.QPolygonF([
            QtCore.QPointF(5.0, 3.2),
            QtCore.QPointF(13.0, 8.0),
            QtCore.QPointF(5.0, 12.8),
        ])
        painter.drawPolygon(poly)
    elif name == "stop":
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawRoundedRect(QtCore.QRectF(4.0, 4.0, 8.0, 8.0), 1.6, 1.6)
    elif name == "bolt":
        poly = QtGui.QPolygonF([
            QtCore.QPointF(9.2, 2.2),
            QtCore.QPointF(4.2, 8.8),
            QtCore.QPointF(8.0, 8.8),
            QtCore.QPointF(6.8, 13.8),
            QtCore.QPointF(11.8, 7.2),
            QtCore.QPointF(8.0, 7.2),
        ])
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawPolygon(poly)
    elif name == "refresh":
        painter.drawArc(QtCore.QRectF(2.8, 2.8, 10.4, 10.4), 35 * 16, 285 * 16)
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(11.0, 2.8),
            QtCore.QPointF(13.4, 4.7),
            QtCore.QPointF(10.8, 6.2),
        ]))
    elif name == "alert":
        poly = QtGui.QPolygonF([
            QtCore.QPointF(8.0, 2.3),
            QtCore.QPointF(14.0, 13.2),
            QtCore.QPointF(2.0, 13.2),
        ])
        painter.drawPolygon(poly)
        painter.drawLine(QtCore.QPointF(8.0, 6.4), QtCore.QPointF(8.0, 9.5))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawEllipse(QtCore.QPointF(8.0, 11.4), 0.9, 0.9)
    elif name == "info":
        painter.drawEllipse(QtCore.QPointF(8.0, 8.0), 5.6, 5.6)
        painter.drawLine(QtCore.QPointF(8.0, 7.3), QtCore.QPointF(8.0, 11.2))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawEllipse(QtCore.QPointF(8.0, 5.1), 0.9, 0.9)
    elif name == "layers":
        painter.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(8.0, 2.5), QtCore.QPointF(13.6, 5.5),
            QtCore.QPointF(8.0, 8.5), QtCore.QPointF(2.4, 5.5),
        ]))
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(2.4, 8.5), QtCore.QPointF(8.0, 11.5), QtCore.QPointF(13.6, 8.5),
        ]))
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(2.4, 11.2), QtCore.QPointF(8.0, 14.0), QtCore.QPointF(13.6, 11.2),
        ]))
    elif name == "wallet":
        painter.drawRoundedRect(QtCore.QRectF(2.4, 3.8, 11.2, 8.8), 1.8, 1.8)
        painter.drawLine(QtCore.QPointF(2.4, 6.8), QtCore.QPointF(13.6, 6.8))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawEllipse(QtCore.QPointF(10.8, 9.7), 1.0, 1.0)
    elif name == "activity":
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(1.8, 8.2), QtCore.QPointF(4.6, 8.2),
            QtCore.QPointF(6.4, 3.4), QtCore.QPointF(9.5, 12.6),
            QtCore.QPointF(11.3, 8.2), QtCore.QPointF(14.2, 8.2),
        ]))
    elif name == "scale":
        painter.drawLine(QtCore.QPointF(2.5, 12.5), QtCore.QPointF(13.5, 12.5))
        painter.drawLine(QtCore.QPointF(3.8, 10.5), QtCore.QPointF(6.5, 6.8))
        painter.drawLine(QtCore.QPointF(6.5, 6.8), QtCore.QPointF(9.2, 8.8))
        painter.drawLine(QtCore.QPointF(9.2, 8.8), QtCore.QPointF(12.8, 3.8))
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(10.4, 3.8), QtCore.QPointF(12.8, 3.8), QtCore.QPointF(12.8, 6.2),
        ]))
    elif name == "sliders":
        for y, dot_x in ((4.2, 5.5), (8.0, 10.5), (11.8, 6.8)):
            painter.drawLine(QtCore.QPointF(2.5, y), QtCore.QPointF(13.5, y))
            painter.setBrush(col)
            painter.drawEllipse(QtCore.QPointF(dot_x, y), 1.4, 1.4)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    elif name == "edit":
        painter.drawLine(QtCore.QPointF(9.8, 3.2), QtCore.QPointF(12.8, 6.2))
        painter.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(3.2, 12.8), QtCore.QPointF(4.1, 9.2),
            QtCore.QPointF(10.8, 2.5), QtCore.QPointF(13.5, 5.2),
            QtCore.QPointF(6.8, 11.9),
        ]))
    elif name == "trash":
        painter.drawLine(QtCore.QPointF(3.0, 4.5), QtCore.QPointF(13.0, 4.5))
        painter.drawLine(QtCore.QPointF(6.2, 4.5), QtCore.QPointF(6.6, 2.6))
        painter.drawLine(QtCore.QPointF(6.6, 2.6), QtCore.QPointF(9.4, 2.6))
        painter.drawLine(QtCore.QPointF(9.4, 2.6), QtCore.QPointF(9.8, 4.5))
        painter.drawRoundedRect(QtCore.QRectF(4.2, 4.5, 7.6, 9.0), 1.2, 1.2)
    elif name == "clock":
        painter.drawEllipse(QtCore.QPointF(8.0, 8.0), 5.6, 5.6)
        painter.drawLine(QtCore.QPointF(8.0, 4.8), QtCore.QPointF(8.0, 8.2))
        painter.drawLine(QtCore.QPointF(8.0, 8.2), QtCore.QPointF(10.6, 9.6))
    elif name == "chevron_down":
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(4.0, 6.0), QtCore.QPointF(8.0, 10.0), QtCore.QPointF(12.0, 6.0),
        ]))
    elif name == "chevron_right":
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(6.0, 4.0), QtCore.QPointF(10.0, 8.0), QtCore.QPointF(6.0, 12.0),
        ]))
    elif name == "shield":
        painter.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(8.0, 2.0), QtCore.QPointF(13.2, 4.2),
            QtCore.QPointF(13.2, 8.2), QtCore.QPointF(8.0, 13.8),
            QtCore.QPointF(2.8, 8.2), QtCore.QPointF(2.8, 4.2),
        ]))
    elif name == "empty_fills":
        painter.drawRoundedRect(QtCore.QRectF(2.5, 3.0, 11.0, 10.0), 1.8, 1.8)
        painter.drawLine(QtCore.QPointF(2.5, 6.4), QtCore.QPointF(13.5, 6.4))
        painter.drawLine(QtCore.QPointF(5.2, 9.5), QtCore.QPointF(10.8, 9.5))
    elif name == "empty_orders":
        painter.drawRoundedRect(QtCore.QRectF(3.0, 2.5, 10.0, 11.0), 1.8, 1.8)
        painter.drawLine(QtCore.QPointF(5.5, 6.0), QtCore.QPointF(10.5, 6.0))
        painter.drawLine(QtCore.QPointF(5.5, 9.2), QtCore.QPointF(9.0, 9.2))
    elif name == "check":
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(3.2, 8.4), QtCore.QPointF(6.6, 11.6), QtCore.QPointF(12.8, 4.6),
        ]))

    painter.end()
    return QtGui.QIcon(pixmap)


# Custom item roles for rich StrategyListDelegate rendering
ROLE_SYMBOL = QtCore.Qt.ItemDataRole.UserRole + 2
ROLE_POS_TEXT = QtCore.Qt.ItemDataRole.UserRole + 3
ROLE_POS_TONE = QtCore.Qt.ItemDataRole.UserRole + 4
ROLE_STATE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1


class StrategyListDelegate(QtWidgets.QStyledItemDelegate):
    """Two-row operational strategy card with status semantics, symbol tag, and net position."""

    def sizeHint(self, option, index):
        return QtCore.QSize(236, 76)

    def paint(self, painter, option, index):
        t = cta_tokens()
        selected = bool(option.state & QtWidgets.QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QtWidgets.QStyle.StateFlag.State_MouseOver)

        state_index = index.siblingAtColumn(1)
        state_text = str(state_index.data() or "")
        state_role = str(state_index.data(ROLE_STATE_ROLE) or "secondary")
        symbol = str(index.data(ROLE_SYMBOL) or "")
        pos_text = str(index.data(ROLE_POS_TEXT) or "")
        pos_tone = str(index.data(ROLE_POS_TONE) or "muted")

        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        card_rect = QtCore.QRectF(option.rect.adjusted(0, 4, 0, -4))

        # Status-aware selection highlight (never paint a blocked strategy green!)
        if selected:
            if state_role == "down":
                fill_hex, border_hex, bar_hex = t["down_bg"], t["down_border"], t["down"]
            elif state_role == "warning":
                fill_hex, border_hex, bar_hex = t["warning_bg"], t["warning_border"], t["warning"]
            else:
                fill_hex, border_hex, bar_hex = t["card_hi"], t["accent_line"], t["accent"]
            painter.setBrush(QtGui.QColor(fill_hex))
            painter.setPen(QtGui.QPen(QtGui.QColor(border_hex), 1.0))
            painter.drawRoundedRect(card_rect, 8, 8)

            bar_rect = QtCore.QRectF(card_rect.left() + 0.5, card_rect.top() + 10, 3.0, card_rect.height() - 20)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(bar_hex))
            painter.drawRoundedRect(bar_rect, 1.5, 1.5)
        elif hovered:
            painter.setBrush(QtGui.QColor(t["surface_hover"]))
            painter.setPen(QtGui.QPen(QtGui.QColor(t["stroke_soft"]), 1.0))
            painter.drawRoundedRect(card_rect, 8, 8)

        inner = card_rect.adjusted(12, 10, -12, -10)

        # Row 1 Right: compact symbol pill
        sym_width = 0
        if symbol:
            sym_font = cta_numeric_font()
            sym_font.setPixelSize(10)
            sym_font.setWeight(QtGui.QFont.Weight.DemiBold)
            fm_sym = QtGui.QFontMetrics(sym_font)
            tw = fm_sym.horizontalAdvance(symbol)
            pill_w = tw + 10
            pill_h = 18
            pill_rect = QtCore.QRectF(inner.right() - pill_w, inner.top(), pill_w, pill_h)
            painter.setBrush(QtGui.QColor(t["panel"] if selected else t["surface_soft"]))
            painter.setPen(QtGui.QPen(QtGui.QColor(t["stroke"]), 1.0))
            painter.drawRoundedRect(pill_rect, 4, 4)
            painter.setFont(sym_font)
            painter.setPen(QtGui.QColor(t["muted"]))
            painter.drawText(pill_rect, QtCore.Qt.AlignmentFlag.AlignCenter, symbol)
            sym_width = pill_w + 8

        # Row 1 Left: Strategy name
        name_font = QtGui.QFont(option.font)
        name_font.setPixelSize(13)
        name_font.setWeight(QtGui.QFont.Weight.Bold if selected else QtGui.QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QtGui.QColor(t["text"]))
        name_rect = QtCore.QRectF(inner.left(), inner.top() - 1, max(20, inner.width() - sym_width), 20)
        title = QtGui.QFontMetrics(name_font).elidedText(
            str(index.data() or ""), QtCore.Qt.TextElideMode.ElideRight, int(name_rect.width())
        )
        painter.drawText(name_rect, QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, title)

        # Row 2 Right: Compact position chip
        pos_width = 0
        if pos_text:
            pos_font = cta_numeric_font()
            pos_font.setPixelSize(11)
            pos_font.setWeight(QtGui.QFont.Weight.DemiBold)
            fm_pos = QtGui.QFontMetrics(pos_font)
            pw = fm_pos.horizontalAdvance(pos_text) + 10
            ph = 18
            pos_rect = QtCore.QRectF(inner.right() - pw, inner.bottom() - ph + 1, pw, ph)
            if pos_tone == "up":
                pbg, pfg = t["up_bg"], t["up"]
            elif pos_tone == "down":
                pbg, pfg = t["down_bg"], t["down"]
            else:
                pbg, pfg = t["surface_soft"], t["subtle"]
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(pbg))
            painter.drawRoundedRect(pos_rect, 4, 4)
            painter.setFont(pos_font)
            painter.setPen(QtGui.QColor(pfg))
            painter.drawText(pos_rect, QtCore.Qt.AlignmentFlag.AlignCenter, pos_text)
            pos_width = pw + 8

        # Row 2 Left: Status dot + state text (quiet solid dot, no glow halo)
        dot_color_hex = {
            "up": t["up"],
            "down": t["down"],
            "warning": t["warning"],
        }.get(state_role, t["subtle"])
        dot_color = QtGui.QColor(dot_color_hex)
        dot_center = QtCore.QPointF(inner.left() + 4, inner.bottom() - 8)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(dot_center, 3.0, 3.0)

        st_font = QtGui.QFont(option.font)
        st_font.setPixelSize(11)
        st_font.setWeight(QtGui.QFont.Weight.DemiBold if state_role in {"up", "down", "warning"} else QtGui.QFont.Weight.Normal)
        painter.setFont(st_font)
        painter.setPen(dot_color if state_role in {"up", "down", "warning"} else QtGui.QColor(t["muted"]))
        st_rect = QtCore.QRectF(inner.left() + 13, inner.bottom() - 17, max(20, inner.width() - 13 - pos_width), 18)
        elided_state = QtGui.QFontMetrics(st_font).elidedText(
            state_text, QtCore.Qt.TextElideMode.ElideRight, int(st_rect.width())
        )
        painter.drawText(st_rect, QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, elided_state)

        painter.restore()


def _control_styles(scope: str, c: dict[str, str], scrollbar: str) -> str:
    return f"""
        {scope} QLineEdit, {scope} QComboBox {{
            background:{c['surface']};
            color:{c['text']};
            border:1px solid {c['stroke']};
            border-radius:7px;
            padding:0 10px;
            min-height:32px;
            font-size:12px;
        }}
        {scope} QLineEdit:hover, {scope} QComboBox:hover {{
            border-color:{c['stroke_strong']};
        }}
        {scope} QLineEdit:focus, {scope} QComboBox:focus, {scope} QComboBox:on {{
            border-color:{c['accent']};
        }}
        {scope} QLineEdit QToolButton {{
            min-height:0;
            min-width:0;
            padding:0;
            margin:0;
            border:0;
            background:transparent;
        }}
        {scope} QComboBox {{
            combobox-popup:0;
            padding-right:26px;
        }}
        {scope} QComboBox::drop-down {{
            subcontrol-origin:padding;
            subcontrol-position:top right;
            width:26px;
            border:0;
            background:transparent;
        }}
        {scope} QComboBox::down-arrow {{
            image:url("{_CHEVRON_PATH}");
            width:10px;
            height:6px;
        }}
        {scope} QComboBox > QLineEdit {{
            background:transparent;
            border:0;
            min-height:0;
            padding:0;
        }}
        {scope} QComboBox QAbstractItemView {{
            background:{c['panel']};
            color:{c['text']};
            border:1px solid {c['stroke']};
            border-radius:8px;
            padding:4px;
            outline:0;
            selection-background-color:{c['selected_row']};
            selection-color:{c['text']};
        }}
        {scope} QComboBox QAbstractItemView::item {{
            min-height:26px;
            padding:0 8px;
            border-radius:5px;
        }}
        {scope} QComboBox QAbstractItemView::item:hover {{
            background:{c['table_hover']};
        }}
        {scope} QComboBox QAbstractItemView::item:selected {{
            background:{c['selected_row']};
            color:{c['text']};
        }}
        {scope} QScrollBar {{
            background:transparent;
            border:0;
            margin:0;
        }}
        {scope} QScrollBar:vertical {{ width:7px; }}
        {scope} QScrollBar:horizontal {{ height:7px; }}
        {scope} QScrollBar::handle {{
            background:{_rgba(scrollbar, .30)};
            border-radius:3px;
        }}
        {scope} QScrollBar::handle:vertical {{ min-height:24px; }}
        {scope} QScrollBar::handle:horizontal {{ min-width:24px; }}
        {scope} QScrollBar::handle:hover, {scope} QScrollBar::handle:pressed {{
            background:{_rgba(scrollbar, .62)};
        }}
        {scope} QScrollBar::add-line, {scope} QScrollBar::sub-line {{
            border:0;
            background:transparent;
            width:0;
            height:0;
        }}
        {scope} QScrollBar::add-page, {scope} QScrollBar::sub-page {{
            background:transparent;
        }}
    """


def cta_stylesheet(palette: dict) -> str:
    """Scoped high-specificity stylesheet for the entire CTA workbench window."""
    t = cta_tokens(palette)
    c = {k: _rgb(v) for k, v in t.items() if k != "light"}

    return f"""
        {_control_styles('QWidget#ctaWorkbench', c, t['scrollbar'])}
        /* ─── Canvas & Structural Panels ─── */
        QWidget#ctaWorkbench, QWidget#ctaCanvas, QFrame#ctaDetailPanel {{
            background:{c['canvas']};
            border:0;
            color:{c['text']};
        }}

        QWidget#ctaWorkbench QSplitter::handle:horizontal {{
            background:transparent;
        }}

        /* ─── Left Strategy Sidebar ─── */
        QFrame#ctaSidebar {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QLabel#ctaSectionTitle {{
            font-size:14px;
            font-weight:600;
            color:{c['text']};
            background:transparent;
        }}
        QLabel#ctaRunningSummary {{
            font-size:11px;
            font-weight:500;
            font-family:{_NUMERIC_QSS};
            color:{c['muted']};
            background:{c['surface_soft']};
            border:1px solid {c['stroke_soft']};
            border-radius:4px;
            padding:0 8px;
        }}

        QComboBox#ctaSymbolFilter {{ font-family:{_NUMERIC_QSS}; }}

        /* ─── Sidebar Segmented Filter ─── */
        QFrame#ctaFilterStrip {{
            background:{c['surface']};
            border:1px solid {c['stroke']};
            border-radius:7px;
        }}
        QWidget#ctaWorkbench QPushButton[ctaFilterBtn="true"] {{
            min-height:24px;
            padding:0 8px;
            border:1px solid transparent;
            border-radius:5px;
            background:transparent;
            color:{c['muted']};
            font-size:12px;
            font-weight:500;
        }}
        QWidget#ctaWorkbench QPushButton[ctaFilterBtn="true"]:hover {{
            color:{c['text']};
            background:{c['surface_hover']};
        }}
        QWidget#ctaWorkbench QPushButton[ctaFilterBtn="true"]:checked {{
            background:{c['accent_pale']};
            color:{c['accent']};
            border-color:{c['accent_line']};
        }}

        QTreeWidget#ctaStrategies {{
            background:{c['panel']};
            border:0;
            outline:0;
        }}
        QTreeWidget#ctaStrategies::item {{ padding:0; border:0; }}
        QTreeWidget#ctaStrategies::item:selected {{ background:transparent; }}
        QTreeWidget#ctaStrategies::item:hover {{ background:transparent; }}

        QFrame#ctaSidebarFoot {{
            background:{c['panel']};
            border:0;
            border-top:1px solid {c['stroke_soft']};
        }}

        /* ─── Detail Command Header (quiet, frameless on canvas) ─── */
        QFrame#ctaCommandBar {{
            background:transparent;
            border:0;
        }}
        QLabel#ctaStrategyName {{
            font-size:22px;
            font-weight:600;
            color:{c['text']};
            letter-spacing:-0.2px;
            background:transparent;
        }}
        QLabel#ctaSymbol {{
            color:{c['text2']};
            font-family:{_NUMERIC_QSS};
            font-size:11px;
            font-weight:600;
            padding:0 8px;
            background:{c['surface_soft']};
            border:1px solid {c['stroke']};
            border-radius:4px;
        }}
        QLabel#ctaTemplateSub {{
            color:{c['muted']};
            font-size:12px;
            background:transparent;
        }}

        /* Semantic Status Pill (aligned to 32px action rail) */
        QLabel#ctaState {{
            font-size:12px;
            font-weight:600;
            padding:0 12px;
            border-radius:6px;
            background:{c['surface_soft']};
            border:1px solid {c['stroke']};
            color:{c['muted']};
        }}
        QLabel#ctaState[ctaStateTone="running"],
        QLabel#ctaState[ctaStateRunning="true"] {{
            background:{c['up_bg']};
            border:1px solid {c['up_border']};
            color:{c['up']};
        }}
        QLabel#ctaState[ctaStateTone="blocked"] {{
            background:{c['down_bg']};
            border:1px solid {c['down_border']};
            color:{c['down']};
        }}
        QLabel#ctaState[ctaStateTone="warning"] {{
            background:{c['warning_bg']};
            border:1px solid {c['warning_border']};
            color:{c['warning']};
        }}

        /* ─── Contextual Alert Banner ─── */
        QFrame#ctaAlertBanner {{
            border-radius:10px;
            border:1px solid {c['stroke']};
            background:{c['panel']};
        }}
        QFrame#ctaAlertBanner[ctaAlertTone="blocked"] {{
            background:{c['down_bg']};
            border:1px solid {c['down_border']};
        }}
        QFrame#ctaAlertBanner[ctaAlertTone="warning"] {{
            background:{c['warning_bg']};
            border:1px solid {c['warning_border']};
        }}
        QFrame#ctaAlertBanner[ctaAlertTone="info"] {{
            background:{c['info_bg']};
            border:1px solid {c['info_border']};
        }}
        QLabel#ctaAlertTitle {{
            font-size:12px;
            font-weight:600;
            background:transparent;
        }}
        QFrame#ctaAlertBanner[ctaAlertTone="blocked"] QLabel#ctaAlertTitle {{ color:{c['down']}; }}
        QFrame#ctaAlertBanner[ctaAlertTone="warning"] QLabel#ctaAlertTitle {{ color:{c['warning']}; }}
        QFrame#ctaAlertBanner[ctaAlertTone="info"] QLabel#ctaAlertTitle {{ color:{c['info']}; }}
        QLabel#ctaAlertDetail {{
            font-size:12px;
            color:{c['text2']};
            background:transparent;
        }}

        /* ─── KPI Metric Cards ─── */
        QFrame#ctaMetrics {{ background:transparent; border:0; }}
        QFrame[ctaMetricCard="true"] {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QFrame[ctaMetricCard="true"]:hover {{
            border-color:{c['stroke_strong']};
        }}
        QFrame[ctaMetricCard="true"][ctaCardHighlight="true"] {{
            background:{c['card_hi']};
            border-color:{c['accent_line']};
        }}
        QFrame[ctaMetricCard="true"] QLabel[secondaryMuted="true"] {{
            font-size:12px;
            font-weight:500;
            color:{c['muted']};
            background:transparent;
            border:0;
        }}
        QFrame[ctaMetricCard="true"] QLabel[secondaryValue="true"] {{
            font-size:20px;
            font-weight:600;
            color:{c['text']};
            font-family:{_NUMERIC_QSS};
            background:transparent;
            border:0;
        }}
        QFrame[ctaMetricCard="true"] QLabel[ctaTone="up"] {{ color:{c['up']}; }}
        QFrame[ctaMetricCard="true"] QLabel[ctaTone="down"] {{ color:{c['down']}; }}
        QFrame[ctaMetricCard="true"] QLabel[ctaTone="warning"] {{ color:{c['warning']}; }}
        QFrame[ctaMetricCard="true"] QLabel[ctaTone="muted"] {{ color:{c['muted']}; }}
        QFrame[ctaMetricCard="true"] QLabel[ctaMetricSub="true"] {{
            font-size:12px;
            color:{c['subtle']};
            background:transparent;
            border:0;
        }}

        /* ─── Main Tabbed Card ─── */
        QFrame#ctaMainCard {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QTabWidget#ctaTabs::pane {{
            border:0;
            border-top:1px solid {c['stroke_soft']};
            background:{c['panel']};
            border-bottom-left-radius:10px;
            border-bottom-right-radius:10px;
        }}
        QTabWidget#ctaTabs QTabBar {{
            background:transparent;
            qproperty-expanding:false;
        }}
        QTabWidget#ctaTabs QTabBar::tab {{
            padding:11px 16px;
            font-size:13px;
            font-weight:500;
            color:{c['muted']};
            border:0;
            border-bottom:2px solid transparent;
            background:transparent;
        }}
        QTabWidget#ctaTabs QTabBar::tab:hover {{
            color:{c['text']};
        }}
        QTabWidget#ctaTabs QTabBar::tab:selected {{
            color:{c['text']};
            font-weight:600;
            border-bottom:2px solid {c['tab_indicator']};
        }}
        QTabWidget#ctaTabs QTabBar::scroller {{
            width:40px;
        }}
        QTabWidget#ctaTabs QTabBar QToolButton {{
            min-height:0;
            min-width:0;
            padding:0;
            border:0;
            background:{c['panel']};
            color:{c['text2']};
        }}
        QTabWidget#ctaTabs QTabBar QToolButton:hover {{
            background:{c['surface_hover']};
        }}

        /* ─── Sub-Toolbars & Inline Filter Pills inside Tabs ─── */
        QFrame[ctaSubToolbar="true"] {{
            background:{c['panel']};
            border:0;
            border-bottom:1px solid {c['stroke_soft']};
        }}
        QLabel[ctaCountBadge="true"] {{
            font-size:11px;
            font-weight:500;
            font-family:{_NUMERIC_QSS};
            color:{c['muted']};
            background:transparent;
            border:0;
            padding:0 4px;
        }}
        QWidget#ctaWorkbench QPushButton[ctaPillBtn="true"] {{
            min-height:26px;
            padding:0 10px;
            border-radius:6px;
            border:1px solid {c['stroke']};
            background:{c['panel']};
            color:{c['muted']};
            font-size:12px;
            font-weight:500;
        }}
        QWidget#ctaWorkbench QPushButton[ctaPillBtn="true"]:hover {{
            border-color:{c['stroke_strong']};
            color:{c['text']};
            background:{c['surface_hover']};
        }}
        QWidget#ctaWorkbench QPushButton[ctaPillBtn="true"]:checked {{
            background:{c['accent_pale']};
            border-color:{c['accent_line']};
            color:{c['accent']};
        }}

        /* ─── Tables ─── */
        QWidget#ctaWorkbench QHeaderView::section {{
            background:{c['table_head']};
            color:{c['muted']};
            font-family:'Microsoft YaHei UI';
            font-size:12px;
            font-weight:500;
            border:0;
            border-bottom:1px solid {c['stroke_soft']};
            padding:8px 16px;
        }}
        QWidget#ctaWorkbench QTableView,
        QWidget#ctaWorkbench QTableWidget {{
            background:{c['panel']};
            alternate-background-color:{c['surface_soft']};
            border:0;
            color:{c['text']};
            font-family:{_NUMERIC_QSS};
            selection-background-color:{c['selected_row']};
            selection-color:{c['text']};
        }}
        QWidget#ctaWorkbench QTableView::item,
        QWidget#ctaWorkbench QTableWidget::item {{
            padding:0 16px;
            border-bottom:1px solid {c['stroke_soft']};
        }}
        QWidget#ctaWorkbench QTableView::item:hover,
        QWidget#ctaWorkbench QTableWidget::item:hover {{
            background:{c['table_hover']};
        }}
        QWidget#ctaWorkbench QTableView::item:selected,
        QWidget#ctaWorkbench QTableWidget::item:selected {{
            background:{c['selected_row']};
            color:{c['text']};
        }}

        /* ─── Expanded Fill Detail Card ─── */
        QFrame#ctaFillDetailsCard {{
            background:{c['surface']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QLabel[ctaDetailKey="true"] {{
            color:{c['muted']};
            font-size:11px;
            background:transparent;
        }}
        QLabel[ctaDetailVal="true"] {{
            color:{c['text']};
            font-size:12px;
            font-weight:600;
            font-family:{_NUMERIC_QSS};
            min-height:18px;
            background:transparent;
        }}

        /* ─── Overview Diagnostic Cards ─── */
        QScrollArea#ctaOverviewScroll, QWidget#ctaOverviewContent {{
            background:{c['panel']};
            border:0;
        }}
        QFrame[ctaDiagCard="true"] {{
            background:{c['surface']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QLabel[ctaDiagCardTitle="true"] {{
            font-size:12px;
            font-weight:600;
            color:{c['text']};
            background:transparent;
        }}
        QLabel[ctaDiagKey="true"] {{
            font-size:12px;
            color:{c['muted']};
            background:transparent;
        }}
        QLabel[ctaDiagVal="true"] {{
            font-size:12px;
            font-weight:600;
            color:{c['text']};
            font-family:{_NUMERIC_QSS};
            background:transparent;
        }}
        QLabel[ctaDiagVal="true"][ctaTone="up"] {{ color:{c['up']}; }}
        QLabel[ctaDiagVal="true"][ctaTone="down"] {{ color:{c['down']}; }}
        QLabel[ctaDiagVal="true"][ctaTone="warning"] {{ color:{c['warning']}; }}
        QLabel[ctaDiagVal="true"][ctaTone="muted"] {{ color:{c['muted']}; }}

        /* ─── Capability Notice Banner (Stop Orders) ─── */
        QFrame#ctaCapabilityBanner {{
            background:{c['info_bg']};
            border:1px solid {c['info_border']};
            border-radius:10px;
        }}
        QLabel#ctaStopOrderNotice {{
            color:{c['text2']};
            font-size:12px;
            background:transparent;
        }}

        /* ─── Empty States ─── */
        QFrame[ctaEmptyIcon="true"] {{
            background:{c['surface_soft']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QLabel[ctaEmptyTitle="true"] {{
            color:{c['text']};
            font-size:15px;
            font-weight:600;
            background:transparent;
        }}
        QLabel[ctaEmptySub="true"] {{
            color:{c['muted']};
            font-size:12px;
            background:transparent;
        }}

        /* ─── Buttons (High-Specificity Hierarchy!) ─── */
        QWidget#ctaWorkbench QPushButton {{
            min-height:30px;
            padding:0 12px;
            border-radius:7px;
            font-size:12px;
            font-weight:600;
            background:{c['surface']};
            border:1px solid {c['stroke']};
            color:{c['text2']};
        }}
        QWidget#ctaWorkbench QPushButton:hover {{
            background:{c['surface_hover']};
            border-color:{c['stroke_strong']};
            color:{c['text']};
        }}
        QWidget#ctaWorkbench QPushButton:disabled {{
            color:{c['subtle']};
            background:{c['surface_soft']};
            border-color:{c['stroke_soft']};
        }}

        /* Primary Accent Buttons (higher specificity than generic rule) */
        QWidget#ctaWorkbench QPushButton#ctaCreateStrategy:enabled,
        QWidget#ctaWorkbench QPushButton#ctaInitialize:enabled,
        QWidget#ctaWorkbench QPushButton#ctaStart:enabled,
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="primary"]:enabled {{
            background:{c['primary']};
            border:1px solid {c['primary']};
            color:{c['accent_ink']};
        }}
        QWidget#ctaWorkbench QPushButton#ctaCreateStrategy:hover:enabled,
        QWidget#ctaWorkbench QPushButton#ctaInitialize:hover:enabled,
        QWidget#ctaWorkbench QPushButton#ctaStart:hover:enabled,
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="primary"]:hover:enabled {{
            background:{c['accent_hover']};
            border-color:{c['accent_hover']};
            color:{c['accent_ink']};
        }}

        /* Danger Action Buttons */
        QWidget#ctaWorkbench QPushButton#ctaStop:enabled,
        QWidget#ctaWorkbench QPushButton#ctaStopAll:enabled,
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="danger"]:enabled {{
            background:{c['down_bg']};
            color:{c['down']};
            border:1px solid {c['down_border']};
        }}
        QWidget#ctaWorkbench QPushButton#ctaStop:hover:enabled,
        QWidget#ctaWorkbench QPushButton#ctaStopAll:hover:enabled,
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="danger"]:hover:enabled {{
            border-color:{c['down']};
            background:{c['down_bg']};
            color:{c['down']};
        }}

        /* Icon-Only Menu Button (hide native Qt dropdown triangle) */
        QWidget#ctaWorkbench QPushButton#ctaInstanceActions {{
            min-width:32px;
            max-width:32px;
            min-height:32px;
            max-height:32px;
            padding:0;
        }}
        QWidget#ctaWorkbench QPushButton#ctaGlobalActions {{
            padding:0 18px;
            text-align:center;
        }}
        QWidget#ctaWorkbench QPushButton#ctaGlobalActions::menu-indicator {{
            subcontrol-origin:padding;
            subcontrol-position:right center;
            right:8px;
        }}
        QWidget#ctaWorkbench QPushButton#ctaInstanceActions::menu-indicator {{
            image:none;
            width:0;
        }}

        /* Quiet / Ghost Buttons */
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="ghost"] {{
            background:transparent;
            border:1px solid transparent;
            color:{c['muted']};
        }}
        QWidget#ctaWorkbench QPushButton[ctaBtnVariant="ghost"]:hover {{
            background:{c['surface_hover']};
            border-color:{c['stroke_soft']};
            color:{c['text']};
        }}

        /* ─── Menus ─── */
        QWidget#ctaWorkbench QMenu {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:7px;
            padding:5px;
            color:{c['text']};
        }}
        QWidget#ctaWorkbench QMenu::item {{
            padding:7px 20px 7px 14px;
            border-radius:4px;
            font-size:12px;
        }}
        QWidget#ctaWorkbench QMenu::item:selected {{
            background:{c['surface_hover']};
            color:{c['text']};
        }}
        QWidget#ctaWorkbench QMenu::item:disabled {{
            color:{c['subtle']};
        }}
        QWidget#ctaWorkbench QMenu::separator {{
            height:1px;
            background:{c['stroke_soft']};
            margin:4px 6px;
        }}

        /* ─── Trigger Progress Gauge ─── */
        QProgressBar#triggerGauge {{
            background:{c['surface']};
            border:0;
            border-radius:3px;
            min-height:6px;
            max-height:6px;
        }}
        QProgressBar#triggerGauge::chunk {{
            background:{c['accent']};
            border-radius:3px;
        }}
        QProgressBar#triggerGauge[triggerHot="true"]::chunk {{
            background:{c['up']};
        }}
    """


def cta_dialog_stylesheet(palette: dict | None = None) -> str:
    """Theme-reactive stylesheet for CTA template & parameter configuration dialogs."""
    t = cta_tokens(palette)
    c = {k: _rgb(v) for k, v in t.items() if k != "light"}
    return f"""
        {_control_styles('QDialog', c, t['scrollbar'])}
        QDialog {{
            background:{c['canvas']};
            color:{c['text']};
        }}
        QDialog QLabel {{
            color:{c['text']};
            background:transparent;
            font-family:'Microsoft YaHei UI';
        }}
        QDialog QLabel[role="title"] {{
            font-size:18px;
            font-weight:600;
            color:{c['text']};
        }}
        QDialog QLabel[role="muted"],
        QDialog QLabel[role="help"] {{
            color:{c['muted']};
            font-size:12px;
        }}
        QDialog QLabel[role="section"] {{
            font-size:12px;
            font-weight:600;
            color:{c['text2']};
        }}
        QDialog QLabel[role="code"] {{
            color:{c['muted']};
            background:{c['surface_soft']};
            border:1px solid {c['stroke_soft']};
            border-radius:4px;
            padding:1px 6px;
            font-family:{_NUMERIC_QSS};
            font-size:11px;
        }}
        QDialog QLabel[role="badge"] {{
            color:{c['accent']};
            background:{c['accent_pale']};
            border:1px solid {c['accent_line']};
            border-radius:4px;
            padding:2px 8px;
            font-size:11px;
            font-weight:600;
        }}
        QDialog QFrame[role="field"] {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QDialog QFrame[role="field"]:hover {{
            border-color:{c['stroke_strong']};
        }}
        QDialog QFrame[role="identityField"] {{
            background:{c['card_hi']};
            border:1px solid {c['accent_line']};
            border-radius:10px;
        }}
        QDialog QFrame[role="card"] {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QDialog QListWidget {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:10px;
            outline:0;
            padding:4px;
        }}
        QDialog QListWidget::item {{
            padding:10px 12px;
            border-radius:6px;
            color:{c['text']};
            margin:2px 0;
        }}
        QDialog QListWidget::item:hover {{
            background:{c['surface_hover']};
        }}
        QDialog QListWidget::item:selected {{
            background:{c['card_hi']};
            color:{c['text']};
            border:1px solid {c['accent_line']};
        }}
        QDialog QScrollArea {{
            background:transparent;
            border:0;
        }}
        QDialog QScrollArea > QWidget > QWidget {{
            background:transparent;
        }}
        QDialog QPushButton {{
            min-height:32px;
            padding:0 16px;
            border-radius:7px;
            font-size:12px;
            font-weight:600;
            background:{c['surface']};
            color:{c['text2']};
            border:1px solid {c['stroke']};
        }}
        QDialog QPushButton:hover {{
            background:{c['surface_hover']};
            border-color:{c['stroke_strong']};
            color:{c['text']};
        }}
        QDialog QPushButton:disabled {{
            background:{c['surface_soft']};
            border-color:{c['stroke_soft']};
            color:{c['subtle']};
        }}
        QDialog QPushButton[dialogPrimary="true"]:enabled {{
            background:{c['primary']};
            border:1px solid {c['primary']};
            color:{c['accent_ink']};
        }}
        QDialog QPushButton[dialogPrimary="true"]:hover:enabled {{
            background:{c['accent_hover']};
            border-color:{c['accent_hover']};
            color:{c['accent_ink']};
        }}
    """
