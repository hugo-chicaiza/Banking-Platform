"""Pruebas unitarias de CON-01 y CON-02 (AC-02 · fecha contable).

No requieren base de datos: se monkeypatcha el repositorio.
"""

from datetime import date, datetime, time
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.main import app
from app.modules.contabilidad import repository, service, trazabilidad
from tests.sesion import simular_sesion


@pytest.fixture
def client(monkeypatch):
    from types import SimpleNamespace

    from app.modules.auth import agencias

    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles
            and not ({"CAJERO", "ASESOR"} & set(usuario.roles)),
            acceso_todas_agencias=False,
        ),
    )
    monkeypatch.setattr(trazabilidad, "consultar", lambda conn, asiento: _TRAZABILIDAD)
    app.dependency_overrides[cooperativa] = lambda: None
    simular_sesion(app)
    yield TestClient(app)
    app.dependency_overrides.clear()


def _fila(**cambios):
    fila = {
        "id_fecha_contable": 2,
        "fecha": date(2026, 1, 2),
        "es_dia_contable": True,
        "es_feriado": False,
        "es_fin_de_semana": False,
        "hora_corte": time(19, 0),
    }
    return {**fila, **cambios}


# ---------------------------------------------------------------------------
# CON-01 · GET /contabilidad/fechas-contables/{fecha}
# ---------------------------------------------------------------------------


def test_con01_dia_habil(client, monkeypatch):
    monkeypatch.setattr(repository, "obtener_por_fecha", lambda conn, fecha: _fila())

    r = client.get("/api/v1/contabilidad/fechas-contables/2026-01-02")

    assert r.status_code == 200
    assert r.json() == {
        "idFechaContable": 2,
        "fecha": "2026-01-02",
        "esDiaContable": True,
        "esFeriado": False,
        "esFinDeSemana": False,
        "horaCorte": "19:00:00",
    }


def test_con01_feriado_no_es_dia_contable(client, monkeypatch):
    fila = _fila(
        id_fecha_contable=1,
        fecha=date(2026, 1, 1),
        es_dia_contable=False,
        es_feriado=True,
    )
    monkeypatch.setattr(repository, "obtener_por_fecha", lambda conn, fecha: fila)

    r = client.get("/api/v1/contabilidad/fechas-contables/2026-01-01")

    assert r.status_code == 200
    assert r.json()["esFeriado"] is True
    assert r.json()["esDiaContable"] is False


def test_con01_fin_de_semana(client, monkeypatch):
    fila = _fila(
        id_fecha_contable=3,
        fecha=date(2026, 1, 3),
        es_dia_contable=False,
        es_fin_de_semana=True,
    )
    monkeypatch.setattr(repository, "obtener_por_fecha", lambda conn, fecha: fila)

    r = client.get("/api/v1/contabilidad/fechas-contables/2026-01-03")

    assert r.status_code == 200
    assert r.json()["esFinDeSemana"] is True
    assert r.json()["esDiaContable"] is False


@pytest.mark.parametrize(
    "fecha", ["hoy", "2026-13-01", "2026-02-30", "20260102", "2026-1-2"]
)
def test_con01_fecha_invalida_400(client, monkeypatch, fecha):
    monkeypatch.setattr(repository, "obtener_por_fecha", lambda conn, f: _fila())

    r = client.get(f"/api/v1/contabilidad/fechas-contables/{fecha}")

    assert r.status_code == 400
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.json()["code"] == "FECHA_INVALIDA"


def test_con01_fecha_no_cargada_404(client, monkeypatch):
    monkeypatch.setattr(repository, "obtener_por_fecha", lambda conn, fecha: None)

    r = client.get("/api/v1/contabilidad/fechas-contables/2099-01-01")

    assert r.status_code == 404
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.json()["code"] == "FECHA_NO_ENCONTRADA"


# ---------------------------------------------------------------------------
# CON-02 · GET /contabilidad/fechas-contables/actual
# ---------------------------------------------------------------------------


def test_con02_actual_no_se_confunde_con_la_ruta_de_fecha(client, monkeypatch):
    """Si /actual quedara después de /{fecha}, 'actual' daría 400 FECHA_INVALIDA."""
    monkeypatch.setattr(
        service, "ahora_ecuador", lambda: datetime.fromisoformat("2026-01-02T10:00:00")
    )
    monkeypatch.setattr(repository, "id_fecha_contable", lambda conn, fh: 2)
    monkeypatch.setattr(repository, "obtener_por_id", lambda conn, i: _fila())

    r = client.get("/api/v1/contabilidad/fechas-contables/actual")

    assert r.status_code == 200
    assert r.json()["idFechaContable"] == 2


