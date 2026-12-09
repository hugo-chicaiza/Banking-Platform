"""TRX-01 · GET /api/v1/transacciones (pruebas sin BD)."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.modules.transacciones import repository as repo
from app.modules.transacciones.router import router
from tests.caja_contexto import ID_SUPERVISOR, Contexto, code, crear_contexto, usuario

BASE = "/api/v1/transacciones"
FECHAS = {"desde": "2026-11-01", "hasta": "2026-11-04"}


FILA = {
    "IdTransaccion": 2001,
    "NumeroComprobante": "COMP-001",
    "RegistroUnico": "ATM000000002",
    "MTI": "0200",
    "STAN": "000001",
    "RRN": "000000000001",
    "TipoOperacion": "Normal",
    "TipoTransaccion": "Retiro",
    "IdCuenta": 501,
    "IdCuentaDestino": None,
    "IdTarjeta": None,
    "IdCanal": 4,
    "IdTerminal": None,
    "IdAgencia": "001",
    "IdJornadaCaja": None,
    "IdTransaccionRelacionada": None,
    "Monto": Decimal("40.00"),
    "CodigoRespuesta": "00",
    "Estado": "Completada",
    "IdFechaContable": 20261104,
    "FechaHoraSistema": datetime(2026, 11, 4, 10, 15),
    "CreadoPor": 7,
    "NumeroAutorizacion": None,
    "AgenciaOperacion": "001",
}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(
        monkeypatch, router, repo, roles=("SUPERVISOR",), id_interno=ID_SUPERVISOR
    )


def test_trx01_supervisor_solo_su_agencia(ctx: Contexto) -> None:
    ctx.fake("listar_transacciones", ([FILA], 1))
    r = ctx.cliente.get(
        BASE,
        params={
            **FECHAS,
            "idCuenta": 501,
            "estado": "Completada",
            "sort": "monto,desc",
        },
    )
    assert r.status_code == 200, r.text
    item = r.json()["items"][0]
    assert item["registroUnico"] == "ATM000000002"
    assert item["mti"] == "0200"
    assert item["monto"] == 40.0
    assert item["fechaHoraSistema"] == "2026-11-04T10:15:00-05:00"
    filtros, orden, offset, limite = ctx.llamadas["listar_transacciones"][0]
    assert filtros["alcance"] == "001"
    assert filtros["id_cuenta"] == 501
    assert orden == ("monto", "desc")
    assert (offset, limite) == (0, 20)


def test_trx01_filtros_cajero_jornada_y_comprobante(ctx: Contexto) -> None:
    ctx.fake("listar_transacciones", ([], 0))
    r = ctx.cliente.get(
        BASE,
        params={
            **FECHAS,
            "idCajero": 7,
            "idJornadaCaja": 12,
            "numeroComprobante": "VEN-20261104-000001",
        },
    )
    assert r.status_code == 200, r.text
    filtros = ctx.llamadas["listar_transacciones"][0][0]
    assert filtros["id_cajero"] == 7
    assert filtros["id_jornada"] == 12
    assert filtros["numero_comprobante"] == "VEN-20261104-000001"
    assert filtros["alcance"] == "001"


def test_trx01_auditor_filtra_agencia_asignada(ctx: Contexto) -> None:
    ctx.usuario = replace(usuario("AUDITOR"), id_agencias=("001", "002"))
    ctx.fake("listar_transacciones", ([], 0))
    r = ctx.cliente.get(BASE, params={**FECHAS, "idAgencia": "002"})
    assert r.status_code == 200
    filtros = ctx.llamadas["listar_transacciones"][0][0]
    assert filtros["alcance"] == "002"
    assert filtros["id_agencia"] == "002"


def test_trx01_supervisor_otra_agencia_403(ctx: Contexto) -> None:
    ctx.usuario = replace(usuario("SUPERVISOR"), id_agencias=("001", "002"))
    r = ctx.cliente.get(BASE, params={**FECHAS, "idAgencia": "002"})
    assert r.status_code == 403
    assert code(r) == "SIN_ACCESO_AGENCIA"


@pytest.mark.parametrize(
    "params",
    [
        {"pageSize": 500},
        {"sort": "Saldo,asc"},
        {"desde": "2026-11-05", "hasta": "2026-11-01"},
        {"tipoTransaccion": "x" * 31},
        {"cuenta": 1},
        {"idCajero": 0},
        {"idJornadaCaja": "x"},
        {"numeroComprobante": "A'B"},
    ],
)
def test_trx01_parametros_400(ctx: Contexto, params: dict[str, Any]) -> None:
    ctx.fake("listar_transacciones", ([], 0))
    assert ctx.cliente.get(BASE, params={**FECHAS, **params}).status_code == 400


@pytest.mark.parametrize("roles", [("CAJERO",), ("ASESOR",)])
def test_trx01_roles_no_permitidos_403(ctx: Contexto, roles: tuple[str, ...]) -> None:
    ctx.usuario = usuario(*roles)
    assert ctx.cliente.get(BASE, params=FECHAS).status_code == 403


def test_trx01_sin_sesion_401(ctx: Contexto) -> None:
    ctx.sin_sesion()
    assert ctx.cliente.get(BASE, params=FECHAS).status_code == 401


def test_trx01_proyecta_rechazo_sin_identificador_financiero(ctx: Contexto) -> None:
    rechazo = {
        **FILA,
        "IdTransaccion": None,
        "IdRechazoSinCuenta": 71,
        "IdCuenta": 900,
        "IdAgencia": "001",
        "IdJornadaCaja": 5,
        "CodigoRespuesta": "14",
        "Estado": "Rechazada",
    }
    ctx.fake("listar_transacciones", ([FILA, rechazo], 2))
    respuesta = ctx.cliente.get(BASE, params=FECHAS)
    assert respuesta.status_code == 200, respuesta.text
    normal, rechazado = respuesta.json()["items"]
    assert normal["idTransaccion"] == 2001
    assert rechazado["idRechazoSinCuenta"] == 71
    assert rechazado["cuentaSolicitada"] == 900
    assert rechazado["codigoRespuesta"] == "14"
    assert "idTransaccion" not in rechazado


def test_repositorio_unifica_rechazos_antes_de_paginar() -> None:
    conn = MagicMock()
    conn.execute.return_value.scalar_one.return_value = 2
    conn.execute.return_value.mappings.return_value = [FILA]
    filtros = {
        "estado": "Rechazada",
        "alcance": "001",
        "id_cuenta": 22,
        "id_canal": None,
    }
    filas, total = repo.listar_transacciones(conn, filtros, ("monto", "asc"), 4, 2)
    assert filas == [FILA] and total == 2
    conteo, pagina = conn.execute.call_args_list
    assert "UNION ALL" in str(conteo.args[0])
    sentencia = str(pagina.args[0])
    assert "t.AgenciaOperacion = :alcance" in sentencia
    assert (
        "ORDER BY t.Monto ASC, t.IdTransaccion ASC, t.IdRechazoSinCuenta ASC"
        in sentencia
    )
    assert pagina.args[1] == {
        "estado": "Rechazada",
        "alcance": "001",
        "id_cuenta": 22,
        "offset": 4,
        "limite": 2,
    }


def test_repositorio_conserva_lectura_institucional_y_clave_cliente() -> None:
    conn = MagicMock()
    resultado = conn.execute.return_value.mappings.return_value
    resultado.first.return_value = FILA
    assert repo.buscar_por_registro_unico(conn, "ATM000000002") == FILA
    assert "ClaveIdempotencia" not in str(conn.execute.call_args.args[0])
    assert repo.buscar_por_clave(conn, 4, "ATM000000002") == FILA
    consulta = str(conn.execute.call_args.args[0])
    assert "t.IdCanal = :canal" in consulta
    assert "t.ClaveIdempotencia IS NULL" in consulta
    assert conn.execute.call_args.args[1] == {"canal": 4, "clave": "ATM000000002"}
    resultado.first.return_value = None
    assert repo.buscar_por_clave(conn, 4, "ATM000000002") is None


def test_repositorio_bloquea_cuenta_y_consulta_canal() -> None:
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {"IdCuenta": 7}
    assert repo.obtener_cuenta(conn, 7) == {"IdCuenta": 7}
    assert "UPDLOCK" in str(conn.execute.call_args.args[0])
    resultado = conn.execute.return_value.scalar_one_or_none
    resultado.return_value = 1
    assert repo.operacion_permitida_en_canal(conn, "Retiro", 4)
    # Canal por Id desde el catálogo TipoTransaccionCanal, no por un código fijo.
    assert "CodigoCanal" not in str(conn.execute.call_args.args[0])
    assert conn.execute.call_args.args[1] == {"tipo": "Retiro", "canal": 4}
    resultado.return_value = None
    assert not repo.operacion_permitida_en_canal(conn, "Retiro", 4)


def test_repositorio_envia_importe_neto_de_comision_al_autorizador(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    salidas = MagicMock(return_value={"CodigoRespuesta": "51", "Comision": Decimal(2)})
    monkeypatch.setattr(repo, "ejecutar_con_salidas", salidas)
    ahora = datetime(2026, 12, 1)
    assert (
        repo.autorizar_operacion(
            conn,
            7,
            4,
            "Retiro",
            Decimal(100),
            fecha_hora=ahora,
            comision_aplicada=Decimal(2),
        )["CodigoRespuesta"]
        == "51"
    )
    _, lote, parametros = salidas.call_args.args
    assert "@ComisionAplicada = ?" in lote
    assert parametros == (ahora, 7, 4, "Retiro", Decimal(100), Decimal(2))
    repo.autorizar_operacion(conn, 7, 4, "Retiro", Decimal(100), fecha_hora=ahora)
    assert "@ComisionAplicada" not in salidas.call_args.args[1]
