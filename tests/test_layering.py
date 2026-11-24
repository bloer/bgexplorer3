""" The layers of the package import downwards only: `models` and `versioning`
know nothing of `application`, and the modules that jobs and the API need do
not load the views.
"""
import subprocess
import sys
import unittest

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


class TestLayering(unittest.TestCase):
    def test_job_kinds_does_not_import_blueprints(self):
        loaded = loaded_after_import('bgexplorer.application.job_kinds')
        self.assertNotIn('bgexplorer.application.blueprints', loaded)

    def test_modules_below_the_views_do_not_load_them(self):
        for module in NEEDS_NO_VIEWS:
            with self.subTest(module=module):
                loaded = loaded_after_import(module)
                self.assertNotIn('bgexplorer.application.blueprints', loaded)

    def test_models_and_versioning_do_not_load_the_application(self):
        for module in ('bgexplorer.models.component',
                       'bgexplorer.models.settings',
                       'bgexplorer.versioning.control'):
            with self.subTest(module=module):
                loaded = loaded_after_import(module)
                self.assertEqual(
                    {m for m in loaded
                     if m.startswith('bgexplorer.application')}, set())


if __name__ == '__main__':
    unittest.main()
