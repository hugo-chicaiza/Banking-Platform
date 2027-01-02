"""CLI-I05 (#947): requisitos por producto, su configuración y la excepción temporal."""

import inspect
from datetime import date
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes import excepcion_requisito as excepcion
from app.modules.clientes import requisitos_producto as requisitos
from app.modules.creditos import registro_solicitud
from app.modules.cuentas import cambio_subproducto
from app.modules.cuentas import service as cuentas
from app.modules.productos import requisitos_api as api
from app.modules.tarjetas import service as tarjetas
from tests.sesion import simular_sesion, usuario_con_roles

HOY = date(2026, 12, 30)  # miércoles
CONN = cast(Connection, MagicMock())


def _fila(codigo: str, **cambios: Any) -> dict[str, Any]:
    return {
        "codigo": codigo,
        "nombre_clase": None,
        "excepcion_hasta": None,
        "exceptuado": 0,
        "cumplido": 0,
        **cambios,
    }


def _conn(*filas: dict[str, Any]) -> MagicMock:
    conn = MagicMock(spec=Connection)
    conn.execute.return_value.mappings.return_value = list(filas)
    return conn


def _error(exc: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return exc.value.status_code, cast(dict[str, Any], exc.value.detail)["code"]


def test_sin_configuracion_no_se_exige_nada():
    requisitos.exigir(_conn(), 1, 2, HOY)


def test_lo_cumplido_y_lo_exceptuado_no_impiden():
    conn = _conn(
        _fila("DOMICILIO", cumplido=1),
        _fila("CORREO_VERIFICADO", exceptuado=1, excepcion_hasta=HOY),
    )
    requisitos.exigir(conn, 1, 2, HOY)
    assert [r.estado for r in requisitos.evaluar(conn, 1, 2, HOY)] == [
        "Cumplido",
        "Exceptuado",
    ]


def test_lo_faltante_impide_y_se_dice_que_falta():
    conn = _conn(
        _fila("DOMICILIO"),
        # Una excepción nunca cubre un dato, aunque alguien la insertara a mano
        _fila("ACTIVIDAD_ECONOMICA", exceptuado=1, excepcion_hasta=HOY),
        _fila("DOCUMENTO:RUC", nombre_clase="RUC", excepcion_hasta=date(2026, 12, 29)),
    )
    with pytest.raises(HTTPException) as exc:
        requisitos.exigir(conn, 1, 2, HOY)
    assert _error(exc) == (409, "REQUISITOS_PRODUCTO_PENDIENTES")
    detalle = cast(dict[str, Any], exc.value.detail)
    assert "Dirección principal, Actividad económica, RUC" in str(detalle)
    assert detalle["bloqueos"] == [
        "REQUISITO_PRODUCTO_FALTANTE:DOMICILIO",
        "REQUISITO_PRODUCTO_FALTANTE:ACTIVIDAD_ECONOMICA",
        "REQUISITO_PRODUCTO_FALTANTE:DOCUMENTO:RUC",
    ]


@pytest.mark.parametrize(
    ("codigo", "admite"),
    [
        ("CORREO_VERIFICADO", True),
        ("IDENTIDAD_VERIFICADA", True),
        ("DOCUMENTO:RUC", True),
        ("DOMICILIO", False),
        ("SITUACION_FINANCIERA", False),
        ("DOCUMENTO:IDENTIDAD_ANVERSO", False),
        ("DOCUMENTO:CONSENTIMIENTO", False),
        ("INVENTADO", False),
    ],
)
def test_solo_una_verificacion_admite_excepcion(codigo, admite):
    assert requisitos.admite_excepcion(codigo) is admite


@pytest.mark.parametrize(
    ("feriados", "limite"),
    [
        (set(), date(2027, 1, 6)),
        ({date(2026, 12, 31), date(2027, 1, 1)}, date(2027, 1, 8)),
    ],
)
def test_el_plazo_son_cinco_dias_laborables(monkeypatch, feriados, limite):
    monkeypatch.setattr(requisitos, "dias_feriados", lambda *_: frozenset(feriados))
    assert requisitos.limite_excepcion(CONN, HOY, "001") == limite


@pytest.mark.parametrize(
    "puerta",
    [
        cuentas.abrir_cuenta_pendiente,
        cuentas.activar_si_corresponde,
        cambio_subproducto._validar,
        tarjetas,
        registro_solicitud,
    ],
)
def test_toda_puerta_que_da_un_producto_comprueba_sus_requisitos(puerta):
    assert "requisitos_producto.exigir(" in inspect.getsource(puerta)


# ---------- Excepción ----------


@pytest.fixture
def pendientes(monkeypatch) -> dict[str, dict[str, Any]]:
    filas = {
        "CORREO_VERIFICADO": _fila("CORREO_VERIFICADO"),
        "DOMICILIO": _fila("DOMICILIO"),
        "DOCUMENTO:RUC": _fila(
            "DOCUMENTO:RUC", nombre_clase="RUC", excepcion_hasta=date(2026, 12, 1)
        ),
        "IDENTIDAD_VERIFICADA": _fila("IDENTIDAD_VERIFICADA", cumplido=1),
    }
    evaluar = requisitos.evaluar
    monkeypatch.setattr(
        requisitos, "evaluar", lambda *_: evaluar(_conn(*filas.values()), 1, 2, HOY)
    )
    monkeypatch.setattr(
        excepcion,
        "_cliente",
        lambda *_: {"estado": "Activo", "agencia": "001", "nivel_riesgo": "Bajo"},
    )
    monkeypatch.setattr(excepcion, "_excepciones", lambda *_: [])
    monkeypatch.setattr(requisitos, "dias_feriados", lambda *_: frozenset())
    monkeypatch.setattr(excepcion, "fecha_contable", lambda: HOY)
    monkeypatch.setattr(excepcion, "_participantes", lambda *_: (3, 4))
    return filas


def _contenido(**cambios: Any) -> dict[str, Any]:
    return {
        "idSubProducto": 2,
        "codigos": ["CORREO_VERIFICADO"],
        "hasta": "2027-01-06",
        "motivo": "PRUEBA de excepción",
        **cambios,
    }


MANEJADOR = excepcion.OPERACION_EXCEPCION.manejador


@pytest.mark.usefixtures("pendientes")
def test_quien_aprueba_ve_que_se_exceptua_hasta_cuando_y_el_riesgo():
    plan = MANEJADOR.preparar(CONN, excepcion.objetivo(1), _contenido(), HOY)
    assert plan.antes == {
        "idCliente": 1,
        "nivelRiesgo": "Bajo",
        "pendientes": ["Correo verificado"],
    }
    assert plan.despues == {
        "idSubProducto": 2,
        "exceptuados": ["Correo verificado"],
        "hasta": "2027-01-06",
        "motivo": "PRUEBA de excepción",
    }
    assert plan.version == MANEJADOR.version(CONN, excepcion.objetivo(1))


@pytest.mark.usefixtures("pendientes")
@pytest.mark.parametrize(
    ("cambios", "esperado"),
    [
        ({"motivo": " "}, (422, "CONTENIDO_INVALIDO")),
        ({"codigos": []}, (422, "CONTENIDO_INVALIDO")),
        ({"otro": 1}, (422, "CONTENIDO_INVALIDO")),
        ({"codigos": ["CORREO_VERIFICADO"] * 2}, (422, "REQUISITO_REPETIDO")),
        ({"codigos": ["DOMICILIO"]}, (422, "REQUISITO_SIN_EXCEPCION")),
        ({"codigos": ["IDENTIDAD_VERIFICADA"]}, (409, "REQUISITO_NO_PENDIENTE")),
        ({"codigos": ["INVENTADO"]}, (409, "REQUISITO_NO_PENDIENTE")),
        ({"codigos": ["DOCUMENTO:RUC"]}, (409, "EXCEPCION_YA_USADA")),
        ({"hasta": "2027-01-07"}, (422, "PLAZO_EXCEPCION_INVALIDO")),
        ({"hasta": "2026-12-29"}, (422, "PLAZO_EXCEPCION_INVALIDO")),
    ],
)
def test_pedidos_que_no_proceden(cambios, esperado):
    with pytest.raises(HTTPException) as exc:
        MANEJADOR.preparar(CONN, excepcion.objetivo(1), _contenido(**cambios), HOY)
    assert _error(exc) == esperado


@pytest.mark.parametrize("objetivo", [("x", None), ("1", "001")])
def test_objetivo_invalido(objetivo):
    with pytest.raises(HTTPException) as exc:
        MANEJADOR.version(CONN, Objetivo(excepcion.TIPO_OBJETIVO, *objetivo))
    assert _error(exc) == (422, "OBJETIVO_INVALIDO")


@pytest.mark.usefixtures("pendientes")
def test_al_aprobar_queda_desde_hoy_con_las_dos_personas():
    conn = MagicMock(spec=Connection)
    MANEJADOR.aplicar(conn, excepcion.objetivo(1), _contenido(), "PRUEBA", 55)
    (fila,) = conn.execute.call_args.args[1]
    assert (fila["desde"], fila["hasta"]) == (HOY, date(2027, 1, 6))
    assert (fila["solicitado"], fila["aprobado"], fila["solicitud"]) == (3, 4, 55)


def test_no_se_aplica_si_ya_vencio_o_ya_se_cumplio(pendientes, monkeypatch):
    conn = MagicMock(spec=Connection)
    pendientes["CORREO_VERIFICADO"]["cumplido"] = 1
    with pytest.raises(HTTPException) as exc:
        MANEJADOR.aplicar(conn, excepcion.objetivo(1), _contenido(), "PRUEBA", 55)
    assert _error(exc) == (409, "REQUISITO_NO_PENDIENTE")
    monkeypatch.setattr(excepcion, "fecha_contable", lambda: date(2027, 1, 7))
    with pytest.raises(HTTPException) as exc:
        MANEJADOR.aplicar(conn, excepcion.objetivo(1), _contenido(), "PRUEBA", 55)
    assert _error(exc) == (409, "EXCEPCION_VENCIDA")
    conn.execute.assert_not_called()


def test_sin_aprobador_distinto_no_se_aplica(monkeypatch):
    motor = MagicMock()
    conexion = motor.return_value.connect.return_value.__enter__.return_value
    conexion.execute.return_value.first.return_value = None
    monkeypatch.setattr(excepcion, "get_engine", motor)
    with pytest.raises(HTTPException) as exc:
        excepcion._participantes(55, excepcion.objetivo(1))
    assert _error(exc) == (409, "APROBACION_NO_VALIDA")
    conexion.execute.return_value.first.return_value = (3, 4)
    assert excepcion._participantes(55, excepcion.objetivo(1)) == (3, 4)


# ---------- Rutas del cliente ----------


def _cliente_http(router: Any, prefijo: str, conn: Any, rol: str) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix=prefijo)
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles(rol))
    return TestClient(app)


