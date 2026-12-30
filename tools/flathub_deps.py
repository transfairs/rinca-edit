"""Write packaging/flathub/python-deps.json: Rinca Edit's Python
dependencies as a flatpak-builder module, for Flathub, which builds
without the network. Every file is listed with its URL and SHA-256 and
installed with pip from the build folder.

    .venv/bin/python tools/flathub_deps.py

pip resolves the dependencies of pyproject.toml for the runtime's Python
(PYTHON_VERSION, the one in org.freedesktop.Sdk) on x86_64 Linux, wheels
only, without installing anything. Run it again after changing the
dependencies or the runtime.
"""
import json
import os
import subprocess
import sys
import tempfile
import tomllib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "packaging", "flathub", "python-deps.json")
PYTHON_VERSION = "3.14"
PLATFORMS = ("manylinux_2_39_x86_64", "manylinux_2_34_x86_64", "manylinux_2_28_x86_64",
             "manylinux_2_17_x86_64", "manylinux2014_x86_64", "linux_x86_64")


def requirements():
    with open(os.path.join(HERE, "pyproject.toml"), "rb") as f:
        return tomllib.load(f)["project"]["dependencies"]


def resolve(reqs):
    """pip's install report for reqs: [(name, url, sha256)]."""
    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "report.json")
        cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--dry-run",
               "--ignore-installed", "--only-binary=:all:", "--python-version", PYTHON_VERSION,
               "--implementation", "cp", "--target", os.path.join(tmp, "target"), "--report", report]
        for platform in PLATFORMS:
            cmd += ["--platform", platform]
        subprocess.run(cmd + list(reqs), check=True)
        with open(report) as f:
            data = json.load(f)
    found = []
    for item in data["install"]:
        info = item["download_info"]
        found.append((item["metadata"]["name"], info["url"], info["archive_info"]["hashes"]["sha256"]))
    return sorted(found, key=lambda x: x[0].lower())


def module(found):
    names = " ".join(name for name, _url, _sha in found)
    return {
        "name": "python-deps",
        "buildsystem": "simple",
        "build-commands": [
            "pip3 install --prefix=/app --no-index --find-links=\"file://${PWD}\" "
            f"--no-build-isolation --no-deps --no-compile {names}"
        ],
        "sources": [{"type": "file", "url": url, "sha256": sha} for _name, url, sha in found],
    }


def main():
    found = resolve(requirements())
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(module(found), f, indent=2)
        f.write("\n")
    print(f"{OUT}: {len(found)} packages")


if __name__ == "__main__":
    main()
