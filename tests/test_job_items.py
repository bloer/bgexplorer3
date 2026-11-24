""" The helpers that bulk and upload jobs are built from """
import os
import tempfile
import unittest
from bgexplorer.application import job_kinds as kinds
from bgexplorer.application import jobs as appjobs
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from bgexplorer.versioning.verdoc import (ReadOnlyVersionError,
                                          VersionLockedError, check_writable)
from tests.test_app_components import AppTestCase


class TestItemResults(unittest.TestCase):
    def test_summarise_counts_and_keeps_extra_keys(self):
        results = [kinds.item_ok('a', '/a'), kinds.item_failed('b', 'no'),
                   kinds.item_ok('c')]
        out = kinds.summarise(results, messages=[['x', 'success']])
        self.assertEqual((out['succeeded'], out['failed']), (2, 1))
        self.assertEqual(out['results'][0],
                         {'id': 'a', 'ok': True, 'error': None, 'url': '/a'})
        self.assertEqual(out['results'][1],
                         {'id': 'b', 'ok': False, 'error': 'no', 'url': None})
        self.assertEqual(out['messages'], [['x', 'success']])

    def test_ids_are_strings(self):
        from bson import ObjectId
        oid = ObjectId()
        self.assertEqual(kinds.item_ok(oid)['id'], str(oid))

    def test_a_copy_is_reported_only_when_there_is_one(self):
        self.assertNotIn('copy', kinds.item_ok('a'))
        self.assertEqual(kinds.item_ok('a', None, 'b')['copy'], 'b')

    def test_report_messages(self):
        results = [kinds.item_ok('a'), kinds.item_failed('b', 'gone')]
        self.assertEqual(
            kinds.report_messages('delete', 'Deleted', results, 'document'),
            [['Deleted 1 document', 'success'],
             ['Could not delete b: gone', 'danger']])

    def test_report_messages_caps_the_failures_it_lists(self):
        results = [kinds.item_failed(str(i), 'x') for i in range(8)]
        messages = kinds.report_messages('clone', 'Cloned', results)
        self.assertEqual(len(messages), kinds.MAX_LISTED + 1)
        self.assertEqual(messages[-1], ['and 3 more failed', 'danger'])

    def test_nothing_selected(self):
        self.assertEqual(kinds.report_messages('delete', 'Deleted', []),
                         [['Nothing was selected', 'warning']])

    def test_error_text_matches_what_the_pages_showed(self):
        self.assertEqual(kinds.error_text(KeyError("No spectrum 'x'")),
                         "No spectrum 'x'")
        self.assertEqual(kinds.error_text(ValueError('bad')), 'bad')
        self.assertEqual(kinds.error_text(LookupError()), 'LookupError')


class TestConsumedUpload(unittest.TestCase):
    def make(self):
        handle, path = tempfile.mkstemp()
        os.close(handle)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def test_removed_after_success(self):
        path = self.make()
        with kinds.consumed_upload(path):
            pass
        self.assertFalse(os.path.exists(path))

    def test_removed_after_a_failure(self):
        path = self.make()
        with self.assertRaises(ValueError):
            with kinds.consumed_upload(path):
                raise ValueError('bad file')
        self.assertFalse(os.path.exists(path))

    def test_kept_while_the_job_will_be_retried(self):
        path = self.make()
        with self.assertRaises(VersionLockedError):
            with kinds.consumed_upload(path):
                raise VersionLockedError('locked')
        self.assertTrue(os.path.exists(path))

    def test_a_missing_file_is_not_an_error(self):
        with kinds.consumed_upload('/nonexistent/bgx-upload'):
            pass


class TestRejectReadOnly(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        vc.create_version('b', 'main')

    def test_a_tag_is_refused_and_the_message_says_why(self):
        vc.create_tag('t', 'main')
        with self.assertRaises(ReadOnlyVersionError) as caught:
            appjobs.reject_read_only('t')
        # a permissions refusal, naming the version and the way out
        message = str(caught.exception)
        self.assertIn("'t'", message)
        self.assertIn('read-only', message)
        self.assertIn('permission', message)
        self.assertNotIsInstance(caught.exception, VersionLockedError)

    def test_a_locked_version_is_accepted_so_that_the_job_can_wait(self):
        token = acquire_lock('b', 'someone else')
        self.addCleanup(release_lock, 'b', token)
        with self.assertRaises(VersionLockedError):
            check_writable('b')
        appjobs.reject_read_only('b')

    def test_an_editable_version_is_accepted(self):
        appjobs.reject_read_only('b')


class TestSaveUpload(AppTestCase):
    def test_saved_in_the_files_folder_and_removable_twice(self):
        import io
        from werkzeug.datastructures import FileStorage
        with self.app.app_context():
            path = appjobs.save_upload(FileStorage(io.BytesIO(b'data'),
                                                   'x.bgx'))
            self.addCleanup(appjobs.remove_upload, path)
            self.assertEqual(os.path.dirname(path), appjobs.files_dir())
            with open(path, 'rb') as fileobj:
                self.assertEqual(fileobj.read(), b'data')
            appjobs.remove_upload(path)
            self.assertFalse(os.path.exists(path))
            appjobs.remove_upload(path)


if __name__ == '__main__':
    unittest.main()
