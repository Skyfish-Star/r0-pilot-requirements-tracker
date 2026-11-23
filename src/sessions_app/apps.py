"""App configuration of the session, CSRF and action-token module (MOD-003)."""

from django.apps import AppConfig


class SessionsAppConfig(AppConfig):
    name = "sessions_app"
    verbose_name = "Sessions and action tokens"