def test_con02_usa_la_hora_de_ecuador(client, monkeypatch):
    recibido = {}

    def _fn(conn, fecha_hora):
        recibido["fecha_hora"] = fecha_hora
        return 5

    ahora = datetime.fromisoformat("2026-01-02T19:30:00")
    monkeypatch.setattr(service, "ahora_ecuador", lambda: ahora)
    monkeypatch.setattr(repository, "id_fecha_contable", _fn)
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        lambda conn, i: _fila(id_fecha_contable=5, fecha=date(2026, 1, 5)),
    )

    r = client.get("/api/v1/contabilidad/fechas-contables/actual")

    assert recibido["fecha_hora"] == ahora
    assert r.status_code == 200
    assert r.json()["idFechaContable"] == 5
    assert r.json()["fecha"] == "2026-01-05"


def test_con02_calendario_sin_fechas_500(client, monkeypatch, caplog):
    monkeypatch.setattr(repository, "id_fecha_contable", lambda conn, fh: None)

    r = client.get("/api/v1/contabilidad/fechas-contables/actual")

    assert r.status_code == 500
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.json()["code"] == "CALENDARIO_SIN_FECHA"
    assert "ALERTA" in caplog.text


def test_con02_id_inexistente_500(client, monkeypatch):
    monkeypatch.setattr(repository, "id_fecha_contable", lambda conn, fh: 999)
    monkeypatch.setattr(repository, "obtener_por_id", lambda conn, i: None)

    r = client.get("/api/v1/contabilidad/fechas-contables/actual")

    assert r.status_code == 500
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.json()["code"] == "CALENDARIO_SIN_FECHA"


# ---------------------------------------------------------------------------
# Helpers reutilizables por otros módulos (AC-02)
# ---------------------------------------------------------------------------


def test_ahora_ecuador_es_naive_y_esta_en_utc_menos_5():
    ahora = service.ahora_ecuador()
    assert ahora.tzinfo is None
    assert service.ZONA_ECUADOR.utcoffset(None).total_seconds() == -5 * 3600


def test_resolver_id_fecha_contable_devuelve_el_id(monkeypatch):
    monkeypatch.setattr(repository, "id_fecha_contable", lambda conn, fh: 7)
    conn = Mock(spec=Connection)
    fecha_hora = datetime.fromisoformat("2026-01-07T09:00:00")
    assert service.resolver_id_fecha_contable(conn, fecha_hora) == 7


@pytest.mark.parametrize(
    ("instante", "hora_ecuador"),
    [
        ("2026-01-02T23:59:59+00:00", "2026-01-02T18:59:59"),
        ("2026-01-03T00:00:00+00:00", "2026-01-02T19:00:00"),
        ("2026-01-02T19:00:00-05:00", "2026-01-02T19:00:00"),
        ("2026-01-02T19:00:00", "2026-01-02T19:00:00"),
    ],
)
def test_resolver_envia_a_sql_la_hora_local_del_corte(
    monkeypatch, instante, hora_ecuador
):
    consulta = Mock(return_value=5)
    monkeypatch.setattr(repository, "id_fecha_contable", consulta)
    conn = Mock(spec=Connection)

    assert (
        service.resolver_id_fecha_contable(conn, datetime.fromisoformat(instante)) == 5
    )
    consulta.assert_called_once_with(conn, datetime.fromisoformat(hora_ecuador))


# ---------------------------------------------------------------------------
# CON-03 · GET /contabilidad/cuentas-contables (API Contract Ready)
# ---------------------------------------------------------------------------

_CUENTAS = "/api/v1/contabilidad/cuentas-contables"


def test_con03_contrato_en_el_openapi():
    spec = app.openapi()
    operacion = spec["paths"][_CUENTAS]["get"]

    assert operacion["operationId"] == "CON03"
    assert operacion["x-roles"] == ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
    parametros = {p["name"]: p for p in operacion["parameters"]}
    assert set(parametros) == {"q", "imputable"}
    assert not parametros["q"]["required"]
    assert not parametros["imputable"]["required"]
    esquema = operacion["responses"]["200"]["content"]["application/json"]["schema"]
    assert esquema["type"] == "array"
    assert esquema["items"]["$ref"].endswith("/CuentaContable")
    cuenta = spec["components"]["schemas"]["CuentaContable"]
    propiedades = cuenta["properties"]
    assert "soloAutomatica" in cuenta["required"]
    assert propiedades["soloAutomatica"]["type"] == "boolean"
    assert set(propiedades) == {
        "idCuentaContable",
        "codigoCuenta",
        "nombreCuenta",
        "naturaleza",
        "tipoCuenta",
        "idCuentaSuperior",
        "esImputable",
        "soloAutomatica",
        "saldo",
        "estado",
    }


