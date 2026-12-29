from collections.abc import Iterator
from functools import lru_cache
from typing import Literal

from sqlalchemy import URL, Connection, Engine, create_engine

from app.core.config.settings import get_settings
from app.core.database import tras_confirmar
from app.core.database.entidad import instalar_contexto

DbName = Literal["cooperativa", "seguridad"]


@lru_cache
def get_engine(db: DbName) -> Engine:
    url = URL.create(
        "mssql+pyodbc",
        query={"odbc_connect": get_settings().odbc_connection_string(db)},
    )
    engine = create_engine(url, pool_pre_ping=True)
    instalar_contexto(engine)
    tras_confirmar.instalar(engine)
    return engine


def cooperativa() -> Iterator[Connection]:
    """Dependencia FastAPI: una conexión a CooperativaDB por request."""
    with get_engine("cooperativa").connect() as conn:
        yield conn


def seguridad() -> Iterator[Connection]:
    """Dependencia FastAPI: una conexión a SeguridadDB por request."""
    with get_engine("seguridad").connect() as conn:
        yield conn
