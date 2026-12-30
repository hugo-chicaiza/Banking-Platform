from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.database.db import cooperativa
from app.main import app
from app.modules.catalogos import repository
from app.modules.catalogos.router import listar_productos
from app.modules.catalogos.schemas import Canal
from app.modules.clientes import representacion_empresarial
from app.modules.productos import service as productos_service
from tests.sesion import simular_sesion


@pytest.fixture
def client():
    # Sin BD: cada prueba reemplaza la función del repositorio
    app.dependency_overrides[cooperativa] = lambda: None
    simular_sesion(app)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_paises_con_datos(client, monkeypatch):
    rows = [{"codigo_pais": "ECU", "codigo_numerico": "218", "nombre_pais": "Ecuador"}]
    monkeypatch.setattr(repository, "listar_paises", lambda conn: rows)

    r = client.get("/api/v1/catalogos/paises")

    assert r.status_code == 200
    assert r.json() == [
        {"codigoPais": "ECU", "codigoNumerico": "218", "nombrePais": "Ecuador"}
    ]


def test_paises_sin_datos(client, monkeypatch):
    monkeypatch.setattr(repository, "listar_paises", lambda conn: [])

    r = client.get("/api/v1/catalogos/paises")

    assert r.status_code == 200
    assert r.json() == []


def test_denominaciones_valor_es_numero(client, monkeypatch):
    rows = [
        {
            "id_denominacion": 4,
            "tipo_pieza": "Billete",
            "valor": Decimal("20.00"),
            "descripcion": "Billete de 20",
        },
        {
            "id_denominacion": 8,
            "tipo_pieza": "Moneda",
            "valor": Decimal("0.25"),
            "descripcion": "Moneda de 25",
        },
    ]
    monkeypatch.setattr(repository, "listar_denominaciones", lambda conn: rows)

    r = client.get("/api/v1/catalogos/denominaciones")

    assert r.status_code == 200
    assert r.json() == [
        {
            "idDenominacion": 4,
            "tipoPieza": "Billete",
            "valor": 20.0,
            "descripcion": "Billete de 20",
        },
        {
            "idDenominacion": 8,
            "tipoPieza": "Moneda",
            "valor": 0.25,
            "descripcion": "Moneda de 25",
        },
    ]


def test_tipos_movimiento_caja_con_datos(client, monkeypatch):
    rows = [
        {
            "id_tipo_movimiento_caja": 1,
            "codigo": "DEPOSITO",
            "descripcion": "Depósito",
            "naturaleza": "I",
        }
    ]
    monkeypatch.setattr(repository, "listar_tipos_movimiento_caja", lambda conn: rows)

    r = client.get("/api/v1/catalogos/tipos-movimiento-caja")

    assert r.status_code == 200
    assert r.json() == [
        {
            "idTipoMovimientoCaja": 1,
            "codigo": "DEPOSITO",
            "descripcion": "Depósito",
            "naturaleza": "I",
        }
    ]


def test_actividades_economicas_con_datos(client, monkeypatch):
    rows = [
        {
            "id_actividad_economica": 4,
            "descripcion": "Comercio al por menor",
            "area_actividad": "Comercio al por mayor y menor; reparación de vehículos",
            "codigo_ciiu": "47",
            "codigo_seccion": "G",
            "seccion": "Comercio al por mayor y menor; reparación de vehículos",
            "version_ciiu": "4.0",
        }
    ]
    monkeypatch.setattr(repository, "listar_actividades_economicas", lambda conn: rows)

    r = client.get("/api/v1/catalogos/actividades-economicas")

    assert r.status_code == 200
    assert r.json() == [
        {
            "idActividadEconomica": 4,
            "descripcion": "Comercio al por menor",
            "areaActividad": "Comercio al por mayor y menor; reparación de vehículos",
            "codigoCiiu": "47",
            "codigoSeccion": "G",
            "seccion": "Comercio al por mayor y menor; reparación de vehículos",
            "versionCiiu": "4.0",
        }
    ]


