from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos import desembolso_reverso as reverso
from app.modules.transacciones.dependencias import DatosAsiento


class Resultado:
    def __init__(self, *, fila=None, primero=None, escalar=None):
        self.fila = fila
        self.primero = primero
        self.escalar = escalar

    def mappings(self):
        return self

    def one_or_none(self):
        return self.fila

    def first(self):
        return self.primero

    def scalar_one(self):
        return self.escalar


def _objetivo():
    return Objetivo(tipo="DesembolsoCredito", id="7", agencia="001")


def test_original_exige_desembolso_activo():
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None

    with pytest.raises(HTTPException) as error:
        reverso._original(conn, _objetivo())

    assert error.value.status_code == 404
    assert (
        cast(dict[str, str], error.value.detail)["code"] == "DESEMBOLSO_NO_ENCONTRADO"
    )


def test_revision_reverso_captura_version_y_limita_al_dia_contable(monkeypatch):
    conn = Mock()
    fila = {
        "IdTransaccion": 50,
        "IdFechaContable": 4,
        "IdCanal": 2,
        "CreadoPor": 8,
        "Estado": "DESEMBOLSADO",
    }
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = fila
    monkeypatch.setattr(reverso.nucleo, "reloj", lambda *_: "reloj")
    monkeypatch.setattr(reverso.nucleo, "fecha_contable", lambda *_: 4)
    manejador = reverso.RevisionReverso()

    assert manejador.version(conn, _objetivo()) == "50"
    plan = manejador.preparar(conn, _objetivo(), {}, date(2026, 12, 7))
    assert plan.antes == {"estado": "DESEMBOLSADO"}
    assert plan.despues == {"estado": "REVERSADO"}
    assert plan.version == "50"

    monkeypatch.setattr(reverso.nucleo, "fecha_contable", lambda *_: 5)
    with pytest.raises(HTTPException) as error:
        manejador.preparar(conn, _objetivo(), {}, date(2026, 12, 7))
    assert cast(dict[str, str], error.value.detail)["code"] == "REVERSO_FUERA_DEL_DIA"


def test_revision_reverso_no_aplica_sin_identidad_del_aprobador():
    with pytest.raises(RuntimeError, match="identidad del aprobador"):
        reverso.RevisionReverso().aplicar(Mock(), _objetivo(), {}, "solicitante", 9)


def test_reverso_credito_rechaza_capital_ya_modificado(monkeypatch):
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "IdCredito": 11,
        "IdSolicitud": 7,
        "Estado": "Vigente",
        "CapitalPendiente": Decimal(90),
        "MontoOriginal": Decimal(100),
    }

    with pytest.raises(HTTPException) as error:
        reverso.ReversoCredito().preparar(
            conn, {"IdTransaccion": 50, "IdFechaContable": 4}, 12
        )
    assert cast(dict[str, str], error.value.detail)["code"] == "CREDITO_NO_REVERSABLE"


def test_reverso_credito_requiere_fecha_y_cuotas_sin_cambios(monkeypatch):
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(
            fila={
                "IdCredito": 11,
                "IdSolicitud": 7,
                "Estado": "Vigente",
                "CapitalPendiente": Decimal(100),
                "MontoOriginal": Decimal(100),
            }
        ),
        Resultado(primero=None),
    ]
    liberacion = Mock(return_value=None)
    monkeypatch.setattr(reverso, "liberar_deposito_garantia", liberacion)
    monkeypatch.setattr(reverso.nucleo, "reloj", lambda *_: "reloj")
    monkeypatch.setattr(reverso.nucleo, "fijar_fecha_contable", lambda *_: 4)
    manejador = reverso.ReversoCredito()

    manejador.preparar(conn, {"IdTransaccion": 50, "IdFechaContable": 4}, 12)

    assert (manejador._credito, manejador._solicitud) == (11, 7)
    liberacion.assert_called_once_with(conn, 11, 12)

    monkeypatch.setattr(reverso.nucleo, "fijar_fecha_contable", lambda *_: 5)
    conn.execute.side_effect = [
        Resultado(
            fila={
                "IdCredito": 11,
                "IdSolicitud": 7,
                "Estado": "Vigente",
                "CapitalPendiente": Decimal(100),
                "MontoOriginal": Decimal(100),
            }
        )
    ]
    with pytest.raises(HTTPException) as error:
        manejador.preparar(conn, {"IdTransaccion": 50, "IdFechaContable": 4}, 12)
    assert cast(dict[str, str], error.value.detail)["code"] == "REVERSO_FUERA_DEL_DIA"


def test_reverso_credito_completar_anula_credito_y_libera_garantes_activos():
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = 1
    manejador = reverso.ReversoCredito()
    manejador._credito = 11
    manejador._solicitud = 7

    manejador.completar(conn, {"IdTransaccion": 50}, 51, 12)

    assert conn.execute.call_count == 1
    sql = str(conn.execute.call_args.args[0])
    assert "UPDATE Credito.CreditoGarante SET Estado='Liberado'" in sql
    assert "WHERE IdSolicitud=:solicitud AND Estado='Activo'" in sql
    assert "garantes liberados: ',@garantes" in sql
    assert conn.execute.call_args.args[1]["reverso"] == 51
    assert conn.execute.call_args.args[1]["solicitud"] == 7
    assert conn.execute.call_args.args[1]["saldo"] == Decimal(0)


def test_dependencias_reverso_exige_transaccion_origen(monkeypatch):
    deps = reverso.DependenciasReverso(2, 12)
    datos = cast(DatosAsiento, Mock(id_transaccion_original=None, id_transaccion=51))
    with pytest.raises(RuntimeError, match="transacción original"):
        deps.contabilizar(Mock(), datos)

    monkeypatch.setattr(
        reverso, "reversar_asientos_transaccion", lambda *_a, **_k: [77]
    )
    datos = Mock(id_transaccion_original=50, id_transaccion=51)
    assert deps.contabilizar(Mock(), datos) == 77
