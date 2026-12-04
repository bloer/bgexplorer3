""" The package exposes its version as __version__ """
import unittest
from importlib.metadata import version

import bgexplorer


class TestVersion(unittest.TestCase):
    def test_version_attribute(self):
        self.assertIsInstance(bgexplorer.__version__, str)
        self.assertTrue(bgexplorer.__version__)

    def test_matches_installed_metadata(self):
        self.assertEqual(bgexplorer.__version__, version('bgexplorer'))
