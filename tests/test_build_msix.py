import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import build_msix  # noqa: E402

NS = {"m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
      "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10"}


class ManifestTestCase(unittest.TestCase):

    def test_versions_have_four_numbers(self):
        self.assertEqual(build_msix.msix_version("0.1.0"), "0.1.0.0")
        self.assertEqual(build_msix.msix_version("1.3.0-rc1"), "1.3.0.0")
        self.assertEqual(build_msix.msix_version("2"), "2.0.0.0")

    def test_identity_from_the_environment(self):
        root = ET.fromstring(build_msix.manifest({"RINCA_MSIX_NAME": "12345Robin.RincaEdit",
                                                  "RINCA_MSIX_PUBLISHER": "CN=ABC-123"}, "0.2.0"))
        identity = root.find("m:Identity", NS)
        self.assertEqual(identity.get("Name"), "12345Robin.RincaEdit")
        self.assertEqual(identity.get("Publisher"), "CN=ABC-123")
        self.assertEqual(identity.get("Version"), "0.2.0.0")
        app = root.find("m:Applications/m:Application", NS)
        self.assertEqual(app.get("Executable"), "rinca.exe")

    def test_every_image_it_names_is_there(self):
        # Square44x44Logo.png and the like: Windows picks the scale-N and
        # targetsize-N variants from the images folder.
        root = ET.fromstring(build_msix.manifest({}, "0.1.0"))
        visual = root.find("m:Applications/m:Application/uap:VisualElements", NS)
        names = [visual.get("Square150x150Logo"), visual.get("Square44x44Logo"),
                 root.find("m:Properties/m:Logo", NS).text]
        images = os.listdir(build_msix.IMAGES)
        for name in names:
            base = name.split("\\")[-1][:-len(".png")]
            self.assertIn(f"{base}.scale-100.png", images)

    def test_no_file_type_windows_keeps_for_itself(self):
        for reserved in (".js", ".bat", ".cmd", ".exe", ".ps1", ".vbs", ".csh", ".ksh", ".url"):
            self.assertNotIn(reserved, build_msix.FILE_TYPES)

    def test_stage_adds_manifest_and_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "RincaEdit")
            os.makedirs(folder)
            open(os.path.join(folder, "rinca.exe"), "wb").close()
            package = build_msix.stage(folder, os.path.join(tmp, "package"))
            self.assertTrue(os.path.isfile(os.path.join(package, "AppxManifest.xml")))
            self.assertTrue(os.path.isfile(os.path.join(package, "rinca.exe")))
            self.assertTrue(os.path.isfile(os.path.join(package, "Assets", "StoreLogo.scale-100.png")))
            # without resources.pri Windows needs the plain names
            for base in build_msix.BASE_IMAGES:
                self.assertTrue(os.path.isfile(os.path.join(package, "Assets", base)), base)