def test_con03_cuenta_se_serializa_como_el_contrato():
    from app.modules.contabilidad.schemas import CuentaContable

    cuenta = CuentaContable(
        id_cuenta_contable=1,
        codigo_cuenta="COD01",
        nombre_cuenta="nombreCuenta",
        naturaleza="DEUDORA",
        tipo_cuenta="Ahorros",
        id_cuenta_superior=None,
        es_imputable=True,
        solo_automatica=True,
        saldo=Decimal("150.00"),
        estado="Activo",
    )

    assert cuenta.model_dump(mode="json", by_alias=True) == {
        "idCuentaContable": 1,
        "codigoCuenta": "COD01",
        "nombreCuenta": "nombreCuenta",
        "naturaleza": "DEUDORA",
        "tipoCuenta": "Ahorros",
        "idCuentaSuperior": None,
        "esImputable": True,
        "soloAutomatica": True,
        "saldo": 150.0,
        "estado": "Activo",
    }


def _cuenta(**cambios):
    fila = {
        "id_cuenta_contable": 1,
        "codigo_cuenta": "1",
        "nombre_cuenta": "ACTIVO",
        "naturaleza": "DEUDORA",
        "tipo_cuenta": "ACTIVO",
        "id_cuenta_superior": None,
        "es_imputable": False,
        "solo_automatica": False,
        "saldo": Decimal("150.00"),
        "estado": True,
    }
    return {**fila, **cambios}


@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR", "ADMIN"])
def test_con03_roles_permitidos_reciben_el_plan_de_cuentas(client, monkeypatch, rol):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles(rol))
    monkeypatch.setattr(
        repository, "listar_cuentas_contables", lambda conn, q, i: [_cuenta()]
    )

    r = client.get(_CUENTAS)

    assert r.status_code == 200
    assert r.json() == [
        {
            "idCuentaContable": 1,
            "codigoCuenta": "1",
            "nombreCuenta": "ACTIVO",
            "naturaleza": "DEUDORA",
            "tipoCuenta": "ACTIVO",
            "idCuentaSuperior": None,
            "esImputable": False,
            "soloAutomatica": False,
            "saldo": 150.0,
            "estado": "Activo",
        }
    ]


@pytest.mark.parametrize("valor", [True, False])
def test_con03_devuelve_solo_automatica_almacenado(client, monkeypatch, valor):
    monkeypatch.setattr(
        repository,
        "listar_cuentas_contables",
        lambda conn, q, i: [_cuenta(solo_automatica=valor)],
    )

    respuesta = client.get(_CUENTAS)

    assert respuesta.status_code == 200
    assert respuesta.json()[0]["soloAutomatica"] is valor


def test_con03_estado_inactivo_y_filtros_llegan_al_repositorio(client, monkeypatch):
    recibido = {}

    def _fn(conn, q, imputable):
        recibido.update(q=q, imputable=imputable)
        return [_cuenta(estado=False, es_imputable=True, id_cuenta_superior=1)]

    monkeypatch.setattr(repository, "listar_cuentas_contables", _fn)

    r = client.get(_CUENTAS, params={"q": "caja", "imputable": "true"})

    assert recibido == {"q": "caja", "imputable": True}
    assert r.status_code == 200
    assert r.json()[0]["estado"] == "Inactivo"
    assert r.json()[0]["idCuentaSuperior"] == 1


def test_con03_sin_filtros_y_sin_resultados_devuelve_lista_vacia(client, monkeypatch):
    recibido = {}

    def _fn(conn, q, imputable):
        recibido.update(q=q, imputable=imputable)
        return []

    monkeypatch.setattr(repository, "listar_cuentas_contables", _fn)

    r = client.get(_CUENTAS)

    assert recibido == {"q": None, "imputable": None}
    assert r.status_code == 200
    assert r.json() == []


def test_con03_rol_fuera_de_la_tarea_recibe_403(client):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles("ASESOR"))

    r = client.get(_CUENTAS)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


def test_con03_parametro_desconocido_o_repetido_es_400(client):
    desconocido = client.get(_CUENTAS, params={"nivel": "1"})
    repetido = client.get(f"{_CUENTAS}?q=a&q=b")

    for r in (desconocido, repetido):
        assert r.status_code == 400
        assert r.json()["code"] == "PARAMETRO_INVALIDO"


@pytest.mark.parametrize(
    "consulta",
    ["q=", f"q={'x' * 101}", "imputable=quizas"],
)
def test_con03_valores_invalidos_son_400(client, consulta):
    r = client.get(f"{_CUENTAS}?{consulta}")

    assert r.status_code == 400


