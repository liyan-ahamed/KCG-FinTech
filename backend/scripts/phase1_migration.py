"""Create an isolated PostgreSQL database, then generate or verify migrations.

Usage: python scripts/phase1_migration.py generate "message"|verify
Never drops databases or records.
"""

import os
import sys

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from alembic import command
from app.core.config import get_settings

TEST_DB = "cashbridge_phase1_test_20261215"


def main() -> None:
    base = make_url(get_settings().database_url.get_secret_value())
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        exists = connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                   {"name": TEST_DB})
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    url = base.set(database=TEST_DB)
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    from app.db.session import get_engine
    get_engine.cache_clear()
    config = Config("alembic.ini")
    if sys.argv[1] == "generate":
        message = sys.argv[2] if len(sys.argv) > 2 else "business schema change"
        command.revision(config, message=message, autogenerate=True)
    elif sys.argv[1] == "verify":
        command.upgrade(config, "head")
        import app.models  # noqa: F401
        from app.db.base import Base
        engine = create_engine(url)
        actual = set(inspect(engine).get_table_names())
        expected = set(Base.metadata.tables)
        if not expected <= actual:
            raise SystemExit(f"Missing tables: {expected - actual}")
        command.check(config)
        print(f"Verified {len(expected)} tables in isolated database {TEST_DB}")
    else:
        raise SystemExit("Expected generate or verify")


if __name__ == "__main__":
    main()
