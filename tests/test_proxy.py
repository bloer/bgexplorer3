""" The app behind a reverse proxy that serves it at /bgexplorer: no page may
link to a path outside the prefix, or to an absolute url
"""
import re
import unittest
from urllib.parse import parse_qs, urlsplit
from bs4 import BeautifulSoup
from werkzeug.datastructures import Headers
from werkzeug.test import Client
from bgexplorer.versioning import control as vc
from tests import test_app
from tests.test_app_components import AppTestCase
from tests.test_auth import AuthTestCase
from tests.test_jobs_app import clear_jobs, put_job

PREFIX = '/bgexplorer'
PROXY = {'PROXY_COUNT': 1, 'APPLICATION_ROOT': PREFIX}
PUBLIC = 'public.example.test:8443'  # what the browser sees
BACKEND = 'web:8000'  # what the app itself sees


class ProxyClient(Client):
    """ Requests as nginx sends them: the whole path, the backend's own host,
    and the browser's scheme and host in X-Forwarded-*, unless a test sets
    them. Not `app.test_client()`, which adds APPLICATION_ROOT as the script
    name that the proxy doesn't send """
    def open(self, *args, **kwargs):
        headers = Headers(kwargs.pop('headers', None))
        headers.setdefault('X-Forwarded-Proto', 'https')
        headers.setdefault('X-Forwarded-Host', PUBLIC)
        kwargs.setdefault('base_url', f'http://{BACKEND}')
        return super().open(*args, headers=headers, **kwargs)


def outside_prefix(url: str) -> bool:
    """ Whether following `url` from a page leaves the prefix: a path outside
    it, an absolute url to the browser's host or the app's own, or a `next`
    to either. Other sites (CDNs) and relative urls are fine """
    parts = urlsplit(url)
    if parts.netloc:
        return parts.netloc in (PUBLIC, BACKEND)
    if parts.path.startswith('/') and not (
            parts.path == PREFIX or parts.path.startswith(PREFIX + '/')):
        return True
    return any(outside_prefix(next_) for next_ in
               parse_qs(parts.query).get('next', ()))


def is_url(tag, attr: str) -> bool:
    """ Whether attribute `attr` of `tag` holds a url: the standard ones, the
    data-url, data-ajax-url... that scripts read, and the `next` field """
    return (attr in ('href', 'src', 'action', 'formaction') or 'url' in attr
            or (attr == 'value' and tag.get('name') == 'next'))


def check_urls(case: unittest.TestCase, response) -> None:
    """ Fail if the HTML of `response` has a url outside the prefix. Scripts
    are not read: their urls come from url_for, or are added to the page's """
    soup = BeautifulSoup(response.get_data(as_text=True), 'html.parser')
    found = [f'<{tag.name} {attr}="{value}">'
             for tag in soup.find_all(True)
             for attr, value in tag.attrs.items()
             if is_url(tag, attr) and outside_prefix(value)]
    case.assertEqual(found, [], f"outside {PREFIX} on {response.request.path}")


def next_of(url: str) -> str:
    """ The `next` query value of `url` """
    return parse_qs(urlsplit(url).query)['next'][0]


class TestJobPagesBehindProxy(AppTestCase):
    app_config = PROXY

    def setUp(self):
        super().setUp()
        vc.create_version('main')
        clear_jobs()
        self.addCleanup(clear_jobs)
        self.client = ProxyClient(self.app)

    def get(self, path, **query):
        response = self.client.get(PREFIX + path, query_string=query)
        self.assertEqual(response.status_code, 200, path)
        check_urls(self, response)
        return response

    def test_status_page(self):
        job_id = put_job('app_hold', 'running')
        target = PREFIX + '/explore/main/'
        html = self.html(self.get(f'/jobs/{job_id}', next=target))
        self.assertIn(f'{PREFIX}/jobs/{job_id}/cancel?next={target}', html)

    def test_watch_progress_link(self):
        """ The banner on a version's pages comes back to the same page """
        put_job('save_document', 'running')
        soup = BeautifulSoup(self.get('/explore/main').get_data(as_text=True),
                             'html.parser')
        link = soup.select_one('#stale-banner a')['href']
        self.assertEqual(next_of(link), PREFIX + '/explore/main')


