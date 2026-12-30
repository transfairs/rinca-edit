import os
import shutil
import tempfile
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QStandardPaths
from PySide6.QtWidgets import QApplication

from rinca import profile_migration, userdata

app = QApplication.instance() or QApplication([])


class MigrationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        names = QCoreApplication.organizationName(), QCoreApplication.applicationName()
        self.addCleanup(QCoreApplication.setOrganizationName, names[0])
        self.addCleanup(QCoreApplication.setApplicationName, names[1])
        env = {"XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
               "XDG_DATA_HOME": os.path.join(self.tmp, "data"),
               "XDG_CACHE_HOME": os.path.join(self.tmp, "cache")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(userdata.ENV, None)
        QCoreApplication.setOrganizationName("")
        QCoreApplication.setApplicationName("rinca-edit")
        self.old_config = os.path.join(self.tmp, "config", "qtedit", "qtedit")
        os.makedirs(self.old_config)
        with open(os.path.join(self.old_config, "prefs.json"), "w") as f:
            f.write('{"editor-scheme": "Solarized"}')

    @unittest.skipUnless(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
                         and os.name == "posix" and not os.uname().sysname == "Darwin", "XDG layout")
    def test_copies_once_and_keeps_the_old_profile(self):
        copied = profile_migration.migrate()
        new_config = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
        self.assertEqual(new_config, os.path.join(self.tmp, "config", "rinca-edit"))
        self.assertIn((self.old_config, new_config), copied)
        with open(os.path.join(new_config, "prefs.json")) as f:
            self.assertIn("Solarized", f.read())
        self.assertTrue(os.path.isfile(os.path.join(self.old_config, "prefs.json")))
        self.assertEqual(QCoreApplication.applicationName(), "rinca-edit")
        # the second start finds its own profile and copies nothing
        with open(os.path.join(self.old_config, "prefs.json"), "w") as f:
            f.write("{}")
        self.assertEqual(profile_migration.migrate(), [])
        with open(os.path.join(new_config, "prefs.json")) as f:
            self.assertIn("Solarized", f.read())

    def test_a_named_profile_is_left_alone(self):
        self.assertEqual(profile_migration.migrate({userdata.ENV: self.tmp}), [])


if __name__ == "__main__":
    unittest.main()
