"""Gunicorn configuration (MOD-001, ADR-001, PF-004).

gthread workers, 2 processes x 4 threads, access log off (only the proxy keeps an access log),
``forwarded-allow-ips`` is the proxy address only. Errors go to stderr as gunicorn writes them;
application logging is the JSON configuration of ``tracker.settings_base``.
"""

import os

bind = os.environ.get("GUNICORN_BIND", "0.0.0.0:8000")  # noqa: S104 - container network only
worker_class = "gthread"
workers = 2
threads = 4
timeout = 60
graceful_timeout = 30
max_requests = 1000
max_requests_jitter = 100
accesslog = None
errorlog = "-"
loglevel = "warning"
forwarded_allow_ips = os.environ.get("PROXY_ADDRESS", "127.0.0.1")
# THR-035 / SEC-067 / ST-010: a header name with an underscore (X_Forwarded_For) must never
# reach the app as HTTP_X_FORWARDED_FOR. gunicorn 27.0.1 `header_map` accepts drop, refuse and
# dangerous; "drop" is the default, pinned here so a change of default cannot reopen it. "drop"
# discards such headers silently; "refuse" would answer 400; "dangerous" maps them onto the
# hyphen form.
header_map = "drop"
# The worker heartbeat file lives in tmpfs, not in the read-only root file system.
worker_tmp_dir = "/dev/shm"  # noqa: S108  # nosec B108
