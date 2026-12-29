"""PAR-I01: intermediación solo con socios, operaciones autorizadas por segmento y lo
que ve el aprobador."""

from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, text

from app.modules.aprobaciones.registro import Objetivo
from app.modules.organizacion import (
    actividades,
    aprobacion,
    autorizaciones,
    service,
    socios,
)
from app.modules.parametros.service import hoy

# Antes de que conftest las sustituya en cada prueba
_PERMITIDA = autorizaciones._permitida


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


@pytest.mark.parametrize(
    "tipo,autorizacion,socio,rechazo",
    [
        (None, None, False, None),  # sin tipo registrado no se bloquea nada
        ("Cerrada", None, True, None),
        ("Cerrada", "SEPS-1", False, "OPERACION_SOLO_SOCIOS"),
        ("Abierta", None, True, None),
        ("Abierta", "SEPS-1", False, None),
        ("Abierta", None, False, "AUTORIZACION_TERCEROS_REQUERIDA"),
    ],
)
def test_intermediacion_con_quien_no_es_socio(
    monkeypatch, tipo, autorizacion, socio, rechazo
):
    monkeypatch.setattr(socios, "_regla", lambda _: (tipo, autorizacion))
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = int(socio)
    if rechazo is None:
        socios.exigir(conn, 9)
        return
    with pytest.raises(HTTPException) as error:
        socios.exigir(conn, 9)
    assert _codigo(error) == rechazo


def test_el_aporte_que_hace_socio_no_se_bloquea(monkeypatch):
    monkeypatch.setattr(socios, "_regla", lambda _: ("Cerrada", None))
    monkeypatch.setattr(socios, "es_cuenta_de_aportaciones", lambda *_: True)
    socios.exigir_por_cuenta(MagicMock(), 1, 9)


@pytest.fixture
def base(monkeypatch):
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def sin_bloqueos(conn, cursor, sql, params, context, executemany):
        return sql.replace("WITH (HOLDLOCK)", ""), params

    monkeypatch.setattr(autorizaciones, "_permitida", _PERMITIDA)
    monkeypatch.setattr(autorizaciones, "_segmento", lambda *_: 3)
    with engine.connect() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Organizacion"))
        conn.execute(text("ATTACH DATABASE ':memory:' AS Transacciones"))
        conn.execute(
            text(
                """CREATE TABLE Organizacion.AutorizacionOperacion
                (IdAutorizacion INTEGER PRIMARY KEY, Segmento INT,
                 CodigoTransaccion TEXT, Permitida INT, VigenteDesde DATE,
                 Motivo TEXT, RegistradoPor INT)"""
            )
        )
        yield conn
    engine.dispose()


def _registrar(conn, permitida, desde, segmento=3, codigo="Deposito"):
    autorizaciones.registrar(
        conn,
        {
            "segmento": segmento,
            "codigo_transaccion": codigo,
            "permitida": permitida,
            "vigente_desde": desde,
            "motivo": "Resolución",
        },
        1,
    )


def test_manda_la_ultima_autorizacion_vigente_del_segmento(base):
    autorizaciones.exigir(base, "Deposito")  # sin registro no se restringe
    _registrar(base, False, hoy(), segmento=1)
    _registrar(base, False, hoy() + timedelta(days=1))
    autorizaciones.exigir(base, "Deposito")
    _registrar(base, False, hoy())
    with pytest.raises(HTTPException) as error:
        autorizaciones.exigir(base, "Deposito")
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"
    _registrar(base, True, hoy())
    autorizaciones.exigir(base, "Deposito")


def test_la_matriz_no_habilita_ni_opera_lo_no_autorizado(monkeypatch):
    monkeypatch.setattr(
        autorizaciones, "_permitida", lambda _, codigo, __: codigo != "Suspendida"
    )
    contenido = {
        "actividades": [{"codigoTransaccion": "Suspendida", "permitida": True}],
        "motivo": "Ajuste",
        "actor": 4,
    }
    destino = Objetivo("MatrizOficina", "Ventanilla", None)
    with pytest.raises(HTTPException) as error:
        aprobacion.MatrizActividades().preparar(MagicMock(), destino, contenido, hoy())
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"
    # Aunque el tipo de oficina no tenga matriz, la suspensión rige al operar
    monkeypatch.setattr(actividades, "_reglas", lambda *_: [])
    with pytest.raises(HTTPException) as error:
        actividades.verificar(MagicMock(), "005", "Suspendida", lambda: None)
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"


@pytest.mark.parametrize(
    "contenido,esperado",
    [
        (
            {
                "estado": "C",
                "fechaCierre": "2026-12-28",
                "resolucionCierre": "RES-1",
                "motivo": "Cierre",
                "fechaAvisoCierre": "2026-12-20",
            },
            {
                "fechaCierre": "2026-12-28",
                "resolucionCierre": "RES-1",
                "fechaAvisoCierre": "2026-12-20",
                "cierreDispuestoPorControl": False,
            },
        ),
        (
            {"cierreDispuestoPorControl": True},
            {"fechaAvisoCierre": None, "cierreDispuestoPorControl": True},
        ),
    ],
)
def test_el_aprobador_ve_la_constancia(monkeypatch, contenido, esperado):
    manejador = aprobacion.BajaAgencia()
    fila = {"Estado": "A", "FechaCreacion": datetime(2020, 1, 1)}
    monkeypatch.setattr(manejador, "_leer", lambda *_: fila)
    monkeypatch.setattr(manejador, "version", lambda *_: "v1")
    monkeypatch.setattr(service, "validar_cierre", lambda *_: None)
    monkeypatch.setattr(service, "validar_desactivacion", lambda *_: None)
    respuesta = MagicMock()
    respuesta.model_dump.return_value = {"estado": "A"}
    monkeypatch.setattr(service, "a_respuesta", lambda _: respuesta)
    monkeypatch.setattr(aprobacion, "_diferencias", lambda *_: [])
    plan = manejador.preparar(
        MagicMock(), Objetivo("Agencia", "005", "005"), contenido, date(2026, 12, 28)
    )
    assert plan.despues.items() >= esperado.items()


def test_codigos_de_transferencia_interbancaria_vigentes():
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Transacciones"))
        conn.execute(
            text(
                """CREATE TABLE Transacciones.InterbancariaConfiguracion
                (IdOrganizacion TEXT, IdAgencia TEXT, Hito TEXT, CodigoTipo TEXT,
                 VigenciaDesde DATE)"""
            )
        )
        for agencia, hito, codigo, desde in (
            ("001", "I01", "Vieja", "2026-01-01"),
            ("001", "I01", "Envio", "2026-06-01"),
            ("002", "I01", "Envio", "2026-06-01"),
            ("002", "I03", "Reintegro", "2026-06-01"),
            ("003", "I01", "Futura", "2027-06-01"),
        ):
            conn.execute(
                text(
                    "INSERT INTO Transacciones.InterbancariaConfiguracion "
                    "VALUES('org_1',:a,:h,:c,:d)"
                ),
                {"a": agencia, "h": hito, "c": codigo, "d": desde},
            )
        codigos = actividades.transferencias_interbancarias(
            conn, "org_1", date(2026, 12, 28)
        )
        assert codigos == ["Envio"]
        assert not actividades.transferencias_interbancarias(
            conn, "org_2", date(2026, 12, 28)
        )
    engine.dispose()
