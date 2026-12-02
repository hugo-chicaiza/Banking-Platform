"""E4-02 (#453, #454): libro mayor por cuenta y balance de comprobación.

Sin BD: libros_repository se reemplaza por un repositorio en memoria que aplica las
mismas reglas que el SQL (estados CONTABILIZADO y REVERSADO, descendientes de un
grupo, saldo acumulado antes de paginar, ancestro por nivel con LEN del código). El
SQL real se revisa al final con pruebas sobre su texto.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import libros
from app.modules.contabilidad import libros_repository as repo
from tests.sesion import simular_sesion, usuario_con_roles

_BALANCE = "/api/v1/contabilidad/balance-comprobacion"

# Plan de cuentas de prueba: código -> (id, naturaleza, código del padre)
_CUENTAS = {
    "1": (1, "DEUDORA", None),
    "11": (11, "DEUDORA", "1"),
    "1101": (1101, "DEUDORA", "11"),
    "110105": (110105, "DEUDORA", "1101"),
    "110110": (110110, "DEUDORA", "1101"),
    "2": (2, "ACREEDORA", None),
    "21": (21, "ACREEDORA", "2"),
    "2101": (2101, "ACREEDORA", "21"),
    "210135": (210135, "ACREEDORA", "2101"),
    "3": (3, "ACREEDORA", None),
    "31": (31, "ACREEDORA", "3"),
    "3101": (3101, "ACREEDORA", "31"),
    "310105": (310105, "ACREEDORA", "3101"),
    "4": (4, "DEUDORA", None),
    "41": (41, "DEUDORA", "4"),
    "4101": (4101, "DEUDORA", "41"),
    "410105": (410105, "DEUDORA", "4101"),
    "5": (5, "ACREEDORA", None),
    "51": (51, "ACREEDORA", "5"),
    "5104": (5104, "ACREEDORA", "51"),
    "510405": (510405, "ACREEDORA", "5104"),
}
_POR_ID = {v[0]: (codigo, v[1], v[2]) for codigo, v in _CUENTAS.items()}

# Asientos: número -> (fecha, estado, agencia, [(cuenta, tipo, monto)])
_ASIENTOS = {
    "A1": (
        date(2026, 9, 30),
        "CONTABILIZADO",
        "001",
        [("110105", "DEBITO", 1000), ("310105", "CREDITO", 1000)],
    ),
    "A2": (
        date(2026, 10, 2),
        "CONTABILIZADO",
        "001",
        [("110110", "DEBITO", 200), ("210135", "CREDITO", 200)],
    ),
    "A3": (
        date(2026, 10, 5),
        "CONTABILIZADO",
        "001",
        [("410105", "DEBITO", 50), ("110105", "CREDITO", 50)],
    ),
    # Anulado: no cuenta (criterio 3 de #453)
    "A4": (
        date(2026, 10, 6),
        "ANULADO",
        "001",
        [("110105", "DEBITO", 999), ("510405", "CREDITO", 999)],
    ),
    "A5": (
        date(2026, 10, 7),
        "CONTABILIZADO",
        "002",
        [("110105", "DEBITO", 300), ("510405", "CREDITO", 300)],
    ),
    # Reversado y su reverso: los dos cuentan y se compensan
    "A6": (
        date(2026, 10, 8),
        "REVERSADO",
        "001",
        [("110110", "DEBITO", 80), ("510405", "CREDITO", 80)],
    ),
    "A7": (
        date(2026, 10, 8),
        "CONTABILIZADO",
        "001",
        [("510405", "DEBITO", 80), ("110110", "CREDITO", 80)],
    ),
    # Movimiento en una cuenta de grupo (#457)
    "A8": (
        date(2026, 10, 9),
        "CONTABILIZADO",
        "001",
        [("110105", "DEBITO", 20), ("5104", "CREDITO", 20)],
    ),
    # Borrador: no cuenta
    "A9": (
        date(2026, 10, 20),
        "BORRADOR",
        "001",
        [("110105", "DEBITO", 5), ("310105", "CREDITO", 5)],
    ),
}


def _movimientos():
    """Filas planas, como el JOIN del SQL."""
    filas, id_mov = [], 0
    for numero, (fecha, estado, agencia, lineas) in _ASIENTOS.items():
        for codigo, tipo, monto in lineas:
            id_mov += 1
            filas.append(
                {
                    "id": id_mov,
                    "numero": numero,
                    "id_asiento": int(numero[1:]),
                    "fecha": fecha,
                    "estado": estado,
                    "agencia": agencia,
                    "cuenta": _CUENTAS[codigo][0],
                    "tipo": tipo,
                    "monto": Decimal(monto),
                }
            )
    return filas


def _ancestros(id_cuenta):
    """La cuenta y todos sus ancestros, de la más profunda a la raíz."""
    cadena = []
    actual = _POR_ID[id_cuenta][0]
    while actual is not None:
        cadena.append(_CUENTAS[actual][0])
        actual = _CUENTAS[actual][2]
    return cadena


def _descendientes(id_cuenta):
    return {i for i in _POR_ID if id_cuenta in _ancestros(i)}


def _validos(desde_hasta_agencia):
    _, hasta, agencia = desde_hasta_agencia
    return [
        m
        for m in _movimientos()
        if m["estado"] in ("CONTABILIZADO", "REVERSADO")
        and m["fecha"] <= hasta
        and (agencia is None or m["agencia"] == agencia)
    ]


def _fake_cuenta(conn, id_cuenta):
    if id_cuenta not in _POR_ID:
        return None
    codigo, naturaleza, _ = _POR_ID[id_cuenta]
    return {
        "id_cuenta_contable": id_cuenta,
        "codigo_cuenta": codigo,
        "nombre_cuenta": f"Cuenta {codigo}",
        "naturaleza": naturaleza,
        "es_grupo": any(p == codigo for _, _, p in _POR_ID.values()),
    }


def _fake_resumen(conn, id_cuenta, desde, hasta, agencia):
    arbol = _descendientes(id_cuenta)
    movs = [m for m in _validos((desde, hasta, agencia)) if m["cuenta"] in arbol]

    def suma(antes, tipo):
        return sum(
            (
                m["monto"]
                for m in movs
                if (m["fecha"] < desde) == antes and m["tipo"] == tipo
            ),
            Decimal(0),
        )

    return {
        "debitos_antes": suma(True, "DEBITO"),
        "creditos_antes": suma(True, "CREDITO"),
        "debitos": suma(False, "DEBITO"),
        "creditos": suma(False, "CREDITO"),
        "total": sum(1 for m in movs if m["fecha"] >= desde),
    }


def _fake_movimientos(conn, id_cuenta, desde, hasta, agencia, offset, limite):
    arbol = _descendientes(id_cuenta)
    movs = sorted(
        (
            m
            for m in _validos((desde, hasta, agencia))
            if m["cuenta"] in arbol and m["fecha"] >= desde
        ),
        key=lambda m: (m["fecha"], m["numero"], m["id"]),
    )
    acumulado, filas = Decimal(0), []
    for m in movs:  # la ventana se calcula sobre todo el rango, antes de paginar
        acumulado += m["monto"] if m["tipo"] == "DEBITO" else -m["monto"]
        filas.append(
            {
                "fecha_asiento": m["fecha"],
                "id_asiento_contable": m["id_asiento"],
                "numero_asiento": m["numero"],
                "concepto": f"Concepto {m['numero']}",
                "codigo_cuenta": _POR_ID[m["cuenta"]][0],
                "tipo_movimiento": m["tipo"],
                "monto": m["monto"],
                "id_agencia": m["agencia"],
                "acumulado": acumulado,
            }
        )
    return filas[offset : offset + limite]


def _fake_balance(conn, desde, hasta, agencia, nivel):
    totales: dict[int, dict[str, Decimal]] = {}
    for m in _validos((desde, hasta, agencia)):
        destino = next(
            c for c in _ancestros(m["cuenta"]) if len(_POR_ID[c][0]) <= nivel
        )
        t = totales.setdefault(
            destino,
            {
                k: Decimal(0)
                for k in ("debitos_antes", "creditos_antes", "debitos", "creditos")
            },
        )
        clave = ("debitos" if m["tipo"] == "DEBITO" else "creditos") + (
            "_antes" if m["fecha"] < desde else ""
        )
        t[clave] += m["monto"]
    return [
        {
            "id_cuenta_contable": id_,
            "codigo_cuenta": _POR_ID[id_][0],
            "nombre_cuenta": f"Cuenta {_POR_ID[id_][0]}",
            "naturaleza": _POR_ID[id_][1],
            "nivel": len(_POR_ID[id_][0]),
            **t,
        }
        for id_, t in sorted(totales.items(), key=lambda kv: _POR_ID[kv[0]][0])
    ]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles
            and not ({"CAJERO", "ASESOR"} & set(usuario.roles)),
            acceso_todas_agencias=False,
        ),
    )
    monkeypatch.setattr(repo, "cuenta", _fake_cuenta)
    monkeypatch.setattr(repo, "resumen_mayor", _fake_resumen)
    monkeypatch.setattr(repo, "movimientos_mayor", _fake_movimientos)
    monkeypatch.setattr(repo, "balance", _fake_balance)
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def _mayor(client, cuenta, desde="2026-10-01", hasta="2026-10-31", **extra):
    params = {"fechaDesde": desde, "fechaHasta": hasta, **extra}
    return client.get(
        f"/api/v1/contabilidad/cuentas-contables/{_CUENTAS[cuenta][0]}/mayor",
        params=params,
    )


def _balance(client, desde="2026-10-01", hasta="2026-10-31", **extra):
    return client.get(
        _BALANCE, params={"fechaDesde": desde, "fechaHasta": hasta, **extra}
    )


# ---------------------------------------------------------------------------
# Mayor (#453)
# ---------------------------------------------------------------------------


def test_mayor_de_una_cuenta_deudora_cuadra(client):
    r = _mayor(client, "110105")

    assert r.status_code == 200
    c = r.json()
    assert (
        c["saldoInicial"],
        c["totalDebito"],
        c["totalCredito"],
        c["saldoFinal"],
    ) == (
        1000.0,
        320.0,
        50.0,
        1270.0,
    )
    # Criterio 1: saldo inicial + débitos − créditos = saldo final
    assert c["saldoInicial"] + c["totalDebito"] - c["totalCredito"] == c["saldoFinal"]
    assert c["esGrupo"] is False
    assert c["total"] == 3
    # El último saldo acumulado es el saldo final
    assert c["movimientos"][-1]["saldoAcumulado"] == c["saldoFinal"]


def test_mayor_excluye_anulados_y_borradores(client):
    """Criterio 3: un asiento ANULADO (A4) o en BORRADOR (A9) no aparece."""
    numeros = {
        m["numeroAsiento"] for m in _mayor(client, "110105").json()["movimientos"]
    }

    assert numeros == {"A3", "A5", "A8"}


def test_mayor_de_una_cuenta_acreedora_usa_su_signo(client):
    c = _mayor(client, "310105", desde="2026-09-01", hasta="2026-10-31").json()

    assert (c["saldoInicial"], c["totalCredito"], c["saldoFinal"]) == (
        0.0,
        1000.0,
        1000.0,
    )
    assert c["movimientos"][0]["saldoAcumulado"] == 1000.0


def test_mayor_de_un_grupo_mayoriza_sus_hijas(client):
    c = _mayor(client, "1101").json()

    assert c["esGrupo"] is True
    assert (
        c["saldoInicial"],
        c["totalDebito"],
        c["totalCredito"],
        c["saldoFinal"],
    ) == (
        1000.0,
        600.0,
        130.0,
        1470.0,
    )
    assert {m["codigoCuenta"] for m in c["movimientos"]} == {"110105", "110110"}


def test_mayor_de_un_grupo_incluye_sus_movimientos_propios(client):
    """#457: un movimiento cargado en la cuenta de grupo (5104) también es del grupo."""
    c = _mayor(client, "5104").json()

    assert (c["totalDebito"], c["totalCredito"], c["saldoFinal"]) == (
        80.0,
        400.0,
        320.0,
    )
    assert "5104" in {m["codigoCuenta"] for m in c["movimientos"]}