@pytest.mark.usefixtures("pendientes")
def test_consulta_lo_que_falta_para_un_producto(monkeypatch):
    monkeypatch.setattr(excepcion, "_solicitud_en_curso", lambda *_: 77)
    cliente = _cliente_http(excepcion.router, "/clientes", MagicMock(), "ASESOR")
    r = cliente.get("/clientes/1/requisitos-producto/2")
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert (cuerpo["cumple"], cuerpo["solicitudPendiente"]) == (False, 77)
    assert cuerpo["excepcionMaxima"] == "2027-01-06"
    assert cuerpo["requisitos"][0] == {
        "codigo": "CORREO_VERIFICADO",
        "nombre": "Correo verificado",
        "estado": "Pendiente",
        "admiteExcepcion": True,
        "excepcionHasta": None,
    }


def test_pedir_la_excepcion_la_manda_a_la_cola(monkeypatch):
    cola = MagicMock()
    cola.solicitar.return_value = 91
    monkeypatch.setattr(excepcion.aprobaciones, "servicio", lambda: cola)
    monkeypatch.setattr(excepcion.aprobaciones, "actual", lambda _u: "actor")
    monkeypatch.setattr(excepcion.aprobaciones, "contexto", lambda *_: "contexto")
    cliente = _cliente_http(excepcion.router, "/clientes", MagicMock(), "ASESOR")
    r = cliente.post("/clientes/1/excepciones-requisito", json=_contenido())
    assert (r.status_code, r.json()["idSolicitud"]) == (202, 91)
    actor, codigo, objetivo, contenido, *_ = cola.solicitar.call_args.args
    assert (actor, codigo, objetivo.id) == ("actor", "CLI-EXCEPCION", "1")
    assert contenido == _contenido()


