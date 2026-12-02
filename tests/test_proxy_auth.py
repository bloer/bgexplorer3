""" Logging in through a reverse proxy: the proxy sends the account name and a
secret that only it and the app know
"""
import io
from bgexplorer.application.app import create_app
from bgexplorer.application.auth import SETUP_TOKEN
from bgexplorer.models.component import Component
from bgexplorer.models.settings import get_server_secret
from bgexplorer.models.users import User, Role
from bgexplorer.versioning import control as vc
from tests.dbutil import TEST_MONGODB_URI
from tests.test_auth import AuthTestCase, PASSWORD

SECRET = 'shared-secret'


def as_sent(text: str) -> str:
    """ `text` as a header value reaches the app: the bytes the proxy sent,
    which are UTF-8, read as latin-1 """
    return text.encode('utf-8').decode('latin-1')


def vouch(name, secret=SECRET) -> dict:
    """ The headers the proxy adds, if given """
    headers = {}
    if name is not None:
        headers['X-Remote-User'] = name
    if secret is not None:
        headers['X-Proxy-Secret'] = secret
    return headers


def make_app(**config):
    return create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                              'TESTING': True, 'LOGIN_DISABLED': False,
                              'WTF_CSRF_ENABLED': False, **config})


class ProxyAuthTestCase(AuthTestCase):
    """ An app whose logins are done by the proxy. Has no tests itself """
    app_config = {'PROXY_AUTH_SECRET': SECRET}

    def status(self, url, name='root', secret=SECRET, **kwargs):
        """ The status of a GET sent by the proxy """
        return self.client.get(url, headers=vouch(name, secret),
                               **kwargs).status_code