def test_reverso_y_asiento_reversado_se_compensan(client):
    c = _mayor(client, "110110").json()

    assert (c["totalDebito"], c["totalCredito"], c["saldoFinal"]) == (
        280.0,
        80.0,
        200.0,
    )


def test_la_paginacion_continua_el_saldo(client):
    completo = _mayor(client, "1101", pageSize=100).json()["movimientos"]
    pagina1 = _mayor(client, "1101", pageSize=2, page=1).json()
    pagina2 = _mayor(client, "1101", pageSize=2, page=2).json()
    ultima = _mayor(client, "1101", pageSize=2, page=3).json()

    assert [m["saldoAcumulado"] for m in pagina1["movimientos"]] == [
        m["saldoAcumulado"] for m in completo[:2]
    ]
    assert [m["saldoAcumulado"] for m in pagina2["movimientos"]] == [
        m["saldoAcumulado"] for m in completo[2:4]
    ]
    primera = pagina2["movimientos"][0]
    signo = 1 if primera["tipoMovimiento"] == "DEBITO" else -1
    assert primera["saldoAcumulado"] == (
        pagina1["movimientos"][-1]["saldoAcumulado"] + signo * primera["monto"]
    )
    assert ultima["movimientos"][-1]["saldoAcumulado"] == ultima["saldoFinal"]
    assert pagina1["total"] == pagina2["total"] == len(completo) == 6
    # Los totales no dependen de la página
    assert pagina1["saldoFinal"] == pagina2["saldoFinal"] == ultima["saldoFinal"]


