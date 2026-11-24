"""App configuration of the operator commands (MOD-011). INC-13 adds the restore-state model."""

from django.apps import AppConfig


class OpsmgmtConfig(AppConfig):
    name = "opsmgmt"
    verbose_name = "Operator commands"
