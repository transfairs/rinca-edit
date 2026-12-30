"""Preferences > AI: AI on or off, the provider, its models, server and
API key (kept in the system's keyring), inline suggestions, whether the
current file goes along with chat questions, and how hard Claude thinks."""
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from rinca.ai import providers, settings

PANEL_URL = "Rinca Edit://ai/pref-ai"
PANEL_ID = "aiItem"
PANEL_ENTRY = {"label": "AI", "id": PANEL_ID, "url": PANEL_URL}
AFTER = "codeIntelItem"
BOX_ID = "ai-prefs-vbox"
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def panel_node():
    return {"tag": "window", "attrs": {"id": "ai-prefs-window", "orient": "vertical"}, "children": [
        {"tag": "vbox", "attrs": {"id": BOX_ID, "flex": "1", "class": "autoscroll"}}]}


class AiPrefsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox("Use AI (code is sent to the provider chosen below)")
        self.enabled.setObjectName(settings.PREF_ENABLED)
        layout.addWidget(self.enabled)

        group = QGroupBox("Provider")
        form = QFormLayout(group)
        self.provider = QComboBox()
        self.provider.setObjectName(settings.PREF_PROVIDER)
        for name, info in providers.PROVIDERS.items():
            self.provider.addItem(info["label"], name)
        form.addRow("Provider:", self.provider)
        self.chat_model = QComboBox()
        self.chat_model.setObjectName("ai-chat-model")
        self.chat_model.setEditable(True)
        self.list_models = QPushButton("List Models")
        self.list_models.setObjectName("ai-list-models")
        self.list_models.setToolTip("Ask the provider's server which models it offers")
        chat_row = QHBoxLayout()
        chat_row.addWidget(self.chat_model, 1)
        chat_row.addWidget(self.list_models)
        form.addRow("Chat model:", chat_row)
        self.inline_model = QComboBox()
        self.inline_model.setObjectName("ai-inline-model")
        self.inline_model.setEditable(True)
        form.addRow("Inline model:", self.inline_model)
        self.base_url = QLineEdit()
        self.base_url.setObjectName("ai-base-url")
        form.addRow("Server:", self.base_url)
        self.api_key = QLineEdit()
        self.api_key.setObjectName("ai-api-key")
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API key:", self.api_key)
        self.key_note = QLabel()
        self.key_note.setObjectName("ai-key-note")
        self.key_note.setWordWrap(True)
        form.addRow("", self.key_note)
        self.effort = QComboBox()
        self.effort.setObjectName(settings.PREF_EFFORT)
        self.effort.addItems(EFFORTS)
        form.addRow("Effort (Claude):", self.effort)
        layout.addWidget(group)

        inline = QGroupBox("Inline suggestions")
        ibox = QFormLayout(inline)
        self.inline = QCheckBox("Suggest code while typing (Tab takes it, Esc drops it)")
        self.inline.setObjectName(settings.PREF_INLINE)
        ibox.addRow(self.inline)
        self.delay = QSpinBox()
        self.delay.setObjectName(settings.PREF_INLINE_DELAY)
        self.delay.setRange(100, 5000)
        self.delay.setSingleStep(100)
        self.delay.setSuffix(" ms")
        ibox.addRow("After a pause of:", self.delay)
        layout.addWidget(inline)

        self.send_file = QCheckBox("Send the current file along with chat questions and rewrites")
        self.send_file.setObjectName(settings.PREF_SEND_FILE)
        layout.addWidget(self.send_file)
        layout.addStretch(1)