def test_mayor_por_agencia(client):
    c = _mayor(client, "110105", idAgencia="002").json()

    assert (c["saldoInicial"], c["totalDebito"], c["saldoFinal"]) == (0.0, 300.0, 300.0)
    assert c["idAgencia"] == "002"


def test_con_alcance_parcial_se_usa_la_agencia_operativa(client):
    simular_sesion(app, usuario_con_roles("CONTADOR"))

    c = _mayor(client, "110105").json()

    assert c["idAgencia"] == "001"
    assert "A5" not in {m["numeroAsiento"] for m in c["movimientos"]}


def test_con_alcance_parcial_otra_agencia_es_403(client):
    simular_sesion(app, usuario_con_roles("CONTADOR"))

    r = _mayor(client, "110105", idAgencia="002")

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"fechaHasta": "2026-10-31"}, "RANGO_REQUERIDO"),
        ({"fechaDesde": "2026-10-01"}, "RANGO_REQUERIDO"),
        ({}, "RANGO_REQUERIDO"),
        ({"fechaDesde": "2026-10-31", "fechaHasta": "2026-10-01"}, "RANGO_INVALIDO"),
        ({"fechaDesde": "2026-01-01", "fechaHasta": "2026-04-04"}, "RANGO_EXCEDIDO"),
    ],
)
def test_errores_de_rango_del_mayor(client, params, code):
    r = client.get("/api/v1/contabilidad/cuentas-contables/110105/mayor", params=params)

    assert r.status_code == 400
    assert r.json()["code"] == code


