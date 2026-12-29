"""The Terminal widget of the bottom pane: terminals in tabs, a new one
starting in the project's folder (or the current file's), and the
commands that open, focus and feed them."""
import os
import shlex

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QTabWidget, QToolButton, QVBoxLayout, QWidget

from qtedit.terminal.view import TerminalView

WIDGET_ID = "terminal_widget"
LABEL = "Terminal"
MENU_ID = "menu_terminal"

COMMANDS = (
    ("cmd_terminalToggle", "Terminal", ["Ctrl+`"]),
    ("cmd_terminalNew", "New Terminal", ["Ctrl+Shift+`"]),
    ("cmd_terminalRunSelection", "Run Selection in Terminal", []),
    ("cmd_terminalOpenHere", "Open Terminal in File's Folder", []),
)
DESCRIPTIONS = {
    "cmd_terminalToggle": "Terminal: Show or Focus the Terminal",
    "cmd_terminalNew": "Terminal: New Terminal",
    "cmd_terminalRunSelection": "Terminal: Run the Selection (or Line) in the Terminal",
    "cmd_terminalOpenHere": "Terminal: New Terminal in the Current File's Folder",
}

SHELL_PREF = "terminal_shell"  # the shell command line; empty: $SHELL
# The shell when the pref is empty (tests set /bin/sh).
DEFAULT_ARGV = None

_registered = False


def ensure_registered():
    global _registered
    if _registered:
        return
    _registered = True
    from qtedit import keybindings
    for command, _label, keys in COMMANDS:
        keybindings.register_description(command, DESCRIPTIONS[command])
        if keys:
            keybindings.set_addon_keys(command, keys)


MENU_ANCHOR = "view_menu_splitview_menuseparator"


def menu_items():
    nodes = [{"type": "separator", "id": f"{MENU_ID}_separator"}]
    nodes += [{"type": "menuitem", "id": f"{MENU_ID}_{command}", "label": label, "command": command}
              for command, label, _keys in COMMANDS]
    return nodes


def insert_menu(nodes):
    """View > the terminal commands, before the split view separator."""
    def walk(children):
        result = []
        for child in children:
            if child.get("id") == MENU_ANCHOR:
                result.extend(menu_items())
            if child.get("children"):
                child = dict(child, children=walk(child["children"]))
            result.append(child)
        return result
    return walk(nodes)


class TerminalPane(QWidget):
    def __init__(self, cwd=None, parent=None):
        super().__init__(parent)
        self.setObjectName("terminal-pane")
        self.cwd = cwd or (lambda: None)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("terminal-tabs")
        self.tabs.setTabsClosable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        add = QToolButton()
        add.setObjectName("terminal-new")
        add.setText("+")
        add.setToolTip("New Terminal")
        add.clicked.connect(lambda: self.new_terminal())
        self.tabs.setCornerWidget(add, Qt.Corner.TopRightCorner)
        layout.addWidget(self.tabs)
        self._count = 0

    def terminals(self):
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def current(self):
        return self.tabs.currentWidget()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.tabs.count():
            self.new_terminal()

    def new_terminal(self, cwd=None, argv=None, title=None):
        from qtedit import environ
        from qtedit.prefs import get_global_prefs
        cwd = cwd or self.cwd() or os.path.expanduser("~")
        if argv is None:
            command = (get_global_prefs().get(SHELL_PREF) or "").strip()
            argv = shlex.split(command, posix=os.name != "nt") if command else DEFAULT_ARGV
        self._count += 1
        view = TerminalView(argv=argv, cwd=cwd, env=environ.user_environment())
        name = title or f"Terminal {self._count}"
        index = self.tabs.addTab(view, name)
        self.tabs.setTabToolTip(index, cwd)
        view.title_changed.connect(lambda title, v=view, n=name: self._retitle(v, title or n))
        self.tabs.setCurrentIndex(index)
        view.setFocus()
        return view

    def _retitle(self, view, title):
        index = self.tabs.indexOf(view)
        if index >= 0:
            self.tabs.setTabText(index, title if len(title) <= 30 else "…" + title[-29:])

    def close_tab(self, index):
        view = self.tabs.widget(index)
        if view is None:
            return
        self.tabs.removeTab(index)
        view.close_process()
        view.deleteLater()

    def shutdown(self):
        for view in self.terminals():
            view.close_process()


class TerminalController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.pane = TerminalPane(self.default_cwd)

    def default_cwd(self):
        project = self.window.current_project_dir() if hasattr(self.window, "current_project_dir") else None
        if project and os.path.isdir(project):
            return project
        editor = self.window._editor()
        path = getattr(editor, "filepath", None)
        if path and "://" not in path and os.path.isdir(os.path.dirname(path)):
            return os.path.dirname(path)
        return None

    def show(self):
        self.window.toggle_tab(WIDGET_ID, False)
        view = self.pane.current() or self.pane.new_terminal()
        view.setFocus()
        return view

    def toggle(self):
        view = self.pane.current()
        if view is not None and view.hasFocus():
            self.window._return_focus_to_editor()
            return
        self.show()

    def new(self, cwd=None):
        self.window.toggle_tab(WIDGET_ID, False)
        return self.pane.new_terminal(cwd)

    def open_here(self):
        remote = getattr(self.window, "remote_dev", None)
        if remote is not None:
            # A remote file: a terminal on its machine, in its folder.
            view = remote().open_remote_here()
            if view is not None:
                return view
        editor = self.window._editor()
        path = getattr(editor, "filepath", None)
        cwd = os.path.dirname(path) if path and "://" not in path else None
        return self.new(cwd)

    def run_selection(self):
        editor = self.window._editor()
        if editor is None or not hasattr(editor, "getSelText"):
            return
        if editor.selectionStart() != editor.selectionEnd():
            text = editor.getSelText()
        else:
            line = editor.lineFromPosition(editor.currentPos())
            text = editor.textRange(editor.positionFromLine(line), editor.lineEndPosition(line))
        if not text.strip():
            return
        view = self.pane.current() or self.new()
        self.window.toggle_tab(WIDGET_ID, False)
        view.paste(text.rstrip("\n") + "\n")

    def shutdown(self):
        self.pane.shutdown()

    def commands(self):
        from qtedit.menus import Command
        return {
            "cmd_terminalToggle": Command(self.toggle),
            "cmd_terminalNew": Command(lambda: self.new()),
            "cmd_terminalRunSelection": Command(self.run_selection,
                                                enabled=lambda: self.window._editor() is not None),
            "cmd_terminalOpenHere": Command(self.open_here,
                                            enabled=lambda: bool(getattr(self.window._editor(), "filepath", None))),
        }
