""" Nothing in a request handler changes a document: that is done by a job
kind, which the version lock and the job queue then serialise """
import ast
import pathlib
import unittest

FORBIDDEN = {'save', 'delete', 'clone', 'modify', 'add_spectrum',
             'rename_spectrum', 'remove_spectrum', 'make_specific',
             'import_document', 'import_documents', 'check_writable'}
ROOT = pathlib.Path(__file__).resolve().parent.parent / 'src' / 'bgexplorer'
FILES = ['application/blueprints.py', 'application/radiopurity.py',
         'application/versions.py', 'application/documents_api.py']


class TestNoRequestMutations(unittest.TestCase):
    def test_request_handlers_only_submit_jobs(self):
        found = []
        for name in FILES:
            tree = ast.parse((ROOT / name).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    called = (func.attr if isinstance(func, ast.Attribute)
                              else getattr(func, 'id', None))
                    if called in FORBIDDEN:
                        found.append(f"{name}:{node.lineno} {called}()")
        self.assertEqual(found, [], "mutations in the request thread: "
                         + ", ".join(found))


if __name__ == '__main__':
    unittest.main()