def test_el_mayor_acepta_93_dias(client):
    """Del 1-ene al 3-abr de 2026 son 93 días."""
    assert (
        _mayor(client, "110105", desde="2026-01-01", hasta="2026-04-03").status_code
        == 200
    )


def test_mayor_de_una_cuenta_inexistente_es_404(client):
    r = client.get(
        "/api/v1/contabilidad/cuentas-contables/999/mayor",
        params={"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-31"},
    )

    assert r.status_code == 404
    assert r.json()["code"] == "CUENTA_NO_ENCONTRADA"


@pytest.mark.parametrize(
    ("url", "params"),
    [
        ("/api/v1/contabilidad/cuentas-contables/0/mayor", {}),
        ("/api/v1/contabilidad/cuentas-contables/abc/mayor", {}),
        ("/api/v1/contabilidad/cuentas-contables/110105/mayor", {"pageSize": 101}),
        ("/api/v1/contabilidad/cuentas-contables/110105/mayor", {"page": 0}),
        ("/api/v1/contabilidad/cuentas-contables/110105/mayor", {"idAgencia": "01"}),
        (
            "/api/v1/contabilidad/cuentas-contables/110105/mayor",
            {"fechaDesde": "1/10/2026"},
        ),
    ],
)
def test_parametros_invalidos_del_mayor_son_400(client, url, params):
    r = client.get(
        url, params={"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-31", **params}
    )

    assert r.status_code == 400