# ---------------------------------------------------------------------------
# CON-04 · GET /contabilidad/asientos
# CON-05 · GET /contabilidad/asientos/{idAsiento}
# ---------------------------------------------------------------------------

_ASIENTOS = "/api/v1/contabilidad/asientos"


def _asiento(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "numero_asiento": "001-2026-000007",
        "fecha_asiento": date(2026, 11, 4),
        "id_tipo_asiento": 1,
        "origen": "CAJA",
        "concepto": "Depósito en ventanilla",
        "total_debito": Decimal("150.00"),
        "total_credito": Decimal("150.00"),
        "estado": "CONTABILIZADO",
        "id_asiento_reversion": None,
        "id_agencia": "001",
    }
    return {**fila, **cambios}


def _movimiento(**cambios):
    fila = {
        "id_movimiento_contable": 10,
        "id_cuenta_contable": 3,
        "codigo_cuenta": "110105",
        "tipo_movimiento": "DEBITO",
        "monto": Decimal("150.00"),
        "id_transaccion": 9_000_000_001,
        "id_agencia": "001",
    }
    return {**fila, **cambios}


_ASIENTO_JSON = {
    "idAsientoContable": 7,
    "numeroAsiento": "001-2026-000007",
    "fechaAsiento": "2026-11-04",
    "idTipoAsiento": 1,
    "origen": "CAJA",
    "concepto": "Depósito en ventanilla",
    "totalDebito": 150.0,
    "totalCredito": 150.0,
    "estado": "CONTABILIZADO",
    "idAsientoReversion": None,
    "idAgencia": "001",
}

# #456: CON-05 agrega quién registró y quién aprobó (test_trazabilidad_asiento.py)
_TRAZABILIDAD = {
    "id_usuario_registro": 12,
    "nombre_usuario_registro": "Ana Mora",
    "fecha_hora_registro": datetime(2026, 11, 4, 9, 30),
    "id_usuario_aprobacion": None,
    "nombre_usuario_aprobacion": None,
    "fecha_hora_aprobacion": None,
    "documento_soporte": None,
}
_TRAZABILIDAD_JSON = {
    "idUsuarioRegistro": 12,
    "nombreUsuarioRegistro": "Ana Mora",
    "fechaHoraRegistro": "2026-11-04T09:30:00",
    "idUsuarioAprobacion": None,
    "nombreUsuarioAprobacion": None,
    "fechaHoraAprobacion": None,
    "documentoSoporte": None,
}

_NO_LLEGA = Mock(side_effect=AssertionError("no debe llegar al repositorio"))

# #452: el rango es obligatorio en CON-04 (criterio 1 del issue: 1 al 14 de octubre)
_RANGO = {"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-14"}
_FILTROS_VACIOS = {
    "fecha_desde": date(2026, 10, 1),
    "fecha_hasta": date(2026, 10, 14),
    "origen": None,
    "id_agencia": "001",
    "estado": None,
    "id_cuenta_contable": None,
    "numero_asiento": None,
    "id_transaccion": None,
    "monto_min": None,
    "monto_max": None,
    "id_usuario": None,
}


def _resumen(total, cantidad=None, debito="150.00", credito="150.00"):
    return {
        "total": total,
        "cantidad": total if cantidad is None else cantidad,
        "total_debito_periodo": Decimal(debito),
        "total_credito_periodo": Decimal(credito),
    }


def _capturar_listado(monkeypatch, filas=None, total=None, resumen=None):
    recibido = {}

    def _fn(conn, filtros, page, page_size, campo, direccion):
        recibido.update(
            filtros=filtros,
            page=page,
            page_size=page_size,
            campo=campo,
            direccion=direccion,
        )
        resultado = [_asiento()] if filas is None else filas
        if resumen is not None:
            return resultado, resumen
        return resultado, _resumen(len(resultado) if total is None else total)

    monkeypatch.setattr(repository, "listar_asientos", _fn)
    return recibido


def test_con04_contrato_en_openapi():
    spec = app.openapi()
    operacion = spec["paths"][_ASIENTOS]["get"]

    assert operacion["operationId"] == "CON04"
    assert operacion["x-roles"] == ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
    parametros = {p["name"] for p in operacion["parameters"]}
    assert parametros == {
        "fecha",
        "fechaDesde",
        "fechaHasta",
        "origen",
        "idAgencia",
        "estado",
        "idCuentaContable",
        "numeroAsiento",
        "idTransaccion",
        "montoMin",
        "montoMax",
        "idUsuario",
        "page",
        "pageSize",
        "sort",
    }
    esquema = operacion["responses"]["200"]["content"]["application/json"]["schema"]
    assert esquema["$ref"].endswith("/PageAsiento")
    pagina = spec["components"]["schemas"]["PageAsiento"]["properties"]
    assert set(pagina) == {
        "items",
        "page",
        "pageSize",
        "total",
        "cantidad",
        "totalDebitoPeriodo",
        "totalCreditoPeriodo",
    }
    asiento = spec["components"]["schemas"]["Asiento"]["properties"]
    assert set(asiento) == {*_ASIENTO_JSON, "detalle"}
    linea = spec["components"]["schemas"]["MovimientoAsiento"]["properties"]
    assert set(linea) == {
        "idMovimientoContable",
        "idCuentaContable",
        "codigoCuenta",
        "tipoMovimiento",
        "monto",
        "idTransaccion",
        "idAgencia",
        "glosa",
    }


