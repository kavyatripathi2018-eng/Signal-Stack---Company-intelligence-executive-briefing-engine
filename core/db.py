from contextlib import contextmanager
from sqlalchemy import inspect, text
from sqlmodel import SQLModel, Session, create_engine
from core.config import DB_URL
import db.models  # noqa: F401  (registers tables)

engine = create_engine(DB_URL, connect_args={"check_same_thread": False})


def _migrate():
    """Additive migration: add columns that exist on a model but not yet in the SQLite table.
    Keeps existing data; never drops or alters columns."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ctype = col.type.compile(engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                if isinstance(default, bool):
                    default = int(default)
                dflt = "" if default is None else f" DEFAULT {default!r}" if isinstance(default, str) else f" DEFAULT {default}"
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ctype}{dflt}'))


def init_db():
    SQLModel.metadata.create_all(engine)
    _migrate()


@contextmanager
def session():
    with Session(engine, expire_on_commit=False) as s:
        yield s
