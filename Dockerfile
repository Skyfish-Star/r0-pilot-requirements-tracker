# One multi-stage Dockerfile for the three images of the project (CD-03, MOD-015, ADR-011):
#   --target app        the web app, the migrate step, the maintenance job and the operator commands
#   --target imgworker  the isolated image worker, the only image that contains Pillow (ADR-015)
#   --target backup     the backup job (mariadb client, age, minisign, supercronic)
# Build on the workstation for the NAS (ADR-014, AD-16). The build context is the folder src, so that
# nothing outside it (history, work documents, tests, secrets) can reach an image layer:
#   docker build --platform linux/amd64 --target <target> -f Dockerfile -t <name> src
# Every base image is pinned by tag and digest. Every download is pinned to a version and checked
# against a SHA-256 value (ADD --checksum). Python packages come from the hashed lock files
# (src/deploy/lock, written by src/deploy/make_lock.py) with pip --require-hashes.

# ---------------------------------------------------------------------------------------------
FROM python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python-base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=UTC

# Security upgrade of linux-pam (CVE-2025-6020, HIGH, directory traversal; D-13; user decision VD-12;
# Debian advisory DLA-4941-1). The pinned base digest carries 1.5.2-6+deb12u2, an incomplete fix, and
# no newer python:3.13 image has deb12u3. All four packages are pinned to the exact fixed version from
# bookworm-security, so DL3008 does not apply. Remove this RUN when the pinned base digest carries
# deb12u3 or later.
# Also libzstd1 (CVE-2026-124851, HIGH, information disclosure; D-18; user decision VD-18): the base
# digest carries 1.5.4+dfsg2-5, fixed in 1.5.4+dfsg2-5+deb12u1. Pinned the same way; remove it from
# this RUN once the pinned base digest carries deb12u1 or later.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpam0g=1.5.2-6+deb12u3 \
        libpam-modules=1.5.2-6+deb12u3 \
        libpam-modules-bin=1.5.2-6+deb12u3 \
        libpam-runtime=1.5.2-6+deb12u3 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 \
    && rm -rf /var/lib/apt/lists/*

# ---------------------------------------------------------------------------------------------
# Compiler stage: builds mysqlclient (source archive only) so no compiler reaches the final images.
FROM python-base AS build-app
# DL3008 is ignored on the three unpinned apt-get lines of this file (the pinned pam and zstd
# upgrade in python-base needs no ignore): Debian and Ubuntu package versions are not pinned,
# because the base image digest fixes the package index of the release and the monthly rebuild (SEC-063)
# takes the fixes the distribution ships. A pinned version would break the build
# as soon as the archive drops it, and would keep a known-vulnerable package.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential pkg-config libmariadb-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
COPY deploy/lock/app.txt /tmp/lock/app.txt
RUN /opt/venv/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/lock/app.txt

# Pillow arrives as a wheel, so this stage needs no compiler.
FROM python-base AS build-worker
RUN python -m venv /opt/venv
COPY deploy/lock/worker.txt /tmp/lock/worker.txt
RUN /opt/venv/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/lock/worker.txt

# age 1.3.2 built from source with a Go release that has the standard library fixes the scan asks
# for (the published age binaries are built with Go 1.27.0, CD-18). go install takes the module at
# the fixed version and checks every module against the Go checksum database (go.sum). Static, no cgo.
# Image digest: Docker Hub, library/golang, tag 1.27.4-bookworm, index digest read on 2026-11-25.
FROM golang:1.27.4-bookworm@sha256:ce59b41415e2524ae99926fe1f37ce48ba8c194dcbd2a56a65436cdcefa2bd34 AS build-age
ENV CGO_ENABLED=0 GOTOOLCHAIN=local GOBIN=/out/bin GOFLAGS=-trimpath
RUN go install filippo.io/age/cmd/age@v1.3.2 && go install filippo.io/age/cmd/age-keygen@v1.3.2

# Download stage for the backup image: version-pinned, checksum-checked, nothing else is kept.
FROM python-base AS fetch-tools
ADD --checksum=sha256:9a599b48ba6eb7b1e80f12f36b94ceca7c00b7a5173c95c3efc88d9822957e73 \
    https://github.com/jedisct1/minisign/releases/download/0.12/minisign-0.12-linux.tar.gz /tmp/minisign.tar.gz
ADD --checksum=sha256:cc232108374e8e2b537045f2d5eaa1229f619db314c3ba6a14d38b35dc0aa123 --chmod=0755 \
    https://github.com/aptible/supercronic/releases/download/v0.2.51/supercronic-linux-amd64 /out/bin/supercronic
RUN mkdir -p /out/bin \
    && tar -xzf /tmp/minisign.tar.gz -C /out/bin --strip-components=2 minisign-linux/x86_64/minisign \
    && chmod 0755 /out/bin/minisign

# ---------------------------------------------------------------------------------------------
# app: gunicorn (default command), migrate, maintenance (supercronic) and operator commands.
# No Pillow in this image (ADR-015): its lock file has no Pillow and the worker code is not
# imported here except for the socket protocol constants.
FROM python-base AS app
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=fetch-tools /out/bin/supercronic /usr/local/bin/supercronic
COPY --from=build-app /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    HOME=/tmp \
    DJANGO_SETTINGS_MODULE=tracker.settings
WORKDIR /app/src
# Only what the web process, the maintenance jobs and the operator commands run (SR-006, SEC-054):
# the Django project and its apps, manage.py and the gunicorn settings. The rest of deploy/
# (make_secrets.sh, backup_job.py, restore_verify.py, verify_release.py, make_lock.py, the lock
# files, the Caddyfile, configuration.md) is not copied; the shell scripts and the probes below
# are copied one by one.
COPY manage.py /app/src/manage.py
COPY accounts/ /app/src/accounts/
COPY attachments/ /app/src/attachments/
COPY audit/ /app/src/audit/
COPY imgworker/ /app/src/imgworker/
COPY items/ /app/src/items/
COPY maintenance/ /app/src/maintenance/
COPY opsmgmt/ /app/src/opsmgmt/
COPY policy/ /app/src/policy/
COPY privacy/ /app/src/privacy/
COPY sessions_app/ /app/src/sessions_app/
COPY static_client/ /app/src/static_client/
COPY tracker/ /app/src/tracker/
COPY usermgmt/ /app/src/usermgmt/
COPY deploy/gunicorn.conf.py /app/src/deploy/gunicorn.conf.py
COPY --chmod=0755 deploy/entrypoint.sh deploy/volinit.sh deploy/maintenance-start.sh \
    deploy/maintenance-run.sh /deploy/
COPY deploy/healthcheck.py deploy/proccheck.py /deploy/
COPY deploy/maintenance.crontab /deploy/maintenance.crontab
# Static files for WhiteNoise are collected at build time (API-002). The migrate settings need a
# database password file only to be imported; collectstatic does not connect, so a placeholder
# file that is deleted in the same step is enough.
# Nothing at run time installs packages, so pip, setuptools and the bundled wheels of ensurepip are
# removed from the virtual environment and from the base interpreter (they carry vendored copies of
# libraries, such as urllib3 and msgpack, that the vulnerability scan reports). One RUN (DL3059).
RUN printf 'build-placeholder' > /tmp/build-db-password \
    && DJANGO_SETTINGS_MODULE=tracker.settings_migrate DB_MIGRATE_PASSWORD_FILE=/tmp/build-db-password \
       python manage.py collectstatic --noinput \
    && rm -f /tmp/build-db-password \
    && python -m compileall -q /app/src \
    && rm -rf /opt/venv/lib/python3.13/site-packages/pip /opt/venv/lib/python3.13/site-packages/pip-* \
        /opt/venv/lib/python3.13/site-packages/setuptools /opt/venv/lib/python3.13/site-packages/setuptools-* \
        /opt/venv/lib/python3.13/site-packages/pkg_resources /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.13 \
        /usr/local/lib/python3.13/site-packages/pip /usr/local/lib/python3.13/site-packages/pip-* \
        /usr/local/lib/python3.13/site-packages/setuptools /usr/local/lib/python3.13/site-packages/setuptools-* \
        /usr/local/lib/python3.13/site-packages/pkg_resources /usr/local/lib/python3.13/site-packages/_distutils_hack \
        /usr/local/lib/python3.13/ensurepip/_bundled /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13
USER 10001:10001
EXPOSE 8000
CMD ["gunicorn", "--config", "deploy/gunicorn.conf.py", "tracker.wsgi:application"]

# ---------------------------------------------------------------------------------------------
# imgworker: no network, no secrets, no database (ADR-015). Only the worker package is copied.
FROM python-base AS imgworker
COPY --from=build-worker /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    HOME=/tmp \
    IMGWORKER_SOCKET=/imgsock/imgworker.sock
WORKDIR /app
COPY imgworker/ /app/imgworker/
COPY --chmod=0755 deploy/entrypoint.sh /deploy/entrypoint.sh
# See the app stage: no pip, setuptools or bundled wheels at run time. One RUN (DL3059).
RUN python -m compileall -q /app \
    && rm -rf /opt/venv/lib/python3.13/site-packages/pip /opt/venv/lib/python3.13/site-packages/pip-* \
        /opt/venv/lib/python3.13/site-packages/setuptools /opt/venv/lib/python3.13/site-packages/setuptools-* \
        /opt/venv/lib/python3.13/site-packages/pkg_resources /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.13 \
        /usr/local/lib/python3.13/site-packages/pip /usr/local/lib/python3.13/site-packages/pip-* \
        /usr/local/lib/python3.13/site-packages/setuptools /usr/local/lib/python3.13/site-packages/setuptools-* \
        /usr/local/lib/python3.13/site-packages/pkg_resources /usr/local/lib/python3.13/site-packages/_distutils_hack \
        /usr/local/lib/python3.13/ensurepip/_bundled /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13
USER 10002:10002
CMD ["python", "-m", "imgworker", "serve"]

# ---------------------------------------------------------------------------------------------
# backup: the MariaDB image of the same series as the server, so mariadb-dump matches the
# server (ADR-009). Python 3 runs the job; age and minisign come from the fetch stage.
FROM mariadb:11.4.14@sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5 AS backup
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /usr/local/bin/gosu
COPY --from=fetch-tools /out/bin/ /usr/local/bin/
COPY --from=build-age /out/bin/age /out/bin/age-keygen /usr/local/bin/
COPY --chmod=0755 deploy/entrypoint.sh deploy/backup-start.sh /deploy/
COPY deploy/backup_job.py deploy/healthcheck.py deploy/proccheck.py /deploy/
COPY deploy/backup.crontab /deploy/backup.crontab
ENV HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=UTC
USER 10003:10003
ENTRYPOINT ["/deploy/entrypoint.sh"]
CMD ["/deploy/backup-start.sh"]
