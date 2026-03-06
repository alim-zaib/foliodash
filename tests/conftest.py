"""Shared test fixtures and configuration."""

import json
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, create_engine

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


def load_fixture(name: str) -> dict | list:
    """Load a JSON fixture file."""
    with open(FIXTURES_DIR / name) as f:
        return json.load(f)


@pytest.fixture
def in_memory_engine():
    """Create an in-memory SQLite engine with all tables."""
    import foliodash.models  # noqa: F401

    engine = create_engine("sqlite://", echo=False)
    SQLModel.metadata.create_all(engine)
    return engine


@pytest.fixture
def session(in_memory_engine):
    """Create a session for the in-memory database."""
    with Session(in_memory_engine) as session:
        yield session