class TestVouchedUser(ProxyAuthTestCase):
    def test_nav(self):
        self.make_user('u1', Role.editor)
        pages = {'vouched': self.html(self.client.get(
                     self.url('index'), headers=vouch('u1'))),
                 'anonymous': self.html(self.client.get(self.url('index')))}
        self.assertIn('id="proxyuser">u1<', pages['vouched'])
        self.assertNotIn('id="proxyuser"', pages['anonymous'])
        for page, html in pages.items():
            for id_ in ('loginlink', 'profilelink', 'logoutform'):
                with self.subTest(page=page, id=id_):
                    self.assertNotIn(f'id="{id_}"', html)

    def test_roles_and_enteredby(self):
        self.make_user('v1')
        self.make_user('e1', Role.editor)
        self.make_user('root', Role.site_admin)
        url = self.url('component.edit')
        response = self.client.post(url, data={'name': 'c1'},
                                    headers=vouch('v1'))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Component.objects.count(), 0)
        response = self.client.post(url, data={'name': 'c1'},
                                    headers=vouch('e1'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Component.objects.get().enteredby, 'e1')
        admin = self.url('admin.users')
        self.assertEqual(self.status(admin, 'e1'), 403)
        self.assertEqual(self.status(admin, 'root'), 200)

    def test_names(self):
        self.make_user('u1')
        self.make_user('José', Role.editor)
        for sent, shown in (('u1', 'u1'), (' u1 ', 'u1'),
                            (as_sent('José'), 'José')):
            with self.subTest(sent=sent):
                html = self.html(self.client.get(self.url('index'),
                                                 headers=vouch(sent)))
                self.assertIn(f'id="proxyuser">{shown}<', html)
        # no name, or one that isn't UTF-8 ('Jos\xe9' is the bytes 4a 6f 73
        # e9) or isn't even latin-1, is no one: not an error
        for sent in (None, '', '  ', 'Jos\xe9', '日本'):
            with self.subTest(sent=sent):
                response = self.client.get(self.url('index'),
                                           headers=vouch(sent))
                self.assertEqual(response.status_code, 200)
                self.assertNotIn('id="proxyuser"', self.html(response))

    def test_session_cookie_is_ignored(self):
        """ The proxy decides who it is on every request """
        a = self.make_user('a', Role.site_admin)
        self.make_user('b')
        admin = self.url('admin.users')
        with self.client.session_transaction() as session:
            session['_user_id'] = a.get_id()
        self.assertEqual(self.status(admin, 'b'), 403)
        self.assertEqual(self.client.get(admin).status_code, 302)
        self.assertEqual(self.status(admin, 'a'), 200)

    def test_stray_remember_cookie(self):
        """ Another Flask-Login app on the host sets this, for the whole
        host. Flask-Login then doesn't ask the proxy who this is """
        self.make_user('root', Role.site_admin)
        self.client.set_cookie('remember_token', 'junk')
        self.assertEqual(self.status(self.url('admin.users')), 200)

    def test_anon_view_off(self):
        self.make_user('u1')
        self.set_anon_view(False)
        self.assertEqual(self.status(self.url('index'), 'u1'), 200)
        self.assertEqual(self.client.get(self.url('index')).status_code, 302)


class TestForgedIdentity(ProxyAuthTestCase):
    def test_wrong_secret(self):
        self.make_user('root', Role.site_admin)
        url = self.url('admin.users')
        self.assertEqual(self.status(url), 200)
        # the last two are not latin-1 and not ASCII: not a crash either
        for secret in (None, '', 'wrong', SECRET.upper(), SECRET + ' ',
                       'sécret', '日本'):
            with self.subTest(secret=secret):
                response = self.client.get(url, headers=vouch('root', secret))
                self.assertEqual(response.status_code, 302)
                self.assertIn(self.url('auth.login'),
                              response.headers['Location'])
        # and the answer doesn't tell whether the account exists
        self.assertEqual(self.status(self.url('index'), 'nobody', 'wrong'),
                         200)

    def assert_writes_nothing(self, headers):
        """ A form and an API request that need an editor are refused """
        response = self.client.post(self.url('component.edit'),
                                    data={'name': 'c1'}, headers=headers)
        self.assertEqual(response.status_code, 302)
        self.assertIn(self.url('auth.login'), response.headers['Location'])
        self.assertEqual(Component.objects.count(), 0)
        response = self.client.post(self.url('api.create_version'),
                                    json={'version_tag': 'v2'},
                                    headers=headers)
        self.assertEqual(response.status_code, 401)
        self.assertFalse(vc.version_exists('v2'))

    def test_a_name_without_the_secret_writes_nothing(self):
        """ A location that forgot to send the secret, or a browser that sent
        a name of its own """
        self.make_user('root', Role.site_admin)
        for secret in (None, '', 'wrong'):
            with self.subTest(secret=secret):
                self.assert_writes_nothing(vouch('root', secret))

    def test_the_secret_without_a_name_writes_nothing(self):
        self.make_user('root', Role.site_admin)
        for name in (None, '', ' '):
            with self.subTest(name=name):
                self.assert_writes_nothing(vouch(name))

    def test_unknown_and_inactive_users(self):
        """ Anonymous users can view, but these were vouched for """
        self.make_user('gone', active=False)
        for name in ('nobody', 'gone', '<b>x</b>'):
            with self.subTest(name=name):
                response = self.client.get(self.url('index'),
                                           headers=vouch(name))
                self.assertEqual(response.status_code, 403)
                self.assertIn('no active account', self.html(response))
                self.assertNotIn('<b>x</b>', response.get_data(as_text=True))
                response = self.client.get(self.url('api.list_versions'),
                                           headers=vouch(name))
                self.assertEqual(response.status_code, 403)
                self.assertIn('error', response.get_json())
        # the pages open to everyone still answer
        self.assertEqual(self.status(self.url('auth.login'), 'nobody'), 401)

    def test_the_secret_must_be_a_string(self):
        for value in (True, False, 0, 12345, ['x']):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'PROXY_AUTH_SECRET'):
                    make_app(PROXY_AUTH_SECRET=value)
        for value in (None, ''):
            with self.subTest(value=value):
                make_app(PROXY_AUTH_SECRET=value)


class TestNonAsciiSecret(ProxyAuthTestCase):
    app_config = {'PROXY_AUTH_SECRET': 'sécret-日本'}

    def test_secret(self):
        self.make_user('root', Role.site_admin)
        url = self.url('admin.users')
        secret = as_sent(self.app.config['PROXY_AUTH_SECRET'])
        self.assertEqual(self.status(url, secret=secret), 200)
        for wrong in ('sécret', as_sent('sécret-日本x')):
            with self.subTest(secret=wrong):
                self.assertEqual(self.status(url, secret=wrong), 302)


