""" Logging in, and checking the current user's role

Roles are checked here, in the application layer. Read-only versions are
still enforced separately by the models (`check_writable`).

With the LOGIN_DISABLED config option, everyone has every role.
"""
from functools import wraps
from typing import Optional
from urllib.parse import urlsplit
import hmac
import logging
import flask
from flask_login import LoginManager, current_user, login_user, logout_user
from mongoengine import NotUniqueError
from .. import jobs
from ..models.settings import (get_application_settings, get_server_secret,
                               use_server_secret)
from ..models.users import User, Role, check_login, has_site_admin
from ..versioning.verdoc import set_user_provider
log = logging.getLogger(__name__)

login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message = "Please log in to see this page"
login_manager.login_message_category = 'warning'

# endpoints anyone can reach, even if anonymous viewing is off
PUBLIC_ENDPOINTS = {'auth.login', 'auth.logout', 'auth.setup', 'static',
                    'favicon', 'admin.logo'}

# the one-time token needed to create the first site_admin on /setup
SETUP_TOKEN = 'setup_token'


def proxy_auth_enabled() -> bool:
    """ Whether the reverse proxy does the logging in """
    return bool(flask.current_app.config.get('PROXY_AUTH_SECRET'))


def proxy_user_name() -> Optional[str]:
    """ The name that the proxy sent, if it also sent the secret """
    secret = flask.current_app.config.get('PROXY_AUTH_SECRET')
    if not secret:
        return None
    headers = flask.request.headers
    try:
        # header values are the bytes sent, read as latin-1
        sent = headers.get('X-Proxy-Secret', '').encode('latin-1')
        name = headers.get('X-Remote-User', '').encode('latin-1') \
            .decode('utf-8').strip()
    except UnicodeError:
        return None
    # bytes, so that a secret with accents can't raise an error
    if not hmac.compare_digest(sent, secret.encode('utf-8')):
        return None
    return name or None


# Both loaders are shared by every app, so each looks at its app's config.
# In proxy mode a session can't log anyone in, or it could outlast the proxy's
# word: the user is whoever the proxy says it is now
@login_manager.user_loader
def load_user(session_id: str) -> Optional[User]:
    if proxy_auth_enabled():
        return None
    return User.from_session_id(session_id)


@login_manager.request_loader
def load_proxy_user(request) -> Optional[User]:
    if (name := proxy_user_name()) is None:
        return None
    return User.objects(name=name, active=True).first()


def login_disabled() -> bool:
    return bool(flask.current_app.config.get('LOGIN_DISABLED'))


def needs_setup() -> bool:
    """ Whether the first site_admin still has to be created """
    return not login_disabled() and not has_site_admin()


def current_role() -> Optional[Role]:
    """ The role of the current user, if any. Anonymous users are viewers
    if the application settings allow it
    """
    if login_disabled():
        return Role.site_admin
    if current_user.is_authenticated:
        return current_user.role
    if get_application_settings().allow_anon_view:
        return Role.viewer
    return None


def has_role(role) -> bool:
    """ Whether the current user has `role` (a Role or its name) """
    if isinstance(role, str):
        role = Role[role]
    have = current_role()
    return have is not None and have >= role


def require(role: Role):
    """ Check that the current user has `role`. Returns a response to
    log in if anonymous, raises 403 for a logged in user without the role,
    or returns None if allowed
    """
    if has_role(role):
        return None
    if not current_user.is_authenticated:
        if flask.request.path.startswith('/api/'):
            flask.abort(401, "Log in to use this endpoint")
        return login_manager.unauthorized()
    flask.abort(403, f"This requires the {role.name} role")


def role_required(role: Role):
    """ View decorator: the current user must have `role` """
    def decorator(func):
        @wraps(func)
        def decorated(*args, **kwargs):
            if (response := require(role)) is not None:
                return response
            return func(*args, **kwargs)
        return decorated
    return decorator


SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')


def require_for_changes(role: Role, form_endpoints=()):
    """ A before_request function for a blueprint: requests that may change
    something (anything but GET), and GETs of the endpoints named in
    `form_endpoints` (pages that only show a form), need `role`. New POST
    routes are then protected by default
    """
    def check():
        endpoint = (flask.request.endpoint or '').rsplit('.', 1)[-1]
        if (flask.request.method not in SAFE_METHODS
                or endpoint in form_endpoints):
            return require(role)
        return None
    return check


def is_local_path(target: Optional[str]) -> bool:
    """ Whether `target` is a path on this site, which is safe to redirect
    to, and not another site or a scheme-relative url like //evil.example """
    if not target:
        return False
    parts = urlsplit(target)
    return (not parts.scheme and not parts.netloc and target.startswith('/')
            and not target.startswith('//') and '\\' not in target)


def safe_next(target: Optional[str]) -> str:
    """ `target` if it is a path on this site, else the index """
    return target if is_local_path(target) else flask.url_for('index')


