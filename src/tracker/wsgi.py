"""WSGI entry point: Django wrapped by the ``/healthz`` responder (API-001, MOD-001)."""

import os

from django.core.wsgi import get_wsgi_application

from tracker.healthz import HealthzMiddleware

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tracker.settings")

application = HealthzMiddleware(get_wsgi_application())
