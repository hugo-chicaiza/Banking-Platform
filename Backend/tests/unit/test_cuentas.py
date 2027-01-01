import asyncio
import json
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast, get_args
from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException, Response
from fastapi.dependencies.utils import request_params_to_args
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError
from starlette.datastructures import QueryParams
from starlette.requests import Request

from app.core.api.errors import ProblemDetailsRoute
from app.core.security.auth import Usuario, require_auth
from app.core.security.permisos import permisos_de
from app.main import app
from app.modules.cuentas import repository, router, service
from app.modules.cuentas.schemas import (
    ID_MONEDA_USD,
    BuscarCuentas,
    Cuenta,
    CuentaEstadoUpdate,
    CuentaPendienteCreate,
    CupoSolicitado,
    CupoUpdate,
    EstadoCuenta,
    SaldoCuenta,
)
from app.modules.cuentas.service import actualizar_cupo as _actualizar_cupo_servicio
from tests.sesion import usuario_con_roles

_OBTENER_CUENTA_REAL = service.obtener_cuenta
_OBTENER_CUPOS_REAL = service.obtener_cupos


class _Result:
    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self.filas = filas

    def mappings(self) -> list[dict[str, Any]]:
        return self.filas

    def scalar_one(self) -> Any:
        fila = self.filas[0]
        return next(iter(fila.values()))


class _FakeConn:
    def __init__(self, respuestas: tuple[list[dict[str, Any]], ...] = ()) -> None:
        self.respuestas = list(respuestas)
        self.consultas: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0
        self.rollbacks = 0

    def execute(self, sql: Any, params: dict[str, Any]) -> _Result:
        self.consultas.append((str(sql), params))
        return _Result(self.respuestas.pop(0))

    def commit(self) -> None:
        self.commits += 1

    def in_transaction(self) -> bool:
        return bool(self.consultas) and not (self.commits or self.rollbacks)

    def rollback(self) -> None:
        self.rollbacks += 1


def _fake_conn(*respuestas: list[dict[str, Any]]) -> _FakeConn:
    return _FakeConn(respuestas)


def _cuenta_row(**overrides: Any) -> dict[str, Any]:
    """Fila enriquecida para validar el contrato una vez resuelta la moneda."""
    return {
        "id_cuenta": 501,
        "numero_cuenta": "AH00000001",
        "id_cliente": 125,
        "id_producto": 2,
        "id_agencia": "001",
        "tipo_cuenta": "Ahorro",
        "codigo_tipo_producto": "CUENTA_AHORRO",
        "id_moneda": ID_MONEDA_USD,
        "saldo": Decimal("0.00"),
        "saldo_retenido": Decimal("0.00"),
        "estado": "ACTIVA",
        **overrides,
    }


def _cuenta_bd_row(**overrides: Any) -> dict[str, Any]:
    """Proyección real de A-02: tipo vía Producto, estado de BD y sin moneda."""
    fila = _cuenta_row(**{"estado": "Activa", **overrides})
    fila.pop("id_moneda")
    return fila


def test_e602_eventos_de_la_agencia_activa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "obtener_cuenta", lambda *_: Cuenta(**_cuenta_row()))
    conn = _fake_conn(
        [
            {
                "id_cuenta_evento": 1,
                "tipo_evento": "Apertura",
                "estado_anterior": None,
                "estado_actual": "PendienteDeposito",
                "detalle": "Apertura sin depósito",
                "realizado_por": 2,
                "id_agencia": "001",
                "fecha_evento": datetime(2026, 11, 24, 12),
            }
        ]
    )
    with pytest.raises(HTTPException) as exc:
        service.listar_eventos(cast(Connection, conn), 501, "002")
    assert exc.value.status_code == 404
    assert not conn.consultas
    [evento] = service.listar_eventos(cast(Connection, conn), 501, "001")
    assert evento.estado_actual == "PendienteDeposito"
    assert evento.fecha_evento.tzinfo is UTC
    assert conn.consultas[0][1] == {"id": 501}


def _assert_http_error(
    exc: pytest.ExceptionInfo[HTTPException], status: int, code: str
) -> None:
    assert exc.value.status_code == status
    assert isinstance(exc.value.detail, dict)
    assert exc.value.detail.get("code") == code


def _assert_solo_lectura(db: _FakeConn) -> None:
    assert not db.respuestas
    assert (db.commits, db.rollbacks) == (0, 0)
    assert all(
        palabra not in sql.upper()
        for sql, _ in db.consultas
        for palabra in ("INSERT ", "UPDATE ", "DELETE ", "EXEC ", "MERGE ")
    )
    assert all("Cuentas.Cuenta" in sql for sql, _ in db.consultas)
    assert all(
        "INNER JOIN ProductosFinancieros.Producto AS p" in sql
        and "ON p.IdProducto = c.IdProducto" in sql
        and "ELSE p.TipoCuenta END AS tipo_cuenta" in sql
        and "tp.Codigo AS codigo_tipo_producto" in sql
        and "c.TipoCuenta" not in sql
        and "IdMoneda" not in sql
        for sql, _ in db.consultas
    )
    assert all(
        tabla not in sql
        for sql, _ in db.consultas
        for tabla in ("Clientes.", "Tarjeta.", "Credito.")
    )


@pytest.mark.parametrize("campo", ["idAgencia", "montoInicial", "idMoneda"])
def test_cta01_rechaza_campos_de_apertura_anteriores(campo):
    with pytest.raises(ValidationError):
        CuentaPendienteCreate.model_validate(
            {"idCliente": 125, "idSubProducto": 20, campo: 10}
        )


# CTA-02


def test_cta02_sin_filtros_resumen_y_orden_predeterminado():
    db = _fake_conn([_cuenta_bd_row(total=2), _cuenta_bd_row(id_cuenta=502, total=2)])
    resultado = service.listar_cuentas(cast(Connection, db))
    assert (resultado.page, resultado.page_size, resultado.total) == (1, 20, 2)
    assert [c.id_cuenta for c in resultado.items] == [501, 502]
    sql, params = db.consultas[0]
    assert params == {
        "id_cliente": None,
        "numero_cuenta": None,
        "numero_anterior": None,
        "estado": None,
        "id_agencia": None,
        "campo": "IdCuenta",
        "direccion": "asc",
        "offset": 0,
        "limite": 20,
    }
    body = resultado.model_dump(mode="json", by_alias=True)
    assert body["pageSize"] == 20
    assert set(body["items"][0]) == {
        "idCuenta",
        "numeroCuenta",
        "idCliente",
        "idProducto",
        "idAgencia",
        "tipoCuenta",
        "codigoTipoProducto",
        "estado",
    }
    assert "Saldo" not in sql
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    ("filtros", "estado_bd"),
    [
        ({"id_cliente": 125}, None),
        ({"numero_cuenta": "00000501"}, None),
        ({"estado": "CERRADA"}, "Cerrada"),
        ({"id_agencia": "001"}, None),
        (
            {
                "id_cliente": 125,
                "numero_cuenta": "00000501",
                "estado": "ACTIVA",
                "id_agencia": "001",
            },
            "Activa",
        ),
    ],
)
def test_cta02_filtros_individuales_y_combinados(filtros, estado_bd):
    db = _fake_conn([_cuenta_row(total=1)])
    service.listar_cuentas(cast(Connection, db), **filtros)
    sql, params = db.consultas[0]
    for nombre, columna in [
        ("id_cliente", "IdCliente"),
        ("numero_cuenta", "NumeroCuenta"),
        ("estado", "Estado"),
        ("id_agencia", "IdAgencia"),
    ]:
        assert params[nombre] == (
            estado_bd if nombre == "estado" else filtros.get(nombre)
        )
        assert f"(:{nombre} IS NULL OR c.{columna} = :{nombre})" in sql
    assert sql.count("AND (:") == 4
    assert "LIKE" not in sql
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "valor", ["00000501", "' OR 1=1 --", "%_", "001; DROP TABLE Cuenta"]
)
@pytest.mark.parametrize("filtro", ["numero_cuenta", "id_agencia"])
def test_cta02_cadenas_exactas_ligadas_sin_interpolar(filtro, valor):
    db = _fake_conn([{"id_cuenta": None, "total": 0}])
    service.listar_cuentas(cast(Connection, db), **{filtro: valor})
    sql, params = db.consultas[0]
    assert params[filtro] == valor
    assert isinstance(params[filtro], str)
    assert valor not in sql
    assert "LIKE" not in sql
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    ("page", "page_size", "total", "id_cliente"),
    [(1, 20, 0, None), (1, 20, 0, 999), (4, 2, 5, None)],
)
def test_cta02_lista_vacia_y_pagina_fuera_de_rango(page, page_size, total, id_cliente):
    db = _fake_conn([{"id_cuenta": None, "total": total}])
    resultado = service.listar_cuentas(
        cast(Connection, db), page=page, page_size=page_size, id_cliente=id_cliente
    )
    assert resultado.items == []
    assert (resultado.page, resultado.page_size, resultado.total) == (
        page,
        page_size,
        total,
    )
    sql, params = db.consultas[0]
    assert (params["offset"], params["limite"]) == (
        (page - 1) * page_size,
        page * page_size,
    )
    assert "COUNT(*) AS total FROM Filtrados" in sql
    assert "LEFT JOIN Filtrados" in sql
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("campo", list(service.CAMPOS_ORDEN_CUENTAS))
@pytest.mark.parametrize("direccion", ["asc", "desc"])
def test_cta02_orden_valido_paginacion_y_desempate(campo, direccion):
    db = _fake_conn([_cuenta_row(total=7)])
    resultado = service.listar_cuentas(
        cast(Connection, db), page=2, page_size=3, sort=f"{campo},{direccion}"
    )
    sql, params = db.consultas[0]
    columna = service.CAMPOS_ORDEN_CUENTAS[campo]
    assert (params["campo"], params["direccion"]) == (columna, direccion)
    assert (params["offset"], params["limite"]) == (3, 6)
    orden = " ".join(sql.split())
    expresion = "clase.tipo_cuenta" if campo == "tipoCuenta" else f"c.{columna}"
    assert (
        f":campo = '{columna}' AND :direccion = '{direccion}' THEN {expresion} END {direccion.upper()}"
        in orden
    )
    assert "c.IdCuenta ASC ) AS numero_fila" in orden
    assert (resultado.page, resultado.page_size, resultado.total) == (2, 3, 7)
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "sort",
    [
        "",
        "idCuenta",
        "idCuenta,",
        ",asc",
        "idCuenta,ASC",
        "idCuenta,otro",
        "desconocido,asc",
        "idCuenta,asc,desc",
        "idCuenta; DROP TABLE Cuenta,asc",
        "numeroCuenta,desc;--",
        " idCuenta,asc",
        "idCuenta,asc ",
        "saldo,asc",
    ],
)
def test_cta02_sort_invalido_antes_de_consultar(sort):
    db = _fake_conn()
    with pytest.raises(HTTPException) as exc:
        service.listar_cuentas(cast(Connection, db), sort=sort)
    _assert_http_error(exc, 400, "SORT_INVALIDO")
    assert db.consultas == []
    _assert_solo_lectura(db)


