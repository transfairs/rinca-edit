"""Remote development: terminals on other machines and in dev containers.

SSH: the hosts of the user's OpenSSH configuration and the SFTP/SCP
servers of Preferences > Servers, a terminal on them through the system's
ssh (so its keys, agent, jump hosts and known_hosts apply), and the
folder of a remote file or place as the terminal's starting folder.

Dev containers: a folder with .devcontainer/devcontainer.json (or
.devcontainer.json) can be started, rebuilt and opened in a terminal with
the Dev Containers CLI (`devcontainer`, npm @devcontainers/cli); a
container that is already running is also reached with plain docker or
podman, found by the label the CLI gives it."""

import glob
import json
import os
import re
import shlex
import shutil
import subprocess

SSH_CONFIG = os.path.join("~", ".ssh", "config")
DEVCONTAINER_LABEL = "devcontainer.local_folder"
CLI_INSTALL_HINT = "npm install -g @devcontainers/cli"


# SSH ---------------------------------------------------------------------------

def ssh_config_hosts(path=None, _seen=None):
    """The host names (no patterns) in an OpenSSH client configuration,
    following its Include lines; [] when there is none."""
    path = os.path.expanduser(path or SSH_CONFIG)
    seen = _seen if _seen is not None else set()
    real = os.path.realpath(path)
    if real in seen:
        return []
    seen.add(real)
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    base = os.path.dirname(path)
    hosts = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        keyword, _, value = line.replace("=", " ", 1).partition(" ")
        keyword = keyword.lower()
        if keyword == "host":
            for name in shlex.split(value):
                if not any(c in name for c in "*?!") and name not in hosts:
                    hosts.append(name)
        elif keyword == "include":
            for pattern in shlex.split(value):
                pattern = os.path.expanduser(pattern)
                if not os.path.isabs(pattern):
                    pattern = os.path.join(base, pattern)
                for included in sorted(glob.glob(pattern)):
                    for name in ssh_config_hosts(included, seen):
                        if name not in hosts:
                            hosts.append(name)
    return hosts


def server_hosts(servers):
    """(label, destination, port) of the SSH-based servers of
    Preferences > Servers."""
    found = []
    for server in servers or ():
        if server.scheme not in ("sftp", "scp") or not server.hostname:
            continue
        destination = f"{server.username}@{server.hostname}" if server.username else server.hostname
        found.append((server.alias or destination, destination, server.port if server.port > 0 else None,
                      server.path or ""))
    return found


def remote_shell_command(directory):
    """The command ssh runs: a login shell in the directory (or the home
    folder when it doesn't exist)."""
    if not directory:
        return 'exec "${SHELL:-/bin/sh}" -l'
    return f'cd {shlex.quote(directory)} 2>/dev/null; exec "${{SHELL:-/bin/sh}}" -l'


def ssh_argv(destination, directory=None, port=None, identity=None, ssh="ssh"):
    argv = [ssh, "-t"]
    if port and int(port) != 22:
        argv += ["-p", str(port)]
    if identity:
        argv += ["-i", identity]
    return argv + [destination, remote_shell_command(directory)]


def ssh_target_of_uri(uri, servers=None):
    """(destination, port, directory, identity) for an sftp:// or scp://
    URI's file or folder, or None."""
    from qtedit import remotefiles
    location = remotefiles.parse_uri(uri, servers)
    if location is None or location.protocol not in ("sftp", "scp") or not location.hostname:
        return None
    destination = f"{location.username}@{location.hostname}" if location.username else location.hostname
    port = location.port if location.port and location.port > 0 else None
    return destination, port, location.path, location.privatekey or None


# Dev containers -----------------------------------------------------------------

def find_devcontainer(folder, stop=None):
    """The devcontainer.json for folder (or a folder above it, up to
    stop): .devcontainer/devcontainer.json, .devcontainer.json, or the
    first .devcontainer/<name>/devcontainer.json. Returns (workspace
    folder, config path) or (None, None)."""
    current = os.path.abspath(folder) if folder else None
    stop = os.path.abspath(stop) if stop else None
    while current:
        candidates = [os.path.join(current, ".devcontainer", "devcontainer.json"),
                      os.path.join(current, ".devcontainer.json")]
        candidates += sorted(glob.glob(os.path.join(current, ".devcontainer", "*", "devcontainer.json")))
        for candidate in candidates:
            if os.path.isfile(candidate):
                return current, candidate
        parent = os.path.dirname(current)
        if parent == current or current == stop:
            break
        current = parent
    return None, None


def strip_jsonc(text):
    """JSON with comments and trailing commas (devcontainer.json) as
    JSON."""
    result = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        char = text[i]
        if in_string:
            result.append(char)
            if char == "\\" and i + 1 < n:
                result.append(text[i + 1])
                i += 2
                continue
            if char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            result.append(char)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(result))


def read_config(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.loads(strip_jsonc(handle.read()))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def container_workspace(config, folder):
    """Where the folder is inside the container: workspaceFolder, else
    /workspaces/<folder name>."""
    value = config.get("workspaceFolder")
    if isinstance(value, str) and value:
        return value.replace("${localWorkspaceFolderBasename}", os.path.basename(folder.rstrip(os.sep)))
    return "/workspaces/" + os.path.basename(folder.rstrip(os.sep))


def find_cli(folder=None, path=None):
    """The devcontainer CLI: the project's node_modules/.bin one, else
    the one on PATH."""
    if folder:
        local = os.path.join(folder, "node_modules", ".bin", "devcontainer")
        if os.access(local, os.X_OK):
            return local
    return shutil.which("devcontainer", path=path)


def find_engine(path=None):
    """docker, else podman."""
    return shutil.which("docker", path=path) or shutil.which("podman", path=path)


def up_argv(cli, folder, config_path=None, rebuild=False):
    argv = [cli, "up", "--workspace-folder", folder]
    if config_path and os.path.basename(os.path.dirname(config_path)) not in (".devcontainer", ""):
        argv += ["--config", config_path]
    if rebuild:
        argv.append("--remove-existing-container")
    return argv


LOGIN_SHELL = "command -v bash >/dev/null 2>&1 && exec bash -l || exec sh -l"


def exec_argv(cli, folder, config_path=None):
    argv = [cli, "exec", "--workspace-folder", folder]
    if config_path and os.path.basename(os.path.dirname(config_path)) not in (".devcontainer", ""):
        argv += ["--config", config_path]
    return argv + ["sh", "-c", LOGIN_SHELL]


def running_container(engine, folder, env=None):
    """The id of a running container the Dev Containers tools made for
    folder, or None."""
    try:
        result = subprocess.run(
            [engine, "ps", "-q", "--filter", f"label={DEVCONTAINER_LABEL}={os.path.abspath(folder)}"],
            capture_output=True, text=True, timeout=10, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    ids = result.stdout.split() if result.returncode == 0 else []
    return ids[0] if ids else None


def engine_exec_argv(engine, container, workspace):
    return [engine, "exec", "-it", "-w", workspace, container, "sh", "-c", LOGIN_SHELL]
