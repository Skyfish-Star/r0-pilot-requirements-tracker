"""App configuration of the maintenance jobs (MOD-013). The app has no models."""

from django.apps import AppConfig


class MaintenanceConfig(AppConfig):
    name = "maintenance"
    verbose_name = "Maintenance jobs"
