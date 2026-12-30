"""Running inside a Flatpak: the programs a developer means (their shell,
git, compilers, linters) live on the host system, not in the sandbox, so
Rinca Edit starts them there with flatpak-spawn --host (the manifest grants
org.freedesktop.Flatpak for that).
"""
import os

# What the host process gets from rinca's environment (flatpak-spawn
# gives it the host's own otherwise).
FORWARDED = ("TERM", "COLORTERM", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES")
FORWARDED_PREFIXES = ("GIT_", "RINCA_", "PYTHONIOENCODING")

# The user's login shell, read on the host.
HOST_SHELL = ['sh', '-c', 's=$(getent passwd "$(id -un)" | cut -d: -f7); exec "${s:-/bin/sh}" -l']


def in_flatpak(env=None):
    env = os.environ if env is None else env
    return bool(env.get("FLATPAK_ID")) and os.path.exists("/.flatpak-info")


def host_argv(argv, cwd=None, env=None):
    """argv to run on the host from inside the sandbox."""
    wrapped = ["flatpak-spawn", "--host", "--watch-bus"]
    if cwd:
        wrapped.append(f"--directory={cwd}")
    for name, value in sorted((env or {}).items()):
        if name in FORWARDED or name.startswith(FORWARDED_PREFIXES):
            wrapped.append(f"--env={name}={value}")
    return wrapped + list(argv)