# Adaptación de la base configurada, sin fabricar moneda ni cambiar el contrato.


@pytest.mark.parametrize(
    ("estado_api", "estado_bd"),
    [
        ("ACTIVA", "Activa"),
        ("INACTIVA", "Inactiva"),
        ("BLOQUEADA", "Bloqueada"),
        ("CERRADA", "Cerrada"),
    ],
)
def test_cta02_traduce_estados_en_ambos_sentidos(estado_api, estado_bd):
    fila = _cuenta_bd_row(estado=estado_bd, total=1)
    original = fila.copy()
    db = _fake_conn([fila])
    resultado = service.listar_cuentas(cast(Connection, db), estado=estado_api)
    assert resultado.items[0].estado == estado_api
    assert db.consultas[0][1]["estado"] == estado_bd
    assert fila == original
    _assert_solo_lectura(db)


def test_repositorio_detalle_usa_producto_sin_fabricar_moneda():
    fila = _cuenta_bd_row(estado="Cerrada", tipo_cuenta="Corriente")
    original = fila.copy()
    db = _fake_conn([fila])
    resultado = repository.obtener_cuenta_por_id(cast(Connection, db), 501)
    assert resultado == {**fila, "estado": "CERRADA"}
    assert resultado is not None
    assert "id_moneda" not in resultado
    assert fila == original
    sql, params = db.consultas[0]
    assert params == {"id_cuenta": 501, "agencia": None}
    assert "WHERE c.IdCuenta = :id_cuenta" in sql
    assert "c.IdAgencia = :agencia" in sql
    assert "p.Estado" not in sql  # No excluye productos inactivos.
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("consulta", [service.obtener_cuenta, service.obtener_saldo])
@pytest.mark.parametrize("estado", ["Activa", "Inactiva", "Bloqueada", "Cerrada"])
def test_consulta_deriva_usd_sin_columna_por_cuenta(consulta, estado):
    db = _fake_conn([_cuenta_bd_row(estado=estado)])
    resultado = consulta(cast(Connection, db), 501)
    assert resultado.id_moneda == ID_MONEDA_USD
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("consulta", [service.obtener_cuenta, service.obtener_saldo])
def test_consulta_siempre_aplica_la_regla_global_usd(consulta):
    db = _fake_conn([_cuenta_row(id_moneda=None)])
    resultado = consulta(cast(Connection, db), 501)
    assert resultado.id_moneda == ID_MONEDA_USD
    _assert_solo_lectura(db)


# CTA-03/CTA-04: la moneda se deriva de la regla global y no de la fila.


@pytest.mark.parametrize("estado", get_args(EstadoCuenta))
def test_cta03_detalle_completo_en_cualquier_estado(estado):
    fila = _cuenta_row(
        estado=estado, saldo=Decimal("1500.25"), saldo_retenido=Decimal("200.10")
    )
    db = _fake_conn([fila])
    resultado = service.obtener_cuenta(cast(Connection, db), 501)
    assert resultado.model_dump() == fila
    assert isinstance(resultado.saldo, Decimal)
    assert isinstance(resultado.saldo_retenido, Decimal)
    body = resultado.model_dump(mode="json", by_alias=True)
    assert body["saldo"] == 1500.25
    assert body["saldoRetenido"] == 200.10
    assert (body["idMoneda"], body["idAgencia"]) == (ID_MONEDA_USD, "001")
    sql, params = db.consultas[0]
    assert params == {"id_cuenta": 501, "agencia": None}
    assert "WHERE c.IdCuenta = :id_cuenta" in sql
    assert "c.IdAgencia = :agencia" in sql
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("consulta", [service.obtener_cuenta, service.obtener_saldo])
def test_consulta_cuenta_inexistente_404(consulta):
    db = _fake_conn([])
    with pytest.raises(HTTPException) as exc:
        consulta(cast(Connection, db), 999)
    _assert_http_error(exc, 404, "CUENTA_NO_ENCONTRADA")
    assert db.consultas[0][1] == {"id_cuenta": 999, "agencia": None}
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    ("saldo", "retenido", "disponible"),
    [
        ("1500.25", "200.10", "1300.15"),
        ("0.30", "0.10", "0.20"),
        ("10.37", "0.00", "10.37"),
        ("1.23", "1.23", "0.00"),
        ("1.00", "2.13", "-1.13"),
    ],
)
@pytest.mark.parametrize(
    "estado", [e for e in get_args(EstadoCuenta) if e != "CERRADA"]
)
def test_cta04_saldos_decimal_sin_limitar_disponible(
    monkeypatch: pytest.MonkeyPatch, saldo, retenido, disponible, estado
):
    ahora = datetime(2026, 11, 4, 15, 30, tzinfo=UTC)

    class _Reloj:
        @staticmethod
        def now(zona):
            assert zona == UTC
            return ahora

    monkeypatch.setattr(service, "datetime", _Reloj)
    db = _fake_conn(
        [
            _cuenta_row(
                id_cuenta=712,
                id_moneda=978,
                estado=estado,
                saldo=Decimal(saldo),
                saldo_retenido=Decimal(retenido),
            )
        ]
    )
    resultado = service.obtener_saldo(cast(Connection, db), 712)
    assert (resultado.id_cuenta, resultado.id_moneda) == (712, ID_MONEDA_USD)
    for valor, esperado in [
        (resultado.saldo, saldo),
        (resultado.saldo_retenido, retenido),
        (resultado.saldo_disponible, disponible),
    ]:
        assert isinstance(valor, Decimal)
        assert valor == Decimal(esperado)
    assert resultado.fecha_consulta == ahora
    assert resultado.fecha_consulta.tzinfo == UTC
    body = json.loads(resultado.model_dump_json(by_alias=True))
    assert all(
        isinstance(body[campo], (int, float))
        for campo in ("saldo", "saldoRetenido", "saldoDisponible")
    )
    assert body["fechaConsulta"] == "2026-11-04T15:30:00Z"
    assert len(db.consultas) == 1
    assert db.consultas[0][1] == {"id_cuenta": 712, "agencia": None}
    _assert_solo_lectura(db)


def test_cta04_cerrada_ceros_sin_modificar_fila_ni_detalle():
    fila = _cuenta_row(
        estado="CERRADA", saldo=Decimal("123.45"), saldo_retenido=Decimal("200.12")
    )
    original = fila.copy()
    db = _fake_conn([fila], [fila])
    resultado = service.obtener_saldo(cast(Connection, db), 501)
    assert (
        resultado.saldo
        == resultado.saldo_retenido
        == resultado.saldo_disponible
        == Decimal("0.00")
    )
    assert (resultado.id_cuenta, resultado.id_moneda) == (501, ID_MONEDA_USD)
    detalle = service.obtener_cuenta(cast(Connection, db), 501)
    assert detalle.saldo == original["saldo"]
    assert detalle.saldo_retenido == original["saldo_retenido"]
    assert fila == original
    assert db.consultas[0] == db.consultas[1]
    _assert_solo_lectura(db)


def test_saldo_rechaza_fecha_sin_zona():
    with pytest.raises(ValidationError):
        SaldoCuenta(
            id_cuenta=501,
            id_moneda=ID_MONEDA_USD,
            saldo=Decimal(0),
            saldo_retenido=Decimal(0),
            saldo_disponible=Decimal(0),
            fecha_consulta=datetime(2026, 11, 4),
        )


# Contrato sin servidor HTTP ni sockets.


def test_consultas_contrato_openapi_sin_sockets():
    contrato = app.openapi()
    for sufijo, operacion, modelo in [
        ("", "CTA02Listado", "PageCuenta"),
        ("/{idCuenta}", "CTA03", "CuentaDetalle"),
        ("/{idCuenta}/saldo", "CTA04", "SaldoCuenta"),
    ]:
        ruta = contrato["paths"][f"/api/v1/cuentas{sufijo}"]["get"]
        assert ruta["operationId"] == operacion
        assert ruta["x-roles"] == [
            "ASESOR",
            "CAJERO",
            "SUPERVISOR",
            "ADMIN",
            "CUMPLIMIENTO",
        ]
        assert ruta["responses"]["200"]["content"]["application/json"]["schema"][
            "$ref"
        ].endswith(f"/{modelo}")
        for status in ("400", "401", "403", "404"):
            problema = ruta["responses"][status]["content"]["application/problem+json"][
                "schema"
            ]
            assert {"type", "title", "status", "code", "detail", "traceId"} <= set(
                problema["required"]
            )
    parametros = {
        p["name"]: p["schema"]
        for p in contrato["paths"]["/api/v1/cuentas"]["get"]["parameters"]
    }
    assert set(parametros) == {
        "idCliente",
        "estado",
        "idAgencia",
        "page",
        "pageSize",
        "sort",
    }
    buscar = contrato["paths"]["/api/v1/cuentas/busqueda"]["post"]
    assert buscar["operationId"] == "CTA02"
    assert buscar["requestBody"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/BuscarCuentas")
    assert (
        "numeroCuenta"
        in contrato["components"]["schemas"]["BuscarCuentas"]["properties"]
    )
    assert {
        "type": "string",
        "minLength": 3,
        "maxLength": 3,
    } in parametros["idAgencia"]["anyOf"]
    assert parametros["page"]["default"] == parametros["page"]["minimum"] == 1
    assert parametros["pageSize"]["default"] == 20
    assert parametros["pageSize"]["minimum"] == 1
    assert parametros["pageSize"]["maximum"] == 100
    estados = parametros["estado"]["anyOf"][0]["enum"]
    assert estados == list(get_args(EstadoCuenta))
    assert "CERRADA" in estados and "Cerrada" not in estados
    esquemas = contrato["components"]["schemas"]
    assert esquemas["PageCuenta"]["properties"]["items"]["items"]["$ref"].endswith(
        "/CuentaResumen"
    )
    for modelo in ("Cuenta", "SaldoCuenta"):
        for campo in ("saldo", "saldoRetenido"):
            assert esquemas[modelo]["properties"][campo]["type"] == "number"
    assert esquemas["SaldoCuenta"]["properties"]["saldoDisponible"]["type"] == "number"
    assert esquemas["Cuenta"]["properties"]["idMoneda"]["const"] == ID_MONEDA_USD
    assert esquemas["SaldoCuenta"]["properties"]["idMoneda"]["const"] == ID_MONEDA_USD
    assert (
        esquemas["SaldoCuenta"]["properties"]["fechaConsulta"]["format"] == "date-time"
    )
    assert set(esquemas["Cuenta"]["properties"]) == set(
        Cuenta(**_cuenta_row()).model_dump(by_alias=True)
    )
    assert {
        r.path for r in router._revelacion_router.routes if isinstance(r, APIRoute)
    } == {"/{idCuenta}/revelacion", "/{idCuenta}/revelacion/desafio"}
    consultas = router._consultas_router.routes
    assert {r.path for r in consultas if isinstance(r, APIRoute)} == {
        "",
        "/busqueda",
        "/{idCuenta}",
        "/{idCuenta}/saldo",
        "/{idCuenta}/intereses",
        "/{idCuenta}/movimientos",
        "/{idCuenta}/autorizados",
        "/{idCuenta}/eventos",
    }
    assert all(isinstance(r, ProblemDetailsRoute) for r in consultas)
    assert any(d.dependency is require_auth for d in router.router.dependencies)
    apertura = contrato["paths"]["/api/v1/cuentas"]["post"]
    assert apertura["operationId"] == "CTA01"
    assert apertura["x-roles"] == ["ASESOR", "ADMIN"]
    assert apertura["responses"]["201"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/Cuenta")
    for status in ("400", "401", "403", "409", "422"):
        assert "application/problem+json" in apertura["responses"][status]["content"]
    cuerpo = esquemas["CuentaPendienteCreate"]
    assert set(cuerpo["required"]) == {"idCliente", "idSubProducto"}
    assert set(cuerpo["properties"]) == {*cuerpo["required"], "acreditacion"}
    assert set(esquemas["AcreditacionApertura"]["required"]) == {
        "idVersion",
        "idFirmante",
        "referencia",
    }
    assert all(
        isinstance(r, ProblemDetailsRoute) for r in router._apertura_router.routes
    )


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "page=-1",
        "pageSize=0",
        "pageSize=101",
        "pageSize=abc",
        "idCliente=abc",
        "idAgencia=1",
        "estado=Cerrada",
        "estado=PENDIENTE_ACTIVACION",
        "estado=DESCONOCIDO",
    ],
)
def test_cta02_validacion_real_de_query_sin_sockets(query):
    ruta = next(
        r
        for r in router._consultas_router.routes
        if isinstance(r, APIRoute) and r.endpoint is router.listar_cuentas
    )
    _, errores = request_params_to_args(ruta.dependant.query_params, QueryParams(query))
    assert errores


