DEBUG = False
TESTING = False

MONGODB_URI = "mongodb://127.0.0.1:27017/bgexplorer3_testing"
# SECRET_KEY protects login sessions: anyone who knows it can log in as any
# user. If it isn't set, e.g. with the FLASK_SECRET_KEY environment variable,
# a key is generated once and stored in the database.
SECRET_KEY = None
# At start, indexes that no model declares are dropped from the collections
# bgexplorer owns, so that they don't slow writes. Set False to keep them, e.g.
# if you added your own. This only changes what happens at start: the
# maintenance page and `bgexplorer-schema upgrade` still offer to drop them.
SCHEMA_DROP_STALE_INDEXES = True
# static files are cached for a year; their urls change when the file does
SEND_FILE_MAX_AGE_DEFAULT = 31536000
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
# set True when served over https
SESSION_COOKIE_SECURE = False
# where the app is served, like '/bgexplorer' behind a reverse proxy, which
# must forward that path unchanged. Nothing outside it is served
APPLICATION_ROOT = '/'
# how many reverse proxies in front append to X-Forwarded-Proto and -Host; 0
# trusts none. The nginx config in deploy/ replaces both headers, so this is 1
# even behind another proxy; if that one ends https, make nginx forward its
# X-Forwarded-Proto instead of $scheme
PROXY_COUNT = 0
# The reverse proxy can log users in: after it authenticates them, say with
# LDAP, it sends their account name in X-Remote-User and this secret in
# X-Proxy-Secret, replacing both headers of every request. Accounts and roles
# stay here, but passwords aren't used. None or '' logs in with passwords.
# Anyone who can reach the server's port can send the headers, so only the
# proxy may. Must be a string: python -c "import secrets;
# print(secrets.token_urlsafe(32))" makes one
PROXY_AUTH_SECRET = None
# Flask-Login only asks the proxy login who a request is from if the request
# has no remember cookie. This app never sets one, but another Flask-Login
# app on the same host does, as 'remember_token' for the whole host, which
# would turn the proxy login off for its users
REMEMBER_COOKIE_NAME = 'bgexplorer_remember'

# Background jobs: slow edits run as jobs that the web UI and API can watch.
# JOBS_MODE is 'thread' or 'process' (a pool in each server process), or
# 'eager' to run jobs inside the request, which is the default for TESTING.
JOBS_MODE = None
# jobs run at once in each server process; None means the CPU count, up to 4
JOBS_WORKERS = None
# how long a request waits for its job before sending the user to the
# status page
JOBS_GRACE_SECONDS = 2.5
# how long an API request waits for its job before answering 202 Accepted
JOBS_API_WAIT_SECONDS = 100
# a running job whose server hasn't renewed its lease for this long is
# considered dead
JOBS_LEASE_SECONDS = 60
# how often idle workers look for new jobs
JOBS_POLL_SECONDS = 1
# the least time between writes of a job's progress
JOBS_PROGRESS_INTERVAL = 0.5
# how long ended jobs are kept
JOBS_KEEP_DAYS = 7
# how long to let running jobs finish when the server stops
JOBS_SHUTDOWN_SECONDS = 20
# where uploaded and exported version files wait for the jobs that use them,
# which must be a place that every server process and worker can reach. None
# means 'bgexplorer-jobs' in the temporary directory
JOBS_FILES_DIR = None
