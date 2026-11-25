"""State ``user_account.updated_at`` ``ON UPDATE`` as its own ``RunSQL`` with reverse SQL (DC-020).

``accounts.0001_initial`` (shipped in INC-02) already creates the column with
``ON UPDATE CURRENT_TIMESTAMP(6)`` inside ``CREATE TABLE``, so the forward SQL here changes
nothing on a database built by 0001. It exists so that the setting has a ``RunSQL`` operation
with reverse SQL (the plain ``DEFAULT CURRENT_TIMESTAMP(6)``), which TC-344 runs backwards and
forwards (data design, Migrations table). 0001 is not edited: it has run in CI.

Reverse removes ``ON UPDATE``; the restore detector (SD-03) then no longer sees account changes,
so nothing may run reverse while a restore is pending.
"""

from django.db import migrations

SET_ON_UPDATE = (
    "ALTER TABLE `user_account` MODIFY `updated_at` DATETIME(6) NOT NULL "
    "DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"
)
UNSET_ON_UPDATE = (
    "ALTER TABLE `user_account` MODIFY `updated_at` DATETIME(6) NOT NULL "
    "DEFAULT CURRENT_TIMESTAMP(6)"
)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_recovery_code_pending_login")]

    operations = [migrations.RunSQL([SET_ON_UPDATE], [UNSET_ON_UPDATE])]