def test_cta02_listado_conserva_filtros_no_sensibles():
    ruta = next(
        r
        for r in router._consultas_router.routes
        if isinstance(r, APIRoute) and r.endpoint is router.listar_cuentas
    )
    valores, errores = request_params_to_args(
        ruta.dependant.query_params,
        QueryParams(
            "idCliente=125&idAgencia=001&estado=CERRADA&page=2&pageSize=100&sort=idCuenta,desc"
        ),
    )
    assert not errores
    assert valores == {
        "id_cliente": 125,
        "id_agencia": "001",
        "estado": "CERRADA",
        "page": 2,
        "page_size": 100,
        "sort": "idCuenta,desc",
    }


def test_router_apertura_conserva_payload_y_creado_por(monkeypatch: pytest.MonkeyPatch):
    db = _fake_conn()
    payload = CuentaPendienteCreate.model_validate(
        {"idCliente": 125, "idSubProducto": 20}
    )
    cuenta = Cuenta(**_cuenta_row())

    def abrir(conn, recibido, agencia, creado_por, *, registro):
        assert registro is not None
        assert conn is db
        assert recibido is payload
        assert agencia == "001"
        assert creado_por == 12
        return cuenta

    monkeypatch.setattr(service, "abrir_cuenta_pendiente", abrir)
    usuario = Usuario(
        id_usuario="user_prueba",
        id_sesion="session_prueba",
        id_organizacion=None,
        nombre="Asesor",
        email="asesor@example.ec",
        roles=("ASESOR",),
        permisos=permisos_de(("ASESOR",)),
        id_agencia="001",
    )
    assert (
        router.abrir_cuenta(
            payload,
            usuario,
            12,
            cast(Connection, db),
            Request({"type": "http", "headers": []}),
        )
        is cuenta
    )


@pytest.mark.parametrize(
    "filtros",
    [
        {},
        {
            "id_cliente": 125,
            "numero_cuenta": "00000501",
            "estado": "BLOQUEADA",
            "id_agencia": "001",
            "page": 2,
            "page_size": 3,
            "sort": "numeroCuenta,desc",
        },
    ],
)
def test_router_listado_propaga_parametros(filtros):
    db = _fake_conn([_cuenta_row(total=1)])
    request = Request({"type": "http", "headers": []})
    response = Response()
    resultado = router.buscar_cuentas(
        BuscarCuentas.model_validate(
            BuscarCuentas.model_construct(**filtros).model_dump(by_alias=True)
        ),
        cast(Connection, db),
        usuario_con_roles("ADMIN"),
        request,
        response,
    )
    assert response.headers["Cache-Control"] == "no-store"
    params = db.consultas[0][1]
    for nombre in ("id_cliente", "numero_cuenta", "estado", "id_agencia"):
        esperado = (
            "Bloqueada" if nombre == "estado" and filtros else filtros.get(nombre)
        )
        assert params[nombre] == esperado
    assert resultado.page == filtros.get("page", 1)
    assert resultado.page_size == filtros.get("page_size", 20)
    assert params["campo"] == ("NumeroCuenta" if filtros else "IdCuenta")
    assert params["direccion"] == ("desc" if filtros else "asc")
    _assert_solo_lectura(db)


@pytest.mark.parametrize("consulta", [router.obtener_cuenta, router.obtener_saldo])
def test_router_detalle_y_saldo_propagan_id(consulta):
    filas = [[_cuenta_row(id_cuenta=712)]]
    if consulta is router.obtener_cuenta:
        filas.append(
            [{"nombre_titular": "Titular de prueba", "motivo_estado": "Orden judicial"}]
        )
    db = _fake_conn(*filas)
    resultado = consulta(
        712,
        cast(Connection, db),
        usuario_con_roles("ADMIN"),
        Request({"type": "http", "headers": []}),
        Response(),
    )
    assert resultado.id_cuenta == 712
    assert db.consultas[0][1] == {"id_cuenta": 712, "agencia": None}
    if consulta is router.obtener_cuenta:
        assert resultado.model_dump()["nombre_titular"] == "Titular de prueba"
        assert resultado.model_dump()["motivo_estado"] == "Orden judicial"
        sql, parametros = db.consultas.pop()
        assert "WHERE c.IdCuenta=:id" in sql
        assert parametros == {"id": 712, "estado": "Activa"}
    _assert_solo_lectura(db)


@pytest.mark.parametrize("consulta", ["sort", "cuenta", "saldo"])
def test_consultas_errores_problem_details_sin_sockets(
    monkeypatch: pytest.MonkeyPatch, consulta
):
    db = _fake_conn() if consulta == "sort" else _fake_conn([])

    async def ejecutar(request):
        if consulta == "sort":
            router.listar_cuentas(
                cast(Connection, db),
                usuario_con_roles("ADMIN"),
                request,
                Response(),
                sort="idCuenta,otro",
            )
        elif consulta == "cuenta":
            router.obtener_cuenta(
                999,
                cast(Connection, db),
                usuario_con_roles("ADMIN"),
                request,
                Response(),
            )
        else:
            router.obtener_saldo(
                999,
                cast(Connection, db),
                usuario_con_roles("ADMIN"),
                request,
                Response(),
            )
        raise AssertionError("La consulta debía fallar")

    # El wrapper real convierte la excepción de servicio; se omite solo el motor DI.
    monkeypatch.setattr(APIRoute, "get_route_handler", lambda self: ejecutar)
    ruta = next(
        r for r in router._consultas_router.routes if isinstance(r, ProblemDetailsRoute)
    )
    respuesta = asyncio.run(
        ruta.get_route_handler()(
            Request(
                {"type": "http", "headers": [], "state": {"trace_id": "cuentas-test"}}
            )
        )
    )
    body = json.loads(bytes(respuesta.body))
    assert respuesta.media_type == "application/problem+json"
    if consulta == "sort":
        assert respuesta.status_code == 400
        assert body["code"] == "SORT_INVALIDO"
    else:
        assert respuesta.status_code == 404
        assert body["code"] == "CUENTA_NO_ENCONTRADA"
    assert {"type", "title", "status", "code", "detail", "traceId"} <= body.keys()
    assert body["traceId"] == "cuentas-test"
    _assert_solo_lectura(db)


# CTA-05 / CTA-07 / CTA-08 / CTA-09: se mantienen todas las pruebas en este archivo.
_PERMITIDAS = {
    ("ACTIVA", "INACTIVA"),
    ("INACTIVA", "ACTIVA"),
    ("ACTIVA", "BLOQUEADA"),
    ("BLOQUEADA", "ACTIVA"),
}
_ESTADO_BD = {
    "ACTIVA": "Activa",
    "INACTIVA": "Inactiva",
    "BLOQUEADA": "Bloqueada",
}
_CUPO_BODY = {
    "cupoDiario": "400.00",
    "cupoMensual": "5000.00",
    "montoMaxTransaccion": "200.00",
    "maxTransaccionesDia": 10,
}
_CUPO_SOLICITADO = _CUPO_BODY | {
    "solicitadoPorCliente": True,
    "documentoVerificado": "C",
}


def _cupo_row(**cambios):
    return {
        "id_canal": 1,
        "origen": "Personalizado",
        "cupo_diario": Decimal("400.00"),
        "cupo_mensual": Decimal("5000.00"),
        "monto_max_transaccion": Decimal("200.00"),
        "max_transacciones_dia": 10,
        "fecha_vigencia": None,
        "consumido_hoy": Decimal("100.00"),
        "consumido_mes": Decimal("1200.00"),
        **cambios,
    }


def _historial_row(**cambios):
    return {
        "id_cupo_mod_his": 103,
        "cupo_diario_anterior": None,
        "cupo_diario_nuevo": Decimal("400.00"),
        "cupo_mensual_anterior": None,
        "cupo_mensual_nuevo": Decimal("5000.00"),
        "monto_max_tx_anterior": None,
        "monto_max_tx_nuevo": Decimal("200.00"),
        "modificado_por": 12,
        "fecha_modificacion": datetime(
            2026, 11, 4, 15, 30, tzinfo=timezone(timedelta(hours=-5))
        ),
        "total": 1,
        **cambios,
    }


def _cambiar(
    db: _FakeConn,
    estado: EstadoCuenta = "INACTIVA",
    motivo: str = "Solicitud del titular",
) -> Cuenta:
    return service.cambiar_estado_cuenta(
        cast(Connection, db),
        501,
        CuentaEstadoUpdate.model_validate({"estado": estado, "motivo": motivo}),
        12,
        "127.0.0.1",
        "cta05-test",
    )


