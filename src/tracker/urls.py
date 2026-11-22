"""URL configuration. Routes are added by the increments that build the screens.

``/static/`` is served by WhiteNoise (API-002) and ``/healthz`` by the WSGI wrapper (API-001);
neither is routed here.
"""

from django.urls import URLPattern, URLResolver

urlpatterns: list[URLPattern | URLResolver] = []

handler400 = "tracker.errors.handler400"
handler403 = "tracker.errors.handler403"
handler404 = "tracker.errors.handler404"
handler500 = "tracker.errors.handler500"