def test_tipos_antecedente_con_datos(client, monkeypatch):
    rows = [
        {
            "id_tipo_antecedente": 2,
            "nombre": "Lavado de activos",
            "categoria": "Critico",
            "grupo_coip": "Delitos económicos",
            "puede_impedir_vinculacion": False,
        },
        {
            "id_tipo_antecedente": 3,
            "nombre": "Estafa",
            "categoria": "Alto",
            "grupo_coip": "Delitos contra el derecho a la propiedad",
            "puede_impedir_vinculacion": False,
        },
    ]
    monkeypatch.setattr(
        repository,
        "listar_tipos_antecedente",
        lambda conn, *, incluir_historicos: rows if not incluir_historicos else [],
    )

    r = client.get("/api/v1/catalogos/tipos-antecedente")

    assert r.status_code == 200
    assert r.json() == [
        {
            "idTipoAntecedente": 2,
            "nombre": "Lavado de activos",
            "categoria": "Critico",
            "grupoCoip": "Delitos económicos",
            "puedeImpedirVinculacion": False,
        },
        {
            "idTipoAntecedente": 3,
            "nombre": "Estafa",
            "categoria": "Alto",
            "grupoCoip": "Delitos contra el derecho a la propiedad",
            "puedeImpedirVinculacion": False,
        },
    ]


_PRODUCTO_CUENTA = {
    "id_producto": 1,
    "codigo_producto": "AHO001",
    "nombre_producto": "Ahorro a la vista",
    "tipo_producto": "Cuenta",
    "monto_apertura_minimo": Decimal("20.00"),
    "id_tipo_credito": None,
    "id_red": None,
    "tipo_cuenta": "Ahorro",
    "permite_operaciones_presenciales": True,
    "subproductos": [
        {
            "id_sub_producto": 1,
            "codigo_sub_producto": "AHO001-PN",
            "nombre_sub_producto": "Ahorro a la vista persona natural",
        }
    ],
}


def test_productos_sin_filtro_devuelve_nulos_y_monto_numerico(client, monkeypatch):
    llamada = {}

    def listar(_conn, tipo, tipo_tarjeta, _edad=None):
        llamada["tipo"] = tipo
        llamada["tipo_tarjeta"] = tipo_tarjeta
        return [{**_PRODUCTO_CUENTA, "codigo_tipo_producto": "CUENTA_AHORRO"}]

    monkeypatch.setattr(repository, "listar_productos", listar)

    r = client.get("/api/v1/catalogos/productos")

    assert r.status_code == 200
    assert llamada["tipo"] is None
    assert r.json() == [
        {
            "idProducto": 1,
            "codigoProducto": "AHO001",
            "nombreProducto": "Ahorro a la vista",
            # Sin descripción cargada: el contrato devuelve null
            "descripcion": None,
            "tipoProducto": "Cuenta",
            "montoAperturaMinimo": 20.0,
            "idTipoCredito": None,
            "idRed": None,
            "tipoCuenta": "Ahorro",
            "codigoTipoProducto": "CUENTA_AHORRO",
            "permiteOperacionesPresenciales": True,
            "subproductos": [
                {
                    "idSubProducto": 1,
                    "codigoSubProducto": "AHO001-PN",
                    "nombreSubProducto": "Ahorro a la vista persona natural",
                    "tipoTarjeta": None,
                }
            ],
        }
    ]