@pytest.mark.parametrize("anterior", list(_ESTADO_BD))
@pytest.mark.parametrize("nuevo", list(_ESTADO_BD))
def test_cta05_matriz_completa(anterior, nuevo, eventos_auditados):
    previas = (
        [[{"id_cliente": 125}], [{"id_cliente": 125, "estado": "Activo"}], []]
        if nuevo == "ACTIVA"
        else []
    )
    respuestas = [*previas, [_cuenta_bd_row(estado=_ESTADO_BD[anterior])]]
    valida = (anterior, nuevo) in _PERMITIDAS
    if valida:
        respuestas.extend([[], [_cuenta_bd_row(estado=_ESTADO_BD[nuevo])]])
    db = _fake_conn(*respuestas)
    if valida:
        resultado = _cambiar(db, nuevo)
        assert resultado.estado == nuevo and resultado.id_moneda == 840
        assert db.commits == 1 and db.rollbacks == 0
        assert not db.respuestas
        sql, parametros = db.consultas[-2]
        assert parametros == {"id_cuenta": 501, "estado": _ESTADO_BD[nuevo]}
        assert "SET Estado = :estado" in sql
        assert all("Tarjeta." not in sql for sql, _ in db.consultas)
    else:
        with pytest.raises(HTTPException) as exc:
            _cambiar(db, nuevo)
        _assert_http_error(exc, 409, "TRANSICION_INVALIDA")
        assert db.commits == 0 and db.rollbacks == 1
        assert len(db.consultas) == len(previas) + 1
    assert "WITH (XLOCK, HOLDLOCK)" in db.consultas[len(previas)][0]
    (evento,) = eventos_auditados
    assert evento.usuario == 12 and evento.ip == "127.0.0.1"
    assert f"estadoAnterior={anterior}" in evento.descripcion
    assert f"estadoNuevo={nuevo}" in evento.descripcion
    assert "motivo=Solicitud del titular" in evento.descripcion
    assert "traceId=cta05-test" in evento.descripcion
    assert evento.resultado == ("Exitoso" if valida else "Fallido")


def test_cta05_no_cierra_sin_la_cola_de_aprobaciones():
    with pytest.raises(ValidationError):
        CuentaEstadoUpdate.model_validate(
            {"estado": "CERRADA", "motivo": "Solicitud del titular"}
        )


@pytest.mark.parametrize(
    "etapa",
    [
        "bloquear_cuenta",
        "actualizar_estado_cuenta",
        "obtener_cuenta_por_id",
        "commit",
    ],
)
def test_cta05_rollback_y_auditoria_ante_cualquier_fallo(
    monkeypatch, etapa, eventos_auditados
):
    db = _fake_conn([_cuenta_bd_row()], [], [_cuenta_bd_row()])

    def fallar(*args, **kwargs):
        raise RuntimeError("fallo simulado")

    monkeypatch.setattr(db if etapa == "commit" else repository, etapa, fallar)
    with pytest.raises(RuntimeError):
        _cambiar(db)
    assert db.rollbacks == 1 and db.commits == 0
    assert eventos_auditados[-1].resultado == "Fallido"


@pytest.mark.parametrize("motivo", ["", "   ", "x" * 301, "a\nb"])
def test_cta05_motivo_invalido(motivo):
    with pytest.raises(ValidationError):
        CuentaEstadoUpdate(estado="ACTIVA", motivo=motivo)


@pytest.mark.parametrize("campo", ["usuario", "modificadoPor", "creadoPor"])
def test_cta05_usuario_nunca_viene_del_body(campo):
    with pytest.raises(ValidationError):
        CuentaEstadoUpdate.model_validate(
            {"estado": "ACTIVA", "motivo": "válido", campo: 999}
        )


@pytest.mark.parametrize(
    "origen,vigencia", [("Personalizado", date(2026, 12, 1)), ("Producto", None)]
)
@pytest.mark.parametrize("hoy,mes", [("100.25", "1200.50"), ("0", "0")])
def test_cta07_efectivo_y_consumo_decimal_solo_lectura(origen, vigencia, hoy, mes):
    db = _fake_conn(
        [_cuenta_bd_row()],
        [
            _cupo_row(
                origen=origen,
                fecha_vigencia=vigencia,
                consumido_hoy=Decimal(hoy),
                consumido_mes=Decimal(mes),
            )
        ],
    )
    (resultado,) = service.obtener_cupos(cast(Connection, db), 501)
    assert resultado.origen == origen and resultado.fecha_vigencia == vigencia
    assert resultado.consumido_hoy == Decimal(
        hoy
    ) and resultado.consumido_mes == Decimal(mes)
    assert isinstance(resultado.cupo_diario, Decimal)
    assert db.commits == db.rollbacks == 0
    sql, params = db.consultas[-1]
    assert "Canal.fn_CupoVigenteFecha(:id_cuenta, canal.IdCanal, reloj.hoy)" in sql
    assert params == {"id_cuenta": 501, "id_canal": None}
    assert "t.Estado = 'Completada' AND t.TipoOperacion = 'Normal'" in sql
    assert "tt.Naturaleza = 'D'" in sql
    assert "f.Fecha >= l.inicio_mes AND f.Fecha <= l.hoy" in sql
    assert "t.IdFechaContable = l.IdFechaContable" in sql
    assert (
        "CAST(t.FechaHoraSistema" not in sql
        and "CONVERT(date, t.FechaHoraSistema" not in sql
    )
    assert "COALESCE(cons.consumido_hoy, 0)" in sql
    assert all(p not in sql.upper() for p in ("INSERT ", "UPDATE ", "DELETE ", "EXEC "))


def test_cta07_cuenta_inexistente_y_sin_cupos():
    db = _fake_conn([])
    with pytest.raises(HTTPException) as exc:
        service.obtener_cupos(cast(Connection, db), 501)
    _assert_http_error(exc, 404, "CUENTA_NO_ENCONTRADA")
    assert db.commits == db.rollbacks == 0
    db = _fake_conn([_cuenta_bd_row()], [])
    assert service.obtener_cupos(cast(Connection, db), 501) == []
    assert db.commits == db.rollbacks == 0


@pytest.mark.parametrize(
    ("catalogo", "fila", "por_operacion", "por_dia", "umbral"),
    [
        (None, None, 200, 500, None),
        (10, None, 200, 500, None),
        (10, (150, 750, 100), 150, 500, 100),
        (10, (None, 300, None), 200, 300, None),
    ],
)
def test_e602_cupo_efectivo_aplica_el_menor_tope_por_campo(
    catalogo, fila, por_operacion, por_dia, umbral
):
    conn = Mock(spec=Connection)
    conn.exec_driver_sql.return_value.scalar.return_value = catalogo
    fecha = date(2026, 11, 25)
    cupo = Mock()
    cupo.mappings.return_value.one_or_none.return_value = {
        "MontoMaxTransaccion": Decimal(200),
        "CupoDiario": Decimal(500),
        "CupoMensual": Decimal(2000),
        "MaxTransaccionesDia": 20,
    }
    limite = Mock()
    limite.mappings.return_value = (
        [
            dict(
                zip(
                    (
                        "MontoMaximoOperacion",
                        "MontoMaximoDiario",
                        "MontoRequiereAprobacion",
                    ),
                    fila,
                    strict=True,
                )
            )
        ]
        if fila is not None
        else []
    )
    conn.execute.side_effect = [cupo, limite]

    assert service.cupo_efectivo(
        conn, 501, 4, fecha, tipo="Retiro", grupo=7, agencia="001"
    ) == {
        "MontoMaxTransaccion": por_operacion,
        "CupoDiario": por_dia,
        "CupoMensual": Decimal(2000),
        "MaxTransaccionesDia": 20,
        "MontoRequiereAprobacion": umbral,
    }
    assert conn.execute.call_count == (1 if catalogo is None else 2)
    if catalogo is not None:
        consulta, parametros = conn.execute.call_args.args
        assert "Parametros.LimiteOperacion" in str(consulta)
        assert parametros == {
            "tipo": "Retiro",
            "canal": 4,
            "grupos": "[7]",
            "agencia": "001",
            "fecha": fecha,
        }


def test_e602_canal_sin_cupo_vigente_no_consulta_el_catalogo_institucional():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None

    assert (
        service.cupo_efectivo(
            conn, 501, 4, date(2026, 11, 25), tipo="Retiro", grupo=None, agencia="001"
        )
        is None
    )

    conn.exec_driver_sql.assert_not_called()


def _db_actualizar_cupo(anterior=None, efectivo=None, producto=None, previo=None):
    return _fake_conn(
        [_cuenta_bd_row()],
        [{"id_canal": 1}],
        [
            producto
            or _cupo_row(
                cupo_diario=Decimal(1000),
                cupo_mensual=Decimal(10000),
                monto_max_transaccion=Decimal(500),
                max_transacciones_dia=20,
            )
        ],
        [anterior] if anterior else [],
        [previo or efectivo or _cupo_row()],
        [],
        [],
        [efectivo or _cupo_row()],
        [],
    )


def _actualizar(db, **cambios):
    return service.actualizar_cupo(
        cast(Connection, db),
        501,
        1,
        CupoSolicitado.model_validate(_CUPO_SOLICITADO | cambios),
        12,
    )


@pytest.mark.parametrize("existe", [False, True])
@pytest.mark.parametrize("vencido", [False, True])
def test_cta08_crea_actualiza_historial_una_vez_y_respuesta_efectiva(existe, vencido):
    anterior = _cupo_row(cupo_diario=Decimal(300)) if existe else None
    efectivo = _cupo_row(origen="Producto") if vencido else _cupo_row()
    db = _db_actualizar_cupo(anterior, efectivo)
    resultado = _actualizar(db, fechaVigencia="2020-01-01" if vencido else None)
    assert resultado.origen == ("Producto" if vencido else "Personalizado")
    assert db.commits == 1 and db.rollbacks == 0 and not db.respuestas
    sql, params = db.consultas[-1]
    assert "INSERT Auditoria.EventoPendiente" in sql
    assert params["codigo"] == "CTA_CUPO_CAMBIADO"
    detalle = json.loads(params["contenido"])
    assert detalle["sujeto"] == "12"
    assert detalle["agencia"] == "001"
    assert detalle["cambios"]["modificadoPor"] == 12
    assert detalle["cambios"]["idCanal"] == 1
    assert (
        len([s for s, _ in db.consultas if "INSERT INTO Canal.CuposModHis" in s]) == 1
    )
    sql, params = db.consultas[5]
    assert (
        "UPDATE Canal.CanalCupoClienteCustom"
        if existe
        else "INSERT INTO Canal.CanalCupoClienteCustom"
    ) in sql
    assert params["modificado_por"] == 12
    assert params["fecha_vigencia"] == (date(2020, 1, 1) if vencido else None)
    assert "Estado = 'A'" in sql or "'A', :modificado_por" in sql
    sql, params = db.consultas[6]
    assert params["diario_anterior"] == (Decimal(300) if existe else None)
    assert params["cupo_diario"] == Decimal("400.00") and params["modificado_por"] == 12
    assert "IdCanalCupoCliente" in sql and "IdCanalCupo" in sql
    assert "p.IdSubProducto = c.IdSubProducto" in db.consultas[2][0]
    assert "WITH (HOLDLOCK)" in db.consultas[2][0]
    assert "WITH (UPDLOCK, HOLDLOCK)" in db.consultas[3][0]
    assert db.consultas[-2][1] == {"id_cuenta": 501, "id_canal": 1}