# ---------- Configuración del subproducto ----------


class Base:
    """Responde cada sentencia de la configuración y anota lo que se escribe."""

    def __init__(self) -> None:
        self.estado: str | None = "Activo"
        self.filas = [
            {
                "codigo": "DOMICILIO",
                "tipo_cliente": "Ambos",
                "antiguedad_maxima_dias": None,
            }
        ]
        self.escrito: dict[Any, Any] = {}
        self.conn = MagicMock(spec=Connection)
        self.conn.execute.side_effect = self._ejecutar

    def _ejecutar(self, sentencia: Any, parametros: Any = None) -> MagicMock:
        resultado = MagicMock()
        if sentencia in (api._SUBPRODUCTO, api._SUBPRODUCTO_BLOQUEADO):
            resultado.scalar.return_value = self.estado
        elif sentencia is api._CONFIGURADOS:
            resultado.mappings.return_value = self.filas
        elif sentencia is api._CLASES:
            resultado.mappings.return_value = [{"codigo": "RUC", "nombre": "RUC"}]
        else:
            self.escrito[sentencia] = parametros
        return resultado


@pytest.fixture
def base(monkeypatch) -> Base:
    b = Base()
    b.evento = MagicMock()  # type: ignore[attr-defined]
    auditar = MagicMock()
    auditar.return_value.__enter__.return_value = b.evento  # type: ignore[attr-defined]
    auditar.return_value.__exit__.return_value = False
    monkeypatch.setattr(api, "auditar", auditar)
    return b


