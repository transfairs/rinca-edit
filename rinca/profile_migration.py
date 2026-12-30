"""The profile of qtedit, as Rinca Edit was called before, carried over once.

On the first start of Rinca Edit, when its own profile directories don't
exist yet, the old ones are copied: Qt's AppConfigLocation (prefs,
keybindings, toolbox, add-ons...) and AppDataLocation (history, sessions,
the code intelligence database...). The cache is left behind; it is built
again. The old directories stay as they were, so going back to qtedit
still works. Nothing is copied when RINCA_USERDATADIR names a profile.
"""
import logging
import os
import shutil

from PySide6.QtCore import QCoreApplication, QStandardPaths

from rinca import userdata

log = logging.getLogger(__name__)

OLD_ORGANIZATION = "qtedit"
OLD_APPLICATION = "qtedit"
KINDS = (QStandardPaths.StandardLocation.AppConfigLocation,
         QStandardPaths.StandardLocation.AppDataLocation)
# a running qtedit's single-instance socket and lock files
IGNORE = shutil.ignore_patterns("*.lock", "*.sock", "*.socket", "lock", "__pycache__")


def _locations(organization, application):
    saved = QCoreApplication.organizationName(), QCoreApplication.applicationName()
    QCoreApplication.setOrganizationName(organization)
    QCoreApplication.setApplicationName(application)
    try:
        return [QStandardPaths.writableLocation(kind) for kind in KINDS]
    finally:
        QCoreApplication.setOrganizationName(saved[0])
        QCoreApplication.setApplicationName(saved[1])


def migrate(env=None):
    """Copy what qtedit kept where Rinca Edit has nothing yet; the copied
    directories, as (old, new) pairs."""
    env = os.environ if env is None else env
    if env.get(userdata.ENV):
        return []
    new = [QStandardPaths.writableLocation(kind) for kind in KINDS]
    old = _locations(OLD_ORGANIZATION, OLD_APPLICATION)
    copied = []
    for source, target in zip(old, new):
        if not source or not target or os.path.normcase(source) == os.path.normcase(target):
            continue
        if os.path.exists(target) or not os.path.isdir(source):
            continue
        try:
            shutil.copytree(source, target, symlinks=True, ignore=IGNORE)
        except (OSError, shutil.Error) as exc:
            log.warning("could not carry over %s: %s", source, exc)
            continue
        copied.append((source, target))
    return copied