def _registrar_avisos(monkeypatch, db):
    """Avisos pedidos, con las consultas y confirmaciones que ya había."""
    pedidos: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        service.eventos,
        "cupo_cambiado",
        lambda _c, *datos: pedidos.append((*datos, len(db.consultas), db.commits)),
    )
    return pedidos


def test_cta08_avisa_lo_que_regia_y_lo_que_rige_antes_de_confirmar(monkeypatch):
    """Sin cupo propio o vencido regía el del producto, no lo que diga la fila guardada."""
    db = _db_actualizar_cupo(
        anterior=_cupo_row(cupo_diario=Decimal(50)),
        previo=_cupo_row(origen="Producto", cupo_diario=Decimal(1000)),
    )
    pedidos = _registrar_avisos(monkeypatch, db)
    _actualizar(db)
    ((cuenta, canal, antes, despues, consultas, confirmadas),) = pedidos
    assert (cuenta, canal) == (501, 1)
    assert (antes.cupo_diario, despues.cupo_diario) == (1000, 400)
    assert "fn_CupoVigenteFecha" in db.consultas[4][0]  # leído antes de guardar
    assert "CanalCupoClienteCustom" in db.consultas[5][0]
    assert consultas == len(db.consultas) and confirmadas == 0 and db.commits == 1


def test_cta08_si_el_aviso_falla_no_se_cambia_el_cupo(monkeypatch):
    db = _db_actualizar_cupo()

    def fallar(*_):
        raise RuntimeError("sin aviso")

    monkeypatch.setattr(service.eventos, "cupo_cambiado", fallar)
    with pytest.raises(RuntimeError, match="sin aviso"):
        _actualizar(db)
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("cupoDiario", "1001"),
        ("cupoMensual", "10001"),
        ("montoMaxTransaccion", "501"),
        ("maxTransaccionesDia", 21),
    ],
)
def test_cta08_cada_tope_maximo(campo, valor):
    body = {
        "cupoDiario": "1000",
        "cupoMensual": "10000",
        "montoMaxTransaccion": "500",
        "maxTransaccionesDia": 20,
        campo: valor,
    }
    db = _db_actualizar_cupo()
    with pytest.raises(HTTPException) as exc:
        _actualizar(db, **body)
    _assert_http_error(exc, 422, "CUPO_SOBRE_TOPE")
    assert db.rollbacks == 1 and db.commits == 0 and len(db.consultas) == 3


def test_cta08_asesor_no_modifica_cuenta_de_otra_agencia(monkeypatch):
    db = _fake_conn([{"id_cuenta": 501, "estado": "Activa", "id_agencia": "002"}])
    pedidos = _registrar_avisos(monkeypatch, db)
    with pytest.raises(HTTPException) as exc:
        service.actualizar_cupo(
            cast(Connection, db),
            501,
            1,
            CupoSolicitado.model_validate(_CUPO_SOLICITADO),
            12,
            agencia="001",
        )
    _assert_http_error(exc, 404, "CUENTA_NO_ENCONTRADA")
    assert db.rollbacks == 1 and db.commits == 0
    assert len(db.consultas) == 1 and not pedidos


def test_e609_cuenta_expone_tipo_certificado_aportacion():
    cuenta = Cuenta.model_validate(_cuenta_row(tipo_cuenta="CERTIFICADO_APORTACION"))

    assert cuenta.tipo_cuenta == "CERTIFICADO_APORTACION"


def test_e609_certificado_no_configura_cupos_fuera_de_ventanilla():
    db = _fake_conn(
        [
            _cuenta_bd_row(
                tipo_cuenta=None, codigo_tipo_producto="CERTIFICADO_APORTACION"
            )
        ],
        [{"id_canal": 2, "codigo_canal": "MOBI"}],
    )

    with pytest.raises(HTTPException) as exc:
        service.actualizar_cupo(
            cast(Connection, db),
            501,
            2,
            CupoSolicitado.model_validate(_CUPO_SOLICITADO),
            12,
        )

    _assert_http_error(exc, 409, "CERTIFICADO_SIN_CUPOS_FUERA_VENTANILLA")
    assert len(db.consultas) == 2
    assert db.rollbacks == 1 and db.commits == 0


@pytest.mark.parametrize(
    "cambios", [{"montoMaxTransaccion": "401"}, {"cupoMensual": "399"}]
)
def test_cta08_cupos_inconsistentes(cambios):
    db = _db_actualizar_cupo()
    with pytest.raises(HTTPException) as exc:
        _actualizar(db, **cambios)
    _assert_http_error(exc, 422, "CUPOS_INCONSISTENTES")
    assert db.rollbacks == 1 and db.commits == 0


@pytest.mark.parametrize(
    "etapa,codigo",
    [
        ("cuenta", "CUENTA_NO_ENCONTRADA"),
        ("canal", "CANAL_NO_ENCONTRADO"),
        ("producto", "CUPO_PRODUCTO_NO_CONFIGURADO"),
    ],
)
def test_cta08_recursos_ausentes(etapa, codigo):
    db = _db_actualizar_cupo()
    db.respuestas[{"cuenta": 0, "canal": 1, "producto": 2}[etapa]] = []
    with pytest.raises(HTTPException) as exc:
        _actualizar(db)
    _assert_http_error(exc, 422 if etapa == "producto" else 404, codigo)
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    "etapa",
    [
        "bloquear_cuenta",
        "obtener_canal",
        "bloquear_cupo_producto",
        "bloquear_cupo_personalizado",
        "guardar_cupo_personalizado",
        "insertar_historial_cupo",
        "consultar_cupos_efectivos",
        "encolar_evento",
        "commit",
    ],
)
def test_cta08_rollback_en_cada_etapa(monkeypatch, etapa):
    db = _db_actualizar_cupo()

    def fallar(*args, **kwargs):
        raise RuntimeError("fallo simulado")

    destino = {"commit": db, "encolar_evento": service}.get(etapa, repository)
    monkeypatch.setattr(destino, etapa, fallar)
    with pytest.raises(RuntimeError):
        _actualizar(db)
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    "filas", [[], [_cupo_row(), _cupo_row(id_canal=2)], [_cupo_row(origen="invalido")]]
)
@pytest.mark.parametrize("lectura", [4, -2])  # antes y después de guardar
def test_cta08_no_confirma_sin_respuesta_valida(filas, lectura):
    db = _db_actualizar_cupo()
    db.respuestas[lectura] = filas
    with pytest.raises((HTTPException, ValidationError)):
        _actualizar(db)
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    "cambios",
    [
        {"cupoDiario": "-0.01"},
        {"cupoMensual": "0.001"},
        {"montoMaxTransaccion": "NaN"},
        {"maxTransaccionesDia": 0},
        {"maxTransaccionesDia": True},
        {"maxTransaccionesDia": 1.5},
        {"maxTransaccionesDia": 32768},
        {"modificadoPor": 999},
    ],
)
def test_cta08_body_invalido(cambios):
    with pytest.raises(ValidationError):
        CupoUpdate.model_validate(_CUPO_BODY | cambios)


def test_cta08_error_de_tope_conserva_compatibilidad_global():
    from app.core.api.errors import traducir_error_bd

    error = DBAPIError(
        "SQL SECRETO", {}, Exception("42000", "privado (52003) (SQLExecDirectW)")
    )
    general = traducir_error_bd(error)
    assert general.status_code == 422
    assert isinstance(general.detail, dict)
    assert general.detail.get("code") == "CUPO_EXCEDE_PRODUCTO"

    especifico = traducir_error_bd(error, operacion="CTA08")
    assert especifico.status_code == 422
    assert isinstance(especifico.detail, dict)
    assert especifico.detail.get("code") == "CUPO_SOBRE_TOPE"


@pytest.mark.parametrize("campo", ["cupoDiario", "cupoMensual", "montoMaxTransaccion"])
@pytest.mark.parametrize("valor", [0, "0.00", "-0.01"])
def test_cta08_rechaza_cupos_no_positivos_antes_del_servicio(
    sesion_cuentas, monkeypatch, campo, valor
):

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario

    def no_ejecutar(*args, **kwargs):
        raise AssertionError("Un cupo no positivo debe rechazarse antes del servicio")

    monkeypatch.setattr(service, "actualizar_cupo", no_ejecutar)
    respuesta = asyncio.run(
        _http_cuentas(
            "PUT", "/api/v1/cuentas/501/cupos/1", _CUPO_SOLICITADO | {campo: valor}
        )
    )
    assert respuesta.status_code == 400
    assert respuesta.headers["content-type"].startswith("application/problem+json")
    assert respuesta.json()["code"] == "DATOS_INVALIDOS"
    assert respuesta.json()["errors"][0]["field"] == campo


def test_cta08_admite_el_minimo_positivo_representable_en_la_base():
    importe = Decimal("0.01")
    efectivo = _cupo_row(
        cupo_diario=importe,
        cupo_mensual=importe,
        monto_max_transaccion=importe,
        max_transacciones_dia=1,
    )
    db = _db_actualizar_cupo(efectivo=efectivo)
    resultado = _actualizar(
        db,
        cupoDiario="0.01",
        cupoMensual="0.01",
        montoMaxTransaccion="0.01",
        maxTransaccionesDia=1,
    )
    assert resultado.cupo_diario == resultado.cupo_mensual == importe
    assert resultado.monto_max_transaccion == importe
    parametros = db.consultas[5][1]
    for campo in ("cupo_diario", "cupo_mensual", "monto_max_transaccion"):
        assert parametros[campo] == importe
    assert db.commits == 1 and db.rollbacks == 0


def test_cta08_openapi_publica_importes_estrictamente_positivos():
    propiedades = app.openapi()["components"]["schemas"]["CupoSolicitado"]["properties"]
    for campo in ("cupoDiario", "cupoMensual", "montoMaxTransaccion"):
        numerico = next(p for p in propiedades[campo]["anyOf"] if p["type"] == "number")
        assert numerico["exclusiveMinimum"] == 0
        assert "minimum" not in numerico


@pytest.mark.parametrize(
    "page,total,filas",
    [
        (1, 1, [_historial_row()]),
        (7, 6, [{"id_cupo_mod_his": None, "total": 6}]),
        (1, 0, [{"id_cupo_mod_his": None, "total": 0}]),
    ],
)
def test_cta09_pagina_total_filtro_y_orden_estable(page, total, filas):
    db = _fake_conn([_cuenta_bd_row()], [{"id_canal": 1}], filas)
    respuesta = service.obtener_historial_cupo(cast(Connection, db), 501, 1, page=page)
    assert respuesta.total == total and respuesta.page == page
    assert len(respuesta.items) == (1 if page == total == 1 else 0)
    sql, params = db.consultas[-1]
    assert params == {
        "id_cuenta": 501,
        "id_canal": 1,
        "campo": "FechaModificacion",
        "direccion": "desc",
        "offset": (page - 1) * 20,
        "limite": page * 20,
    }
    assert "cc.IdCuenta = :id_cuenta AND cc.IdCanal = :id_canal" in sql
    assert "cc.IdCanalCupo = h.IdCanalCupoCliente" in sql
    assert "THEN h.FechaModificacion END DESC" in sql and "h.IdCupoModHis DESC" in sql
    assert "LEFT JOIN Historial" in sql
    if respuesta.items:
        assert respuesta.items[0].fecha_modificacion.utcoffset() == timedelta(hours=-5)
    assert db.commits == db.rollbacks == 0