def test_con05_contrato_en_openapi():
    operacion = app.openapi()["paths"][f"{_ASIENTOS}/{{idAsiento}}"]["get"]

    assert operacion["operationId"] == "CON05"
    assert operacion["x-roles"] == ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
    assert [p["name"] for p in operacion["parameters"]] == ["idAsiento"]
    esquema = operacion["responses"]["200"]["content"]["application/json"]["schema"]
    assert esquema["$ref"].endswith("/AsientoDetalle")
    assert "404" in operacion["responses"]


@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR", "ADMIN"])
def test_con04_roles_permitidos_reciben_la_pagina(client, monkeypatch, rol):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles(rol))
    _capturar_listado(monkeypatch, total=877)

    r = client.get(_ASIENTOS, params=_RANGO)

    assert r.status_code == 200
    assert r.json() == {
        "items": [{**_ASIENTO_JSON, "detalle": []}],
        "page": 1,
        "pageSize": 20,
        "total": 877,
        "cantidad": 877,
        "totalDebitoPeriodo": 150.0,
        "totalCreditoPeriodo": 150.0,
    }


def test_con04_solo_rango_usa_orden_y_pagina_por_defecto(client, monkeypatch):
    recibido = _capturar_listado(monkeypatch)

    r = client.get(_ASIENTOS, params=_RANGO)

    assert r.status_code == 200
    assert recibido == {
        "filtros": _FILTROS_VACIOS,
        "page": 1,
        "page_size": 20,
        "campo": "fechaAsiento",
        "direccion": "desc",
    }


def test_con04_filtros_normalizados_llegan_al_repositorio(client, monkeypatch):
    recibido = _capturar_listado(monkeypatch)

    r = client.get(
        _ASIENTOS,
        params={
            "fecha": "2026-11-04",
            "origen": " caja ",
            "idAgencia": "001",
            "estado": "contabilizado",
        },
    )

    assert r.status_code == 200
    # `fecha` sigue valiendo como atajo de un solo día
    assert recibido["filtros"] == {
        **_FILTROS_VACIOS,
        "fecha_desde": date(2026, 11, 4),
        "fecha_hasta": date(2026, 11, 4),
        "origen": "CAJA",
        "estado": "CONTABILIZADO",
    }


def test_con04_origen_nuevo_no_es_rechazado(client, monkeypatch):
    # Texto libre, no enum: un origen que aún no existe en la DB se acepta.
    recibido = _capturar_listado(monkeypatch, filas=[])

    r = client.get(_ASIENTOS, params={**_RANGO, "origen": "transferencia"})

    assert r.status_code == 200
    assert recibido["filtros"]["origen"] == "TRANSFERENCIA"
    assert r.json()["items"] == []
    assert r.json()["total"] == 0


def test_con04_paginacion_y_sort_llegan_al_repositorio(client, monkeypatch):
    recibido = _capturar_listado(monkeypatch, total=877)

    r = client.get(
        _ASIENTOS,
        params={**_RANGO, "page": "3", "pageSize": "100", "sort": "totalDebito,asc"},
    )

    assert r.status_code == 200
    assert (recibido["page"], recibido["page_size"]) == (3, 100)
    assert (recibido["campo"], recibido["direccion"]) == ("totalDebito", "asc")
    assert (r.json()["page"], r.json()["pageSize"], r.json()["total"]) == (3, 100, 877)


@pytest.mark.parametrize(
    "sort",
    [
        "fechaAsiento",
        "fechaAsiento,DESC",
        "fechaAsiento,desc,extra",
        "concepto,asc",
        "FechaAsiento,asc",
        "fechaAsiento;DROP TABLE x,asc",
        ",asc",
    ],
)
def test_con04_sort_invalido_es_400(client, monkeypatch, sort):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params={**_RANGO, "sort": sort})

    assert r.status_code == 400
    assert r.json()["code"] == "ORDEN_INVALIDO"
    assert sort not in r.json()["detail"]


