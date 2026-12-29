"""requirements.txt (the Snap's python-requirements) lists what
pyproject.toml's dependencies do."""
import os
import re
import tomllib
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def normalized(requirement):
    return re.sub(r"\s+", "", requirement).replace("'", '"')


class RequirementsTestCase(unittest.TestCase):
    def test_in_step(self):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            declared = {normalized(r) for r in tomllib.load(f)["project"]["dependencies"]}
        with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
            listed = {normalized(line) for line in f if line.strip() and not line.startswith("#")}
        self.assertEqual(listed, declared)
