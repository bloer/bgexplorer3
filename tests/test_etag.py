import datetime
import unittest
import flask
from mongoengine import disconnect
from werkzeug.http import parse_date
from bgexplorer.application.api import APIError, error_response
from bgexplorer.application.etag import (NotModified, add_validators,
                                         check_preconditions, document_etag,
                                         validator_headers)
from bgexplorer.models.component import Component
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.versioning.control import create_branch, create_version
from tests.dbutil import connect_test_db, reset_versioned


class EtagCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        reset_versioned()
        create_version('main')
        self.app = flask.Flask(__name__)
        self.doc = Component(name='c1', comment='a').save()

    def get(self, name='c1'):
        return Component.select_version('main').get(name=name)

    def request(self, method='GET', **headers):
        return self.app.test_request_context('/x', method=method,
                                             headers=headers)

    def check(self, doc=None, method='GET', **headers):
        with self.request(method, **headers):
            check_preconditions(doc or self.get(), flask.request)


class TestDocumentEtag(EtagCase):
    def test_is_a_weak_tag_without_the_storage_id(self):
        tag = document_etag(self.doc)
        self.assertRegex(tag, r'^W/"[0-9a-f]{16}"$')
        self.assertNotIn(str(self.doc.id), tag)

    def test_is_the_same_whenever_the_document_is_read(self):
        tags = {document_etag(self.get()) for _ in range(3)}
        self.assertEqual(tags, {document_etag(self.doc)})

    def test_changes_when_saved(self):
        doc = self.get()
        doc.comment = 'b'
        doc.save()
        self.assertNotEqual(document_etag(self.get()), document_etag(self.doc))

    def test_changes_when_saved_without_a_change(self):
        before = document_etag(self.get())
        self.get().save()
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_queryset_update(self):
        before = document_etag(self.get())
        Component.select_version('main').update(set__comment='b')
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_document_update(self):
        before = document_etag(self.get())
        self.get().update(set__comment='b')
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_attachment_push(self):
        before = document_etag(self.get())
        attachment = InlineAttachment(data=b'x', filename='f.txt',
                                      mimetype='text/plain', description='d')
        attachment.clean()
        self.get().modify(push__attachments=attachment)
        self.assertNotEqual(document_etag(self.get()), before)

    def test_copy_differs_from_the_original(self):
        """ After a copy-on-write edit the branch's copy and main's copy are
        different documents, even though they began identical """
        create_branch('b2', 'main')
        shared = document_etag(Component.select_version('b2').get(name='c1'))
        self.assertEqual(shared, document_etag(self.get()))
        doc = Component.select_version('b2').get(name='c1')
        doc.comment = 'z'
        doc.save()
        branch = Component.select_version('b2').get(name='c1')
        self.assertNotEqual(document_etag(branch), document_etag(self.get()))
        self.assertEqual(document_etag(self.get()), shared)

    def test_branching_keeps_the_tag(self):
        before = document_etag(self.get())
        create_branch('b2', 'main')
        self.assertEqual(document_etag(self.get()), before)


class TestValidatorHeaders(EtagCase):
    def test_last_modified_is_the_stored_time_in_utc(self):
        headers = validator_headers(self.get())
        stamp = parse_date(headers['Last-Modified'])
        self.assertEqual(stamp.tzinfo, datetime.timezone.utc)
        self.assertEqual(int(stamp.timestamp()),
                         int(self.get().modified.timestamp()))
        self.assertEqual(headers['ETag'], document_etag(self.get()))

    def test_add_validators_returns_the_response(self):
        with self.app.app_context():
            response = flask.jsonify(a=1)
            self.assertIs(add_validators(response, self.get()), response)
            self.assertEqual(response.headers['ETag'],
                             document_etag(self.get()))


class TestIfMatch(EtagCase):
    def test_matching_tag_passes(self):
        self.check(**{'If-Match': document_etag(self.get())})

    def test_strong_form_of_the_tag_passes(self):
        self.check(**{'If-Match': document_etag(self.get())[2:]})

    def test_star_passes(self):
        self.check(**{'If-Match': '*'})

    def test_no_header_passes(self):
        self.check(method='PATCH')

    def test_stale_tag_is_precondition_failed(self):
        old = document_etag(self.get())
        self.get().update(set__comment='b')
        with self.assertRaises(APIError) as caught:
            self.check(method='PATCH', **{'If-Match': old})
        self.assertEqual(caught.exception.status, 412)
        self.assertNotIsInstance(caught.exception, NotModified)

    def test_failure_response_has_the_standard_error_body(self):
        with self.assertRaises(APIError) as caught:
            self.check(method='PATCH', **{'If-Match': 'W/"0000000000000000"'})
        with self.app.app_context():
            response = error_response(caught.exception)
        self.assertEqual(response.status_code, 412)
        message = response.get_json()['error']['message']
        self.assertIn('changed since you read it', message)
        self.assertEqual(response.headers['ETag'], document_etag(self.get()))

    def test_one_of_several_tags_is_enough(self):
        tags = f'W/"0000000000000000", {document_etag(self.get())}'
        self.check(**{'If-Match': tags})


class TestIfNoneMatch(EtagCase):
    def test_get_with_the_current_tag_is_not_modified(self):
        with self.assertRaises(NotModified) as caught:
            self.check(**{'If-None-Match': document_etag(self.get())})
        self.assertEqual(caught.exception.status, 304)
        with self.app.app_context():
            response = error_response(caught.exception)
        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.data, b'')
        self.assertEqual(response.headers['ETag'], document_etag(self.get()))
        self.assertIn('Last-Modified', response.headers)

    def test_head_with_the_current_tag_is_not_modified(self):
        with self.assertRaises(NotModified):
            self.check(method='HEAD',
                       **{'If-None-Match': document_etag(self.get())})

    def test_get_with_an_old_tag_passes(self):
        old = document_etag(self.get())
        self.get().update(set__comment='b')
        self.check(**{'If-None-Match': old})

    def test_put_with_star_or_current_tag_is_precondition_failed(self):
        """ `If-None-Match: *` on a PUT means 'only if it doesn't exist' """
        for value in ('*', document_etag(self.get())):
            with self.assertRaises(APIError) as caught:
                self.check(method='PUT', **{'If-None-Match': value})
            self.assertEqual(caught.exception.status, 412)

    def test_error_response_headers_of_other_errors(self):
        with self.app.app_context():
            response = error_response(APIError("bad", 400))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json(), {'error': {'message': 'bad'}})
        self.assertNotIn('ETag', response.headers)


if __name__ == '__main__':
    unittest.main()