@pytest.mark.parametrize(
    "fecha", ["2026-13-01", "2026-02-30", "04/11/2026", "20261104"]
)
def test_con04_fecha_invalida_es_400(client, monkeypatch, fecha):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params={"fecha": fecha})

    assert r.status_code == 400
    assert r.json()["code"] == "FECHA_INVALIDA"


@pytest.mark.parametrize(
    "consulta",
    [
        "page=0",
        "page=abc",
        "page=2147483648",
        "pageSize=0",
        "pageSize=101",
        "idAgencia=01",
        "idAgencia=0001",
        "origen=",
        f"origen={'X' * 21}",
        f"estado={'X' * 21}",
        f"sort={'x' * 41}",
    ],
)
def test_con04_parametros_invalidos_son_400(client, consulta):
    r = client.get(f"{_ASIENTOS}?{consulta}")

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


def test_con04_filtro_solo_espacios_es_400(client, monkeypatch):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params={**_RANGO, "estado": "   "})

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


def test_con04_parametro_desconocido_o_repetido_es_400(client):
    desconocido = client.get(_ASIENTOS, params={"agencia": "001"})
    repetido = client.get(f"{_ASIENTOS}?estado=A&estado=B")

    for r in (desconocido, repetido):
        assert r.status_code == 400
        assert r.json()["code"] == "PARAMETRO_INVALIDO"


def test_con04_rol_fuera_de_la_tarea_recibe_403(client):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles("ASESOR"))

    r = client.get(_ASIENTOS)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


def test_con04_repositorio_arma_sql_parametrizado_y_paginado():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one.return_value = _resumen(877)
    conn.execute.return_value.mappings.return_value.all.return_value = []

    filas, resumen = repository.listar_asientos(
        conn,
        {
            **_FILTROS_VACIOS,
            "fecha_desde": None,
            "fecha_hasta": None,
            "origen": "CAJA",
        },
        3,
        50,
        "numeroAsiento",
        "asc",
    )

    assert (filas, resumen) == ([], _resumen(877))
    (conteo, p_conteo), (consulta, p_consulta) = (
        (str(c.args[0]), c.args[1]) for c in conn.execute.call_args_list
    )
    assert "COUNT(*)" in conteo
    assert p_conteo == {"origen": "CAJA", "id_agencia": "001"}
    assert "Origen = :origen" in consulta
    assert "IdAgencia = :id_agencia" in consulta
    assert "FechaAsiento >= :fecha_desde" not in consulta
    assert "ORDER BY NumeroAsiento ASC, IdAsientoContable DESC" in consulta
    assert "OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY" in consulta
    assert p_consulta == {
        "origen": "CAJA",
        "id_agencia": "001",
        "offset": 100,
        "page_size": 50,
    }


def test_con04_repositorio_sin_desempate_doble_al_ordenar_por_id():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one.return_value = _resumen(0)
    conn.execute.return_value.mappings.return_value.all.return_value = []

    repository.listar_asientos(
        conn,
        {**_FILTROS_VACIOS, "id_agencia": None},
        1,
        20,
        "idAsientoContable",
        "desc",
    )

    consulta = str(conn.execute.call_args_list[1].args[0])
    assert "a.FechaAsiento >= :fecha_desde" in consulta
    assert "a.FechaAsiento <= :fecha_hasta" in consulta
    assert "ORDER BY IdAsientoContable DESC OFFSET" in consulta


# #452 · Rango de fechas, filtros y totales del periodo en CON-04


def test_con04_rango_del_criterio_1_llega_y_devuelve_totales(client, monkeypatch):
    recibido = _capturar_listado(
        monkeypatch,
        filas=[_asiento(), _asiento(id_asiento_contable=8)],
        resumen=_resumen(45, cantidad=44, debito="9876.50", credito="9876.50"),
    )

    r = client.get(_ASIENTOS, params={**_RANGO, "pageSize": "2"})

    assert r.status_code == 200
    assert recibido["filtros"]["fecha_desde"] == date(2026, 10, 1)
    assert recibido["filtros"]["fecha_hasta"] == date(2026, 10, 14)
    cuerpo = r.json()
    assert len(cuerpo["items"]) == 2
    # Totales de todas las páginas, no de esta
    assert (cuerpo["total"], cuerpo["cantidad"]) == (45, 44)
    assert cuerpo["totalDebitoPeriodo"] == 9876.5
    assert cuerpo["totalCreditoPeriodo"] == 9876.5


@pytest.mark.parametrize(
    "params",
    [{}, {"fechaDesde": "2026-10-01"}, {"fechaHasta": "2026-10-14"}],
)
def test_con04_sin_rango_es_400_rango_requerido(client, monkeypatch, params):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params=params)

    assert r.status_code == 400
    assert r.json()["code"] == "RANGO_REQUERIDO"


