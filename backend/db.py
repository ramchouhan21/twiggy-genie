"""Database configuration for the Twiggy Genie backend."""

import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR / ".env")

# On Windows, use psycopg's pure Python implementation with PostgreSQL's
# installed libpq.dll. This avoids depending on a separately bundled DLL.
if sys.platform == "win32":
    pg_root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PostgreSQL"
    pg_bins = sorted(
        (path / "bin" for path in pg_root.glob("*") if (path / "bin" / "libpq.dll").is_file()),
        reverse=True,
    )
    if pg_bins:
        os.environ["PATH"] = str(pg_bins[0]) + os.pathsep + os.environ.get("PATH", "")
    os.environ.setdefault("PSYCOPG_IMPL", "python")

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set. Copy backend/.env.example to backend/.env "
        "and configure the local twiggy_genie PostgreSQL credentials."
    )
DATABASE_URL_PARSED = make_url(DATABASE_URL)
if DATABASE_URL_PARSED.get_backend_name() != "postgresql":
    raise RuntimeError("DATABASE_URL must use PostgreSQL.")
if DATABASE_URL_PARSED.database != "twiggy_genie":
    raise RuntimeError("DATABASE_URL must target the dedicated twiggy_genie database.")


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def ensure_schema() -> None:
    """Create new app tables and migrate the cart version column in place."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("carts")}
        if "version" not in columns:
            connection.execute(
                text("ALTER TABLE carts ADD COLUMN version INTEGER NOT NULL DEFAULT 0")
            )