def test_parametro_desconocido_es_400(client):
    r = _mayor(client, "110105", estado="ANULADO")

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


# ---------------------------------------------------------------------------
# Balance de comprobación (#454)
# ---------------------------------------------------------------------------


def test_balance_debitos_iguales_a_creditos_y_ecuacion(client):
    r = _balance(client)

    assert r.status_code == 200
    t = r.json()["totales"]
    # Criterio 1: la suma de débitos es igual a la de créditos
    assert t["debitos"] == t["creditos"] == 730.0
    # Criterio 2: Activo = Pasivo + Patrimonio + (Ingresos − Gastos)
    assert (t["activo"], t["pasivo"], t["patrimonio"]) == (1470.0, 200.0, 1000.0)
    assert (t["ingresos"], t["gastos"], t["resultado"]) == (320.0, 50.0, 270.0)
    assert t["activo"] == t["pasivo"] + t["patrimonio"] + t["resultado"]
    assert t["cuadra"] is True


def test_balance_por_defecto_es_de_nivel_6(client):
    c = _balance(client).json()

    assert c["nivel"] == 6
    filas = {f["codigoCuenta"]: f for f in c["cuentas"]}
    assert filas["110105"]["saldoInicial"] == 1000.0
    assert filas["110105"]["saldoFinal"] == 1270.0
    # Cada fila cuadra: saldo inicial + movimiento con su signo = saldo final
    for f in c["cuentas"]:
        signo = 1 if f["naturaleza"] == "DEUDORA" else -1
        assert (
            f["saldoInicial"] + signo * (f["debitos"] - f["creditos"])
            == f["saldoFinal"]
        )


def test_balance_de_nivel_6_muestra_el_movimiento_cargado_en_un_grupo(client):
    """#457: el crédito en 5104 queda en su propia fila y el balance sigue cuadrando."""
    filas = {f["codigoCuenta"]: f for f in _balance(client).json()["cuentas"]}

    assert filas["5104"]["creditos"] == 20.0
    assert filas["510405"]["creditos"] == 380.0


def test_balance_de_nivel_4_mayoriza(client):
    c = _balance(client, nivel=4).json()
    filas = {f["codigoCuenta"]: f for f in c["cuentas"]}

    assert set(filas) == {"1101", "2101", "3101", "4101", "5104"}
    assert (filas["1101"]["debitos"], filas["1101"]["creditos"]) == (600.0, 130.0)
    assert filas["5104"]["saldoFinal"] == 320.0
    assert all(f["nivel"] == 4 for f in c["cuentas"])
    assert c["totales"]["debitos"] == c["totales"]["creditos"]


def test_balance_de_nivel_1_por_elemento(client):
    c = _balance(client, nivel=1).json()

    assert [f["codigoCuenta"] for f in c["cuentas"]] == ["1", "2", "3", "4", "5"]
    assert c["totales"]["cuadra"] is True


