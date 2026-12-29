"""#455 (E4-02/E4-05): exportación del libro diario y del mayor en CSV y PDF.

Sin BD: las consultas se reemplazan por filas fijas y la auditoría por una lista.
"""

import csv
from contextlib import nullcontext
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.core.database.db import cooperativa
from app.core.pdf import Institucion
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import exportacion_libros as exportacion
from app.modules.contabilidad import libros_repository, repository
from tests.sesion import simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad"
_DIARIO = f"{_BASE}/asientos/export"
_MAYOR = f"{_BASE}/cuentas-contables/110105/mayor/export"
_RANGO = {"fechaDesde": "2026-11-01", "fechaHasta": "2026-11-30"}


def _linea(tipo="DEBITO", monto="100.00", concepto="Depósito", cuenta="110105"):
    return {
        "fecha_asiento": date(2026, 11, 4),
        "numero_asiento": "2026-000001",
        "origen": "AUTOMATICO",
        "estado": "CONTABILIZADO",
        "concepto": concepto,
        "codigo_cuenta": cuenta,
        "nombre_cuenta": "Caja; efectivo",
        "tipo_movimiento": tipo,
        "monto": Decimal(monto),
        "id_agencia": "001",
    }


@pytest.fixture
def entorno(monkeypatch):
    e = SimpleNamespace(
        lineas=[_linea(), _linea("CREDITO", cuenta="210135")],
        topes={"REP_FILAS_MAX_CSV": 50000, "REP_FILAS_MAX_PDF": 2000},
        eventos=[],
        consultas=[],
    )

    def lineas(conn, filtros, limite):
        e.consultas.append((filtros, limite))
        return e.lineas[:limite]

    monkeypatch.setattr(repository, "lineas_libro_diario", lineas)
    monkeypatch.setattr(
        libros_repository,
        "cuenta",
        lambda conn, id_: (
            {
                "id_cuenta_contable": id_,
                "codigo_cuenta": "110105",
                "nombre_cuenta": "Efectivo",
                "naturaleza": "DEUDORA",
                "es_grupo": False,
            }
            if id_ == 110105
            else None
        ),
    )
    monkeypatch.setattr(
        libros_repository,
        "resumen_mayor",
        lambda *a: {
            "debitos_antes": 50,
            "creditos_antes": 0,
            "debitos": 100,
            "creditos": 130,
            "total": 2,
        },
    )
    monkeypatch.setattr(
        libros_repository,
        "movimientos_mayor",
        lambda conn, id_, desde, hasta, agencia, offset, limite: [
            {**_linea(), "id_asiento_contable": 1, "acumulado": 100},
            {
                **_linea("CREDITO", "130.00"),
                "id_asiento_contable": 2,
                "acumulado": -30,
            },
        ][offset : offset + limite],
    )
    monkeypatch.setattr(
        exportacion.general, "valor", lambda conn, clave, fecha: e.topes[clave]
    )
    monkeypatch.setattr(
        exportacion.pdf_tool,
        "institucion_actual",
        lambda conn: Institucion(nombre="Cooperativa de Prueba"),
    )
    monkeypatch.setattr(
        exportacion,
        "get_engine",
        lambda _: SimpleNamespace(begin=lambda: nullcontext()),
    )
    monkeypatch.setattr(
        exportacion, "registrar_en_transaccion", lambda _, ev: e.eventos.append(ev)
    )
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles, acceso_todas_agencias=False
        ),
    )
    return e


def _usuario(rol="ADMIN", *permisos):
    u = usuario_con_roles(rol)
    return replace(u, permisos=(*u.permisos, *(permisos or ("org-exportar",))))


@pytest.fixture
def client(entorno):
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, _usuario())
    yield TestClient(app)
    app.dependency_overrides.clear()


def _filas(respuesta) -> list[list[str]]:
    texto = respuesta.content.decode("utf-8-sig")
    return list(csv.reader(StringIO(texto, newline=""), delimiter=";"))


def _texto_pdf(respuesta) -> str:
    return "\n".join(
        p.extract_text() for p in PdfReader(BytesIO(respuesta.content)).pages
    )


def test_diario_csv_con_bom_punto_y_coma_y_una_fila_por_linea(client):
    r = client.get(_DIARIO, params={"formato": "csv", **_RANGO})

    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["cache-control"] == "no-store"
    assert (
        'filename="libro-diario_2026-11-01_2026-11-30.csv"'
        in r.headers["content-disposition"]
    )
    cabecera, debito, credito = _filas(r)
    assert cabecera == [
        "Fecha", "Asiento", "Origen", "Estado", "Concepto", "Cuenta",
        "Nombre de la cuenta", "Agencia", "Débito", "Crédito",
    ]  # fmt: skip
    assert debito[-2:] == ["100.00", ""] and credito[-2:] == ["", "100.00"]
    assert debito[6] == "Caja; efectivo"  # el separador dentro del texto no lo parte


