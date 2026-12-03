""" Site administration pages, for site_admin users only """
import io
import flask
from bson import ObjectId
from mongoengine.errors import ValidationError, NotUniqueError
from werkzeug.datastructures import MultiDict
from ..versioning import control as vc
from ..jobs import models as job_models
from ..versioning import maintenance
from ..jobs import maintenance as job_maintenance
from ..models.sourceterm import clear_calculation_cache
from ..models.schema import SchemaError, check_schema, ensure_schema
from ..models.settings import ApplicationSettings, get_application_settings
from ..models.users import User, is_last_site_admin
from .api import validation_fields, check_editable
from . import jobs as appjobs
from .forms import update_object
from .auth import require, Role, proxy_auth_enabled

# form fields the site settings editor may change; the logo is uploaded
APP_SETTINGS_FIELDS = ('org_name', 'org_url', 'allow_anon_view')
MAX_LOGO_SIZE = 1024 * 1024


def create_admin_blueprint() -> flask.Blueprint:
    bp = flask.Blueprint('admin', __name__)

    @bp.before_request
    def check_role():
        # the logo is shown on every page, including the login page
        if flask.request.endpoint != 'admin.logo':
            return require(Role.site_admin)
        return None

    @bp.get('/')
    def index():
        return flask.render_template('admin_index.html')

    @bp.route('/settings', methods=['GET', 'POST'])
    def settings():
        app_settings = get_application_settings()
        errors = {}
        if flask.request.method == 'POST':
            form = flask.request.form
            update_object(app_settings,
                          MultiDict([(k, v) for k, v in form.items(multi=True)
                                     if k in APP_SETTINGS_FIELDS]),
                          errors=errors)
            logo = flask.request.files.get('org_logo')
            if 'remove_logo' in form:
                app_settings.org_logo = None
            elif logo and logo.filename:
                data = logo.read()
                if len(data) > MAX_LOGO_SIZE:
                    errors['org_logo'] = "The logo must be smaller than 1 MB"
                elif not (logo.mimetype or '').startswith('image/'):
                    errors['org_logo'] = "The logo must be an image"
                else:
                    app_settings.org_logo = data
            if not errors:
                try:
                    app_settings.save()
                except ValidationError as e:
                    errors = validation_fields(e)
                else:
                    flask.flash("Site settings saved", 'success')
                    return flask.redirect(flask.url_for('.settings'))
        return flask.render_template('admin_settings.html',
                                     app_settings=app_settings,
                                     errors=errors), 400 if errors else 200

    @bp.get('/logo')
    def logo():
        app_settings = ApplicationSettings.objects.only('org_logo').first()
        if not app_settings or not app_settings.org_logo:
            flask.abort(404)
        data = app_settings.org_logo
        mimetype = 'image/svg+xml' if data.lstrip()[:1] == b'<' else None
        return flask.send_file(io.BytesIO(data),
                               mimetype=mimetype or _image_type(data))

    @bp.get('/maintenance')
    def maintenance_page():
        try:
            schema_report = check_schema()
        except SchemaError as e:
            flask.flash(str(e), 'danger')
            schema_report = None
        return flask.render_template('admin_maintenance.html',
                                     schema_report=schema_report,
                                     stats=maintenance.database_stats(),
                                     orphans=maintenance.find_orphans(),
                                     locks=maintenance.find_locks(),
                                     jobs=job_maintenance.find_jobs(limit=50),
                                     versions=vc.list_versions())

    @bp.post('/maintenance/clear-cache')
    def clear_cache():
        clear_calculation_cache()
        flask.flash("Cleared the calculation cache", 'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

    @bp.post('/maintenance/schema')
    def sync_schema():
        try:
            report = ensure_schema()
        except SchemaError as e:
            flask.flash(str(e), 'danger')
        else:
            flask.flash(f"Indexes are up to date: {len(report.created)} "
                        f"created, {len(report.replaced)} replaced, "
                        f"{len(report.dropped)} dropped", 'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

    @bp.post('/maintenance/rebuild')
    def rebuild():
        version = flask.request.form.get('version', '')
        if not vc.version_exists(version):
            flask.abort(404, f"No version '{version}'")
        check_editable(version)
        return appjobs.submit_and_redirect(
            'rebuild', {'version': version}, version,
            flask.url_for('.maintenance_page'))

    def job_or_404(job_id):
        job = job_models.get(job_id)
        if job is None:
            flask.abort(404, "There is no such job")
        return job

    @bp.post('/jobs/<job_id>/cancel')
    def cancel_job(job_id):
        job = job_or_404(job_id)
        outcome = job_maintenance.cancel_job(job.id)
        if outcome == 'cancelled':
            flask.flash(f"Cancelled {job.label}", 'success')
        elif outcome == 'requested':
            flask.flash(f"Asked {job.label} to stop at its next safe point",
                        'success')
        else:
            flask.flash(f"{job.label} had already ended", 'warning')
        return flask.redirect(flask.url_for('.maintenance_page') + '#jobs')

    @bp.post('/jobs/<job_id>/abandon')
    def abandon_job(job_id):
        job = job_or_404(job_id)
        if job_maintenance.abandon_job(job.id):
            flask.flash(f"{job.label} was abandoned. Whatever was running it "
                        "may still be at work, and any version lock it holds "
                        "stays until cleared below", 'warning')
        else:
            flask.flash(f"{job.label} is not running", 'warning')
        return flask.redirect(flask.url_for('.maintenance_page') + '#jobs')

    @bp.post('/jobs/clear')
    def clear_jobs():
        cleared = job_maintenance.clear_jobs(
            files_dir=flask.current_app.config['JOBS_FILES_DIR'])
        flask.flash(f"Removed {len(cleared)} finished job(s)", 'success')
        return flask.redirect(flask.url_for('.maintenance_page') + '#jobs')

    @bp.post('/maintenance/clear-locks')
    def clear_locks():
        expired_only = flask.request.form.get('expired_only') == 'true'
        version = flask.request.form.get('version')
        cleared = maintenance.clear_locks([version] if version else None,
                                          expired_only=expired_only)
        flask.flash(f"Cleared {len(cleared)} lock(s)", 'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

    @bp.post('/maintenance/delete-orphans')
    def delete_orphans():
        count = maintenance.delete_orphans()
        clear_calculation_cache()
        flask.flash(f"Removed or fixed {count} orphaned documents", 'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

    @bp.get('/users')
    def users():
        return flask.render_template('admin_users.html',
                                     users=User.objects, roles=list(Role))

    @bp.route('/users/new', methods=['GET', 'POST'])
    def new_user():
        return _edit_user(User())

    @bp.route('/users/<userid>', methods=['GET', 'POST'])
    def edit_user(userid):
        user = (User.objects(id=userid).first()
                if ObjectId.is_valid(userid) else None)
        if user is None:
            flask.abort(404, f"No user with id {userid}")
        return _edit_user(user)

    return bp


def _edit_user(user: User):
    """ Show and handle the form to create or change `user` """
    errors = {}
    if flask.request.method == 'POST':
        errors = _update_user(user, flask.request.form)
        if not errors:
            flask.flash(f"Saved user '{user.name}'", 'success')
            return flask.redirect(flask.url_for('.users'))
    return flask.render_template('admin_user.html', user=user,
                                 roles=list(Role), errors=errors), \
        400 if errors else 200


def _update_user(user: User, form) -> dict:
    """ Update `user` from `form`, and save it if there are no errors.
    Returns the errors, keyed by field name
    """
    errors = {}
    isnew = user.pk is None
    if isnew:
        user.name = form.get('name', '').strip()
        if not user.name:
            errors['name'] = "A name is required"
    try:
        role = Role[form.get('role', '')]
    except KeyError:
        errors['role'] = "Unknown role"
        role = user.role
    active = isnew or 'active' in form
    if (not isnew and is_last_site_admin(user)
            and (role is not Role.site_admin or not active)):
        errors['role'] = ("This is the last active site_admin, so can't be "
                          "changed or deactivated")
    user.role = role
    user.active = active
    password = form.get('password', '')
    if not proxy_auth_enabled() and (password or isnew):
        try:
            user.set_password(password)
        except ValueError as e:
            errors['password'] = str(e)
    if not errors:
        try:
            user.save()
        except NotUniqueError:
            errors['name'] = f"There is already a user named '{user.name}'"
        except ValidationError as e:
            errors.update(validation_fields(e))
    return errors


def _image_type(data: bytes) -> str:
    """ Guess an image mimetype from its first bytes """
    for magic, mimetype in ((b'\x89PNG', 'image/png'),
                            (b'\xff\xd8', 'image/jpeg'),
                            (b'GIF8', 'image/gif'),
                            (b'RIFF', 'image/webp')):
        if data.startswith(magic):
            return mimetype
    return 'application/octet-stream'
