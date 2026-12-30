"""Preferences > Code Intelligence > Language Servers: language servers on
or off, hover tooltips, when completion starts, each known server with
whether it is installed (and how to install it), turned off per server,
its workspace settings (JSON), and servers of one's own (JSON).
"""
import json

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (QCheckBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QSpinBox,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from rinca.lsp import servers

PANEL_URL = "Rinca Edit://lsp/pref-lsp"
PANEL_ID = "lspItem"
PANEL_ENTRY = {"label": "Language Servers", "id": PANEL_ID, "url": PANEL_URL}
PARENT_IDS = ("codeIntelItem",)
BOX_ID = "lsp-prefs-vbox"
PREFS = {servers.PREF_ENABLED, "lsp_hover", "lsp_completion_min_chars", servers.PREF_SERVERS,
         servers.PREF_DISABLED, servers.PREF_SETTINGS, "lsp_hint_missing"}


def panel_node():
    return {"tag": "window", "attrs": {"id": "lsp-prefs-window", "orient": "vertical"}, "children": [
        {"tag": "vbox", "attrs": {"id": BOX_ID, "flex": "1", "class": "autoscroll"}}]}


class LspPrefsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox("Use language servers for completion, diagnostics and refactoring")
        self.enabled.setObjectName(servers.PREF_ENABLED)
        layout.addWidget(self.enabled)
        self.hover = QCheckBox("Show documentation when hovering over code")
        self.hover.setObjectName("lsp_hover")
        layout.addWidget(self.hover)
        self.hint = QCheckBox("Tell me when a language server would help but isn't installed")
        self.hint.setObjectName("lsp_hint_missing")
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        row.addWidget(QLabel("Show completions after typing"))
        self.min_chars = QSpinBox()
        self.min_chars.setObjectName("lsp_completion_min_chars")
        self.min_chars.setRange(1, 9)
        row.addWidget(self.min_chars)
        row.addWidget(QLabel("characters"))
        row.addStretch(1)
        layout.addLayout(row)

        group = QGroupBox("Servers")
        box = QVBoxLayout(group)
        self.tree = QTreeWidget()
        self.tree.setObjectName("lsp-servers")
        self.tree.setHeaderLabels(["Use", "Server", "Languages", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        box.addWidget(self.tree, 1)
        box.addWidget(QLabel("Settings of the selected server (JSON):"))
        self.settings = QPlainTextEdit()
        self.settings.setObjectName(servers.PREF_SETTINGS)
        self.settings.setPlaceholderText('{"python": {"analysis": {"typeCheckingMode": "standard"}}}')
        self.settings.setMaximumHeight(110)
        box.addWidget(self.settings)
        self.settings_error = QLabel()
        self.settings_error.setStyleSheet("color: #c00;")
        box.addWidget(self.settings_error)
        layout.addWidget(group, 1)

        custom = QGroupBox("Servers of your own (JSON list)")
        cbox = QVBoxLayout(custom)
        self.custom = QPlainTextEdit()
        self.custom.setObjectName(servers.PREF_SERVERS)
        self.custom.setPlaceholderText(
            '[{"id": "mylsp", "name": "My Server", "command": "mylsp --stdio",\n'
            '  "languages": {"Python": "python"}, "extensions": {".py": "python"},\n'
            '  "root_markers": [".git"]}]')
        self.custom.setMaximumHeight(110)
        cbox.addWidget(self.custom)
        self.custom_error = QLabel()
        self.custom_error.setStyleSheet("color: #c00;")
        cbox.addWidget(self.custom_error)
        layout.addWidget(custom)


class LspPrefsScript(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.widget = LspPrefsWidget()
        box = panel.elements.get(BOX_ID)
        target = box.layout() if box is not None and box.layout() is not None else panel.layout()
        while box is not None and target.count():
            target.takeAt(0)
        target.addWidget(self.widget, 1)
        self._settings = {}
        self._current = None
        self.widget.tree.currentItemChanged.connect(self._select)
        self.widget.settings.textChanged.connect(self._settings_edited)
        self.widget.custom.textChanged.connect(self._check_custom)

    def _prefs(self):
        from rinca.prefs import get_global_prefs
        return self.panel.prefs if self.panel.prefs is not None else get_global_prefs()

    def loaded(self):
        prefs = self._prefs()
        w = self.widget
        w.enabled.setChecked(prefs.get(servers.PREF_ENABLED) is not False)
        w.hover.setChecked(prefs.get("lsp_hover") is not False)
        w.hint.setChecked(prefs.get("lsp_hint_missing") is not False)
        w.min_chars.setValue(int(prefs.get("lsp_completion_min_chars") or 2))
        custom = prefs.get(servers.PREF_SERVERS) or []
        w.custom.setPlainText(json.dumps(custom, indent=2) if custom else "")
        self._settings = {k: dict(v) for k, v in (prefs.get(servers.PREF_SETTINGS) or {}).items()
                          if isinstance(v, dict)}
        self.fill(prefs)

    def fill(self, prefs):
        w = self.widget
        disabled = set(prefs.get(servers.PREF_DISABLED) or [])
        w.tree.clear()
        for spec in servers.all_servers(prefs):
            argv = servers.command_for(spec)
            status = argv[0] if argv else f"not installed ({spec.install_hint})" if spec.install_hint else \
                "not installed"
            languages = ", ".join(sorted(set(spec.languages) | {e for e in spec.extensions}))
            item = QTreeWidgetItem(["", spec.name, languages, status])
            item.setData(0, Qt.ItemDataRole.UserRole, spec.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Unchecked if spec.id in disabled else Qt.CheckState.Checked)
            item.setToolTip(3, status)
            w.tree.addTopLevelItem(item)
        for column in range(3):
            w.tree.resizeColumnToContents(column)
        if w.tree.topLevelItemCount():
            w.tree.setCurrentItem(w.tree.topLevelItem(0))

    def _select(self, item, _previous):
        self._current = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        settings = self._settings.get(self._current) if self._current else None
        self.widget.settings.blockSignals(True)
        self.widget.settings.setPlainText(json.dumps(settings, indent=2) if settings else "")
        self.widget.settings.blockSignals(False)
        self.widget.settings_error.clear()

    def _settings_edited(self):
        if not self._current:
            return
        text = self.widget.settings.toPlainText().strip()
        if not text:
            self._settings.pop(self._current, None)
            self.widget.settings_error.clear()
            return
        try:
            value = json.loads(text)
        except ValueError as exc:
            self.widget.settings_error.setText(f"Not valid JSON: {exc}")
            return
        if not isinstance(value, dict):
            self.widget.settings_error.setText("The settings must be a JSON object.")
            return
        self.widget.settings_error.clear()
        self._settings[self._current] = value

    def _custom(self):
        text = self.widget.custom.toPlainText().strip()
        if not text:
            return []
        value = json.loads(text)
        if not isinstance(value, list) or not all(isinstance(v, dict) and v.get("id") for v in value):
            raise ValueError("a list of servers, each with an \"id\"")
        return value

    def _check_custom(self):
        try:
            self._custom()
            self.widget.custom_error.clear()
        except ValueError as exc:
            self.widget.custom_error.setText(f"Not valid: {exc}")

    def values(self):
        w = self.widget
        disabled = []
        for i in range(w.tree.topLevelItemCount()):
            item = w.tree.topLevelItem(i)
            if item.checkState(0) != Qt.CheckState.Checked:
                disabled.append(item.data(0, Qt.ItemDataRole.UserRole))
        values = {servers.PREF_ENABLED: w.enabled.isChecked(), "lsp_hover": w.hover.isChecked(),
                  "lsp_hint_missing": w.hint.isChecked(), "lsp_completion_min_chars": w.min_chars.value(),
                  servers.PREF_DISABLED: disabled, servers.PREF_SETTINGS: dict(self._settings)}
        try:
            values[servers.PREF_SERVERS] = self._custom()
        except ValueError:
            pass  # kept as it was
        return values

    def changes(self, prefs):
        result = {}
        defaults = {servers.PREF_ENABLED: True, "lsp_hover": True, "lsp_hint_missing": True,
                    "lsp_completion_min_chars": 2, servers.PREF_DISABLED: [], servers.PREF_SETTINGS: {},
                    servers.PREF_SERVERS: []}
        for pref, value in self.values().items():
            current = prefs.get(pref)
            if current is None:
                current = defaults.get(pref)
            if current != value:
                result[pref] = value
        return result


def register_panel():
    from rinca import prefs_panels
    prefs_panels.register_child_panel(dict(PANEL_ENTRY), panel_node(), PARENT_IDS)
    prefs_panels.PANEL_SCRIPTS[PANEL_URL] = LspPrefsScript
    prefs_panels.SUPPORTED_PREFS.update(PREFS)
