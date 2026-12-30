<p align="center"><img src="packaging/icons/256.png" width="128" alt=""></p>

# Rinca Edit

**A code editor with teeth.** [transfairs.github.io/rinca-edit](https://transfairs.github.io/rinca-edit/)

Rinca Edit is a code editor for whatever you write, from a quick script to
a whole project. Go to Anything finds any file before you finish typing,
language servers keep completions sharp, and when the code bites back, the
debugger, the terminal and an AI are right there. Set a breakpoint in Python, PHP, Perl or Node and watch your
variables change line by line, let git show you what the fix changed, and
ask Anthropic, OpenAI, Gemini, Mistral or a model on your own machine
about the function nobody remembers writing.

![Rinca Edit with a Python file open](site/images/editor.png)

Old Komodo hand? Rinca Edit grew out of Komodo Edit, so your key bindings,
color schemes and menus are where you left them.

Why Rinca? It is the island next door to Komodo. Same dragons, new home.

## Get it

Grab the latest build from [Releases](https://github.com/transfairs/rinca-edit/releases):

| System | Download |
|---|---|
| Linux | `RincaEdit-<version>-x86_64.AppImage`: make it executable and run it |
| Debian, Ubuntu, Mint | `rinca-edit_<version>_amd64.deb`: `sudo apt install ./rinca-edit_*_amd64.deb` |
| Linux (Flatpak) | `RincaEdit-<version>-x86_64.flatpak`: `flatpak install --user RincaEdit-*.flatpak` |
| Windows 10 and 11 | `RincaEdit-<version>-setup.exe`, no administrator rights needed |
| macOS 14 or newer | `RincaEdit-<version>-arm64.dmg` (Apple Silicon) or `-x86_64.dmg` (Intel) |

On a Mac, the first start needs one extra click: the app is not notarized
by Apple yet, so open System Settings, Privacy & Security, and choose
"Open Anyway".

Rinca Edit tells you when a new version is out. The AppImage updates
itself in place; the next .deb and the next Windows installer are one
click away.

Coming from Komodo? Your color schemes, key binding schemes (`.kkf`),
toolboxes, projects and macros work as they are.

## Run it from source

Rinca Edit needs Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/rinca [files...]
```

`rinca --help` lists Komodo's command line options: `-l 42` or
`file.py#42` opens at a line, `-n` opens a new window. A second `rinca`
hands its files to the window that is already open.

A few features use programs from your system when they are there:

| Feature | Needs |
|---|---|
| Check Spelling | Enchant 2 and Hunspell dictionaries (on a Mac: `brew install enchant`) |
| Source control | `git` |
| Go debugging | delve (`dlv`) |
| Ruby debugging | Ruby 3.1 or newer |
| PHP debugging | Xdebug |
| Node.js debugging | Node.js (Microsoft's js-debug is downloaded once, after asking) |
| Server passwords | a keyring (Secret Service, KWallet, macOS Keychain, Windows Credential Locker) |

## Build the packages

```sh
tools/build_appimage.sh          # RincaEdit-<version>-x86_64.AppImage
tools/build_deb.sh               # rinca-edit_<version>_amd64.deb
tools/build_snap.sh              # rinca-edit_<version>_amd64.snap (classic)
tools/build_flatpak.sh           # RincaEdit-<version>-x86_64.flatpak, installed for you
tools/build_macos.sh             # on a Mac: RincaEdit-<version>-<arch>.dmg
python tools\build_windows.py --installer   # on Windows, with Inno Setup
python tools\build_msix.py       # then the Microsoft Store's MSIX (Windows SDK)
```

The scripts build from the committed files, so commit first. Pushing a
tag like `v0.2.0` builds all of them on GitHub and attaches them to the
release, which is where the update check looks. Every push to `main`
builds them too, as downloads of that workflow run.

## Tests

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -p no:warnings
.venv/bin/python -m flake8 rinca tests tools
```

`tox` runs the same plus coverage and `pip-audit`. The tests never touch
your git config, keyring, SSH agent or `known_hosts`.

## Where it comes from

Rinca Edit started as a Qt rewrite of the
[Komodo Edit](https://github.com/Komodo/KomodoEdit) user interface and
still carries Komodo's code intelligence, skins, schemes, samples and
language data (in `komodo/` and parts of `rinca/`). `docs/reference/`
holds the Komodo 12.10 screenshots it was matched against.

## License

Like Komodo Edit: the Mozilla Public License 1.1, the GNU GPL 2.0 or later,
or the GNU LGPL 2.1 or later, at your choice. See [LICENSE.txt](LICENSE.txt).