def test_con04_93_dias_pasa_y_94_es_400_rango_excedido(client, monkeypatch):
    _capturar_listado(monkeypatch)
    # 1-ene al 3-abr de 2026 son 93 días con ambos extremos incluidos
    dentro = client.get(
        _ASIENTOS, params={"fechaDesde": "2026-01-01", "fechaHasta": "2026-04-03"}
    )
    fuera = client.get(
        _ASIENTOS, params={"fechaDesde": "2026-01-01", "fechaHasta": "2026-04-04"}
    )

    assert dentro.status_code == 200
    assert fuera.status_code == 400
    assert fuera.json()["code"] == "RANGO_EXCEDIDO"


def test_con04_hasta_antes_de_desde_es_400_rango_invalido(client, monkeypatch):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(
        _ASIENTOS, params={"fechaDesde": "2026-10-14", "fechaHasta": "2026-10-01"}
    )

    assert r.status_code == 400
    assert r.json()["code"] == "RANGO_INVALIDO"


def test_con04_fecha_junto_con_rango_es_400(client, monkeypatch):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params={**_RANGO, "fecha": "2026-10-05"})

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


def test_con04_filtros_nuevos_llegan_al_repositorio(client, monkeypatch):
    recibido = _capturar_listado(monkeypatch)

    r = client.get(
        _ASIENTOS,
        params={
            **_RANGO,
            "idCuentaContable": "3",
            "numeroAsiento": " 001-2026-000007 ",
            "idTransaccion": "9000000001",
            "montoMin": "10.50",
            "montoMax": "500",
            "idUsuario": "42",
        },
    )

    assert r.status_code == 200
    assert recibido["filtros"] == {
        **_FILTROS_VACIOS,
        "id_cuenta_contable": 3,
        "numero_asiento": "001-2026-000007",
        "id_transaccion": 9_000_000_001,
        "monto_min": Decimal("10.50"),
        "monto_max": Decimal(500),
        "id_usuario": 42,
    }


def test_con04_monto_minimo_mayor_que_maximo_es_400(client, monkeypatch):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(_ASIENTOS, params={**_RANGO, "montoMin": "500", "montoMax": "10"})

    assert r.status_code == 400
    assert r.json()["code"] == "RANGO_MONTO_INVALIDO"


@pytest.mark.parametrize(
    "consulta",
    [
        "fechaDesde=01/10/2026",
        "fechaHasta=2026-02-30",
        "idCuentaContable=0",
        "idCuentaContable=abc",
        "idTransaccion=0",
        "idTransaccion=9223372036854775808",
        "idUsuario=0",
        "montoMin=-1",
        "montoMax=1.234",
        "montoMin=abc",
        "numeroAsiento=",
        f"numeroAsiento={'9' * 31}",
    ],
)
def test_con04_filtros_nuevos_invalidos_son_400(client, monkeypatch, consulta):
    monkeypatch.setattr(repository, "listar_asientos", _NO_LLEGA)

    r = client.get(
        f"{_ASIENTOS}?fechaDesde=2026-10-01&fechaHasta=2026-10-14&{consulta}"
    )

    assert r.status_code == 400
    assert r.json()["code"] in {"DATOS_INVALIDOS", "PARAMETRO_INVALIDO"}


def test_con04_repositorio_filtra_por_cuenta_en_lineas_y_borradores():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one.return_value = _resumen(0)
    conn.execute.return_value.mappings.return_value.all.return_value = []

    repository.listar_asientos(
        conn,
        {**_FILTROS_VACIOS, "id_cuenta_contable": 3, "id_transaccion": 77},
        1,
        20,
        "fechaAsiento",
        "desc",
    )

    (resumen, p_resumen), (consulta, p_consulta) = (
        (" ".join(str(c.args[0]).split()), c.args[1])
        for c in conn.execute.call_args_list
    )
    for sql in (resumen, consulta):
        assert "FROM Contabilidad.MovimientosContables m" in sql
        assert "m.IdCuentaContable = :id_cuenta_contable" in sql
        assert "l.IdCuentaContable = :id_cuenta_contable" in sql
        assert "m.IdTransaccion = :id_transaccion" in sql
    assert p_resumen["id_cuenta_contable"] == 3
    assert p_consulta["id_transaccion"] == 77