@pytest.mark.parametrize("campo", ["fechaModificacion", "idCupoModHis"])
@pytest.mark.parametrize("direccion", ["asc", "desc"])
def test_cta09_sort_valido(campo, direccion):
    db = _fake_conn([_cuenta_bd_row()], [{"id_canal": 1}], [])
    service.obtener_historial_cupo(
        cast(Connection, db), 501, 1, sort=f"{campo},{direccion}"
    )
    sql, params = db.consultas[-1]
    assert params["campo"] == campo[0].upper() + campo[1:]
    assert params["direccion"] == direccion
    assert f"{campo},{direccion}" not in sql


@pytest.mark.parametrize(
    "sort",
    [
        "",
        "FechaModificacion,desc",
        "fechaModificacion,DESC",
        "fechaModificacion",
        "idCupoModHis,desc;DROP TABLE Canal.CuposModHis",
        "idCupoModHis,asc,desc",
        "idCuenta,asc",
    ],
)
def test_cta09_sort_invalido_o_inyeccion_no_consulta(sort):
    db = _fake_conn()
    with pytest.raises(HTTPException) as exc:
        service.obtener_historial_cupo(cast(Connection, db), 501, 1, sort=sort)
    _assert_http_error(exc, 400, "SORT_INVALIDO")
    assert not db.consultas and db.commits == db.rollbacks == 0


@pytest.mark.parametrize("cuenta", [False, True])
def test_cta09_cuenta_o_canal_inexistente(cuenta):
    db = _fake_conn([_cuenta_bd_row()], []) if cuenta else _fake_conn([])
    with pytest.raises(HTTPException) as exc:
        service.obtener_historial_cupo(cast(Connection, db), 501, 1)
    _assert_http_error(
        exc, 404, "CANAL_NO_ENCONTRADO" if cuenta else "CUENTA_NO_ENCONTRADA"
    )
    assert db.commits == db.rollbacks == 0


async def _http_cuentas(method, path, body=None):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        return await client.request(
            method, path, json=body, headers={"X-Request-Id": "cuentas-http"}
        )


@pytest.fixture
def sesion_cuentas(monkeypatch):
    from unittest.mock import Mock

    from app.core.database.db import cooperativa
    from app.core.security.auth import usuario_actual
    from app.modules.cuentas import estado_operativo
    from app.modules.cuentas import router as cuentas_api

    usuario = Usuario(
        id_usuario="user_cta",
        id_sesion="ses_cta",
        id_organizacion=None,
        nombre="Interno",
        email="interno@example.ec",
        roles=("ADMIN",),
        permisos=permisos_de(("ADMIN",)),
        id_agencia="001",
        id_interno=12,
    )
    monkeypatch.setattr(service, "obtener_cuenta", lambda *a: Cuenta(**_cuenta_row()))
    monkeypatch.setattr(estado_operativo, "bloquear", lambda *a: None)
    monkeypatch.setattr(cuentas_api, "encolar_evento", lambda *a, **k: None)
    monkeypatch.setattr(service.audit, "registrar", lambda *a: None)
    monkeypatch.setattr(
        service, "obtener_cupos", lambda *a: [service.CupoEfectivo(**_cupo_row())]
    )
    monkeypatch.setattr(
        service, "actualizar_cupo", lambda *a, **k: service.CupoEfectivo(**_cupo_row())
    )
    monkeypatch.setattr(
        service,
        "obtener_historial_cupo",
        lambda *a, **k: service.PageCupoHistorial(
            items=[], page=1, page_size=20, total=0
        ),
    )
    app.dependency_overrides[cooperativa] = lambda: Mock()
    yield usuario, usuario_actual
    app.dependency_overrides.clear()


_RUTAS_NUEVAS = [
    (
        "PATCH",
        "/api/v1/cuentas/501/estado",
        {"estado": "BLOQUEADA", "motivo": "PREVENTIVO"},
        {"ASESOR", "SUPERVISOR", "CUMPLIMIENTO"},
    ),
    ("GET", "/api/v1/cuentas/501/cupos", None, {"ASESOR", "SUPERVISOR", "ADMIN"}),
    (
        "PUT",
        "/api/v1/cuentas/501/cupos/1",
        _CUPO_SOLICITADO,
        {"ASESOR", "SUPERVISOR", "ADMIN"},
    ),
    (
        "GET",
        "/api/v1/cuentas/501/cupos/1/historial",
        None,
        {"SUPERVISOR", "AUDITOR", "ADMIN"},
    ),
]


@pytest.mark.parametrize("method,path,body,permitidos", _RUTAS_NUEVAS)
@pytest.mark.parametrize(
    "rol",
    [
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
        "AUDITOR",
        "CUMPLIMIENTO",
        "CAJERO",
        "CONTADOR",
        "APROBADOR_CREDITO",
    ],
)
def test_cta_roles_efectivos_http(
    sesion_cuentas, monkeypatch, method, path, body, permitidos, rol
):
    from dataclasses import replace

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: replace(
        usuario, roles=(rol,), permisos=permisos_de((rol,))
    )
    respuesta = asyncio.run(_http_cuentas(method, path, body))
    permitido = rol in permitidos and not (path.endswith("/estado") and rol == "ASESOR")
    assert respuesta.status_code == (200 if permitido else 403)
    if not permitido:
        assert respuesta.json()["code"] == "SIN_PERMISO"
        assert respuesta.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize("method,path,body,permitidos", _RUTAS_NUEVAS)
def test_cta_sin_sesion_401(sesion_cuentas, method, path, body, permitidos):
    respuesta = asyncio.run(_http_cuentas(method, path, body))
    assert respuesta.status_code == 401
    assert respuesta.json()["traceId"] == "cuentas-http"


@pytest.mark.parametrize("index", [0, 2])
def test_cta_escrituras_exigen_usuario_auditoria_real(
    sesion_cuentas, monkeypatch, index
):

    usuario, dependencia = sesion_cuentas
    from dataclasses import replace

    app.dependency_overrides[dependencia] = lambda: replace(usuario, id_interno=None)
    method, path, body, _ = _RUTAS_NUEVAS[index]
    respuesta = asyncio.run(_http_cuentas(method, path, body))
    assert (
        respuesta.status_code == 403
        # require_auth lo rechaza antes de la ruta
        and respuesta.json()["code"] == "USUARIO_NO_REGISTRADO"
    )


@pytest.mark.parametrize("falla_auditoria", [False, True])
def test_cta05_router_encola_antes_del_commit(
    sesion_cuentas, monkeypatch, falla_auditoria
):
    from dataclasses import replace

    from app.core.config.logs import trace_id_actual
    from app.modules.cuentas import estado_operativo
    from app.modules.cuentas import router as cuentas_api

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: replace(
        usuario, roles=("SUPERVISOR",)
    )
    llamadas = []

    def cambiar(*args):
        llamadas.append(args)

    monkeypatch.setattr(estado_operativo, "bloquear", cambiar)
    eventos = []

    def encolar(conn, **evento):
        conn.commit.assert_not_called()
        assert trace_id_actual.get() == "cuentas-http"
        eventos.append(evento)
        if falla_auditoria:
            raise HTTPException(status_code=503)

    monkeypatch.setattr(cuentas_api, "encolar_evento", encolar)
    respuesta = asyncio.run(_http_cuentas(*_RUTAS_NUEVAS[0][:3]))
    assert respuesta.status_code == (503 if falla_auditoria else 200)
    assert llamadas[0][1:] == (501, "001", "PREVENTIVO", 12)
    conn = llamadas[0][0]
    assert conn.commit.call_count == (0 if falla_auditoria else 1)
    assert conn.rollback.call_count == (1 if falla_auditoria else 0)
    assert eventos[0]["origen"] == "127.0.0.1"
    assert eventos[0]["codigo"] == "CTA_BLOQUEO"
    assert eventos[0]["id_interno"] == 12
    assert eventos[0]["agencia"] == "001"


def test_cta_nuevos_contratos_openapi():
    contrato = app.openapi()
    for method, path, _, roles in _RUTAS_NUEVAS:
        path = path.replace("/501", "/{idCuenta}").replace("/1/", "/{idCanal}/")
        if path.endswith("/cupos/1"):
            path = path[:-1] + "{idCanal}"
        op = contrato["paths"][path][method.lower()]
        esperado = {"PATCH": "CTA05", "PUT": "CTA08"}.get(
            method, "CTA09" if "historial" in path else "CTA07"
        )
        assert op["operationId"] == esperado and set(op["x-roles"]) == roles
        assert op["security"]
        for status in ("400", "401", "403", "404", "409", "422", "500"):
            assert "application/problem+json" in op["responses"][status]["content"]
    esquemas = contrato["components"]["schemas"]
    assert set(esquemas["CuentaEstadoUpdate"]["properties"]) == {
        "estado",
        "motivo",
        "documentoVerificado",
    }
    assert esquemas["CuentaEstadoUpdate"]["properties"]["estado"]["enum"] == list(
        _ESTADO_BD
    )
    # Pydantic distingue esquemas de entrada (Decimal) y salida (Money).
    efectivo = esquemas["CupoEfectivo"]["properties"]
    assert set(efectivo) == {
        "idCanal",
        "origen",
        "cupoDiario",
        "cupoMensual",
        "montoMaxTransaccion",
        "maxTransaccionesDia",
        "fechaVigencia",
        "consumidoHoy",
        "consumidoMes",
        "topeDiarioProducto",
        "topeMensualProducto",
        "topeTransaccionProducto",
        "topeFrecuenciaProducto",
    }
    for campo in (
        "cupoDiario",
        "cupoMensual",
        "montoMaxTransaccion",
        "consumidoHoy",
        "consumidoMes",
    ):
        assert efectivo[campo]["type"] == "number"
    assert esquemas["Cuenta"]["properties"]["idMoneda"]["const"] == 840


@pytest.mark.parametrize("index", [0, 2])
def test_cta_escrituras_rechazan_body_extra_http(sesion_cuentas, monkeypatch, index):
    from dataclasses import replace

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: (
        replace(usuario, roles=("SUPERVISOR",)) if index == 0 else usuario
    )
    method, path, body, _ = _RUTAS_NUEVAS[index]
    respuesta = asyncio.run(_http_cuentas(method, path, body | {"modificadoPor": 999}))
    assert respuesta.status_code == 400
    assert respuesta.json()["code"] == "DATOS_INVALIDOS"
    assert respuesta.json()["errors"][0]["field"] == "modificadoPor"


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "pageSize=0",
        "pageSize=101",
        "pageSize=abc",
        "page=1&page=2",
        "idCliente=125",
    ],
)
def test_cta09_validacion_http_de_paginacion_y_parametros(sesion_cuentas, query):
    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario
    respuesta = asyncio.run(
        _http_cuentas("GET", "/api/v1/cuentas/501/cupos/1/historial?" + query)
    )
    assert respuesta.status_code == 400
    assert respuesta.headers["content-type"].startswith("application/problem+json")


