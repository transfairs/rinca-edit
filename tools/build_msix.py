"""Build RincaEdit-<version>-x64.msix, the package for the Microsoft Store,
from the folder tools/build_windows.py made:

    python tools\\build_msix.py [FOLDER] [--makeappx MAKEAPPX.exe]

FOLDER (default build-windows\\RincaEdit) is copied to build-msix\\package
with AppxManifest.xml and the images (packaging/windows/msix, from
tools/make_icons.py), then packed with the Windows SDK's makeappx.exe
beside the folder.

The package is not signed: the Store signs what it publishes. Its
identity must be the one Partner Center reserved for the app, from
RINCA_MSIX_NAME, RINCA_MSIX_PUBLISHER (the "CN=..." of the account) and
RINCA_MSIX_PUBLISHER_NAME; the defaults only serve a local test build.
A copy from the Store runs from WindowsApps, which tells Rinca Edit that
the Store brings its updates (rinca/updates.py store_managed).
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tomllib
from xml.sax.saxutils import quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))
RINCA_DIR = os.path.dirname(HERE)
IMAGES = os.path.join(RINCA_DIR, "packaging", "windows", "msix")

DEFAULT_NAME = "RobinTrauer.RincaEdit"
DEFAULT_PUBLISHER = "CN=Robin Trauer"
DEFAULT_PUBLISHER_NAME = "Robin Trauer"
DESCRIPTION = ("A code editor with teeth: from a quick script to a whole project, "
               "with the debugger, the terminal and an AI right there.")
# The file types Rinca Edit offers to open (Open With); the installer's
# list (tools/windows/rinca-edit.iss) without the ones Windows keeps for
# itself in packages (.js and such).
FILE_TYPES = (".txt", ".md", ".py", ".pyw", ".mjs", ".ts", ".json", ".html", ".htm", ".css",
              ".scss", ".less", ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".php", ".pl", ".pm",
              ".rb", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cc", ".java", ".kt", ".cs", ".sh",
              ".sql", ".lua", ".tcl", ".log")

# The images the manifest names; the files are their scale-N and
# targetsize-N variants.
BASE_IMAGES = ("Square44x44Logo.png", "Square150x150Logo.png", "StoreLogo.png")

MANIFEST = """\
<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap rescap">
  <Identity Name={name} Publisher={publisher} Version="{version}" ProcessorArchitecture="x64"/>
  <Properties>
    <DisplayName>Rinca Edit</DisplayName>
    <PublisherDisplayName>{publisher_name}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0"/>
  </Dependencies>
  <Resources>
    <Resource Language="en-us"/>
    <Resource Language="de-de"/>
  </Resources>
  <Applications>
    <Application Id="RincaEdit" Executable="rinca.exe" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="Rinca Edit" Description={description} BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Square150x150Logo.png"
                          Square44x44Logo="Assets\\Square44x44Logo.png"/>
      <Extensions>
        <uap:Extension Category="windows.fileTypeAssociation">
          <uap:FileTypeAssociation Name="rincaedit">
            <uap:DisplayName>Rinca Edit</uap:DisplayName>
            <uap:SupportedFileTypes>
{file_types}
            </uap:SupportedFileTypes>
          </uap:FileTypeAssociation>
        </uap:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust"/>
  </Capabilities>
