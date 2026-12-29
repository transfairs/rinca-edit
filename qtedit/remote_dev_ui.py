"""Tools > Remote Development: SSH terminals and dev containers
(remote_dev.py) in the Terminal pane."""
import os

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QInputDialog

from qtedit import remote_dev

MENU_ID = "menu_remoteDevelopment"
RECENT_PREF = "remote_ssh_recent"  # the last hosts chosen, newest first
RECENT_MAX = 10

SSH_TERMINAL = "cmd_remoteSshTerminal"
CONTAINER_START = "cmd_devcontainerStart"
CONTAINER_REBUILD = "cmd_devcontainerRebuild"
CONTAINER_TERMINAL = "cmd_devcontainerTerminal"
COMMANDS = [
    (SSH_TERMINAL, "New SSH Terminal...", "Remote: New Terminal on Another Machine over SSH"),
    (None, None, None),
    (CONTAINER_START, "Start Dev Container", "Remote: Start the Project's Dev Container"),
    (CONTAINER_REBUILD, "Rebuild Dev Container", "Remote: Rebuild and Start the Project's Dev Container"),
    (CONTAINER_TERMINAL, "Open Terminal in Dev Container", "Remote: New Terminal in the Project's Dev Container"),
]
_registered = False


def ensure_registered():
    global _registered
    if _registered:
        return
    _registered = True
    from qtedit import keybindings, prefs
    prefs.DEFAULT_PREFS.setdefault(RECENT_PREF, [])
    for command, _label, description in COMMANDS:
        if command:
            keybindings.register_description(command, description)


def insert_menu(nodes):
    """Tools > Remote Development, after Tests (or Macros)."""
    children = []
    for index, (command, label, _description) in enumerate(COMMANDS):
        if command is None:
            children.append({"type": "separator", "id": f"{MENU_ID}_separator{index}", "children": []})
        else:
            children.append({"type": "menuitem", "id": f"{MENU_ID}_{command}", "label": label,
                             "command": command, "children": []})
    menu = {"type": "menu", "id": MENU_ID, "label": "Remote Development", "children": children}
    inserted = []

    def walk(items, anchor):
        result = []
        for item in items:
            if item.get("children"):
                item = dict(item, children=walk(item["children"], anchor))
            result.append(item)
            if item.get("id") == anchor and not inserted:
                inserted.append(True)
                result.append(menu)
        return result
    result = walk(nodes, "menu_unittests")
    return result if inserted else walk(nodes, "menu_macros")


