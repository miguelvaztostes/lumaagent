"""Database construction and transaction-scoped tenant identity."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker


def build_engine(database_url: str) -> Engine:
    """Create a pooled PostgreSQL engine with stale-connection detection."""
    return create_engine(database_url, pool_pre_ping=True)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create sessions that keep domain objects usable after commit."""
    return sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


@contextmanager
def tenant_transaction(
    factory: sessionmaker[Session],
    tenant_id: UUID,
) -> Iterator[Session]:
    """Open a transaction whose PostgreSQL RLS identity fails closed outside its scope."""
    with factory() as session, session.begin():
        session.execute(
            text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )
        yield session
