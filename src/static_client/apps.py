from django.apps import AppConfig


class StaticClientConfig(AppConfig):  # type: ignore[misc]  # Django ships no mypy-readable types
    name = "static_client"
    default_auto_field = "django.db.models.BigAutoField"
