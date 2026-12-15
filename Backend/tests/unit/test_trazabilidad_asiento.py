"""#456: quién registró y quién aprobó el asiento (CON-05) y quién no puede aprobarlo.

Sin BD: se simulan el repositorio y la conexión a SeguridadDB.
"""

from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.contabilidad import (
    asientos_manuales,
    repository,
    service,
    trazabilidad,
)
from tests.sesion import simular_sesion, usuario_con_roles

_REGISTRO = {"id_usuario": 12, "fecha_hora": datetime(2026, 11, 30, 9, 30)}
# UTC: en Ecuador (UTC-5) todavía es 30 de noviembre
_RESOLUCION = {"id_usuario": 20, "fecha_hora": datetime(2026, 12, 1, 1, 15)}
_DOCUMENTO = {"tipo": "Factura", "numero": "001-001-000012345"}
_NOMBRES = {12: "Ana Mora", 20: "Luis Vera"}


def _asiento(**cambios: Any) -> dict[str, Any]:
    fila = {
        "id_asiento_contable": 7,
        "origen": "MANUAL",
        "estado": "CONTABILIZADO",
        "id_asiento_reversion": None,
    }
    return {**fila, **cambios}


@pytest.fixture
def seg(monkeypatch):
    """SeguridadDB simulada: guarda los parámetros y responde según la consulta."""
    estado = SimpleNamespace(resolucion=_RESOLUCION, nombres=_NOMBRES, solicitudes=[])

    def _execute(sql, params):
        resultado = MagicMock()
        if "Seguridad.SolicitudAprobacion" in str(sql):
            estado.solicitudes.append((str(sql), params))
            resultado.mappings.return_value.first.return_value = estado.resolucion
        else:
            resultado.mappings.return_value = [
                {"id_usuario": i, "nombre": estado.nombres[i]}
                for i in params["ids"]
                if i in estado.nombres
            ]
        return resultado

    conexion = MagicMock()
    conexion.execute.side_effect = _execute
    motor = MagicMock()
    motor.connect.return_value.__enter__.return_value = conexion
    monkeypatch.setattr(trazabilidad, "get_engine", lambda base: motor)
    monkeypatch.setattr(repository, "registro_asiento", lambda conn, i: _REGISTRO)
    monkeypatch.setattr(repository, "documento_soporte", lambda conn, i: _DOCUMENTO)
    estado.motor = motor
    return estado


def test_manual_muestra_quien_registro_y_quien_aprobo(seg):
    datos = trazabilidad.consultar(MagicMock(), _asiento())

    assert datos == {
        "id_usuario_registro": 12,
        "nombre_usuario_registro": "Ana Mora",
        "fecha_hora_registro": datetime(2026, 11, 30, 9, 30),
        "id_usuario_aprobacion": 20,
        "nombre_usuario_aprobacion": "Luis Vera",
        "fecha_hora_aprobacion": datetime(2026, 11, 30, 20, 15),
        "documento_soporte": _DOCUMENTO,
    }
    ((sql, params),) = seg.solicitudes
    assert params == {
        "codigo": "CON-ASIENTO-MANUAL",
        "tipo": "AsientoContable",
        "id": "7",
    }
    assert "Estado IN ('Aprobada', 'Ejecutada')" in sql


def test_el_reverso_muestra_quien_aprobo_el_reverso(seg):
    trazabilidad.consultar(
        MagicMock(), _asiento(id_asiento_contable=9, id_asiento_reversion=7)
    )

    ((_, params),) = seg.solicitudes
    assert (params["codigo"], params["id"]) == ("CON-ASIENTO-REVERSO", "7")


@pytest.mark.parametrize(
    "asiento",
    [
        _asiento(origen="CAJA"),
        _asiento(estado="BORRADOR"),
        _asiento(estado="PENDIENTE_APROBACION"),
        _asiento(estado="ANULADO"),
    ],
    ids=["automatico", "borrador", "pendiente", "anulado"],
)
def test_sin_aprobacion_los_campos_van_en_null(seg, asiento):
    datos = trazabilidad.consultar(MagicMock(), asiento)

    assert seg.solicitudes == []
    assert datos["nombre_usuario_registro"] == "Ana Mora"
    assert datos["id_usuario_aprobacion"] is None
    assert datos["nombre_usuario_aprobacion"] is None
    assert datos["fecha_hora_aprobacion"] is None


def test_el_automatico_no_tiene_documento_de_soporte(seg):
    datos = trazabilidad.consultar(MagicMock(), _asiento(origen="CAJA"))

    assert datos["documento_soporte"] is None


def test_usuario_sin_nombre_conserva_su_id(seg):
    seg.nombres = {}

    datos = trazabilidad.consultar(MagicMock(), _asiento())

    assert (datos["id_usuario_registro"], datos["nombre_usuario_registro"]) == (
        12,
        None,
    )
    assert datos["id_usuario_aprobacion"] == 20


def test_si_seguridad_no_responde_no_dice_que_no_hay_aprobador(seg):
    seg.motor.connect.side_effect = OperationalError("", {}, Exception())

    with pytest.raises(OperationalError):
        trazabilidad.consultar(MagicMock(), _asiento())


def test_con05_de_otra_agencia_no_llega_a_la_trazabilidad(monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global=False, acceso_todas_agencias=False
        ),
    )
    monkeypatch.setattr(
        service, "obtener_asiento", lambda conn, i: {**_asiento(), "id_agencia": "002"}
    )
    consultar = MagicMock()
    monkeypatch.setattr(trazabilidad, "consultar", consultar)
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    try:
        r = TestClient(app).get("/api/v1/contabilidad/asientos/7")
    finally:
        app.dependency_overrides.clear()

    assert r.status_code == 403
    consultar.assert_not_called()


def test_quien_registro_no_aprueba_aunque_lo_envie_otra_persona(monkeypatch):
    monkeypatch.setattr(asientos_manuales, "get_engine", lambda base: MagicMock())
    monkeypatch.setattr(repository, "registro_asiento", lambda conn, i: _REGISTRO)
    objetivo = Objetivo("AsientoContable", "7", "001")

    asientos_manuales.validar_aprobador(objetivo, 20)
    with pytest.raises(HTTPException) as error:
        asientos_manuales.validar_aprobador(objetivo, 12)

    assert error.value.status_code == 403
    assert cast(dict, error.value.detail)["code"] == "APROBADOR_ES_SOLICITANTE"


def test_sql_del_registro():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    assert repository.registro_asiento(conn, 7) is None

    sql, params = conn.execute.call_args.args
    assert "IdUsuarioCreacion AS id_usuario, FechaSistema AS fecha_hora" in str(sql)
    assert params == {"id": 7}