def create_auth_blueprint() -> flask.Blueprint:
    bp = flask.Blueprint('auth', __name__)

    @bp.route('/login', methods=['GET', 'POST'])
    def login():
        if proxy_auth_enabled():
            flask.abort(401, "Logging in is done by the reverse proxy")
        error = None
        if flask.request.method == 'POST':
            form = flask.request.form
            user = check_login(form.get('username'), form.get('password'))
            if user is not None:
                # a new session, so an old session id can't be reused
                flask.session.clear()
                login_user(user)
                flask.flash(f"Logged in as {user.name}", 'success')
                return flask.redirect(safe_next(flask.request.args.get('next')))
            error = "Unknown user name or wrong password"
        return flask.render_template('login.html', error=error), \
            401 if error else 200

    @bp.route('/setup', methods=['GET', 'POST'])
    def setup():
        """ Create the first site_admin, with the token from the log """
        if not needs_setup():
            flask.abort(404)
        errors = {}
        if flask.request.method == 'POST':
            form = flask.request.form
            user = User(name=form.get('username', '').strip(),
                        role=Role.site_admin)
            if not user.name:
                errors['username'] = "Enter a user name"
            elif User.objects(name=user.name).first() is not None:
                errors['username'] = "That name is taken"
            if form.get('password') != form.get('confirm_password'):
                errors['confirm_password'] = "The passwords don't match"
            else:
                try:
                    user.set_password(form.get('password', ''))
                except ValueError as e:
                    errors['password'] = str(e)
            if not errors:
                # used up first, so only one request can create the user
                if not use_server_secret(SETUP_TOKEN,
                                         form.get('token', '').strip()):
                    errors['token'] = "Wrong setup token"
                else:
                    try:
                        user.save()
                    except NotUniqueError:
                        errors['username'] = "That name is taken"
            if not errors:
                log.warning(f"Created the first site_admin '{user.name}'")
                flask.session.clear()
                login_user(user)
                flask.flash(f"Created site admin {user.name}. You can now "
                            "add other users", 'success')
                return flask.redirect(flask.url_for('admin.users'))
        return flask.render_template('setup.html', errors=errors), \
            400 if errors else 200

    @bp.post('/logout')
    def logout():
        logout_user()
        flask.flash("Logged out", 'success')
        return flask.redirect(flask.url_for('index'))

    @bp.route('/profile', methods=['GET', 'POST'])
    def profile():
        if not current_user.is_authenticated:
            if login_disabled():
                return flask.render_template('profile.html', errors={})
            return login_manager.unauthorized()
        errors = {}
        if flask.request.method == 'POST':
            form = flask.request.form
            new = form.get('new_password', '')
            if not current_user.check_password(form.get('current_password')):
                errors['current_password'] = "Wrong password"
            elif new != form.get('confirm_password'):
                errors['confirm_password'] = "The passwords don't match"
            else:
                try:
                    current_user.set_password(new)
                except ValueError as e:
                    errors['new_password'] = str(e)
            if not errors:
                current_user.save()
                # the session id changes with the password
                login_user(current_user._get_current_object())
                flask.flash("Password changed", 'success')
                return flask.redirect(flask.url_for('.profile'))
        return flask.render_template('profile.html', errors=errors), \
            400 if errors else 200

    return bp


def _entered_by() -> Optional[str]:
    """ The name of the logged in user making a change, for `enteredby`: the
    user that submitted the job if this runs in one """
    if (name := jobs.current_user()) is not None:
        return name
    if flask.has_request_context() and current_user.is_authenticated:
        return current_user.name
    return None


def init_app(app: flask.Flask) -> None:
    """ Set up logins for `app`. Call before registering other
    before_request functions, so that login is checked first
    """
    secret = app.config.get('PROXY_AUTH_SECRET')
    if secret is not None and not isinstance(secret, str):
        # FLASK_* values are read as JSON, so 12345 would be a number
        raise ValueError(
            f"PROXY_AUTH_SECRET must be a string, not {secret!r}. Use "
            "secrets.token_urlsafe(32), or put a number-like secret in a "
            "second pair of quotes: FLASK_PROXY_AUTH_SECRET='\"12345\"'")
    login_manager.init_app(app)
    app.register_blueprint(create_auth_blueprint())

    @app.before_request
    def check_view_permission():
        if flask.request.endpoint in PUBLIC_ENDPOINTS:
            return None
        # not in the loader, which also runs for the error page. Anonymous
        # would be wrong for someone the proxy has vouched for
        if (not login_disabled() and not current_user.is_authenticated
                and (name := proxy_user_name()) is not None):
            log.warning("The proxy logged in %r, which has no active account",
                        name)
            flask.abort(403, f"There is no active account named {name!r}. "
                        "A site admin can create one")
        return require(Role.viewer)

    with app.app_context():
        if needs_setup():
            log.warning(
                "There is no site_admin yet. Create one at /setup with the "
                f"setup token {get_server_secret(SETUP_TOKEN)}, or with "
                "'bgexplorer-users create NAME --role site_admin'")

    set_user_provider(_entered_by)
    app.add_template_global(needs_setup, 'needs_setup')
    app.add_template_global(has_role, 'has_role')
    app.add_template_global(login_disabled, 'login_disabled')
    app.add_template_global(proxy_auth_enabled, 'proxy_auth_enabled')