def test_catalogo_cuenta_empresa_usa_regla_vigente_y_conserva_elegibilidad(monkeypatch):
    monkeypatch.setattr(repository, "perfil_cliente", lambda *_: ("Juridico", None))
    monkeypatch.setattr(
        repository, "listar_productos", lambda *_: [dict(_PRODUCTO_CUENTA)]
    )
    monkeypatch.setattr(
        representacion_empresarial, "regla_empresarial_vigente", lambda *_: (2, 1)
    )
    monkeypatch.setattr(productos_service, "cliente_elegible", lambda *_: (True, []))
    monkeypatch.setattr(
        productos_service, "condiciones_vigentes", lambda *_: {"vigente": True}
    )

    from unittest.mock import Mock

    conexion = Mock()
    assert (
        listar_productos(conexion, tipo="Cuenta", id_cliente=56)[0]["subproductos"][0][
            "id_sub_producto"
        ]
        == 1
    )

    monkeypatch.setattr(
        productos_service, "cliente_elegible", lambda *_: (False, ["NO_ELEGIBLE"])
    )
    assert listar_productos(conexion, tipo="Cuenta", id_cliente=56) == []


@pytest.mark.parametrize("tipo", ["Cuenta", "Tarjeta", "Credito"])
def test_productos_filtra_por_cada_tipo(client, monkeypatch, tipo):
    llamada = {}

    def listar(_conn, recibido, _tipo_tarjeta, _edad=None):
        llamada["tipo"] = recibido
        return []

    monkeypatch.setattr(repository, "listar_productos", listar)

    r = client.get("/api/v1/catalogos/productos", params={"tipo": tipo})

    assert r.status_code == 200
    assert llamada["tipo"] == tipo


@pytest.mark.parametrize(
    ("params", "esperado"),
    [
        ({"tipoTarjeta": "Credito"}, (None, "Credito")),
        ({"tipo": "Tarjeta", "tipoTarjeta": "Debito"}, ("Tarjeta", "Debito")),
    ],
)
def test_productos_filtra_por_tipo_de_tarjeta(client, monkeypatch, params, esperado):
    llamada = {}

    def listar(_conn, tipo, tipo_tarjeta, _edad=None):
        llamada["args"] = (tipo, tipo_tarjeta)
        return []

    monkeypatch.setattr(repository, "listar_productos", listar)

    r = client.get("/api/v1/catalogos/productos", params=params)

    assert r.status_code == 200 and llamada["args"] == esperado


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"tipo": "Cuenta", "tipoTarjeta": "Debito"}, "PARAMETRO_INVALIDO"),
        ({"tipoTarjeta": "debito"}, "DATOS_INVALIDOS"),
        ({"tipoTarjeta": "Prepago"}, "DATOS_INVALIDOS"),
    ],
)
def test_productos_tipo_de_tarjeta_invalido_400(client, params, code):
    r = client.get("/api/v1/catalogos/productos", params=params)

    assert r.status_code == 400 and r.json()["code"] == code


def test_repositorio_filtra_subproductos_por_tipo_de_tarjeta(monkeypatch):
    productos = [
        {"id_producto": 4, "tipo_producto": "Tarjeta"},
    ]
    subproductos = [
        {
            "id_producto": 4,
            "id_sub_producto": 3,
            "codigo_sub_producto": "TDB001-MC",
            "nombre_sub_producto": "Débito",
            "tipo_producto": "Tarjeta",
        },
        {
            "id_producto": 4,
            "id_sub_producto": 6,
            "codigo_sub_producto": "TCR001-MC",
            "nombre_sub_producto": "Crédito",
            "tipo_producto": "Tarjeta",
        },
    ]
    consultas = []

    def filas(_conn, sql, params=None):
        consultas.append(params)
        datos = (
            productos if "FROM ProductosFinancieros.Producto\n" in sql else subproductos
        )
        return [dict(f) for f in datos]

    monkeypatch.setattr(repository, "_rows", filas)

    credito = repository.listar_productos(None, None, "Credito")  # type: ignore[arg-type]

    assert consultas == [{"tipo": "Tarjeta"}, {"tipo": "Tarjeta", "edad": None}]
    assert [s["id_sub_producto"] for s in credito[0]["subproductos"]] == [6]
    assert credito[0]["subproductos"][0]["tipo_tarjeta"] == "Credito"
    todos = repository.listar_productos(None, "Tarjeta")  # type: ignore[arg-type]
    assert [s["tipo_tarjeta"] for s in todos[0]["subproductos"]] == [
        "Debito",
        "Credito",
    ]


