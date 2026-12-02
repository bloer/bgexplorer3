---
title: Administration
nav_order: 10
---

# Administration
{: .no_toc }

1. TOC
{:toc}

## Users and roles

The server has local user accounts. There is no self-registration and no
password reset by email: site admins manage all accounts.
**Avoid password reuse**. I have attempted to follow best-practices for
storing hashed passwords, but you should assume security is minimal at best.

Each user has one role, and each role can do everything the ones before it can:

| Role | Can |
|------|-----|
| `viewer` | read everything. Only needed when anonymous viewing is off |
| `editor` | edit documents; create, edit, merge and delete branches; import |
| `admin` | also create tags (read-only snapshots), and clear version locks |
| `site_admin` | also change the site settings, manage users and run maintenance, on the **Admin** pages |

Anyone can view the models without logging in, unless **allow anon view** is
turned off in the site settings. Users can hange their own password on their
**profile** page.

### Users

**Admin → Users** lists the accounts. **New user** asks for a name, role and
password. Editing a user can change their role, deactivate them, or set a new
password; a new password or deactivation ends their sessions. The last active
site admin can't be demoted or deactivated.

## Site settings

**Admin → Site settings**:

- **Organization name, URL and logo**: the logo (an image under 1 MB) is shown at
  the right of the navigation bar, linked to the URL.
- **Allow anon view**: whether people who aren't logged in can view models.

## Maintenance

**Admin → Maintenance** shows the size of each collection and version, and has:

- **Clear calculation cache**: deletes all stored calculated results. They are
  recalculated when next viewed.
- **Rebuild source terms**: deletes and regenerates all SourceTerms of a
  branch. SourceTerms are normally kept up to date automatically; use this if
  they look wrong.
- **Locks**: lists the locked versions and who locked them and why. Locks
  expire a few minutes after their operation last renewed them, so only
  locks left by failed operations stay (those without an expiry always do).
  **Clear expired locks** removes the ones that have run out; **Clear**
  removes any single lock, which is only safe if its operation is no longer
  running.
- **Delete orphans**: removes documents that no version uses, and SourceTerms
  that refer to missing documents. Editing a document that several versions
  share first copies it under a temporary tag; if that is interrupted, the
  copy is listed here and this restores it to its version, or discards it if
  the version still has the document. Copies younger than a minute are left
  alone.
