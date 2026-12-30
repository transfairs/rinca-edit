"""Where Rinca Edit finds Komodo's own files: skins, icons, API catalogs,
add-on modules, samples and the like (KOMODO_ROOT/src/..., contrib/...).
All are sources in git: the UDL lexers, which Komodo's build compiled,
Rinca Edit compiles itself (rinca/udl/lexers).

Run from the repository, that is the checkout rinca/ sits in. An
installed Rinca Edit (the snap) has no checkout around it: there
RINCA_KOMODO_ROOT names the copy of those files that
tools/stage_komodo_data.py made (KOMODO_DATA lists what it copies).
"""
import os

ENV = "RINCA_KOMODO_ROOT"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Rinca Edit's own repository keeps those files in komodo/; inside a
# Komodo Edit checkout they are the tree around the project directory.
_BUNDLED = os.path.join(PROJECT_ROOT, "komodo")
REPO_ROOT = _BUNDLED if os.path.isdir(_BUNDLED) else os.path.dirname(PROJECT_ROOT)
KOMODO_ROOT = os.environ.get(ENV) or REPO_ROOT

# The parts of the Komodo tree Rinca Edit reads at run time, relative to
# KOMODO_ROOT (found with the test suite under an audit hook plus the
# paths the code builds for Qt's own file reads).
KOMODO_DATA = (
    "contrib/catalogs",  # DTDs and RELAX NG schemas (XML/HTML completion)
    "contrib/jslint/jshint.js",
    "src/chrome/komodo/content/sdk",  # require("ko/editor"), require("ko/views") in macros
    "src/chrome/komodo/skin",
    "src/codeintel/lib/codeintel2/catalogs",  # API catalogs
    "src/editor/catalogs",  # the XML catalogs pointing at contrib/catalogs
    "src/images",
    "src/lint/perl",  # HTML::Lint, HTML::Tidy wrappers
    "src/modules",  # the bundled add-ons
    "src/samples",  # sample project, abbreviations, file templates
    "src/schemes/color_schemes",
    "src/sdk/share",  # koextgen templates
    "src/udl/skel",  # the UDL languages' XML catalogs (xmlcatalogs/)
)