@pytest.mark.parametrize(
    ("codigo", "tipo"),
    [
        ("TDB001-MC", "Debito"),
        ("tcr002-VI", "Credito"),
        ("AHO001-PN", None),
        ("", None),
    ],
)
def test_tipo_de_tarjeta_por_prefijo_del_subproducto(codigo, tipo):
    from app.modules.catalogos.subproductos import tipo_tarjeta_de

    assert tipo_tarjeta_de(codigo) == tipo


@pytest.mark.parametrize("tipo", ["Otro", "cuenta", "' OR 1=1 --"])
def test_productos_tipo_invalido_400(client, tipo):
    r = client.get("/api/v1/catalogos/productos", params={"tipo": tipo})

    assert r.status_code == 400
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "DATOS_INVALIDOS"
    assert r.json()["errors"][0]["field"] == "tipo"
    assert tipo not in r.text


@pytest.mark.parametrize("query", ["tipo=Cuenta&tipo=Credito", "otro=1"])
def test_productos_parametros_ambiguos_400(client, query):
    r = client.get(f"/api/v1/catalogos/productos?{query}")

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


def test_canales_con_datos(client, monkeypatch):
    rows = [
        {
            "id_canal": 2,
            "codigo_canal": "ATM",
            "nombre_canal": "Cajero automático",
            "requiere_tarjeta": True,
            "requiere_pin": True,
            "requiere_terminal": True,
            "requiere_jornada_caja": False,
            "modo": "Presencial",
        }
    ]

    monkeypatch.setattr(
        repository,
        "listar_canales",
        lambda conn: rows,
    )

    r = client.get("/api/v1/catalogos/canales")

    assert r.status_code == 200
    assert r.json() == [
        {
            "idCanal": 2,
            "codigoCanal": "ATM",
            "nombreCanal": "Cajero automático",
            "requiereTarjeta": True,
            "requierePin": True,
            "requiereTerminal": True,
            "requiereJornadaCaja": False,
            "modo": "Presencial",
        }
    ]


def test_canales_sin_modo(client, monkeypatch):
    # SIS no tiene modo; un modo fuera de los tres valores sigue siendo un error.
    fila = {
        "id_canal": 6,
        "codigo_canal": "SIS",
        "nombre_canal": "Procesos internos",
        "requiere_tarjeta": False,
        "requiere_pin": False,
        "requiere_terminal": False,
        "requiere_jornada_caja": False,
        "modo": None,
    }
    monkeypatch.setattr(repository, "listar_canales", lambda conn: [fila])
    r = client.get("/api/v1/catalogos/canales")
    assert r.status_code == 200
    assert r.json()[0]["modo"] is None

    with pytest.raises(ValidationError):
        Canal.model_validate({**fila, "modo": "Otro"})


def test_canales_sin_datos(client, monkeypatch):
    monkeypatch.setattr(
        repository,
        "listar_canales",
        lambda conn: [],
    )

    r = client.get("/api/v1/catalogos/canales")

    assert r.status_code == 200
    assert r.json() == []


def test_agencias_sql_ordena_matriz_primero():
    # CAT-06: el orden no depende del código; una sucursal "AMB-..." no pasa a la Matriz
    capturado: dict[str, str] = {}

    class _Conn:
        def execute(self, sql, params):
            capturado["sql"] = " ".join(str(sql).split())

            class _R:
                def mappings(self):
                    return []

            return _R()

    repository.listar_agencias(_Conn())  # type: ignore[arg-type]

    assert (
        "ORDER BY CASE a.TipoAgencia WHEN 'Matriz' THEN 0 ELSE 1 END, a.Codigo"
        in capturado["sql"]
    )