- **Jobs**: lists the [background jobs](#background-jobs) with their status,
  progress and who started them. **Cancel** removes a queued job, or asks a
  running one to stop at its next safe point. **Abandon** gives up on a running
  job that is stuck, so that it no longer holds up the jobs behind it; it
  doesn't stop whatever is running it, and doesn't release the version's lock
  (see Locks). **Clear finished jobs** removes the finished ones, and their
  files; they are removed after `JOBS_KEEP_DAYS` anyway. The same is done by
  [`bgexplorer-jobs`](cli.html#bgexplorer-jobs).

## Spectrum binning

Spectra of the same name share their bins, which the first one sets.
Administrators reset them from a version's settings page, once the spectra are
deleted; see [spectrum binning](settings.html#spectrum-binning).

## Background jobs

Edits that can take minutes on a large model (changing a version's settings,
rebuilding source terms, merging, importing, exporting and deleting a version)
run as background jobs. After submitting one, the browser is taken to a page
that follows its progress, and then to where the edit was made. If the job
finishes within `JOBS_GRACE_SECONDS`, the page isn't shown at all.

Jobs of one version run one at a time in the order they were submitted, and the
ones that rewrite the whole version (rebuild, merge, import, delete) wait for
the others to finish. Jobs of different versions run in parallel, up to
`JOBS_WORKERS` at once.

While a version has jobs that edit it, its pages show a banner saying that
the figures may not include the edits yet, and are calculated from the results
as they were. API responses have the header `X-Bgexplorer-Stale`, see the
[API](api.html#jobs).

A running job renews its lease every few seconds. If the process running it dies,
the lease runs out after `JOBS_LEASE_SECONDS` and the job is marked failed (or
run again, for the jobs that are safe to repeat) the next time a worker looks.

How the jobs are run depends on `JOBS_MODE`:

- `thread`: in threads of the web server's processes. They share the memory
  and the cache of calculated results with the pages, but compete with them
  for the CPU.
- `process`: in separate worker processes started by each web server process.
  They don't slow down the web threads, but they start with no cache and use
  memory of their own.
- `eager`: during the request, with no pool; the setting of the tests.

## Configuration

The server is configured with environment variables and a configuration file.
Any Flask setting can be
given as `FLASK_<NAME>`; values are parsed as JSON where possible, so
`FLASK_LOGIN_DISABLED=true` is a boolean.

| Variable | Default | Meaning |
|----------|---------|---------|
| `FLASK_MONGODB_URI` | `mongodb://127.0.0.1:27017/bgexplorer3_testing` (Docker: `mongodb://mongo:27017/bgexplorer`) | the database |
| `FLASK_SECRET_KEY` | generated | protects login sessions, see below |
| `FLASK_SESSION_COOKIE_SECURE` | `false` | set `true` when users reach the server over https |
| `FLASK_APPLICATION_ROOT` | `/` | the path the server is served at behind a [reverse proxy](#running-behind-a-reverse-proxy), such as `/bgexplorer` |
| `FLASK_PROXY_COUNT` | `0` | how many reverse proxies in front add to `X-Forwarded-Proto` and `X-Forwarded-Host`; `0` trusts neither |
| `FLASK_TRUSTED_HOSTS` | not set | a JSON list of the host names the server answers to, such as `["bge.example.org"]`; other hosts get a 400. Set it behind a proxy |
| `FLASK_LOGIN_DISABLED` | `false` | give everyone every role, e.g. for a server only you can reach |
| `GUNICORN_CMD_ARGS` | `--workers 2 --threads 4 --timeout 120 --access-logfile -` | gunicorn's options, in Docker |
| `BGEXPLORER_PORT` | `8000` | the port Docker Compose publishes |
| `FLASK_JOBS_MODE` | `thread` | how [background jobs](#background-jobs) run: `thread`, `process` or `eager` |
| `FLASK_JOBS_WORKERS` | CPU count, up to 4 | jobs run at once in each server process |
| `FLASK_JOBS_GRACE_SECONDS` | `2.5` | how long a web request waits for its job before the browser is sent to the status page |
| `FLASK_JOBS_API_WAIT_SECONDS` | `100` | how long an API request waits for its job before answering `202` |
| `FLASK_JOBS_LEASE_SECONDS` | `60` | a running job whose lease wasn't renewed for this long is considered dead |
| `FLASK_JOBS_POLL_SECONDS` | `1` | how often idle workers look for new jobs |
| `FLASK_JOBS_PROGRESS_INTERVAL` | `0.5` | the least time between writes of a job's progress |
| `FLASK_JOBS_KEEP_DAYS` | `7` | how long finished jobs are kept |
| `FLASK_JOBS_SHUTDOWN_SECONDS` | `20` | how long to let running jobs finish when the server stops |
| `FLASK_JOBS_FILES_DIR` | `bgexplorer-jobs` in the temporary directory | where uploaded and exported version files wait for their jobs; every server process and worker must reach it, so with several containers it must be a shared volume |

Settings can also be put in a Python file named by `BGEXPLORER_CONFIG`.

### The secret key

The `SECRET_KEY` signs login sessions: anyone who knows it can log in as any
user. If none is configured, the server generates one the first time it starts
and keeps it in the database's `server_secrets` collection. It then stays the
same across restarts and is shared by every worker.

To end everyone's sessions, delete that document (or change the configured
key) and restart.

## Running behind a reverse proxy

Run Background Explorer behind a reverse proxy to handle TLS, or to serve it at
a path such as `/bgexplorer` next to other sites, and set
`FLASK_SESSION_COOKIE_SECURE=true` when users reach it over https. Three more
settings tell the server about the proxy:

- `FLASK_APPLICATION_ROOT`: the path the server is served at, such as
  `/bgexplorer`; the default `/` is the root. Links, redirects and the path of
  the session cookie then start with it, and the server answers only there:
  `/bgexplorer` is redirected to `/bgexplorer/`, and everything else is a 404.
- `FLASK_PROXY_COUNT`: how many reverse proxies in front of the server add to
  the `X-Forwarded-Proto` and `X-Forwarded-Host` headers. The default, `0`,
  trusts neither header.
- `FLASK_TRUSTED_HOSTS`: the host names the server answers to, as a JSON list
  such as `["bge.example.org"]` (quote it in a shell or YAML file); other hosts
  get a 400. Give names only: the port is ignored, and a leading dot, as in
  `.example.org`, includes the subdomains.

The proxy must send these two headers, which the server reads only if
`FLASK_PROXY_COUNT` is above 0:

| Header | Value | Used for |
|--------|-------|----------|
| `X-Forwarded-Proto` | `https` or `http`, as the browser used | the scheme of the redirects the server builds with a full address, and the referrer check of forms posted over https |
| `X-Forwarded-Host` | the host and port the browser used | the host of those redirects, and the `FLASK_TRUSTED_HOSTS` check |

The server ignores `X-Forwarded-For` and `X-Forwarded-Prefix`: it doesn't use
the client's address, and the prefix comes only from `FLASK_APPLICATION_ROOT`.

The nginx and Apache settings and the Compose files below were checked against
those projects' documentation, not run, so try them on a test setup first.

### nginx

Put this in the `server` block of the site, with the address of the server in
place of `web:8000`. `deploy/nginx.conf` is the same, with `listen 80;`:

```nginx
server {
    # listen, server_name and TLS settings as for any site

    # versions are imported by uploading their files, which can be large
    client_max_body_size 1g;

    location /bgexplorer {
        # no path after the address: nginx sends the whole path, prefix and all
        proxy_pass http://web:8000;
        # these two replace what the browser sent, so the server can trust them
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $http_host;
        # the sender's address is added to the end of the list it sent
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        # an API request can wait 100 s for its job; nginx's default is 60 s
        proxy_read_timeout 300s;
    }
}
```

### Apache

Enable `mod_proxy`, `mod_proxy_http` and `mod_headers`, and put this in the
`<VirtualHost>` that serves https, with the address of the server in place of
`host:8000`:

```apache
ProxyPass "/bgexplorer" "http://host:8000/bgexplorer"
ProxyTimeout 300
RequestHeader set X-Forwarded-Proto "https"
```

`mod_proxy` adds `X-Forwarded-For` and `X-Forwarded-Host` itself, the latter
from the `Host` the browser sent, so `ProxyPreserveHost` can stay off.
`ProxyTimeout` can only be set for the whole server or a virtual host, not
inside a `<Location>`.

### Checklist

- **Path**: the proxy must forward it unchanged, `/bgexplorer` included. In
  nginx that means no path after the address in `proxy_pass`; in Apache, the
  same path on both sides of `ProxyPass`.
- **Prefix**: set `FLASK_APPLICATION_ROOT` to that same path, in the
  environment or in the file named by `BGEXPLORER_CONFIG`, so that the job
  workers see it too.
- **Proxy count**: `FLASK_PROXY_COUNT` is the number of proxies that add to the
  two headers. It is 1 for the nginx settings above, even with another proxy in
  front of nginx, because nginx replaces both headers. If that other proxy ends
  TLS:

  - nginx's `$scheme` is then `http`: use `$http_x_forwarded_proto` in its
    place in the `X-Forwarded-Proto` line, to pass the proxy's value on, and
    let only that proxy reach nginx, because nginx then believes the header as
    it arrives.
  - the proxy must send the browser's `Host` on (in Apache,
    `ProxyPreserveHost On`), because nginx copies it into `X-Forwarded-Host`.

- **Host**: `X-Forwarded-Host` must have the host and port the browser used.
  nginx's `$http_host` is the `Host` header as the browser sent it, while
  `$host` leaves out the port. The `Host` nginx sends to the server is
  `$proxy_host`, the address in `proxy_pass`, which the server replaces with
  `X-Forwarded-Host`.
- **Trusted hosts**: set `FLASK_TRUSTED_HOSTS`, because the browser chooses the
  host that ends up in that header.
- **The server's port**: only the proxy should reach it; the Compose setup
  below doesn't publish it. With `FLASK_PROXY_COUNT` set, the server believes
  the forwarded headers of whoever connects to it.
- **Outside the prefix**: the proxy decides what is served there. The server
  itself serves only the prefix.
- **API**: its URLs are under the prefix as well, such as
  `https://bge.example.org/bgexplorer/api/v1/versions`, and so are the `url`
  and `Location` values it returns.
- **Old jobs**: finished jobs from before `FLASK_APPLICATION_ROOT` was set keep
  the links they stored, which lack the prefix and answer 404. Their data is
  intact.
- **Size and timeouts**: nginx answers `413` to request bodies over 1 MB unless
  told otherwise, and the files uploaded to
  [import a version](versions.html#export-and-import) can be larger. `1g` is
  finite on purpose: nginx reads a whole request body before the server checks
  who sent it, so raise it only as far as your imports need. An API request can
  wait up to 100 s for its job (`FLASK_JOBS_API_WAIT_SECONDS`) without a byte
  being sent, while nginx's `proxy_read_timeout` and Apache's `ProxyTimeout`
  are 60 s unless set, so both are 300 above.

### Docker Compose

`compose.proxy.yaml` adds nginx, with `deploy/nginx.conf`, in front of the
server:

```sh
docker compose -f compose.yaml -f compose.proxy.yaml up -d
```

The server is then at `http://localhost:8000/bgexplorer/`; `BGEXPLORER_PORT` is
the port of nginx. The second file sets `FLASK_APPLICATION_ROOT` and
`FLASK_PROXY_COUNT` for `web` and removes the port that `compose.yaml`
publishes for it, so that it can be reached only through nginx. It needs Docker
Compose 2.24.4 or later. To check, look for `ports` under `web` in the merged
file, where there should be none:

```sh
docker compose -f compose.yaml -f compose.proxy.yaml config
```

To set `FLASK_TRUSTED_HOSTS`, add it to the `environment` of `web` in
`compose.proxy.yaml`. This nginx serves plain http: to put a TLS proxy in front
of it, see the checklist.

nginx looks up `web` when it starts, so after `web` is recreated, run
`docker compose restart proxy`.

## Backups

- Export important versions to files, see [Versions](versions.html#export-and-import).
- Back up the whole database with `mongodump`, which also keeps the users and
  site settings. With Docker Compose:

  ```sh
  docker compose exec mongo mongodump --archive --gzip > bgexplorer.archive.gz
  ```
