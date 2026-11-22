"""TC-340: READ COMMITTED on the app connection; no STATEMENT binary logging (MOD-001, DAT-013).

Needs the MariaDB service, so it runs in CI (CD-01) and is deselected locally with -m "not db".
"""

from __future__ import annotations

import pytest
from django.db import connection


@pytest.mark.tc("TC-340")
@pytest.mark.db
@pytest.mark.django_db
def test_app_connection_reads_committed_and_server_does_not_log_statements() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@transaction_isolation")
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == "READ-COMMITTED"

        cursor.execute("SELECT @@log_bin, @@binlog_format")
        log_bin, binlog_format = cursor.fetchone()
    assert int(log_bin) == 0 or binlog_format != "STATEMENT"