_RUTA = "/productos/subproductos/2/requisitos"


def test_configurar_reemplaza_el_conjunto_y_queda_auditado(base):
    admin = _cliente_http(api.router, "/productos", base.conn, "ADMIN")
    leido = admin.get(_RUTA).json()
    assert [r["codigo"] for r in leido["requisitos"]] == ["DOMICILIO"]
    ruc = next(d for d in leido["disponibles"] if d["codigo"] == "DOCUMENTO:RUC")
    assert ruc["esDocumento"] and ruc["admiteExcepcion"]

    nuevos = [
        {
            "codigo": "DOCUMENTO:RUC",
            "tipoCliente": "Juridico",
            "antiguedadMaximaDias": 90,
        },
        {"codigo": "CORREO_VERIFICADO"},
    ]
    r = admin.put(_RUTA, json={"requisitos": nuevos, "huella": leido["huella"]})
    assert r.status_code == 200, r.text
    assert r.json()["huella"] != leido["huella"]
    assert base.escrito[api._BORRAR]["codigos"] == ["DOMICILIO"]
    correo, documento = base.escrito[api._INSERTAR]
    assert (correo["codigo"], correo["clase"]) == ("CORREO_VERIFICADO", None)
    assert (documento["clase"], documento["antiguedad"]) == ("RUC", 90)
    cambios = base.evento.confirmar.call_args.kwargs["cambios"]
    assert cambios["antes"][0]["codigo"] == "DOMICILIO"
    assert [c["codigo"] for c in cambios["despues"]] == [
        "CORREO_VERIFICADO",
        "DOCUMENTO:RUC",
    ]


@pytest.mark.parametrize(
    ("requisitos_", "huella", "estado", "esperado"),
    [
        ([], "0" * 64, "Activo", (409, "REQUISITOS_CAMBIARON")),
        ([], None, "Retirado", (409, "PRODUCTO_RETIRADO")),
        ([], None, None, (404, "SUBPRODUCTO_NO_ENCONTRADO")),
        ([{"codigo": "INVENTADO"}], None, "Activo", (422, "REQUISITO_NO_DISPONIBLE")),
    ],
)
def test_configuraciones_que_no_proceden(base, requisitos_, huella, estado, esperado):
    base.estado = estado
    vigente = api._huella([api.RequisitoConfigurado(codigo="DOMICILIO")])
    admin = _cliente_http(api.router, "/productos", base.conn, "ADMIN")
    r = admin.put(_RUTA, json={"requisitos": requisitos_, "huella": huella or vigente})
    assert (r.status_code, r.json()["code"]) == esperado
    assert not base.escrito


@pytest.mark.parametrize(
    "requisitos_",
    [
        [{"codigo": "DOMICILIO", "antiguedadMaximaDias": 90}],
        [{"codigo": "DOMICILIO"}, {"codigo": "DOMICILIO"}],
        [{"codigo": "DOCUMENTO:RUC", "antiguedadMaximaDias": 0}],
    ],
)
def test_contenido_invalido(base, requisitos_):
    admin = _cliente_http(api.router, "/productos", base.conn, "ADMIN")
    r = admin.put(_RUTA, json={"requisitos": requisitos_, "huella": "0" * 64})
    assert (r.status_code, r.json()["code"]) == (400, "DATOS_INVALIDOS")


def test_un_asesor_no_configura(base):
    asesor = _cliente_http(api.router, "/productos", base.conn, "ASESOR")
    r = asesor.put(_RUTA, json={"requisitos": [], "huella": "0" * 64})
    assert r.status_code == 403