class TestFormsBehindProxy(AppTestCase):
    # normalized at startup: the cookie path, redirects and links are all
    # relative to /bgexplorer whatever the slashes the administrator typed
    app_config = {**PROXY, 'APPLICATION_ROOT': 'bgexplorer/',
                  'WTF_CSRF_ENABLED': True}

    def setUp(self):
        super().setUp()
        self.client = ProxyClient(self.app)

    def test_post_needs_the_token(self):
        response = self.client.post(PREFIX + '/versions/new',
                                    data={'version_tag': 'b1'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(vc.version_exists('b1'))

    def test_the_token_works_over_https_under_the_prefix(self):
        response = self.client.get(PREFIX + '/versions/new')
        self.assertEqual(response.status_code, 200)
        cookies = response.headers.getlist('Set-Cookie')
        self.assertTrue(any(re.search(rf'Path={PREFIX}(;|$)', cookie)
                            for cookie in cookies))
        token = self.html(response).split('name="csrf_token" value="')[1] \
            .split('"')[0]
        response = self.client.post(
            PREFIX + '/versions/new',
            data={'version_tag': 'b1', 'csrf_token': token},
            headers={'Referer': f'https://{PUBLIC}{PREFIX}/versions/new'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], PREFIX + '/explore/b1')
        self.assertTrue(vc.version_exists('b1'))

    def test_the_slash_redirect_uses_the_public_host(self):
        for path in ('', '/admin'):
            with self.subTest(path=path):
                response = self.client.get(PREFIX + path)
                self.assertEqual(response.status_code, 308)
                self.assertEqual(response.headers['Location'],
                                 f'https://{PUBLIC}{PREFIX}{path}/')

    def test_nothing_outside_the_prefix(self):
        for path in ('/', '/bgexplorer2/x'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_only_the_last_forwarded_host_counts(self):
        response = self.client.get(PREFIX, headers={
            'X-Forwarded-Host': f'evil.test, {PUBLIC}'})
        self.assertEqual(response.headers['Location'],
                         f'https://{PUBLIC}{PREFIX}/')

    def test_a_forwarded_prefix_is_ignored(self):
        response = self.client.get(PREFIX + '/', headers={
            'X-Forwarded-Prefix': '/evil'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('/evil', response.get_data(as_text=True))

    def test_api_urls(self):
        vc.create_version('main')
        response = self.client.get(PREFIX + '/api/v1/versions')
        self.assertEqual(response.status_code, 200)
        urls = [version['url'] for version in response.get_json()['versions']]
        self.assertTrue(urls)
        response = self.client.post(PREFIX + '/api/v1/versions',
                                    json={'version_tag': 'b2'})
        self.assertEqual(response.status_code, 201)
        urls += [response.get_json()['url'], response.headers['Location']]
        for url in urls:
            self.assertTrue(url.startswith(PREFIX + '/api/'), url)


class TestLoginBehindProxy(AuthTestCase):
    app_config = PROXY

    def setUp(self):
        super().setUp()
        self.client = ProxyClient(self.app)

    def test_login_link_comes_back_to_the_page(self):
        for path in ('/', '/?x=1'):
            with self.subTest(path=path):
                response = self.client.get(PREFIX + path)
                self.assertEqual(response.status_code, 200)
                check_urls(self, response)
                soup = BeautifulSoup(response.get_data(as_text=True),
                                     'html.parser')
                self.assertEqual(next_of(soup.find(id='loginlink')['href']),
                                 PREFIX + path)

    def test_log_in_and_go_back(self):
        self.make_user('u1')
        self.set_anon_view(False)
        response = self.client.get(PREFIX + '/explore/main')
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response.headers['Location'])
        self.assertEqual(location.path, PREFIX + '/login')
        target = next_of(response.headers['Location'])
        self.assertEqual(target, PREFIX + '/explore/main')
        response = self.login('u1', next=target)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], target)
        self.assertEqual(self.client.get(target).status_code, 200)


class TestPagesBehindProxy(test_app.AppSmokeTest, unittest.TestCase):
    """ Every page of the small model, as in test_app. Last, because a
    failure to populate leaves the database connected for the next class """
    app_config = PROXY
    populate = classmethod(test_app.TestAppSmall.populate.__func__)

    def setUp(self):
        super().setUp()
        self.client = ProxyClient(self.app)

    def check_get(self, endpoint, url):
        if not url.startswith(PREFIX + '/'):
            url = PREFIX + url
        response = super().check_get(endpoint, url)
        if response.mimetype == 'text/html':
            check_urls(self, response)
        return response
