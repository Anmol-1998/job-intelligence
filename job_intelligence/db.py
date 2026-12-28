from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from job_intelligence.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
# With log_sql every query is written to the log, but never the values sent with it.
engine = create_engine(settings.database_url, pool_pre_ping=True, echo=settings.log_sql,
    hide_parameters=settings.log_sql)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session