@pytest.mark.parametrize("texto", ["=1+1", "+1", "-1", "@SUM(A1)"])
def test_las_formulas_salen_neutralizadas(client, entorno, texto):
    entorno.lineas = [_linea(concepto=texto)]

    r = client.get(_DIARIO, params={"formato": "csv", **_RANGO})

    assert _filas(r)[1][4] == "'" + texto


def test_el_concepto_oculta_identificadores_como_en_la_consulta(client, entorno):
    entorno.lineas = [_linea(concepto="Depósito cuenta 1234567890")]

    r = client.get(_DIARIO, params={"formato": "csv", **_RANGO})

    assert _filas(r)[1][4] == "Depósito cuenta [oculto]"


def test_diario_pasa_los_filtros_y_pide_una_fila_mas_que_el_tope(client, entorno):
    r = client.get(
        _DIARIO,
        params={"formato": "csv", **_RANGO, "origen": "manual", "montoMin": "10.50"},
    )

    assert r.status_code == 200
    filtros, limite = entorno.consultas[0]
    assert limite == 50001
    assert filtros["fecha_desde"] == date(2026, 11, 1)
    assert filtros["origen"] == "MANUAL"
    assert filtros["monto_min"] == Decimal("10.50")


def test_mayor_csv_con_saldo_acumulado(client):
    r = client.get(_MAYOR, params={"formato": "csv", **_RANGO})

    assert r.status_code == 200
    filas = _filas(r)
    assert filas[0][-3:] == ["Débito", "Crédito", "Saldo"]
    assert [f[-3:] for f in filas[1:]] == [
        ["100.00", "", "150.00"],
        ["", "130.00", "20.00"],
    ]


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
def test_pdf_con_entidad_rango_usuario_y_emision(client, url):
    r = client.get(url, params={"formato": "pdf", **_RANGO})

    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    texto = _texto_pdf(r)
    for esperado in (
        "Cooperativa de Prueba",
        "2026-11-01 a 2026-11-30",
        "Usuario de prueba",
        "Fecha de emisión",
        "Total débitos",
        "100.00",
    ):
        assert esperado in texto


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
def test_pdf_no_parte_fechas_ni_codigos_de_cuenta(client, entorno, url):
    entorno.lineas = [_linea(cuenta="1101050101", monto="1234567.89")]

    texto = _texto_pdf(client.get(url, params={"formato": "pdf", **_RANGO}))

    assert "2026-11-04" in texto and "Agencia" in texto
    if url == _DIARIO:
        assert "1101050101" in texto and "1,234,567.89" in texto


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
@pytest.mark.parametrize(
    ("formato", "parametro"),
    [("csv", "REP_FILAS_MAX_CSV"), ("pdf", "REP_FILAS_MAX_PDF")],
)
def test_pasarse_del_tope_es_422_con_el_parametro(
    client, entorno, url, formato, parametro
):
    entorno.topes[parametro] = 1

    r = client.get(url, params={"formato": formato, **_RANGO})

    assert r.status_code == 422
    assert r.json()["code"] == parametro
    assert entorno.eventos == []


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
def test_el_tope_exacto_se_exporta(client, entorno, url):
    entorno.topes["REP_FILAS_MAX_CSV"] = 2

    r = client.get(url, params={"formato": "csv", **_RANGO})

    assert r.status_code == 200 and len(_filas(r)) == 3


def test_cada_exportacion_queda_en_la_auditoria(client, entorno):
    client.get(_DIARIO, params={"formato": "csv", **_RANGO, "estado": "REVERSADO"})
    client.get(_MAYOR, params={"formato": "pdf", **_RANGO})

    diario, mayor = entorno.eventos
    assert diario.accion == mayor.accion == "REP_EXPORTACION"
    assert diario.usuario == 1
    assert diario.descripcion == "listado=libro-diario formato=csv filas=2"
    assert diario.cambios == {
        "filtros": {
            "fecha_desde": date(2026, 11, 1),
            "fecha_hasta": date(2026, 11, 30),
            "estado": "REVERSADO",
        }
    }
    assert mayor.descripcion == "listado=libro-mayor-110105 formato=pdf filas=2"
    assert mayor.id_registro == "110105"