def test_cta09_convierte_datetime2_local_sin_inventar_columnas():
    db = _fake_conn(
        [_cuenta_bd_row()],
        [{"id_canal": 1}],
        [_historial_row(fecha_modificacion=datetime(2026, 11, 4, 15, 30))],
    )
    (item,) = service.obtener_historial_cupo(cast(Connection, db), 501, 1).items
    assert item.fecha_modificacion.isoformat() == "2026-11-04T15:30:00-05:00"


@pytest.mark.parametrize(
    "etapa", ["guardar_cupo_personalizado", "insertar_historial_cupo", "commit"]
)
def test_cta08_trigger_rollback_y_error_http_sanitizado(
    sesion_cuentas, monkeypatch, etapa
):

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario
    # Restaurar solo el servicio: se conservan los dobles de auditoría y autenticación.
    monkeypatch.setattr(service, "actualizar_cupo", _actualizar_cupo_servicio)
    db = _db_actualizar_cupo()

    def fallar(*args, **kwargs):
        raise DBAPIError(
            "SQL_SECRETO",
            {"parametro": "DATO_PRIVADO"},
            Exception("42000", "mensaje privado (52003) (SQLExecDirectW)"),
        )

    monkeypatch.setattr(db if etapa == "commit" else repository, etapa, fallar)
    from app.core.database.db import cooperativa

    app.dependency_overrides[cooperativa] = lambda: db
    respuesta = asyncio.run(
        _http_cuentas("PUT", "/api/v1/cuentas/501/cupos/1", _CUPO_SOLICITADO)
    )
    assert respuesta.status_code == 422
    assert respuesta.json()["code"] == "CUPO_SOBRE_TOPE"
    assert all(
        secreto not in respuesta.text
        for secreto in ("SQL_SECRETO", "DATO_PRIVADO", "mensaje privado")
    )
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    "estado", ["Pendiente", "Inactivo", "Bloqueado", "Suspendido", "Eliminado"]
)
def test_cta05_no_reactiva_cuenta_de_cliente_no_activo(estado):
    db = _fake_conn([{"id_cliente": 125}], [{"id_cliente": 125, "estado": estado}])
    with pytest.raises(HTTPException) as exc:
        _cambiar(db, "ACTIVA")
    _assert_http_error(exc, 409, "CLIENTE_NO_ACTIVO")
    assert db.commits == 0 and db.rollbacks == 1
    assert not any("UPDATE " in sql for sql, _ in db.consultas)


def test_cta05_riesgo_rechazado_impide_reactivar_incluso_con_cliente_activo():
    db = _fake_conn(
        [{"id_cliente": 125}],
        [{"id_cliente": 125, "estado": "Activo"}],
        [{"resultado_evaluacion": "Rechazado"}],
    )
    with pytest.raises(HTTPException) as exc:
        _cambiar(db, "ACTIVA")
    _assert_http_error(exc, 409, "RIESGO_RECHAZADO")
    assert db.commits == 0 and db.rollbacks == 1


def test_cta05_reactivacion_serializa_cliente_antes_de_cuenta():
    db = _fake_conn(
        [{"id_cliente": 125}],
        [{"id_cliente": 125, "estado": "Activo"}],
        [],
        [_cuenta_bd_row(estado="Inactiva")],
        [],
        [_cuenta_bd_row(estado="Activa")],
    )
    assert _cambiar(db, "ACTIVA").estado == "ACTIVA"
    assert "Clientes.Cliente WITH (UPDLOCK, HOLDLOCK)" in db.consultas[1][0]
    assert "Cuentas.Cuenta AS c WITH (XLOCK, HOLDLOCK)" in db.consultas[3][0]
    assert db.commits == 1 and db.rollbacks == 0


def test_cta05_reactivacion_de_cuenta_inexistente():
    db = _fake_conn([])
    with pytest.raises(HTTPException) as exc:
        _cambiar(db, "ACTIVA")
    _assert_http_error(exc, 404, "CUENTA_NO_ENCONTRADA")
    assert db.rollbacks == 1 and db.commits == 0


def _movimiento_row(**cambios):
    return {
        "id_movimiento": 801,
        "id_transaccion": 901,
        "numero_comprobante": "COMP-901",
        "tipo_transaccion": "TRANSFERENCIA",
        "tipo_movimiento": "C",
        "rol_cuenta": "Destino",
        "monto": Decimal("50.25"),
        "saldo_anterior": Decimal("100.00"),
        "saldo_posterior": Decimal("150.25"),
        "fecha_contable": date(2026, 11, 9),
        "fecha_hora_sistema": datetime(2026, 11, 8, 20, 0),
        "id_canal": 1,
        "total": 1,
        **cambios,
    }


def _movimientos(db, **cambios):
    return service.listar_movimientos(
        cast(Connection, db),
        501,
        **{
            "desde": date(2026, 11, 1),
            "hasta": date(2026, 11, 9),
            **cambios,
        },
    )


def test_cta06_usa_movimientos_propios_y_fecha_contable_con_saldos_historicos():
    db = _fake_conn([_cuenta_bd_row(estado="Cerrada")], [_movimiento_row()])
    resultado = _movimientos(db, tipo_transaccion="TRANSFERENCIA")
    item = resultado.items[0]
    assert (item.saldo_anterior, item.saldo_posterior) == (
        Decimal("100.00"),
        Decimal("150.25"),
    )
    assert item.fecha_contable == date(2026, 11, 9)
    assert item.fecha_hora_sistema.utcoffset() == timedelta(hours=-5)
    assert item.rol_cuenta == "Destino"
    assert (
        resultado.model_dump(mode="json", by_alias=True)["items"][0]["saldoPosterior"]
        == 150.25
    )
    sql, params = db.consultas[1]
    assert "m.IdCuenta=:id_cuenta" in sql
    assert "m.SaldoAnterior" in sql and "m.SaldoPosterior" in sql
    assert "f.Fecha>=:desde AND f.Fecha<=:hasta" in sql
    assert "f.IdFechaContable=m.IdFechaContable" in sql
    assert "t.IdCuenta=:id_cuenta" not in sql and "t.Estado" not in sql
    assert params["tipo_transaccion"] == "TRANSFERENCIA"
    assert params["campo"] == "FechaHoraSistema" and params["direccion"] == "desc"
    assert db.commits == db.rollbacks == 0


def test_cta06_reverso_se_muestra_junto_al_movimiento_original():
    original = _movimiento_row(
        tipo_movimiento="D",
        rol_cuenta="Origen",
        saldo_anterior=Decimal(100),
        saldo_posterior=Decimal("49.75"),
        total=2,
    )
    reverso = _movimiento_row(
        id_movimiento=802,
        id_transaccion=902,
        saldo_anterior=Decimal("49.75"),
        saldo_posterior=Decimal(100),
        rol_cuenta="Origen",
        total=2,
    )
    db = _fake_conn([_cuenta_bd_row()], [reverso, original])
    resultado = _movimientos(db)
    assert resultado.total == 2
    assert [m.tipo_movimiento for m in resultado.items] == ["C", "D"]
    assert [m.id_transaccion for m in resultado.items] == [902, 901]


@pytest.mark.parametrize("total", [0, 8])
def test_cta06_pagina_vacia_conserva_total(total):
    db = _fake_conn([_cuenta_bd_row()], [{"id_movimiento": None, "total": total}])
    resultado = _movimientos(db, page=3, page_size=5)
    assert resultado.items == [] and resultado.total == total
    assert resultado.page == 3 and resultado.page_size == 5
    assert db.consultas[1][1]["offset"] == 10


@pytest.mark.parametrize(
    "cambios,code",
    [
        ({"desde": date(2026, 11, 10)}, "RANGO_FECHAS_INVALIDO"),
        ({"page": 0}, "PAGINACION_INVALIDA"),
        ({"page_size": 101}, "PAGINACION_INVALIDA"),
        ({"sort": "monto; DROP TABLE Cuenta,asc"}, "SORT_INVALIDO"),
        ({"sort": "idCuenta,desc"}, "SORT_INVALIDO"),
    ],
)
def test_cta06_filtros_invalidos_no_consultan(cambios, code):
    db = _fake_conn()
    with pytest.raises(HTTPException) as exc:
        _movimientos(db, **cambios)
    _assert_http_error(exc, 400, code)
    assert not db.consultas


def test_cta06_cuenta_inexistente_no_parece_cuenta_sin_movimientos():
    db = _fake_conn([])
    with pytest.raises(HTTPException) as exc:
        _movimientos(db)
    _assert_http_error(exc, 404, "CUENTA_NO_ENCONTRADA")


def test_cta06_tipo_transaccion_se_liga_como_valor():
    db = _fake_conn([_cuenta_bd_row()], [{"id_movimiento": None, "total": 0}])
    valor = "' OR 1=1 --"
    _movimientos(db, tipo_transaccion=valor, sort="monto,asc")
    sql, params = db.consultas[1]
    assert valor not in sql and params["tipo_transaccion"] == valor
    assert params["campo"] == "Monto" and "m.IdMovimiento DESC" in sql


@pytest.mark.parametrize(
    "query",
    [
        "",
        "desde=2026-11-01",
        "desde=no-fecha&hasta=2026-11-09",
        "desde=2026-11-01&hasta=2026-11-09&pageSize=101",
        "desde=2026-11-01&hasta=2026-11-09&desconocido=1",
        "desde=2026-11-01&hasta=2026-11-09&desde=2026-11-02",
    ],
)
def test_cta06_http_rechaza_fechas_ausentes_y_parametros_invalidos(
    sesion_cuentas, query
):
    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario
    respuesta = asyncio.run(
        _http_cuentas("GET", "/api/v1/cuentas/501/movimientos?" + query)
    )
    assert respuesta.status_code == 400
    assert respuesta.headers["content-type"] == "application/problem+json"


def test_cta06_http_propaga_aliases_y_rango_inclusivo(sesion_cuentas, monkeypatch):
    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario
    recibidos = {}

    def consultar(conn, id_cuenta, **kwargs):
        recibidos.update(id_cuenta=id_cuenta, **kwargs)
        return service.PageMovimientoCuenta(items=[], page=2, page_size=10, total=0)

    monkeypatch.setattr(service, "listar_movimientos", consultar)
    respuesta = asyncio.run(
        _http_cuentas(
            "GET",
            "/api/v1/cuentas/501/movimientos?desde=2026-11-09&hasta=2026-11-09&tipoTransaccion=RETIRO&page=2&pageSize=10&sort=idMovimiento,asc",
        )
    )
    assert respuesta.status_code == 200
    assert recibidos == {
        "id_cuenta": 501,
        "agencia": None,
        "desde": date(2026, 11, 9),
        "hasta": date(2026, 11, 9),
        "tipo_transaccion": "RETIRO",
        "page": 2,
        "page_size": 10,
        "sort": "idMovimiento,asc",
    }