def test_balance_a_una_fecha_anterior(client):
    """Al 30-sep solo existe A1: activo 1000 = patrimonio 1000."""
    t = _balance(client, desde="2026-09-01", hasta="2026-09-30").json()["totales"]

    assert (t["activo"], t["patrimonio"], t["resultado"]) == (1000.0, 1000.0, 0.0)
    assert t["cuadra"] is True


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"fechaDesde": "2026-10-01"}, "RANGO_REQUERIDO"),
        ({"fechaDesde": "2026-10-31", "fechaHasta": "2026-10-01"}, "RANGO_INVALIDO"),
        ({"fechaDesde": "2025-01-01", "fechaHasta": "2026-01-02"}, "RANGO_EXCEDIDO"),
        (
            {"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-31", "nivel": 3},
            "NIVEL_INVALIDO",
        ),
        (
            {"fechaDesde": "2026-10-01", "fechaHasta": "2026-10-31", "nivel": 8},
            "NIVEL_INVALIDO",
        ),
    ],
)
def test_errores_del_balance(client, params, code):
    r = client.get(_BALANCE, params=params)

    assert r.status_code == 400
    assert r.json()["code"] == code


def test_el_balance_acepta_366_dias(client):
    assert _balance(client, desde="2025-11-01", hasta="2026-11-01").status_code == 200


def test_balance_descuadrado_lo_informa(monkeypatch):
    """Si los datos no cuadran (por ejemplo, un asiento sin su contrapartida en la
    agencia filtrada), `cuadra` es falso en vez de ocultarlo."""
    monkeypatch.setattr(
        repo,
        "balance",
        lambda *a: [
            {
                "id_cuenta_contable": 1,
                "codigo_cuenta": "1",
                "nombre_cuenta": "Activo",
                "naturaleza": "DEUDORA",
                "nivel": 1,
                "debitos_antes": 0,
                "creditos_antes": 0,
                "debitos": Decimal(100),
                "creditos": 0,
            }
        ],
    )

    t = libros.balance_comprobacion(
        MagicMock(), date(2026, 10, 1), date(2026, 10, 31), None, 1
    )["totales"]

    assert t["cuadra"] is False


# ---------------------------------------------------------------------------
# Roles y matriz
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"])
def test_roles_de_lectura_contable(client, rol):
    simular_sesion(app, usuario_con_roles(rol))

    assert _mayor(client, "110105").status_code == 200
    assert _balance(client).status_code == 200


@pytest.mark.parametrize(
    "rol", ["CAJERO", "ASESOR", "APROBADOR_CREDITO", "CUMPLIMIENTO"]
)
def test_otros_roles_reciben_403(client, rol):
    simular_sesion(app, usuario_con_roles(rol))

    for r in (_mayor(client, "110105"), _balance(client)):
        assert r.status_code == 403
        assert r.json()["code"] == "SIN_PERMISO"


def test_fuera_de_la_matriz_es_403(client):
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia="002"))

    for r in (_mayor(client, "110105"), _balance(client)):
        assert r.status_code == 403
        assert r.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"


# ---------------------------------------------------------------------------
# Contrato
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "operation_id", "codigos"),
    [
        (
            "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor",
            "CON08Mayor",
            ["RANGO_REQUERIDO", "RANGO_INVALIDO", "RANGO_EXCEDIDO", "93"],
        ),
        (
            _BALANCE,
            "CON09Balance",
            ["RANGO_REQUERIDO", "RANGO_EXCEDIDO", "366", "NIVEL_INVALIDO"],
        ),
    ],
)
def test_contrato_en_openapi(ruta, operation_id, codigos):
    operacion = app.openapi()["paths"][ruta]["get"]

    assert operacion["operationId"] == operation_id
    assert operacion["x-roles"] == ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]
    for code in codigos:
        assert code in operacion["responses"]["400"]["description"]
    assert "AGENCIA_OPERATIVA_REQUERIDA" in operacion["responses"]["403"]["description"]


