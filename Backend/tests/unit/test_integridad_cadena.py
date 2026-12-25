"""Detección de rupturas de la cadena de la bitácora, con el SQL real de integridad.py
ejecutado en SQLite en memoria (fn_HashRegistro se reemplaza por SHA-256 de Python)."""

import hashlib
import sqlite3

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.core.database.entidad import ENTIDAD_SQL
from app.core.tareas import registro
from app.modules.auditoria import integridad

COLUMNAS = [
    "IdEvento",
    "CodigoEvento",
    "NombreAccion",
    "FechaHoraUTC",
    "FechaHora",
    "UsuarioID",
    "TablaAfectada",
    "IDRegistro",
    "DireccionIP",
    "Descripcion",
    "Resultado",
    "RolesWorkOS",
    "IdAgencia",
    "IdSesion",
    "Canal",
    "IdCorrelacion",
    "TipoObjetivo",
    "IdObjetivo",
    "Cambios",
    "FormatoAnterior",
]


def _hash(*campos) -> str:
    return hashlib.sha256("|".join(map(str, campos)).encode()).hexdigest()


def _sqlite(sql: str):
    return text(
        sql.replace(ENTIDAD_SQL, "1")
        .replace("Auditoria.AuditoriaArchivo", "archivo")
        .replace("Auditoria.Auditoria", "bitacora")
        .replace("Auditoria.VerificacionIntegridad", "verificacion")
        .replace("Auditoria.fn_HashRegistro", "fn_hash")
    )


@pytest.fixture
def conn(monkeypatch):
    def conectar():
        c = sqlite3.connect(":memory:", check_same_thread=False)
        c.create_function("fn_hash", 22, _hash)
        return c

    motor = create_engine("sqlite://", creator=conectar, poolclass=StaticPool)
    monkeypatch.setattr(
        integridad, "_PRIMERA_ROTA", _sqlite(integridad._PRIMERA_ROTA.text)
    )
    monkeypatch.setattr(integridad, "_ANCLA_ROTA", _sqlite(integridad._ANCLA_ROTA.text))
    with motor.begin() as c:
        for tabla in ("bitacora", "archivo"):
            c.execute(
                text(
                    f"CREATE TABLE {tabla} (Secuencia int, HashAnterior text, Hash text, {', '.join(COLUMNAS)}, IdEntidad int)"
                )
            )
        c.execute(
            text(
                "CREATE TABLE verificacion (SecuenciaHasta int, Resultado text, HashHasta text, IdEntidad int)"
            )
        )
        anterior = None
        for n in range(1, 6):
            fila = {k: f"{k}{n}" for k in COLUMNAS}
            h = _hash(n, anterior, *fila.values())
            c.execute(
                text(
                    f"INSERT INTO bitacora VALUES (:n, :ant, :h, {', '.join(':' + k for k in COLUMNAS)}, 1)"
                ),
                {"n": n, "ant": anterior, "h": h, **fila},
            )
            anterior = h
        yield c


def _primera(c):
    return integridad.primera_rota(c, 1, 5)


def test_cadena_integra_no_se_marca(conn):
    assert _primera(conn) is None


def test_alteracion_detectada(conn):
    conn.execute(text("UPDATE bitacora SET Descripcion = 'otra' WHERE Secuencia = 3"))
    assert _primera(conn) == 3


def test_borrado_en_medio_deja_hueco(conn):
    conn.execute(text("DELETE FROM bitacora WHERE Secuencia = 3"))
    assert _primera(conn) == 3


def test_borrado_del_final_lo_detecta_el_ancla(conn):
    conn.execute(
        text(
            "INSERT INTO verificacion VALUES (5, 'Integra', (SELECT Hash FROM bitacora WHERE Secuencia = 5), 1)"
        )
    )
    conn.execute(text("DELETE FROM bitacora WHERE Secuencia = 5"))
    assert _primera(conn) == 5


def test_la_cadena_de_otra_entidad_no_se_mezcla(conn):
    conn.execute(
        text("INSERT INTO bitacora (Secuencia, Hash, IdEntidad) VALUES (3, 'ajeno', 2)")
    )
    assert _primera(conn) is None


def test_atm06_apagada_no_cuenta_trabajo(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "app.core.config.settings.get_settings",
        lambda: SimpleNamespace(atm_pin_recovery_enabled=False),
    )
    conteo = registro._atm06_recuperacion()
    assert (conteo.procesados, conteo.errores) == (0, 0)