def test_cta06_openapi_publica_fechas_obligatorias_y_respuesta():
    ruta = app.openapi()["paths"]["/api/v1/cuentas/{idCuenta}/movimientos"]["get"]
    assert ruta["operationId"] == "CTA06"
    assert ruta["x-roles"] == [
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ]
    parametros = {p["name"]: p for p in ruta["parameters"]}
    assert parametros["desde"]["required"] and parametros["hasta"]["required"]
    assert ruta["responses"]["200"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/PageMovimientoCuenta")


@pytest.mark.parametrize(
    "cambios",
    [
        {"maxTransaccionesDia": 5, "fechaVigencia": "2027-01-01"},
        {"maxTransaccionesDia": 10, "fechaVigencia": None},
    ],
)
def test_cta08_conserva_configuracion_sin_ampliar_esquema_del_historial(cambios):
    anterior = _cupo_row(fecha_vigencia=date(2026, 12, 31))
    db = _db_actualizar_cupo(anterior)
    _actualizar(db, **cambios)
    _, guardados = db.consultas[5]
    assert guardados["max_transacciones_dia"] == cambios["maxTransaccionesDia"]
    assert guardados["fecha_vigencia"] == (
        date.fromisoformat(cambios["fechaVigencia"])
        if cambios["fechaVigencia"]
        else None
    )
    sql, params = db.consultas[6]
    assert "MaxTransaccionesDiaAnterior" not in sql and "FechaVigenciaNueva" not in sql
    assert params["diario_anterior"] == anterior["cupo_diario"]
    assert params["modificado_por"] == 12
    assert db.commits == 1 and db.rollbacks == 0


def test_cta08_primer_cupo_sigue_guardando_historial_original():
    db = _db_actualizar_cupo()
    _actualizar(db, maxTransaccionesDia=5, fechaVigencia="2027-01-01")
    params = db.consultas[6][1]
    assert (
        params["diario_anterior"]
        is params["mensual_anterior"]
        is params["max_anterior"]
        is None
    )
    assert params["cupo_diario"] == Decimal(400) and params["modificado_por"] == 12


def test_cta09_devuelve_contrato_original_sin_columnas_retiradas():
    fila = _historial_row()
    db = _fake_conn([_cuenta_bd_row()], [{"id_canal": 1}], [fila])
    respuesta = service.obtener_historial_cupo(cast(Connection, db), 501, 1)
    item = respuesta.model_dump(mode="json", by_alias=True)["items"][0]
    assert set(item) == {
        "idCupoModHis",
        "cupoDiarioAnterior",
        "cupoDiarioNuevo",
        "cupoMensualAnterior",
        "cupoMensualNuevo",
        "montoMaxTxAnterior",
        "montoMaxTxNuevo",
        "modificadoPor",
        "fechaModificacion",
        "solicitadoPorCliente",
        "documentoVerificado",
    }
    sql = db.consultas[2][0]
    assert "MaxTransaccionesDia" not in sql and "FechaVigencia" not in sql


def test_cta09_entradas_anteriores_conservan_importes_desconocidos_en_null():
    fila = _historial_row()
    db = _fake_conn([_cuenta_bd_row()], [{"id_canal": 1}], [fila])
    item = service.obtener_historial_cupo(cast(Connection, db), 501, 1).items[0]
    assert (
        item.cupo_diario_anterior
        is item.cupo_mensual_anterior
        is item.monto_max_tx_anterior
        is None
    )


def test_cta09_openapi_no_publica_columnas_retiradas():
    propiedades = app.openapi()["components"]["schemas"]["CupoHistorial"]["properties"]
    for nombre in (
        "maxTransaccionesDiaAnterior",
        "maxTransaccionesDiaNuevo",
        "fechaVigenciaAnterior",
        "fechaVigenciaNueva",
    ):
        assert nombre not in propiedades


def test_seg030_cajero_recibe_solo_terminacion(sesion_cuentas, monkeypatch):
    # REQ cruce K-DAT-06
    # REQ asvs 14.2.6
    from app.modules.cuentas.schemas import CuentaResumen

    _, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario_con_roles("CAJERO")
    cuenta = CuentaResumen.model_validate(_cuenta_row(numero_cuenta="0012345678"))
    consulta = Mock(
        return_value=service.PageCuenta(items=[cuenta], page=1, page_size=20, total=1)
    )
    monkeypatch.setattr(service, "listar_cuentas", consulta)
    respuesta = asyncio.run(
        _http_cuentas(
            "POST", "/api/v1/cuentas/busqueda", {"numeroCuenta": "0012345678"}
        )
    )
    assert respuesta.status_code == 200, respuesta.text
    item = respuesta.json()["items"][0]
    assert item["numeroCuenta"] == "******5678"
    assert item["idCuenta"] == cuenta.id_cuenta
    assert "0012345678" not in respuesta.text
    assert consulta.call_args.kwargs["numero_cuenta"] == "0012345678"
    assert respuesta.headers["cache-control"] == "no-store"


def test_cta02_rechaza_numero_en_la_url(sesion_cuentas, monkeypatch):
    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario
    consulta = Mock()
    monkeypatch.setattr(service, "listar_cuentas", consulta)
    respuesta = asyncio.run(
        _http_cuentas("GET", "/api/v1/cuentas?numeroCuenta=00000501")
    )
    assert respuesta.status_code == 400
    assert "00000501" not in respuesta.text
    consulta.assert_not_called()


def test_cta02_post_limita_agencia_y_audita_sin_numero(sesion_cuentas, monkeypatch):
    from app.core.config.logs import trace_id_actual

    _, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario_con_roles("ASESOR")
    consulta = Mock(
        return_value=service.PageCuenta(items=[], page=1, page_size=20, total=0)
    )
    monkeypatch.setattr(service, "listar_cuentas", consulta)
    eventos = []
    monkeypatch.setattr(
        service.audit,
        "registrar",
        lambda evento: eventos.append((trace_id_actual.get(), evento)),
    )
    payload = {"numeroCuenta": "00000501"}
    respuesta = asyncio.run(_http_cuentas("POST", "/api/v1/cuentas/busqueda", payload))
    assert respuesta.status_code == 200
    assert respuesta.headers["cache-control"] == "no-store"
    assert consulta.call_args.kwargs["id_agencia"] == "001"
    assert consulta.call_args.kwargs["numero_cuenta"] == "00000501"

    denegada = asyncio.run(
        _http_cuentas(
            "POST", "/api/v1/cuentas/busqueda", payload | {"idAgencia": "002"}
        )
    )
    assert denegada.status_code == 403
    assert consulta.call_count == 1
    assert [
        (trace, evento.resultado)
        for trace, evento in eventos
        if evento.accion == "CTA_CONSULTA"
    ] == [
        ("cuentas-http", "Exitoso"),
        ("cuentas-http", "Fallido"),
    ]
    assert all("00000501" not in evento.descripcion for _, evento in eventos)


@pytest.mark.parametrize(
    "sufijo", ["", "/saldo", "/cupos", "/movimientos?desde=2026-11-09&hasta=2026-11-09"]
)
def test_cta_recurso_fuera_de_agencia_no_devuelve_datos(
    sesion_cuentas, monkeypatch, sufijo
):
    from app.core.database.db import cooperativa

    _, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario_con_roles("ASESOR")
    monkeypatch.setattr(service, "obtener_cuenta", _OBTENER_CUENTA_REAL)
    monkeypatch.setattr(service, "obtener_cupos", _OBTENER_CUPOS_REAL)
    db = _fake_conn([])
    app.dependency_overrides[cooperativa] = lambda: db
    respuesta = asyncio.run(_http_cuentas("GET", f"/api/v1/cuentas/501{sufijo}"))
    assert respuesta.status_code == 404
    assert db.consultas[0][1] == {"id_cuenta": 501, "agencia": "001"}
    assert "c.IdAgencia = :agencia" in db.consultas[0][0]


@pytest.mark.parametrize(
    ("rol", "agencia"), [("ASESOR", "001"), ("SUPERVISOR", None), ("ADMIN", None)]
)
def test_cta07_y_cta08_usan_el_mismo_alcance_de_agencia(
    sesion_cuentas, monkeypatch, rol, agencia
):
    _, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: usuario_con_roles(rol)
    cupo = service.CupoEfectivo(**_cupo_row())
    consulta, cambio = Mock(return_value=[cupo]), Mock(return_value=cupo)
    monkeypatch.setattr(service, "obtener_cupos", consulta)
    monkeypatch.setattr(service, "actualizar_cupo", cambio)
    ruta = "/api/v1/cuentas/501/cupos"
    leida = asyncio.run(_http_cuentas("GET", ruta))
    cambiada = asyncio.run(_http_cuentas("PUT", f"{ruta}/1", _CUPO_SOLICITADO))
    assert leida.status_code == cambiada.status_code == 200
    assert consulta.call_args.args[1:] == (501, agencia)
    assert cambio.call_args.kwargs["agencia"] == agencia


def test_cta07_asesor_sin_agencia_activa(sesion_cuentas):
    from dataclasses import replace

    usuario, dependencia = sesion_cuentas
    app.dependency_overrides[dependencia] = lambda: replace(
        usuario, roles=("ASESOR",), id_agencia=None
    )
    respuesta = asyncio.run(_http_cuentas("GET", "/api/v1/cuentas/501/cupos"))
    assert respuesta.status_code == 403
    assert respuesta.json()["code"] == "AGENCIA_REQUERIDA"


def test_e601_anulacion_revierte_si_no_se_puede_encolar(monkeypatch):
    from unittest.mock import Mock

    conn = Mock()
    conn.execute.return_value.mappings.return_value.first.return_value = {
        "Estado": "PendienteDeposito",
        "Fecha": service.hoy(),
    }
    monkeypatch.setattr(service, "obtener_cuenta", lambda *_: Cuenta(**_cuenta_row()))
    registro = Mock(confirmar=Mock(side_effect=RuntimeError("outbox no disponible")))

    with pytest.raises(RuntimeError, match="outbox no disponible"):
        service.anular_apertura(
            conn, 501, "001", "Solicitud de QA", 12, registro=registro
        )

    registro.confirmar.assert_called_once()
    assert "Solicitud de QA" not in str(registro.confirmar.call_args.kwargs["cambios"])
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()


def test_e601_vencimiento_encola_por_cuenta_sin_confirmar_transaccion(monkeypatch):
    from unittest.mock import Mock

    conn = Mock()
    conn.execute.return_value.all.return_value = [(101, "001"), (102, "002")]
    monkeypatch.setattr(service.general, "valor", lambda *_: 30)
    registrar = Mock()
    monkeypatch.setattr(service, "encolar", registrar)
    assert service.anular_pendientes_vencidas(conn, service.hoy()) == 2
    assert [llamada.kwargs["objetivo"] for llamada in registrar.call_args_list] == [
        "101",
        "102",
    ]
    assert [llamada.args[4] for llamada in registrar.call_args_list] == ["001", "002"]
    conn.commit.assert_not_called()
