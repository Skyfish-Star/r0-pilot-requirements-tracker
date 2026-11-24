"""Seed the four priority levels (DAT-003, seed data).

Reference data and the per-level lock rows of the rank service (ADR-004): 1 Critical, 2 High,
3 Medium, 4 Low, so ascending ``id`` is the list order (REQ-011). The mapping is an assumption of
the data design. Not credentials. Reverse deletes the four rows; it fails with the foreign-key
error while items exist, which is correct because ``0001`` is not reversed first.
"""

from typing import Any

from django.db import migrations

LEVELS = ((1, "Critical"), (2, "High"), (3, "Medium"), (4, "Low"))


def insert_levels(apps: Any, schema_editor: Any) -> None:
    level = apps.get_model("items", "PriorityLevel")
    for pk, name in LEVELS:
        level.objects.get_or_create(pk=pk, defaults={"name": name})


def delete_levels(apps: Any, schema_editor: Any) -> None:
    level = apps.get_model("items", "PriorityLevel")
    level.objects.filter(pk__in=[pk for pk, _ in LEVELS]).delete()


class Migration(migrations.Migration):
    dependencies = [("items", "0001_initial")]

    operations = [migrations.RunPython(insert_levels, delete_levels)]
