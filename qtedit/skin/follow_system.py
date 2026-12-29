"""The color schemes follow the desktop's light or dark mode: with
scheme-follow-system on, the interface, widget and editor schemes become
scheme-dark or scheme-light whenever the desktop switches (Qt's
QStyleHints.colorScheme, which reads the portal's color-scheme setting
on Linux, and the system setting on Windows and macOS)."""

FOLLOW_PREF = "scheme-follow-system"
LIGHT_PREF = "scheme-light"
DARK_PREF = "scheme-dark"
SCHEME_PREFS = ("interface-scheme", "widget-scheme", "editor-scheme")
DEFAULTS = {FOLLOW_PREF: False, LIGHT_PREF: "Tomorrow_Light", DARK_PREF: "Default"}
PANEL_URL = "chrome://komodo/content/pref/pref-ui.xul"


def system_is_dark():
    """True or False, or None when the desktop doesn't say."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return None
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    return None


def scheme_for(prefs, dark):
    from qtedit import schemes
    name = prefs.get(DARK_PREF if dark else LIGHT_PREF) or DEFAULTS[DARK_PREF if dark else LIGHT_PREF]
    return name if name in schemes.scheme_names() else schemes.DEFAULT_NAME


def apply(prefs, dark=None):
    """Set the scheme prefs for the desktop's mode, when following it.
    Returns the scheme name set, or None."""
    if not prefs.get(FOLLOW_PREF, False):
        return None
    if dark is None:
        dark = system_is_dark()
    if dark is None:
        return None
    name = scheme_for(prefs, dark)
    for pref in SCHEME_PREFS:
        if prefs.get(pref) != name:
            prefs.set(pref, name)
    return name


def watch(app, prefs):
    """Follow the desktop's changes, and the prefs' (switching following
    on applies the mode at once)."""
    from PySide6.QtGui import QGuiApplication
    hints = QGuiApplication.styleHints()
    hints.colorSchemeChanged.connect(lambda _scheme: apply(prefs))

    def changed(name):
        if name in DEFAULTS:
            apply(prefs)
    prefs.changed.connect(changed)


def register():
    """The defaults, and the checkbox and lists in Preferences >
    Appearance's Color Scheme box."""
    from qtedit import prefs as prefs_module, prefs_panels
    for name, value in DEFAULTS.items():
        prefs_module.DEFAULT_PREFS.setdefault(name, value)
    prefs_panels.SUPPORTED_PREFS.update(DEFAULTS)

    def row(label, pref):
        return {"tag": "hbox", "attrs": {"align": "center"}, "children": [
            {"tag": "label", "attrs": {"value": label, "width": "100"}, "children": []},
            {"tag": "menulist", "attrs": {"id": pref, "pref": "true", "preftype": "string", "width": "300"},
             "children": [{"tag": "menupopup", "children": []}]},
        ]}
    node = {"tag": "vbox", "attrs": {"id": "scheme-follow-system-box"}, "children": [
        {"tag": "checkbox", "attrs": {
            "id": FOLLOW_PREF, "pref": "true", "prefstring": FOLLOW_PREF, "prefattribute": "checked",
            "label": "Follow the desktop's light or dark mode"}, "children": []},
        row("Light Mode: ", LIGHT_PREF),
        row("Dark Mode: ", DARK_PREF),
    ]}
    prefs_panels.add_overlay(__name__, PANEL_URL, node, parent="pref_appearance_interface")


register()
