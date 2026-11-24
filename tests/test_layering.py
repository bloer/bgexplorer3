""" The layers of the package import downwards only: `models` and `versioning`
know nothing of `application`, and the modules that jobs and the API need do
not load the views.
"""
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

NEEDS_NO_VIEWS = ('bgexplorer.application.job_kinds',
                  'bgexplorer.application.api',
                  'bgexplorer.application.documents',
                  'bgexplorer.application.documents_api',
                  'bgexplorer.application.etag',
                  'bgexplorer.application.table_api',
                  'bgexplorer.application.tables',
                  'bgexplorer.application.table_data')


def loaded_after_import(module: str) -> set:
    """ The names of the bgexplorer modules that are loaded once `module` is
    imported in a fresh interpreter """
    code = ("import sys; import " + module + "; "
            "print('\\n'.join(m for m in sys.modules "
            "if m.startswith('bgexplorer')))")
    out = subprocess.run([sys.executable, '-c', code], check=True,
                         capture_output=True, text=True).stdout
    return set(out.split())


NEEDS_NO_APPLICATION = ('bgexplorer.models.component',
                        'bgexplorer.models.settings',
                        'bgexplorer.versioning.control')


class TestLayering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # each import needs a fresh interpreter, so run them side by side
        modules = NEEDS_NO_VIEWS + NEEDS_NO_APPLICATION
        with ThreadPoolExecutor(len(modules)) as pool:
            cls.loaded = dict(zip(modules,
                                  pool.map(loaded_after_import, modules)))

    def test_modules_below_the_views_do_not_load_them(self):
        for module in NEEDS_NO_VIEWS:
            with self.subTest(module=module):
                self.assertNotIn('bgexplorer.application.blueprints',
                                 self.loaded[module])

    def test_models_and_versioning_do_not_load_the_application(self):
        for module in NEEDS_NO_APPLICATION:
            with self.subTest(module=module):
                self.assertEqual(
                    {m for m in self.loaded[module]
                     if m.startswith('bgexplorer.application')}, set())


if __name__ == '__main__':
    unittest.main()