class AiPrefsScript(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.widget = AiPrefsWidget()
        box = panel.elements.get(BOX_ID)
        target = box.layout() if box is not None and box.layout() is not None else panel.layout()
        while box is not None and target.count():
            target.takeAt(0)
        target.addWidget(self.widget, 1)
        self._per_provider = {}  # name -> {chat, inline, base_url, key}
        self._shown = None
        self.widget.provider.currentIndexChanged.connect(self._provider_changed)
        self.widget.list_models.clicked.connect(self.fetch_models)

    def _prefs(self):
        from rinca.prefs import get_global_prefs
        return self.panel.prefs if self.panel.prefs is not None else get_global_prefs()

    def loaded(self):
        prefs = self._prefs()
        w = self.widget
        w.enabled.setChecked(settings.enabled(prefs))
        for name in providers.PROVIDERS:
            self._per_provider[name] = {
                "chat": settings.model(prefs, "chat", name), "inline": settings.model(prefs, "inline", name),
                "base_url": prefs.get(settings.base_url_pref(name)) or "",
                "key": settings.stored_key(name) or ""}
        self._original_keys = {name: v["key"] for name, v in self._per_provider.items()}
        w.inline.setChecked(bool(prefs.get(settings.PREF_INLINE)))
        w.delay.setValue(int(prefs.get(settings.PREF_INLINE_DELAY) or settings.DEFAULTS[settings.PREF_INLINE_DELAY]))
        send = prefs.get(settings.PREF_SEND_FILE)
        w.send_file.setChecked(True if send is None else bool(send))
        effort = prefs.get(settings.PREF_EFFORT) or "medium"
        w.effort.setCurrentIndex(max(0, EFFORTS.index(effort) if effort in EFFORTS else 1))
        index = w.provider.findData(settings.provider_name(prefs))
        w.provider.blockSignals(True)
        w.provider.setCurrentIndex(max(0, index))
        w.provider.blockSignals(False)
        self._show(w.provider.currentData())

    def _store_shown(self):
        if self._shown is None:
            return
        w = self.widget
        self._per_provider[self._shown] = {
            "chat": w.chat_model.currentText().strip(), "inline": w.inline_model.currentText().strip(),
            "base_url": w.base_url.text().strip(), "key": w.api_key.text().strip()}

    def _provider_changed(self, _index):
        self._store_shown()
        self._show(self.widget.provider.currentData())

    def _show(self, name):
        w = self.widget
        values = self._per_provider[name]
        info = providers.PROVIDERS[name]
        models = list(info["models"])
        if info.get("local"):
            # On this computer: asking is quick, and costs nothing.
            try:
                models = providers.list_models(name, base_url=values["base_url"] or None) or models
            except providers.ProviderError:
                pass
        self._fill_models(models, values)
        w.base_url.setText(values["base_url"])
        w.base_url.setPlaceholderText(info["base_url"] or info.get("url_hint") or "the default API address")
        w.api_key.setText(values["key"])
        w.api_key.setEnabled(not info.get("local"))
        w.effort.setEnabled(name == providers.ANTHROPIC)
        w.key_note.setText(self._note(name))
        self._shown = name

    def _fill_models(self, models, values):
        w = self.widget
        for combo, kind in ((w.chat_model, "chat"), (w.inline_model, "inline")):
            combo.clear()
            combo.addItems(models)
            combo.setEditText(values[kind])

    def _note(self, name):
        info = providers.PROVIDERS[name]
        variable = info.get("key_env")
        if name == providers.ANTHROPIC:
            note = ("Without a key here, the key in ANTHROPIC_API_KEY or the sign-in from `ant auth login` "
                    "is used. Claude Opus 5.6 needs an organization with 30-day data retention.")
        elif info.get("local"):
            note = f"{info['label'].split(' (')[0]} runs models on this computer; no key is needed."
        elif name == providers.COMPATIBLE:
            note = "Any server with OpenAI's chat completions API (vLLM, llama.cpp, LiteLLM, a company gateway...)."
        else:
            note = "List Models asks the server which models your key can use."
            if name == providers.AZURE:
                note = "Enter your resource's address; the model is the name of your deployment. " + note
            if variable:
                note += f" Without a key here, the one in {variable} is used."
        if not info.get("local") and not settings.keyring_available():
            note += " No keyring is available, so the key can't be stored."
        return note

    def fetch_models(self):
        """List Models: the shown provider's models, from its server."""
        self._store_shown()
        name = self._shown
        values = self._per_provider[name]
        key = values["key"] or settings.env_key(name)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            models = providers.list_models(name, api_key=key, base_url=values["base_url"] or None)
        except providers.ProviderError as exc:
            self.widget.key_note.setText(str(exc))
            return []
        finally:
            QApplication.restoreOverrideCursor()
        self._fill_models(models, values)
        self.widget.key_note.setText(f"{len(models)} models." if models else "The server lists no models.")
        if models and not values["chat"]:
            self.widget.chat_model.setEditText(models[0])
        return models

    def values(self):
        self._store_shown()
        w = self.widget
        values = {settings.PREF_ENABLED: w.enabled.isChecked(), settings.PREF_PROVIDER: w.provider.currentData(),
                  settings.PREF_INLINE: w.inline.isChecked(), settings.PREF_INLINE_DELAY: w.delay.value(),
                  settings.PREF_SEND_FILE: w.send_file.isChecked(), settings.PREF_EFFORT: w.effort.currentText()}
        for name, data in self._per_provider.items():
            info = providers.PROVIDERS[name]
            values[settings.model_pref(name, "chat")] = "" if data["chat"] == info["chat_model"] else data["chat"]
            values[settings.model_pref(name, "inline")] = ("" if data["inline"] == info["inline_model"]
                                                           else data["inline"])
            values[settings.base_url_pref(name)] = data["base_url"]
        return values

    def changes(self, prefs):
        result = {}
        for pref, value in self.values().items():
            current = prefs.get(pref)
            if current is None:
                current = settings.DEFAULTS.get(pref, "")
            if current != value:
                result[pref] = value
        # The keys go to the keyring, not the prefs.
        for name, data in self._per_provider.items():
            if data["key"] != self._original_keys.get(name, ""):
                settings.set_api_key(name, data["key"])
                self._original_keys[name] = data["key"]
        return result


def register_panel():
    from rinca import prefs_panels
    prefs_panels.register_panel(dict(PANEL_ENTRY), panel_node(), after=AFTER)
    prefs_panels.PANEL_SCRIPTS[PANEL_URL] = AiPrefsScript
    prefs_panels.SUPPORTED_PREFS.update(settings.all_prefs())
