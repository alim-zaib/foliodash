"""SQLite engine/session factory and table creation."""

from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine

from foliodash.config import Settings


def get_engine(settings: Settings):
    """Create a SQLAlchemy engine for the configured SQLite database."""
    db_path = Path(settings.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{db_path}", echo=False)


def create_all_tables(engine) -> None:
    """Create all tables defined in models.py. Import ensures models are registered."""
    import foliodash.models  # noqa: F401

    SQLModel.metadata.create_all(engine)


def get_session(engine) -> Session:
    """Create a new database session."""
    return Session(engine)
