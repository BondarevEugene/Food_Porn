"""Exercise the new revision with and without historical rate data."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.util import load_python_file

migration = load_python_file(
    str(Path(__file__).resolve().parents[1] / "alembic" / "versions"),
    "20261218_0044_currency_rates.py",
)


@pytest.mark.parametrize("legacy_table", [False, True])
def test_rates_upgrade_preserves_data_across_rollback_and_reapply(legacy_table):
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        if legacy_table:
            conn.exec_driver_sql(
                "CREATE TABLE currency_rates (id INTEGER PRIMARY KEY, date VARCHAR(10) UNIQUE, rate NUMERIC)"
            )
            conn.exec_driver_sql("INSERT INTO currency_rates VALUES (1, '2026-12-18', 43.25)")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert sa.inspect(conn).has_table("currency_rates")
            if not legacy_table:
                conn.exec_driver_sql("INSERT INTO currency_rates (date, rate) VALUES ('2026-12-18', 43.25)")
                assert conn.exec_driver_sql(
                    "SELECT currency_from, currency_to FROM currency_rates"
                ).one() == ("USD", "UAH")
                assert sa.inspect(conn).get_indexes("currency_rates")[0]["unique"]
            migration.downgrade()
            migration.upgrade()
            assert conn.exec_driver_sql("SELECT rate FROM currency_rates").scalar_one() == 43.25
    engine.dispose()