</Package>
"""


def version():
    with open(os.path.join(RINCA_DIR, "pyproject.toml"), "rb") as f:
        return tomllib.load(f)["project"]["version"]


def msix_version(v):
    """An MSIX version has four numbers, the last 0 for the Store:
    1.2.3 -> 1.2.3.0; a suffix (1.3.0-rc1) is dropped."""
    numbers = []
    for part in v.split("-")[0].split(".")[:3]:
        digits = "".join(c for c in part if c.isdigit())
        numbers.append(digits or "0")
    while len(numbers) < 3:
        numbers.append("0")
    return ".".join(numbers + ["0"])


def manifest(env=None, v=None):
    env = os.environ if env is None else env
    types = "\n".join(f"              <uap:FileType>{t}</uap:FileType>" for t in FILE_TYPES)
    return MANIFEST.format(
        name=quoteattr(env.get("RINCA_MSIX_NAME") or DEFAULT_NAME),
        publisher=quoteattr(env.get("RINCA_MSIX_PUBLISHER") or DEFAULT_PUBLISHER),
        publisher_name=env.get("RINCA_MSIX_PUBLISHER_NAME") or DEFAULT_PUBLISHER_NAME,
        version=msix_version(v or version()),
        description=quoteattr(DESCRIPTION),
        file_types=types)


def stage(folder, package):
    """The package's folder: the build plus manifest and images."""
    if os.path.exists(package):
        shutil.rmtree(package)
    shutil.copytree(folder, package)
    assets = os.path.join(package, "Assets")
    os.makedirs(assets, exist_ok=True)
    for path in glob.glob(os.path.join(IMAGES, "*.png")):
        shutil.copy2(path, assets)
    # The names the manifest gives, for a package without resources.pri
    # (then Windows only knows these, scaled).
    for base in BASE_IMAGES:
        shutil.copy2(os.path.join(IMAGES, base.replace(".png", ".scale-100.png")), os.path.join(assets, base))
    with open(os.path.join(package, "AppxManifest.xml"), "w", encoding="utf-8") as f:
        f.write(manifest())
    return package


def make_pri(makepri, package, work):
    """resources.pri, from which Windows picks the image for the scale and
    size it shows (scale-N, targetsize-N). Indexed from a copy of the
    manifest and the images only, not the whole program."""
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    shutil.copytree(os.path.join(package, "Assets"), os.path.join(work, "Assets"))
    shutil.copy2(os.path.join(package, "AppxManifest.xml"), work)
    config = os.path.join(work, "priconfig.xml")
    subprocess.run([makepri, "createconfig", "/cf", config, "/dq", "en-US", "/pv", "10.0.0", "/o"], check=True)
    pri = os.path.join(work, "resources.pri")
    subprocess.run([makepri, "new", "/pr", work, "/cf", config, "/mn", os.path.join(work, "AppxManifest.xml"),
                    "/of", pri, "/o"], check=True)
    shutil.copy2(pri, os.path.join(package, "resources.pri"))


def find_makeappx(given=None):
    if given:
        return given
    if os.environ.get("MAKEAPPX"):
        return os.environ["MAKEAPPX"]
    found = shutil.which("makeappx")
    if found:
        return found
    base = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Windows Kits", "10", "bin")
    candidates = sorted(glob.glob(os.path.join(base, "10.*", "x64", "makeappx.exe")), reverse=True)
    return candidates[0] if candidates else None


def main(argv):
    parser = argparse.ArgumentParser(description="Build the Microsoft Store package of Rinca Edit.")
    parser.add_argument("folder", nargs="?", default=os.path.join(RINCA_DIR, "build-windows", "RincaEdit"))
    parser.add_argument("--makeappx", help="the Windows SDK's makeappx.exe")
    args = parser.parse_args(argv)
    makeappx = find_makeappx(args.makeappx)
    if not makeappx:
        parser.error("no makeappx.exe: install the Windows SDK or pass --makeappx")
    out = os.path.join(RINCA_DIR, "build-msix")
    package = stage(args.folder, os.path.join(out, "package"))
    makepri = os.path.join(os.path.dirname(makeappx), "makepri.exe")
    if os.path.isfile(makepri):
        make_pri(makepri, package, os.path.join(out, "pri"))
    target = os.path.join(out, f"RincaEdit-{version()}-x64.msix")
    subprocess.run([makeappx, "pack", "/o", "/d", package, "/p", target], check=True)
    print(target)
    return target


if __name__ == "__main__":
    main(sys.argv[1:])