class RemoteDevController(QObject):
    """One window's remote development commands."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    # -- helpers

    def _prefs(self):
        from qtedit.prefs import get_global_prefs
        return get_global_prefs()

    def _env(self):
        from qtedit import environ
        return environ.user_environment()

    def _notify(self, message, warn=True):
        notifier = getattr(self.window, "notifier", None)
        if notifier is not None:
            (notifier.warn if warn else notifier.send)(message, "remote")
        else:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self.window, "Remote Development", message)

    def _terminal(self, argv, title, cwd=None):
        terminal = self.window.terminal()
        self.window.toggle_tab("terminal_widget", False)
        return terminal.pane.new_terminal(cwd or os.path.expanduser("~"), argv=argv, title=title)

    def _servers(self):
        from qtedit import remotefiles
        try:
            return remotefiles.load_servers()
        except Exception:  # a broken servers file: no servers
            return []

    def _current_remote(self):
        editor = self.window._editor()
        path = getattr(editor, "filepath", None)
        if path and "://" in path:
            return remote_dev.ssh_target_of_uri(path, self._servers())
        return None

    # -- SSH

    def host_choices(self):
        """(label, (destination, port, directory, identity)) to offer:
        the current remote file's host, recent ones, the Servers, then
        the SSH configuration's hosts."""
        choices = []
        seen = set()

        def add(label, target):
            if label not in seen:
                seen.add(label)
                choices.append((label, target))
        current = self._current_remote()
        if current is not None:
            destination, port, path, identity = current
            add(destination, (destination, port, os.path.dirname(path) if path else None, identity))
        for label in self._prefs().get(RECENT_PREF) or []:
            add(label, (label, None, None, None))
        for label, destination, port, path in remote_dev.server_hosts(self._servers()):
            add(label, (destination, port, path or None, None))
        for host in remote_dev.ssh_config_hosts():
            add(host, (host, None, None, None))
        return choices

    def ssh_terminal(self, choice=None):
        choices = self.host_choices()
        if choice is None:
            labels = [label for label, _target in choices]
            choice, ok = QInputDialog.getItem(
                self.window, "New SSH Terminal", "Host (user@host, or a host from ~/.ssh/config):", labels,
                0, True)
            if not ok or not choice.strip():
                return None
        choice = choice.strip()
        target = dict(choices).get(choice, (choice, None, None, None))
        destination, port, directory, identity = target
        ssh = self._prefs().get("sshBinary") or "ssh"
        self._remember(choice)
        return self._terminal(remote_dev.ssh_argv(destination, directory, port, identity, ssh=ssh), choice)

    def open_remote_here(self):
        """Open Terminal in File's Folder for a remote file."""
        current = self._current_remote()
        if current is None:
            return None
        destination, port, path, identity = current
        ssh = self._prefs().get("sshBinary") or "ssh"
        return self._terminal(remote_dev.ssh_argv(destination, os.path.dirname(path) or None, port, identity,
                                                  ssh=ssh), destination)

    def _remember(self, label):
        prefs = self._prefs()
        recent = [label] + [r for r in prefs.get(RECENT_PREF) or [] if r != label]
        prefs.set(RECENT_PREF, recent[:RECENT_MAX])

    # -- dev containers

    def devcontainer(self):
        """(folder, config path) of the current project or file, or
        (None, None)."""
        folder = self.window.project_environment_folder() if hasattr(
            self.window, "project_environment_folder") else None
        if not folder:
            return None, None
        return remote_dev.find_devcontainer(folder)

    def has_devcontainer(self):
        return self.devcontainer()[0] is not None

    def start_container(self, rebuild=False):
        folder, config = self.devcontainer()
        if folder is None:
            self._notify("There is no .devcontainer/devcontainer.json in this project")
            return None
        cli = remote_dev.find_cli(folder, self._env().get("PATH"))
        if cli is None:
            self._notify("Starting a dev container needs the Dev Containers CLI: " + remote_dev.CLI_INSTALL_HINT)
            return None
        title = "Dev Container" + (" (rebuild)" if rebuild else "")
        return self._terminal(remote_dev.up_argv(cli, folder, config, rebuild=rebuild), title, folder)

    def container_terminal(self):
        folder, config = self.devcontainer()
        if folder is None:
            self._notify("There is no .devcontainer/devcontainer.json in this project")
            return None
        env = self._env()
        cli = remote_dev.find_cli(folder, env.get("PATH"))
        name = os.path.basename(folder.rstrip(os.sep))
        if cli is not None:
            return self._terminal(remote_dev.exec_argv(cli, folder, config), f"{name} (container)", folder)
        engine = remote_dev.find_engine(env.get("PATH"))
        container = remote_dev.running_container(engine, folder, env) if engine else None
        if container is None:
            self._notify("The dev container isn't running, and starting it needs the Dev Containers CLI: "
                         + remote_dev.CLI_INSTALL_HINT)
            return None
        workspace = remote_dev.container_workspace(remote_dev.read_config(config), folder)
        return self._terminal(remote_dev.engine_exec_argv(engine, container, workspace), f"{name} (container)",
                              folder)

    def commands(self):
        from qtedit.menus import Command
        return {
            SSH_TERMINAL: Command(lambda: self.ssh_terminal()),
            CONTAINER_START: Command(lambda: self.start_container(False), enabled=self.has_devcontainer),
            CONTAINER_REBUILD: Command(lambda: self.start_container(True), enabled=self.has_devcontainer),
            CONTAINER_TERMINAL: Command(self.container_terminal, enabled=self.has_devcontainer),
        }