class TestSecretOff(AuthTestCase):
    """ With no secret, or an empty one, the headers mean nothing """
    app_config = {'PROXY_AUTH_SECRET': ''}

    def test_headers_are_ignored(self):
        self.make_user('root', Role.site_admin)
        url = self.url('admin.users')
        for secret in ('', SECRET, None):
            with self.subTest(secret=secret):
                response = self.client.get(url, headers=vouch('root', secret))
                self.assertEqual(response.status_code, 302)
        response = self.client.get(self.url('index'),
                                   headers=vouch('nobody'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="loginlink"', self.html(response))

    def test_passwords_still_work(self):
        self.make_user('root', Role.site_admin)
        self.assertEqual(self.login('root').status_code, 302)
        self.assertEqual(self.client.get(self.url('admin.users')).status_code,
                         200)
        # uploads need no extra header
        response = self.client.post(self.url('api.import_version'),
                                    data={'version_tag': 'x'})
        self.assertEqual(response.status_code, 400)


class TestSecretUnset(TestSecretOff):
    app_config = {'PROXY_AUTH_SECRET': None}


class TestLoginPage(ProxyAuthTestCase):
    def test_login_is_done_by_the_proxy(self):
        self.make_user('u1')
        url = self.url('auth.login')
        for headers in ({}, vouch('u1')):
            with self.subTest(headers=headers):
                response = self.client.get(url, headers=headers)
                self.assertEqual(response.status_code, 401)
                html = self.html(response)
                self.assertIn('reverse proxy', html)
                self.assertNotIn('name="password"', html)
        response = self.client.post(url, data=dict(username='u1',
                                                   password=PASSWORD))
        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as session:
            self.assertNotIn('_user_id', session)


class TestFirstAdmin(ProxyAuthTestCase):
    def test_setup_then_login(self):
        """ With no accounts, /setup creates the one the proxy vouches for """
        headers = vouch('root')
        self.assertEqual(self.client.get(self.url('index'), headers=headers)
                         .status_code, 403)
        url = self.url('auth.setup')
        self.assertEqual(self.client.get(url, headers=headers).status_code,
                         200)
        response = self.client.post(url, headers=headers, data=dict(
            token=get_server_secret(SETUP_TOKEN), username='root',
            password=PASSWORD, confirm_password=PASSWORD))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.status(self.url('admin.users')), 200)


class TestUserAdmin(ProxyAuthTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.make_user('root', Role.site_admin)

    def test_no_passwords(self):
        headers = vouch('root')
        url = self.url('admin.new_user')
        html = self.html(self.client.get(url, headers=headers))
        self.assertIn('id="userform"', html)
        self.assertNotIn('id="password"', html)
        response = self.client.post(url, headers=headers, data=dict(
            name='u1', role='editor', password=PASSWORD))
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(name='u1')
        self.assertIs(user.role, Role.editor)
        self.assertIsNone(user.pwhash)
        # nor do edits change them
        url = self.url('admin.edit_user', userid=self.root.id)
        response = self.client.post(url, headers=headers, data=dict(
            role='site_admin', active='true', password='battery staple'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.get(name='root').check_password(PASSWORD))

    def test_another_app_uses_passwords(self):
        """ The login functions belong to the module, so are shared by every
        app, which must each look at its own config """
        User(name='nopass', role=Role.editor).save()
        other = make_app()
        client = other.test_client()
        admin = self.url('admin.users')
        response = client.get(admin, headers=vouch('root'))
        self.assertEqual(response.status_code, 302)
        response = client.post(self.url('auth.login'), data=dict(
            username='nopass', password=PASSWORD))
        self.assertEqual(response.status_code, 401)
        response = client.post(self.url('auth.login'), data=dict(
            username='root', password=PASSWORD))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.get(admin).status_code, 200)
        # and this one still goes by the proxy
        self.assertEqual(self.status(admin), 200)
        self.assertEqual(self.client.get(admin).status_code, 302)


class TestUploads(ProxyAuthTestCase):
    """ A proxy that sends a user's credentials with every request, like
    cached basic auth, is not protected by the SameSite cookie, so the
    endpoints for multipart forms need a header that can't be sent
    cross-site """
    MARKED = {'X-Requested-With': 'XMLHttpRequest'}

    def test_uploads_need_a_header(self):
        self.make_user('u1', Role.editor)
        headers = vouch('u1')
        url = self.url('api.import_version')
        response = self.client.post(url, headers=headers, data=dict(
            version_tag='x', file=(io.BytesIO(b'junk'), 'x.bgx')))
        self.assertEqual(response.status_code, 403)
        self.assertIn('X-Requested-With', response.get_json()['error']
                      ['message'])
        self.assertFalse(vc.version_exists('x'))
        # with it, the request is checked as usual
        response = self.client.post(url, data={'version_tag': 'x'},
                                    headers={**headers, **self.MARKED})
        self.assertEqual(response.status_code, 400)
        self.assertIn('Choose a version file', response.get_json()['error']
                      ['message'])

    def test_cancel_needs_a_header(self):
        self.make_user('u1', Role.editor)
        headers = vouch('u1')
        url = self.url('api.cancel_job', job_id='nonesuch')
        self.assertEqual(self.client.post(url, headers=headers).status_code,
                         403)
        response = self.client.post(url, headers={**headers, **self.MARKED})
        self.assertEqual(response.status_code, 404)

    def test_json_needs_no_header(self):
        self.make_user('u1', Role.editor)
        response = self.client.post(self.url('api.create_version'),
                                    json={'version_tag': 'v2'},
                                    headers=vouch('u1'))
        self.assertEqual(response.status_code, 201)