def test_con04_resumen_excluye_anulados_y_usa_el_total_mostrado():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one.return_value = _resumen(0)
    conn.execute.return_value.mappings.return_value.all.return_value = []

    repository.listar_asientos(
        conn,
        {**_FILTROS_VACIOS, "monto_min": Decimal(10), "monto_max": Decimal(99)},
        1,
        20,
        "fechaAsiento",
        "desc",
    )

    resumen = " ".join(str(conn.execute.call_args_list[0].args[0]).split())
    assert "COUNT(*) AS total" in resumen
    assert "COUNT(CASE WHEN a.Estado <> 'ANULADO' THEN 1 END) AS cantidad" in resumen
    assert (
        "THEN COALESCE(b.BorradorDebito, a.TotalDebito) END), 0) AS total_debito_periodo"
        in resumen
    )
    assert "COALESCE(b.BorradorDebito, a.TotalDebito) >= :monto_min" in resumen
    assert "COALESCE(b.BorradorDebito, a.TotalDebito) <= :monto_max" in resumen
    assert "ORDER BY" not in resumen


@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR", "ADMIN"])
def test_con05_devuelve_asiento_con_detalle(client, monkeypatch, rol):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles(rol))
    pedido = {}

    def _cabecera(conn, id_asiento):
        pedido["cabecera"] = id_asiento
        return _asiento()

    def _lineas(conn, id_asiento):
        pedido["lineas"] = id_asiento
        return [
            _movimiento(),
            _movimiento(
                id_movimiento_contable=11,
                id_cuenta_contable=8,
                codigo_cuenta="210135",
                tipo_movimiento="CREDITO",
                id_transaccion=None,
                id_agencia=None,
            ),
        ]

    monkeypatch.setattr(repository, "obtener_asiento", _cabecera)
    monkeypatch.setattr(repository, "movimientos_asiento", _lineas)

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 200
    assert pedido == {"cabecera": 7, "lineas": 7}
    assert r.json() == {
        **_ASIENTO_JSON,
        **_TRAZABILIDAD_JSON,
        "detalle": [
            {
                "idMovimientoContable": 10,
                "idCuentaContable": 3,
                "codigoCuenta": "110105",
                "tipoMovimiento": "DEBITO",
                "monto": 150.0,
                "idTransaccion": 9_000_000_001,
                "idAgencia": "001",
                "glosa": None,
            },
            {
                "idMovimientoContable": 11,
                "idCuentaContable": 8,
                "codigoCuenta": "210135",
                "tipoMovimiento": "CREDITO",
                "monto": 150.0,
                "idTransaccion": None,
                "idAgencia": None,
                "glosa": None,
            },
        ],
    }


def test_con05_asiento_reversado_publica_su_enlace(client, monkeypatch):
    monkeypatch.setattr(
        repository,
        "obtener_asiento",
        lambda conn, i: _asiento(estado="REVERSADO", id_asiento_reversion=8),
    )
    monkeypatch.setattr(repository, "movimientos_asiento", lambda conn, i: [])

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 200
    assert r.json()["estado"] == "REVERSADO"
    assert r.json()["idAsientoReversion"] == 8


def test_con05_asiento_inexistente_es_404(client, monkeypatch):
    monkeypatch.setattr(repository, "obtener_asiento", lambda conn, i: None)
    monkeypatch.setattr(repository, "movimientos_asiento", _NO_LLEGA)

    r = client.get(f"{_ASIENTOS}/999999")

    assert r.status_code == 404
    assert r.json()["code"] == "ASIENTO_NO_ENCONTRADO"
    assert "999999" not in r.json()["detail"]


@pytest.mark.parametrize("id_asiento", ["0", "-1", "abc", "1.5", "2147483648"])
def test_con05_id_invalido_es_400(client, id_asiento):
    r = client.get(f"{_ASIENTOS}/{id_asiento}")

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


def test_con05_parametros_de_consulta_son_400(client):
    r = client.get(f"{_ASIENTOS}/7", params={"detalle": "true"})

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


def test_con05_rol_fuera_de_la_tarea_recibe_403(client):
    from tests.sesion import usuario_con_roles

    simular_sesion(app, usuario_con_roles("CAJERO"))

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


def test_con05_repositorio_toma_codigo_de_cuenta_y_ordena_por_movimiento():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.all.return_value = []

    repository.movimientos_asiento(conn, 7)

    consulta = str(conn.execute.call_args.args[0])
    assert "JOIN Contabilidad.CuentasContables" in consulta
    assert "c.CodigoCuenta" in consulta
    assert "ORDER BY m.IdMovimientoContable" in consulta
    assert conn.execute.call_args.args[1] == {"id": 7}


def test_concepto_publico_oculta_numero_de_cuenta():
    from app.modules.contabilidad.service import _concepto_publico

    asiento = {"concepto": "Pago cuota 3 a la cuenta 999000123456", "id_agencia": "001"}
    assert _concepto_publico(asiento)["concepto"] == "Pago cuota 3 a la cuenta [oculto]"
    assert asiento["concepto"].endswith("999000123456")
