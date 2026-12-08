"""Native Qt settings dialog for workbench tab behavior and remote server connection."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from .appearance import NUMERIC_FONT, colors
from .branding import window_title
from .secondary_theme import apply_secondary_style
from .workbench_settings import (
    PAGE_OPEN_NEW_WINDOW,
    PAGE_OPEN_SAME_TAB,
    SSH_MODE_ALIAS,
    SSH_MODE_EXPLICIT,
    _atomic_write_json,
    load_connection_settings,
    load_workbench_settings,
    resolve_ssh_config_alias,
    save_connection_settings,
    save_workbench_settings,
)

_CHEVRON_PATH = (Path(__file__).resolve().parent / "assets" / "chevron.svg").as_posix()


def _rgb(hex_color: str) -> str:
    r, g, b = QtGui.QColor(hex_color).getRgb()[:3]
    return f"rgb({r},{g},{b})"


def _dialog_tokens(palette: dict | None = None) -> dict[str, str]:
    pal = palette or colors()
    light = pal["bg"] == "#FFFFFF"
    if light:
        return {
            "canvas": "#F7F9FA",
            "card": "#FFFFFF",
            "surface": "#ECF0F2",
            "surface_hover": "#E4EBEE",
            "input": "#F7F9FA",
            "stroke": "#D7E1E6",
            "stroke_strong": "#B6C6CE",
            "text": "#171A20",
            "text2": "#334850",
            "muted": "#5D6B72",
            "accent": "#007F69",
            "accent_hover": "#006957",
            "accent_ink": "#FFFFFF",
            "accent_pale": "#E8F6F3",
            "accent_line": "#9ED4C6",
            "up": "#008565",
            "down": "#D92D48",
            "down_bg": "#FFF1F3",
            "down_line": "#F2BCC5",
            "scroll": "#CBD5DC",
            "scroll_hover": "#A9B8C2",
        }
    return {
        "canvas": "#131820",
        "card": "#181F29",
        "surface": "#202833",
        "surface_hover": "#273140",
        "input": "#131820",
        "stroke": "#2B3543",
        "stroke_strong": "#415166",
        "text": "#E7EDF5",
        "text2": "#C5D0DE",
        "muted": "#8895A6",
        "accent": "#00BE91",
        "accent_hover": "#1BD1A5",
        "accent_ink": "#071A15",
        "accent_pale": "#142925",
        "accent_line": "#275347",
        "up": "#44D5AE",
        "down": "#F05C6B",
        "down_bg": "#311C22",
        "down_line": "#5D303B",
        "scroll": "#2D394A",
        "scroll_hover": "#43536B",
    }


def _settings_stylesheet(palette: dict | None = None) -> str:
    t = _dialog_tokens(palette)
    c = {k: _rgb(v) for k, v in t.items()}
    return f"""
        QDialog#workbenchSettingsDialog, QDialog#configFileEditorDialog {{
            background:{c['canvas']};
            color:{c['text']};
        }}
        QDialog#workbenchSettingsDialog QLabel, QDialog#configFileEditorDialog QLabel {{
            color:{c['text']};
            background:transparent;
            font-family:'Microsoft YaHei UI';
        }}
        QLabel#settingsHeading {{
            font-size:19px;
            font-weight:600;
            color:{c['text']};
        }}
        QLabel[settingsSection="true"] {{
            font-size:13px;
            font-weight:600;
            color:{c['text']};
        }}
        QLabel[settingsFieldLabel="true"] {{
            font-size:12px;
            color:{c['muted']};
        }}
        QLabel[settingsBadge="true"] {{
            font-size:11px;
            font-weight:600;
            color:{c['up']};
            background:{c['accent_pale']};
            border:1px solid {c['accent_line']};
            border-radius:4px;
            padding:1px 7px;
        }}
        QFrame[settingsCard="true"] {{
            background:{c['card']};
            border:1px solid {c['stroke']};
            border-radius:10px;
        }}
        QFrame[settingsDivider="true"] {{
            background:{c['stroke']};
            border:0;
            max-height:1px;
            min-height:1px;
        }}
        QRadioButton[modeTile="true"] {{
            background:{c['input']};
            border:1px solid {c['stroke']};
            border-radius:8px;
            padding:11px 14px;
            spacing:10px;
            font-size:13px;
            font-weight:500;
            color:{c['text2']};
        }}
        QRadioButton[modeTile="true"]:hover {{
            border-color:{c['stroke_strong']};
            background:{c['surface']};
            color:{c['text']};
        }}
        QRadioButton[modeTile="true"]:checked {{
            background:{c['accent_pale']};
            border:1px solid {c['accent_line']};
            color:{c['text']};
            font-weight:600;
        }}
        QRadioButton[modeTile="true"]::indicator {{
            width:14px;
            height:14px;
            border-radius:9px;
            border:2px solid {c['stroke_strong']};
            background:{c['card']};
        }}
        QRadioButton[modeTile="true"]::indicator:checked {{
            width:10px;
            height:10px;
            border-radius:9px;
            border:4px solid {c['accent']};
            background:{c['card']};
        }}
        QDialog#workbenchSettingsDialog QLineEdit,
        QDialog#workbenchSettingsDialog QComboBox {{
            min-height:34px;
            max-height:34px;
            padding:0 11px;
            background:{c['input']};
            border:1px solid {c['stroke']};
            border-radius:7px;
            color:{c['text']};
            font-size:12px;
        }}
        QDialog#workbenchSettingsDialog QLineEdit[mono="true"] {{
            font-family:'{NUMERIC_FONT}',Consolas,monospace;
        }}
        QDialog#workbenchSettingsDialog QLineEdit[readOnly="true"] {{
            background:{c['surface']};
            color:{c['text2']};
        }}
        QDialog#workbenchSettingsDialog QLineEdit:hover,
        QDialog#workbenchSettingsDialog QComboBox:hover {{
            border-color:{c['stroke_strong']};
        }}
        QDialog#workbenchSettingsDialog QLineEdit:focus,
        QDialog#workbenchSettingsDialog QComboBox:focus {{
            border-color:{c['accent']};
        }}
        QDialog#workbenchSettingsDialog QComboBox::drop-down {{
            border:0;
            width:26px;
            background:transparent;
        }}
        QDialog#workbenchSettingsDialog QComboBox::down-arrow {{
            image:url("{_CHEVRON_PATH}");
            width:10px;
            height:6px;
        }}
        QDialog#workbenchSettingsDialog QComboBox QAbstractItemView {{
            background:{c['card']};
            color:{c['text']};
            border:1px solid {c['stroke']};
            border-radius:7px;
            padding:4px;
            selection-background-color:{c['accent_pale']};
            selection-color:{c['text']};
        }}
        QDialog#workbenchSettingsDialog QPushButton,
        QDialog#configFileEditorDialog QPushButton {{
            min-height:34px;
            padding:0 14px;
            border-radius:7px;
            font-size:12px;
            font-weight:500;
            background:{c['surface']};
            color:{c['text2']};
            border:1px solid {c['stroke']};
        }}
        QDialog#workbenchSettingsDialog QPushButton:hover,
        QDialog#configFileEditorDialog QPushButton:hover {{
            background:{c['surface_hover']};
            border-color:{c['stroke_strong']};
            color:{c['text']};
        }}
        QDialog#workbenchSettingsDialog QPushButton[settingsPrimary="true"],
        QDialog#configFileEditorDialog QPushButton[settingsPrimary="true"] {{
            background:{c['accent']};
            border:1px solid {c['accent']};
            color:{c['accent_ink']};
            font-weight:600;
            padding:0 20px;
        }}
        QDialog#workbenchSettingsDialog QPushButton[settingsPrimary="true"]:hover,
        QDialog#configFileEditorDialog QPushButton[settingsPrimary="true"]:hover {{
            background:{c['accent_hover']};
            border-color:{c['accent_hover']};
            color:{c['accent_ink']};
        }}
        QLabel#settingsFeedback {{
            background:{c['down_bg']};
            border:1px solid {c['down_line']};
            color:{c['down']};
            border-radius:7px;
            padding:8px 12px;
            font-size:12px;
        }}
        QLabel#settingsKeyStatus {{
            font-size:11px;
            color:{c['muted']};
        }}
        QLabel#settingsKeyStatus[statusTone="ok"] {{ color:{c['up']}; }}
        QLabel#settingsKeyStatus[statusTone="warn"] {{ color:{c['down']}; }}
        QFrame#sshModeStrip {{
            background:{c['input']};
            border:1px solid {c['stroke']};
            border-radius:7px;
            padding:2px;
        }}
        QDialog#workbenchSettingsDialog QPushButton[sshSegBtn="true"] {{
            min-height:28px;
            max-height:28px;
            padding:0 12px;
            border:1px solid transparent;
            border-radius:5px;
            background:transparent;
            color:{c['muted']};
            font-size:12px;
            font-weight:500;
        }}
        QDialog#workbenchSettingsDialog QPushButton[sshSegBtn="true"]:hover {{
            color:{c['text']};
        }}
        QDialog#workbenchSettingsDialog QPushButton[sshSegBtn="true"]:checked {{
            background:{c['accent_pale']};
            border:1px solid {c['accent_line']};
            color:{c['up']};
            font-weight:600;
        }}
        QLabel#sshAliasPreview {{
            font-family:'{NUMERIC_FONT}','Microsoft YaHei UI',Consolas,monospace;
            font-size:11px;
            color:{c['text2']};
            background:{c['surface']};
            border:1px solid {c['stroke']};
            border-radius:6px;
            padding:6px 10px;
        }}
        QLabel#sshAliasPreview[aliasMatched="false"] {{
            color:{c['muted']};
        }}
        QPlainTextEdit#configJsonEditor {{
            background:{c['card']};
            color:{c['text']};
            border:1px solid {c['stroke']};
            border-radius:8px;
            padding:10px;
            font-family:'{NUMERIC_FONT}',Consolas,monospace;
            font-size:12px;
        }}
        QPlainTextEdit#configJsonEditor:focus {{
            border-color:{c['accent']};
        }}
        QDialog#workbenchSettingsDialog QScrollArea {{
            background:transparent;
            border:0;
        }}
        QDialog#workbenchSettingsDialog QScrollArea > QWidget > QWidget {{
            background:transparent;
        }}
        QDialog#workbenchSettingsDialog QScrollBar:vertical,
        QDialog#configFileEditorDialog QScrollBar:vertical {{
            background:transparent;
            width:7px;
            margin:2px 0;
        }}
        QDialog#workbenchSettingsDialog QScrollBar::handle:vertical,
        QDialog#configFileEditorDialog QScrollBar::handle:vertical {{
            background:{c['scroll']};
            border-radius:3px;
            min-height:28px;
        }}
        QDialog#workbenchSettingsDialog QScrollBar::handle:vertical:hover,
        QDialog#configFileEditorDialog QScrollBar::handle:vertical:hover {{
            background:{c['scroll_hover']};
        }}
        QDialog#workbenchSettingsDialog QScrollBar::add-line:vertical,
        QDialog#workbenchSettingsDialog QScrollBar::sub-line:vertical,
        QDialog#configFileEditorDialog QScrollBar::add-line:vertical,
        QDialog#configFileEditorDialog QScrollBar::sub-line:vertical {{
            height:0;
        }}
    """


class ConfigFileEditorDialog(QtWidgets.QDialog):
    """Built-in JSON editor for viewing/editing the actual connection.json file."""

    def __init__(self, path: Path, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path)
        self.saved = False
        self.setObjectName("configFileEditorDialog")
        self.setWindowTitle(window_title("编辑配置文件"))
        self.setModal(True)
        self.resize(560, 440)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        path_label = QtWidgets.QLabel(str(self.path))
        path_label.setProperty("settingsFieldLabel", True)
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(path_label)

        self.editor = QtWidgets.QPlainTextEdit()
        self.editor.setObjectName("configJsonEditor")
        self.editor.setPlainText(self._load_initial_text())
        root.addWidget(self.editor, 1)

        self.error_label = QtWidgets.QLabel()
        self.error_label.setObjectName("settingsFeedback")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(8)
        open_ext_btn = QtWidgets.QPushButton("系统编辑器打开")
        open_ext_btn.setObjectName("openExternalConfigBtn")
        open_ext_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        open_ext_btn.clicked.connect(self._open_external)
        foot.addWidget(open_ext_btn)
        foot.addStretch(1)

        cancel_btn = QtWidgets.QPushButton("取消")
        cancel_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QtWidgets.QPushButton("保存配置")
        save_btn.setObjectName("saveRawConfigBtn")
        save_btn.setProperty("settingsPrimary", True)
        save_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save)
        foot.addWidget(cancel_btn)
        foot.addWidget(save_btn)
        root.addLayout(foot)

        apply_secondary_style(self, extra=_settings_stylesheet)

    def _load_initial_text(self) -> str:
        if self.path.is_file():
            try:
                return self.path.read_text(encoding="utf-8")
            except OSError:
                pass
        defaults = load_connection_settings(self.path)
        return json.dumps(defaults, ensure_ascii=False, indent=2)

    def _open_external(self) -> None:
        if not self.path.is_file():
            try:
                data = json.loads(self.editor.toPlainText() or "{}")
                if isinstance(data, dict):
                    _atomic_write_json(self.path, data)
            except (OSError, ValueError):
                pass
        if self.path.is_file():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.path)))

    def _save(self) -> None:
        self.error_label.hide()
        try:
            parsed = json.loads(self.editor.toPlainText())
            if not isinstance(parsed, dict):
                raise ValueError("配置文件顶层必须为 JSON 对象")
            _atomic_write_json(self.path, parsed)
        except (OSError, ValueError) as exc:
            self.error_label.setText(f"无法保存：{exc}")
            self.error_label.show()
            return
        self.saved = True
        self.accept()


class WorkbenchSettingsDialog(QtWidgets.QDialog):
    """Settings modal for page opening mode and remote server SSH/tunnel config."""

    def __init__(
        self,
        settings_path: Path,
        connection_path: Path,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings_path = Path(settings_path)
        self.connection_path = Path(connection_path)
        self.saved_workbench: dict[str, Any] | None = None
        self.saved_connection: dict[str, Any] | None = None
        self.connection_changed = False

        self.setObjectName("workbenchSettingsDialog")
        self.setWindowTitle(window_title("工作台设置"))
        self.setModal(True)
        self.setMinimumWidth(560)
        self.resize(610, 620)

        self._initial_workbench = load_workbench_settings(self.settings_path)
        self._initial_connection = load_connection_settings(self.connection_path)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        heading = QtWidgets.QLabel("工作台设置")
        heading.setObjectName("settingsHeading")
        root.addWidget(heading)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        body = QtWidgets.QWidget()
        body_layout = QtWidgets.QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(14)

        body_layout.addWidget(self._build_page_mode_card())
        body_layout.addWidget(self._build_connection_card())
        body_layout.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.feedback = QtWidgets.QLabel()
        self.feedback.setObjectName("settingsFeedback")
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        root.addWidget(self.feedback)

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch(1)

        cancel_btn = QtWidgets.QPushButton("取消")
        cancel_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QtWidgets.QPushButton("保存设置")
        save_btn.setObjectName("saveWorkbenchSettingsBtn")
        save_btn.setProperty("settingsPrimary", True)
        save_btn.setDefault(True)
        save_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

        apply_secondary_style(self, extra=_settings_stylesheet)
        self._sync_transport_fields()
        self._update_key_status()

    def _make_label(self, text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setProperty("settingsFieldLabel", True)
        return label

    def _build_page_mode_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setProperty("settingsCard", True)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(12)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(8)
        title = QtWidgets.QLabel("页面打开方式")
        title.setProperty("settingsSection", True)
        badge = QtWidgets.QLabel("立即生效")
        badge.setProperty("settingsBadge", True)
        head.addWidget(title)
        head.addWidget(badge)
        head.addStretch(1)
        layout.addLayout(head)

        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(10)
        self.mode_group = QtWidgets.QButtonGroup(self)

        self.same_tab_radio = QtWidgets.QRadioButton("同一标签页（默认）")
        self.same_tab_radio.setObjectName("modeSameTab")
        self.same_tab_radio.setProperty("modeTile", True)
        self.same_tab_radio.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self.new_window_radio = QtWidgets.QRadioButton("独立窗口打开")
        self.new_window_radio.setObjectName("modeNewWindow")
        self.new_window_radio.setProperty("modeTile", True)
        self.new_window_radio.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self.mode_group.addButton(self.same_tab_radio)
        self.mode_group.addButton(self.new_window_radio)

        if self._initial_workbench.get("page_open_mode") == PAGE_OPEN_NEW_WINDOW:
            self.new_window_radio.setChecked(True)
        else:
            self.same_tab_radio.setChecked(True)

        tiles.addWidget(self.same_tab_radio, 1)
        tiles.addWidget(self.new_window_radio, 1)
        layout.addLayout(tiles)
        return card

    def _build_connection_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setProperty("settingsCard", True)
        outer = QtWidgets.QVBoxLayout(card)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(12)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(8)
        title = QtWidgets.QLabel("远程服务器配置")
        title.setProperty("settingsSection", True)
        head.addWidget(title)
        head.addStretch(1)
        outer.addLayout(head)

        # Row 1: active config file path + Edit button on the right
        file_row = QtWidgets.QHBoxLayout()
        file_row.setSpacing(8)
        self.config_path_edit = QtWidgets.QLineEdit(str(self.connection_path))
        self.config_path_edit.setObjectName("configFilePath")
        self.config_path_edit.setReadOnly(True)
        self.config_path_edit.setProperty("mono", True)
        self.config_path_edit.setCursorPosition(len(str(self.connection_path)))
        self.edit_config_btn = QtWidgets.QPushButton("编辑")
        self.edit_config_btn.setObjectName("editConfigFileBtn")
        self.edit_config_btn.setFixedWidth(68)
        self.edit_config_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.edit_config_btn.clicked.connect(self._open_config_editor)
        file_row.addWidget(self.config_path_edit, 1)
        file_row.addWidget(self.edit_config_btn)

        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self._conn_form = form
        form.addRow(self._make_label("配置文件"), file_row)

        divider = QtWidgets.QFrame()
        divider.setProperty("settingsDivider", True)
        form.addRow(divider)

        self.transport_combo = QtWidgets.QComboBox()
        self.transport_combo.setObjectName("transportMode")
        self.transport_combo.addItem("自动选择", "auto")
        self.transport_combo.addItem("SSH 隧道", "ssh")
        self.transport_combo.addItem("Cloudflare Tunnel", "cloudflared")
        self.transport_combo.currentIndexChanged.connect(self._sync_transport_fields)
        form.addRow(self._make_label("连接方式"), self.transport_combo)

        ssh_strip = QtWidgets.QFrame()
        ssh_strip.setObjectName("sshModeStrip")
        ssh_strip_row = QtWidgets.QHBoxLayout(ssh_strip)
        ssh_strip_row.setContentsMargins(0, 0, 0, 0)
        ssh_strip_row.setSpacing(4)
        self.ssh_mode_group = QtWidgets.QButtonGroup(self)
        self.ssh_mode_group.setExclusive(True)

        self.ssh_alias_mode_btn = QtWidgets.QPushButton("SSH 别名（~/.ssh/config）")
        self.ssh_alias_mode_btn.setObjectName("sshModeAlias")
        self.ssh_alias_mode_btn.setProperty("sshSegBtn", True)
        self.ssh_alias_mode_btn.setCheckable(True)
        self.ssh_alias_mode_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self.ssh_explicit_mode_btn = QtWidgets.QPushButton("显式配置（IP / 密钥）")
        self.ssh_explicit_mode_btn.setObjectName("sshModeExplicit")
        self.ssh_explicit_mode_btn.setProperty("sshSegBtn", True)
        self.ssh_explicit_mode_btn.setCheckable(True)
        self.ssh_explicit_mode_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self.ssh_mode_group.addButton(self.ssh_alias_mode_btn)
        self.ssh_mode_group.addButton(self.ssh_explicit_mode_btn)
        self.ssh_alias_mode_btn.toggled.connect(self._sync_ssh_mode_fields)
        ssh_strip_row.addWidget(self.ssh_alias_mode_btn, 1)
        ssh_strip_row.addWidget(self.ssh_explicit_mode_btn, 1)
        form.addRow(self._make_label("SSH 配置"), ssh_strip)

        # Mode A: SSH Alias (~/.ssh/config)
        self.alias_field_box = QtWidgets.QWidget()
        alias_col = QtWidgets.QVBoxLayout(self.alias_field_box)
        alias_col.setContentsMargins(0, 0, 0, 0)
        alias_col.setSpacing(6)
        self.ssh_alias_edit = QtWidgets.QLineEdit()
        self.ssh_alias_edit.setObjectName("sshAlias")
        self.ssh_alias_edit.setProperty("mono", True)
        self.ssh_alias_edit.setPlaceholderText("quant")
        self.ssh_alias_edit.textChanged.connect(self._update_alias_preview)
        self.ssh_alias_preview = QtWidgets.QLabel()
        self.ssh_alias_preview.setObjectName("sshAliasPreview")
        self.ssh_alias_preview.setWordWrap(True)
        self.ssh_alias_preview.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        alias_col.addWidget(self.ssh_alias_edit)
        alias_col.addWidget(self.ssh_alias_preview)
        self.ssh_alias_label = self._make_label("SSH 别名")
        form.addRow(self.ssh_alias_label, self.alias_field_box)

        # Mode B: Explicit IP / User / Port / Key
        self.server_host_edit = QtWidgets.QLineEdit()
        self.server_host_edit.setObjectName("serverHost")
        self.server_host_edit.setProperty("mono", True)
        self.server_host_edit.setPlaceholderText("例如 47.100.12.34")
        self.server_host_label = self._make_label("服务器 IP / 地址")
        form.addRow(self.server_host_label, self.server_host_edit)

        self.user_port_box = QtWidgets.QWidget()
        user_port_row = QtWidgets.QHBoxLayout(self.user_port_box)
        user_port_row.setContentsMargins(0, 0, 0, 0)
        user_port_row.setSpacing(8)
        self.ssh_user_edit = QtWidgets.QLineEdit()
        self.ssh_user_edit.setObjectName("sshUser")
        self.ssh_user_edit.setPlaceholderText("root / ubuntu")
        self.ssh_port_edit = QtWidgets.QLineEdit()
        self.ssh_port_edit.setObjectName("sshPort")
        self.ssh_port_edit.setProperty("mono", True)
        self.ssh_port_edit.setFixedWidth(84)
        self.ssh_port_edit.setPlaceholderText("22")
        user_port_row.addWidget(self.ssh_user_edit, 1)
        user_port_row.addWidget(self._make_label("端口"))
        user_port_row.addWidget(self.ssh_port_edit)
        self.ssh_user_label = self._make_label("SSH 用户名")
        form.addRow(self.ssh_user_label, self.user_port_box)

        self.key_field_box = QtWidgets.QWidget()
        key_wrap = QtWidgets.QVBoxLayout(self.key_field_box)
        key_wrap.setContentsMargins(0, 0, 0, 0)
        key_wrap.setSpacing(4)
        key_row = QtWidgets.QHBoxLayout()
        key_row.setSpacing(6)
        self.ssh_key_edit = QtWidgets.QLineEdit()
        self.ssh_key_edit.setObjectName("sshKeyPath")
        self.ssh_key_edit.setProperty("mono", True)
        self.ssh_key_edit.setPlaceholderText("私钥路径（.pem / id_ed25519）")
        self.ssh_key_edit.textChanged.connect(self._update_key_status)
        browse_btn = QtWidgets.QPushButton("浏览")
        browse_btn.setObjectName("browseKeyBtn")
        browse_btn.setFixedWidth(64)
        browse_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(self._browse_key)
        clear_btn = QtWidgets.QPushButton("清空")
        clear_btn.setFixedWidth(56)
        clear_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self.ssh_key_edit.clear)
        key_row.addWidget(self.ssh_key_edit, 1)
        key_row.addWidget(browse_btn)
        key_row.addWidget(clear_btn)
        self.key_status = QtWidgets.QLabel()
        self.key_status.setObjectName("settingsKeyStatus")
        self.key_status.hide()
        key_wrap.addLayout(key_row)
        key_wrap.addWidget(self.key_status)
        self.ssh_key_label = self._make_label("连接密钥文件")
        form.addRow(self.ssh_key_label, self.key_field_box)

        ports_row = QtWidgets.QHBoxLayout()
        ports_row.setSpacing(8)
        self.local_port_edit = QtWidgets.QLineEdit()
        self.local_port_edit.setObjectName("localPort")
        self.local_port_edit.setProperty("mono", True)
        self.local_port_edit.setPlaceholderText("18765")
        self.remote_port_edit = QtWidgets.QLineEdit()
        self.remote_port_edit.setObjectName("remotePort")
        self.remote_port_edit.setProperty("mono", True)
        self.remote_port_edit.setPlaceholderText("8770")
        ports_row.addWidget(self.local_port_edit, 1)
        ports_row.addWidget(self._make_label("远程端口"))
        ports_row.addWidget(self.remote_port_edit, 1)
        form.addRow(self._make_label("本机端口"), ports_row)

        self.cf_host_edit = QtWidgets.QLineEdit()
        self.cf_host_edit.setObjectName("cfHost")
        self.cf_host_edit.setProperty("mono", True)
        self.cf_host_edit.setPlaceholderText("wb-tcp.example.com")
        self.cf_host_label = self._make_label("Cloudflare 主机")
        form.addRow(self.cf_host_label, self.cf_host_edit)

        outer.addLayout(form)
        self._apply_connection_values(self._initial_connection)
        return card

    def _set_form_row_visible(self, field: QtWidgets.QWidget, visible: bool) -> None:
        if hasattr(self._conn_form, "setRowVisible"):
            self._conn_form.setRowVisible(field, visible)
        else:
            label = self._conn_form.labelForField(field)
            if label is not None:
                label.setVisible(visible)
            field.setVisible(visible)

    def current_ssh_mode(self) -> str:
        return SSH_MODE_EXPLICIT if self.ssh_explicit_mode_btn.isChecked() else SSH_MODE_ALIAS

    def _sync_ssh_mode_fields(self, *_args) -> None:
        explicit = self.current_ssh_mode() == SSH_MODE_EXPLICIT
        self._set_form_row_visible(self.alias_field_box, not explicit)
        self._set_form_row_visible(self.server_host_edit, explicit)
        self._set_form_row_visible(self.user_port_box, explicit)
        self._set_form_row_visible(self.key_field_box, explicit)
        if not explicit:
            self._update_alias_preview()
        else:
            self._update_key_status()

    def _update_alias_preview(self) -> None:
        alias = self.ssh_alias_edit.text().strip()
        info = resolve_ssh_config_alias(alias)
        if info.get("matched"):
            parts = []
            if info.get("hostname"):
                parts.append(info["hostname"])
            if info.get("user"):
                parts.append(info["user"])
            if info.get("port"):
                parts.append(f"端口 {info['port']}")
            if info.get("identity_file"):
                parts.append(Path(info["identity_file"]).name)
            summary = " · ".join(parts) if parts else "已匹配 ~/.ssh/config"
            self.ssh_alias_preview.setText(f"~/.ssh/config：{summary}")
            self.ssh_alias_preview.setProperty("aliasMatched", "true")
        else:
            self.ssh_alias_preview.setText(
                "未在 ~/.ssh/config 中找到该别名" if alias else "请填写 ~/.ssh/config 中的 Host 别名"
            )
            self.ssh_alias_preview.setProperty("aliasMatched", "false")
        self.ssh_alias_preview.style().unpolish(self.ssh_alias_preview)
        self.ssh_alias_preview.style().polish(self.ssh_alias_preview)

    def _apply_connection_values(self, data: dict[str, Any]) -> None:
        idx = self.transport_combo.findData(data["transport_mode"])
        if idx >= 0:
            self.transport_combo.setCurrentIndex(idx)
        if data.get("ssh_mode") == SSH_MODE_EXPLICIT:
            self.ssh_explicit_mode_btn.setChecked(True)
        else:
            self.ssh_alias_mode_btn.setChecked(True)
        self.server_host_edit.setText(data["server_host"])
        self.ssh_user_edit.setText(data["ssh_user"])
        self.ssh_port_edit.setText(str(data["ssh_port"]))
        self.ssh_key_edit.setText(data["ssh_key_path"])
        self.ssh_alias_edit.setText(data["ssh_alias"])
        self.local_port_edit.setText(str(data["local_port"]))
        self.remote_port_edit.setText(str(data["remote_port"]))
        self.cf_host_edit.setText(data["cf_host"])
        self._sync_transport_fields()
        self._sync_ssh_mode_fields()
        self._update_alias_preview()
        self._update_key_status()

    def _reload_connection_from_file(self) -> None:
        reloaded = load_connection_settings(self.connection_path)
        self._apply_connection_values(reloaded)
        if reloaded != self._initial_connection:
            self.connection_changed = True

    def _open_config_editor(self) -> None:
        editor = ConfigFileEditorDialog(self.connection_path, parent=self)
        try:
            if editor.exec() == QtWidgets.QDialog.DialogCode.Accepted and editor.saved:
                self._reload_connection_from_file()
        finally:
            editor.deleteLater()

    def _browse_key(self) -> None:
        initial = self.ssh_key_edit.text().strip()
        start_dir = str(Path(initial).parent) if initial and Path(initial).parent.exists() else str(Path.home() / ".ssh")
        if not Path(start_dir).exists():
            start_dir = str(Path.home())
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "选择 SSH 私钥文件",
            start_dir,
            "SSH 私钥文件 (*.pem *.key id_* *);;All Files (*)",
        )
        if selected:
            self.ssh_key_edit.setText(selected)

    def _update_key_status(self) -> None:
        raw = self.ssh_key_edit.text().strip()
        if not raw:
            self.key_status.hide()
            return
        path = Path(raw).expanduser()
        if path.is_file():
            self.key_status.setText(f"已检测到：{path.name}")
            self.key_status.setProperty("statusTone", "ok")
        else:
            self.key_status.setText("未找到该密钥文件")
            self.key_status.setProperty("statusTone", "warn")
        self.key_status.style().unpolish(self.key_status)
        self.key_status.style().polish(self.key_status)
        self.key_status.show()

    def _sync_transport_fields(self) -> None:
        mode = self.transport_combo.currentData()
        show_cf = mode in ("auto", "cloudflared")
        self._set_form_row_visible(self.cf_host_edit, show_cf)

    def current_page_open_mode(self) -> str:
        return PAGE_OPEN_NEW_WINDOW if self.new_window_radio.isChecked() else PAGE_OPEN_SAME_TAB

    def _current_connection_payload(self) -> dict[str, Any]:
        ssh_mode = self.current_ssh_mode()
        if ssh_mode == SSH_MODE_ALIAS:
            return {
                "transport_mode": self.transport_combo.currentData(),
                "ssh_mode": SSH_MODE_ALIAS,
                "server_host": "",
                "ssh_user": "",
                "ssh_port": "22",
                "ssh_key_path": "",
                "ssh_alias": self.ssh_alias_edit.text().strip(),
                "local_port": self.local_port_edit.text().strip(),
                "remote_port": self.remote_port_edit.text().strip(),
                "cf_host": self.cf_host_edit.text().strip(),
            }
        return {
            "transport_mode": self.transport_combo.currentData(),
            "ssh_mode": SSH_MODE_EXPLICIT,
            "server_host": self.server_host_edit.text().strip(),
            "ssh_user": self.ssh_user_edit.text().strip(),
            "ssh_port": self.ssh_port_edit.text().strip(),
            "ssh_key_path": self.ssh_key_edit.text().strip(),
            "ssh_alias": self.ssh_alias_edit.text().strip(),
            "local_port": self.local_port_edit.text().strip(),
            "remote_port": self.remote_port_edit.text().strip(),
            "cf_host": self.cf_host_edit.text().strip(),
        }

    def _connection_inputs_dirty(self, payload: dict[str, Any]) -> bool:
        baseline = load_connection_settings(self.connection_path)
        comparable = {
            "transport_mode": baseline["transport_mode"],
            "ssh_mode": baseline["ssh_mode"],
            "server_host": baseline["server_host"],
            "ssh_user": baseline["ssh_user"],
            "ssh_port": str(baseline["ssh_port"]),
            "ssh_key_path": baseline["ssh_key_path"],
            "ssh_alias": baseline["ssh_alias"],
            "local_port": str(baseline["local_port"]),
            "remote_port": str(baseline["remote_port"]),
            "cf_host": baseline["cf_host"],
        }
        return payload != comparable

    def _save(self) -> None:
        self.feedback.hide()
        conn_payload = self._current_connection_payload()
        dirty_conn = self._connection_inputs_dirty(conn_payload)
        key_text = conn_payload["ssh_key_path"]
        if conn_payload["ssh_mode"] == SSH_MODE_EXPLICIT and key_text and not Path(key_text).expanduser().is_file():
            self.feedback.setText("指定的 SSH 密钥文件不存在，请重新选择或清空。")
            self.feedback.show()
            return
        try:
            wb_saved = save_workbench_settings(
                self.settings_path,
                {"page_open_mode": self.current_page_open_mode()},
            )
            if dirty_conn:
                conn_saved = save_connection_settings(self.connection_path, conn_payload)
            else:
                conn_saved = load_connection_settings(self.connection_path)
        except (OSError, ValueError) as exc:
            self.feedback.setText(f"保存失败：{exc}")
            self.feedback.show()
            return
        self.saved_workbench = wb_saved
        self.saved_connection = conn_saved
        self.connection_changed = self.connection_changed or (conn_saved != self._initial_connection)
        self.accept()
