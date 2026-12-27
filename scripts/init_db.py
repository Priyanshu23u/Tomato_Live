"""
Idempotent local PostgreSQL database initialization script.

1. Loads configuration from .env via app.config.get_settings().
2. Parses DATABASE_SYNC_URL safely (preserving special characters in credentials).
3. Connects to the maintenance database ('postgres') and creates the target database
   if it does not already exist (with autocommit and concurrent-creation handling).
4. Checks for unmanaged existing tables before running Alembic migrations.
5. Runs `alembic upgrade head` and verifies revision, tables, indexes, and constraints.
"""

import sys
from pathlib import Path

import psycopg2
from psycopg2 import errors, sql
from sqlalchemy.engine import make_url

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings  # noqa: E402

REQUIRED_TABLES = (
    "users",
    "restaurants",
    "riders",
    "orders",
    "dispatch_offers",
    "order_assignments",
    "idempotency_records",
    "outbox_events",
)
REQUIRED_INDEXES = (
    "uq_active_order_assignment",
    "uq_pending_offer_per_order",
)
REQUIRED_CONSTRAINTS = ("ck_rider_active_within_capacity",)


def _connect_pg(
    *,
    host: str,
    port: int,
    user: str,
    password: str | None,
    dbname: str,
    sslmode: str | None = None,
):
    kwargs: dict = {
        "host": host,
        "port": port,
        "user": user,
        "dbname": dbname,
    }
    if password is not None:
        kwargs["password"] = password
    if sslmode:
        kwargs["sslmode"] = sslmode
    return psycopg2.connect(**kwargs)


def main() -> int:
    settings = get_settings()
    url = make_url(settings.DATABASE_SYNC_URL)

    if not url.drivername.startswith("postgresql"):
        print(f"ERROR: Unsupported database driver '{url.drivername}'. Expected PostgreSQL.")
        return 1

    target_db = url.database
    if not target_db:
        print("ERROR: Target database name is missing in DATABASE_SYNC_URL.")
        return 1

    host = url.host or "localhost"
    port = url.port or 5432
    user = url.username or "postgres"
    password = url.password
    sslmode = url.query.get("sslmode") or ("require" if settings.DB_SSL_REQUIRED else None)

    print(f"Checking PostgreSQL server at {host}:{port} (target database: '{target_db}')...")

    # Step 1: Connect to maintenance database and ensure target database exists
    try:
        maint_conn = _connect_pg(
            host=host,
            port=port,
            user=user,
            password=password,
            dbname="postgres",
            sslmode=sslmode,
        )
    except psycopg2.Error as exc:
        print(f"ERROR: Could not connect to PostgreSQL maintenance database at {host}:{port}.")
        print(f"Detail: {exc.__class__.__name__}: {str(exc).strip()}")
        print(
            "Check that PostgreSQL is running and DATABASE_URL / DATABASE_SYNC_URL "
            "in .env are valid."
        )
        return 1

    maint_conn.autocommit = True
    try:
        with maint_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
            exists = cur.fetchone() is not None
            if exists:
                print(f"Database '{target_db}' already exists; preserving existing data.")
            else:
                try:
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db)))
                    print(f"Created database '{target_db}'.")
                except errors.DuplicateDatabase:
                    print(f"Database '{target_db}' was created concurrently; continuing.")
                except errors.InsufficientPrivilege as exc:
                    print(f"ERROR: Insufficient privilege to create database '{target_db}': {exc}")
                    return 1
    finally:
        maint_conn.close()

    # Step 2: Check for unmanaged tables before running Alembic
    target_conn = _connect_pg(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=target_db,
        sslmode=sslmode,
    )
    try:
        with target_conn.cursor() as cur:
            cur.execute(
                """
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                """
            )
            existing_tables = {row[0] for row in cur.fetchall()}
    finally:
        target_conn.close()

    if existing_tables and "alembic_version" not in existing_tables:
        print(
            f"ERROR: Database '{target_db}' contains existing public tables "
            f"({sorted(existing_tables)}) without 'alembic_version'. "
            "Refusing to overwrite or blindly stamp an unmanaged schema."
        )
        return 1

    # Step 3: Run Alembic migrations
    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", settings.DATABASE_SYNC_URL.replace("%", "%%"))

    expected_head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
    print(f"Running Alembic migrations to head ({expected_head})...")
    command.upgrade(alembic_cfg, "head")

    # Step 4: Verify revision, tables, partial unique indexes, and check constraints
    verify_conn = _connect_pg(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=target_db,
        sslmode=sslmode,
    )
    try:
        with verify_conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version")
            rev_row = cur.fetchone()
            actual_rev = rev_row[0] if rev_row else None
            if actual_rev != expected_head:
                print(
                    f"ERROR: Migration revision mismatch: expected '{expected_head}', "
                    f"got '{actual_rev}'."
                )
                return 1

            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            tables = {row[0] for row in cur.fetchall()}
            missing_tables = [t for t in REQUIRED_TABLES if t not in tables]
            if missing_tables:
                print(f"ERROR: Missing required tables: {missing_tables}")
                return 1

            cur.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
            indexes = {row[0] for row in cur.fetchall()}
            missing_indexes = [idx for idx in REQUIRED_INDEXES if idx not in indexes]
            if missing_indexes:
                print(f"ERROR: Missing required indexes: {missing_indexes}")
                return 1

            cur.execute(
                """
                SELECT conname
                FROM pg_constraint
                WHERE connamespace = 'public'::regnamespace
                """
            )
            constraints = {row[0] for row in cur.fetchall()}
            missing_constraints = [c for c in REQUIRED_CONSTRAINTS if c not in constraints]
            if missing_constraints:
                print(f"ERROR: Missing required constraints: {missing_constraints}")
                return 1
    finally:
        verify_conn.close()

    print(
        f"SUCCESS: Database '{target_db}' initialized at revision '{expected_head}' "
        f"({len(REQUIRED_TABLES)} tables, {len(REQUIRED_INDEXES)} partial unique indexes, "
        f"{len(REQUIRED_CONSTRAINTS)} check constraints verified)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