def test_si_la_auditoria_falla_no_se_entrega(entorno, monkeypatch):
    def falla(*_):
        raise RuntimeError("sin auditoría")

    monkeypatch.setattr(exportacion, "registrar_en_transaccion", falla)

    with pytest.raises(RuntimeError):
        exportacion.diario(
            MagicMock(),
            _usuario(),
            "127.0.0.1",
            "csv",
            {"fecha_desde": date(2026, 11, 1), "fecha_hasta": date(2026, 11, 30)},
        )


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
def test_sin_org_exportar_es_403(client, entorno, url):
    u = usuario_con_roles("CONTADOR")
    simular_sesion(
        app,
        replace(u, permisos=tuple(p for p in u.permisos if p != "org-exportar")),
    )

    r = client.get(url, params={"formato": "csv", "idAgencia": "001", **_RANGO})

    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"
    assert entorno.eventos == []


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
def test_un_rol_sin_libros_es_403_aunque_pueda_exportar(client, url):
    simular_sesion(app, _usuario("CAJERO"))

    r = client.get(url, params={"formato": "csv", **_RANGO})

    assert r.status_code == 403


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"formato": "csv"}, "RANGO_REQUERIDO"),
        (
            {"formato": "csv", "fechaDesde": "2026-01-01", "fechaHasta": "2026-12-01"},
            "RANGO_EXCEDIDO",
        ),
        ({"formato": "csv", **_RANGO, "page": "1"}, "PARAMETRO_INVALIDO"),
    ],
)
def test_errores_400(client, url, params, code):
    r = client.get(url, params=params)

    assert r.status_code == 400 and r.json()["code"] == code


@pytest.mark.parametrize("url", [_DIARIO, _MAYOR])
@pytest.mark.parametrize("formato", [{}, {"formato": "xlsx"}])
def test_formato_obligatorio_y_de_la_lista(client, url, formato):
    assert client.get(url, params={**formato, **_RANGO}).status_code == 400


def test_mayor_de_una_cuenta_inexistente_es_404(client):
    r = client.get(
        f"{_BASE}/cuentas-contables/999/mayor/export",
        params={"formato": "csv", **_RANGO},
    )

    assert r.status_code == 404 and r.json()["code"] == "CUENTA_NO_ENCONTRADA"


def test_sql_del_diario_solo_contabilizados_y_en_orden():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []

    repository.lineas_libro_diario(
        conn, {"fecha_desde": date(2026, 11, 1), "estado": None, "origen": "MANUAL"}, 11
    )

    sql, params = conn.execute.call_args.args
    sql = " ".join(str(sql).split())
    assert "a.Estado IN ('CONTABILIZADO', 'REVERSADO')" in sql
    assert "a.Origen = :origen" in sql and ":estado" not in sql
    assert "ORDER BY a.FechaAsiento, a.NumeroAsiento, lin.IdMovimientoContable" in sql
    assert params == {
        "fecha_desde": date(2026, 11, 1),
        "origen": "MANUAL",
        "limite": 11,
    }


def test_contrato_en_openapi():
    rutas = app.openapi()["paths"]
    diario = rutas[_DIARIO]["get"]
    mayor = rutas[f"{_BASE}/cuentas-contables/{{idCuentaContable}}/mayor/export"]["get"]

    for operacion in (diario, mayor):
        pendiente = operacion["responses"]["202"]["content"]["application/json"][
            "schema"
        ]
        assert set(pendiente["properties"]) == {
            "idSolicitud",
            "estado",
            "requiereAprobacion",
        }
        assert set(operacion["responses"]["200"]["content"]) == {
            "text/csv",
            "application/pdf",
        }
        assert "REP_FILAS_MAX_CSV" in operacion["responses"]["422"]["description"]
        assert operacion["x-permissions"] == ["org-exportar"]
    consulta = rutas[f"{_BASE}/asientos"]["get"]["parameters"]
    filtros = {p["name"] for p in consulta} - {"page", "pageSize", "sort"}
    assert {p["name"] for p in diario["parameters"]} == filtros | {"formato"}


@pytest.mark.parametrize("formato", ["csv", "pdf"])
def test_masiva_no_entrega_hasta_aprobacion_y_lleva_marca(
    client, monkeypatch, reserva_exportacion_local, formato
):
    from app.core.security import exportaciones

    escribir = MagicMock()
    monkeypatch.setattr(exportaciones, "registrar_en_transaccion", escribir)
    solicitar = MagicMock(return_value=31)
    monkeypatch.setattr(exportaciones, "_solicitar", solicitar)
    consulta = reserva_exportacion_local.execute.return_value
    consulta.one.return_value = (998, False)
    params = {"formato": formato, **_RANGO}
    pendiente = client.get(_DIARIO, params=params)
    assert pendiente.status_code == 202 and pendiente.json()["idSolicitud"] == 31
    assert "content-disposition" not in pendiente.headers
    consulta.mappings.return_value.first.return_value = {
        "Estado": "Ejecutada",
        "IdSolicitud": 31,
    }
    descarga = client.get(_DIARIO, params=params)
    assert descarga.status_code == 200
    marca = escribir.call_args.args[1].id_registro
    assert "SEG-" + marca in (
        _texto_pdf(descarga) if formato == "pdf" else descarga.text
    )