def test_contrato_esquemas():
    esquemas = app.openapi()["components"]["schemas"]

    assert {
        "saldoInicial",
        "totalDebito",
        "totalCredito",
        "saldoFinal",
        "movimientos",
        "total",
    } <= set(esquemas["MayorCuenta"]["properties"])
    assert {"saldoAcumulado", "numeroAsiento", "tipoMovimiento"} <= set(
        esquemas["MovimientoMayor"]["properties"]
    )
    assert {
        "activo",
        "pasivo",
        "patrimonio",
        "ingresos",
        "gastos",
        "resultado",
        "cuadra",
    } <= set(esquemas["TotalesBalance"]["properties"])


# ---------------------------------------------------------------------------
# SQL del repositorio
# ---------------------------------------------------------------------------


def _sql(llamada):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one.return_value = {}
    conn.execute.return_value.mappings.return_value.first.return_value = None
    conn.execute.return_value.mappings.return_value = []
    llamada(conn)
    return str(conn.execute.call_args.args[0]), conn.execute.call_args.args[1]


def _sql_con_one(llamada):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one.return_value = {"total": 0}
    llamada(conn)
    return str(conn.execute.call_args.args[0]), conn.execute.call_args.args[1]


def test_sql_resumen_del_mayor():
    sql, params = _sql_con_one(
        lambda c: repo.resumen_mayor(
            c, 1101, date(2026, 10, 1), date(2026, 10, 31), None
        )
    )

    assert "WITH arbol AS" in sql and "h.IdCuentaSuperior = t.IdCuentaContable" in sql
    assert "a.Estado IN ('CONTABILIZADO', 'REVERSADO')" in sql
    assert "a.FechaAsiento < :desde" in sql and "a.FechaAsiento <= :hasta" in sql
    assert "(:agencia IS NULL OR m.IdAgencia = :agencia)" in sql
    assert params == {
        "id": 1101,
        "desde": date(2026, 10, 1),
        "hasta": date(2026, 10, 31),
        "agencia": None,
    }


def test_sql_movimientos_del_mayor_acumula_antes_de_paginar():
    sql, params = _sql(
        lambda c: repo.movimientos_mayor(
            c, 1101, date(2026, 10, 1), date(2026, 10, 31), "001", 50, 50
        )
    )

    ventana = sql.index("OVER (ORDER BY a.FechaAsiento, a.NumeroAsiento")
    pagina = sql.index("OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY")
    assert ventana < pagina
    assert "ROWS UNBOUNDED PRECEDING" in sql
    assert "a.Estado IN ('CONTABILIZADO', 'REVERSADO')" in sql
    assert "a.FechaAsiento BETWEEN :desde AND :hasta" in sql
    assert (params["offset"], params["limite"], params["agencia"]) == (50, 50, "001")


def test_sql_balance_asigna_cada_movimiento_a_su_ancestro_por_nivel():
    sql, params = _sql(
        lambda c: repo.balance(c, date(2026, 10, 1), date(2026, 10, 31), None, 6)
    )

    assert "WITH ancestros AS" in sql
    assert "WHERE LEN(c.CodigoCuenta) <= :nivel" in sql
    assert "ORDER BY LEN(c.CodigoCuenta) DESC" in sql
    assert "WHERE orden = 1" in sql
    assert "a.Estado IN ('CONTABILIZADO', 'REVERSADO')" in sql
    assert "LEN(c.CodigoCuenta)  AS nivel" in sql
    assert params["nivel"] == 6


def test_sql_cuenta_informa_si_es_de_grupo():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    assert repo.cuenta(conn, 1101) is None
    sql, params = str(conn.execute.call_args.args[0]), conn.execute.call_args.args[1]

    assert "h.IdCuentaSuperior = c.IdCuentaContable" in sql
    assert params == {"id": 1101}
