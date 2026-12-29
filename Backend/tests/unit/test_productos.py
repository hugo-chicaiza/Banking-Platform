"""Productos y subproductos (/api/v1/productos), sin BD.

El repositorio se reemplaza por un almacén en memoria con las restricciones reales:
UQ_Producto_Codigo, UQ_SubProducto_Codigo, Estado A/I, TipoCuenta solo en Cuenta.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.auth import ROLES
from app.core.security.permisos import PERMISOS
from app.modules.aprobaciones import router as apr
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo
from app.modules.productos import activacion, estado_aprobacion
from app.modules.productos import repository as repo
from app.modules.productos.programacion import validar_cupos
from app.modules.productos.programacion_schemas import CuposNuevos
from app.modules.productos.router import router
from app.modules.productos.schemas import ProductoCreate
from tests.sesion import simular_sesion, usuario_con_roles

BASE = "https://testserver/api/v1/productos"


@pytest.mark.parametrize(
    "ruta,tipo", [("/7", "Producto"), ("/subproductos/7", "SubProducto")]
)
def test_solicitud_de_estado_entrega_el_objetivo_a_la_cola(admin, asesor, ruta, tipo):
    url = f"{BASE}{ruta}/estado"
    assert asesor.post(url, json={"estado": "Suspendido"}).status_code == 403
    assert admin.post(url, json={"estado": "Borrador"}).status_code == 400
    respuesta = admin.post(url, json={"estado": "Suspendido"})
    assert respuesta.status_code == 202
    assert respuesta.json() == {
        "idSolicitud": 37,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    cola = admin.app.dependency_overrides[apr.servicio]()
    args = cola.solicitar.call_args.args
    assert args[1:4] == (
        "PRD-ESTADO",
        Objetivo(tipo, "7", None),
        {"estado": "Suspendido"},
    )


@pytest.mark.parametrize(
    "ruta,tipo", [("/7", "Producto"), ("/subproductos/7", "SubProducto")]
)
def test_historial_de_estado_conserva_aprobador_y_fecha(admin, monkeypatch, ruta, tipo):
    motor = MagicMock()
    conn = motor.connect.return_value.__enter__.return_value
    conn.execute.return_value.mappings.return_value = [
        {
            "idSolicitud": 37,
            "antes": "Activo",
            "despues": "Suspendido",
            "fechaInicio": "2026-11-23T22:30:00Z",
            "solicitante": "Gestor de prueba",
            "aprobador": "Supervisor de prueba",
        }
    ]
    monkeypatch.setattr("app.modules.productos.router.motor", lambda _: motor)
    respuesta = admin.get(f"{BASE}{ruta}/historial")
    assert respuesta.status_code == 200
    assert respuesta.json()[0]["aprobador"] == "Supervisor de prueba"
    assert respuesta.json()[0]["fechaInicio"] == "2026-11-23T22:30:00Z"
    assert conn.execute.call_args.args[1]["tipo"] == tipo


def _duplicado(restriccion: str) -> DBAPIError:
    mensaje = f"Violation of UNIQUE KEY constraint '{restriccion}'. (2627)"
    return DBAPIError("INSERT ...", {}, Exception(mensaje))


SEGMENTOS = ("CP", "EP", "PY", "CO", "EC", "ES", "VI", "VS", "IN", "MI", "AS", "AA")


@dataclass
class BdFalsa:
    productos: dict[int, dict[str, Any]] = field(default_factory=dict)
    subs: dict[int, dict[str, Any]] = field(default_factory=dict)
    redes: set[int] = field(default_factory=lambda: {2})
    tipos_credito: dict[int, dict[str, Any]] = field(default_factory=dict)
    grupos: dict[int, dict[str, Any]] = field(
        default_factory=lambda: {
            i: {
                "id_grupo_producto": i,
                "codigo": codigo,
                "nombre": nombre,
                "naturaleza": naturaleza,
                "descripcion": None,
                "orden": i * 10,
                "estado": "A",
            }
            for i, codigo, nombre, naturaleza in (
                (1, "CTA", "Cuentas", "Cuenta"),
                (2, "TAR", "Tarjetas", "Tarjeta"),
                (3, "CRE", "Créditos", "Credito"),
                (4, "INV", "Inversiones", "Inversion"),
            )
        }
    )
    en_uso: set[int] = field(default_factory=set)
    con_reglas_calendario: set[int] = field(default_factory=set)
    siguiente: int = 10

    def _producto(self, id_: int) -> dict[str, Any] | None:
        p = self.productos.get(id_)
        return dict(p) if p else None

    def obtener(self, _c: Any, id_: int, *, bloquear: bool = False) -> Any:
        return self._producto(id_)

    def listar(self, _c: Any) -> list[dict[str, Any]]:
        return [dict(p) for p in self.productos.values()]

    def listar_subs(
        self, _c: Any, id_producto: int | None = None
    ) -> list[dict[str, Any]]:
        return [
            dict(s)
            for s in self.subs.values()
            if id_producto in (None, s["id_producto"])
        ]

    def obtener_sub(self, _c: Any, id_: int, *, bloquear: bool = False) -> Any:
        s = self.subs.get(id_)
        return dict(s) if s else None

    def insertar(self, _c: Any, d: dict[str, Any]) -> int:
        if any(
            p["codigo_producto"] == d["codigo_producto"]
            for p in self.productos.values()
        ):
            raise _duplicado("UQ_Producto_Codigo")
        self.siguiente += 1
        self.productos[self.siguiente] = {
            "id_producto": self.siguiente,
            "codigo_producto": d["codigo_producto"],
            "nombre_producto": d["nombre_producto"],
            "descripcion": d["descripcion"],
            "tipo_producto": d["tipo_producto"],
            "tipo_cuenta": d["tipo_cuenta"],
            "monto_apertura_minimo": d["monto_apertura_minimo"]
            if d["tipo_producto"] == "Cuenta"
            else None,
            "id_tipo_credito": d["id_tipo_credito"],
            "nombre_tipo_credito": "Consumo" if d["id_tipo_credito"] else None,
            "id_red": d["id_red"],
            "nombre_red": "Mastercard" if d["id_red"] else None,
            "id_tipo_producto": d["id_tipo_producto"],
            "id_grupo_producto": d["id_grupo_producto"],
            "codigo_grupo": self.grupos[d["id_grupo_producto"]]["codigo"],
            "nombre_grupo": self.grupos[d["id_grupo_producto"]]["nombre"],
            "tipo_tarjeta": d["tipo_tarjeta"],
            "segmento_credito": (
                self.tipos_credito.get(d["id_tipo_credito"]) or {}
            ).get("segmento"),
            "permite_operaciones_presenciales": d["permite_operaciones_presenciales"],
            "estado": "I",
            "estado_catalogo": "Borrador",
        }
        return self.siguiente

    def actualizar(self, _c: Any, id_: int, cambios: dict[str, Any]) -> None:
        self.productos[id_].update(cambios)

    def insertar_tipo_credito(
        self, _c: Any, codigo: str, nombre: str, _descripcion: Any, segmento: str
    ) -> int | None:
        if segmento not in SEGMENTOS:
            return None
        self.siguiente += 1
        self.tipos_credito[self.siguiente] = {"codigo": codigo, "segmento": segmento}
        return self.siguiente

    def sincronizar_tipo_credito(
        self, _c: Any, id_: int, cambios: dict[str, Any]
    ) -> None:
        if "segmento_credito" in cambios:
            self.tipos_credito[id_]["segmento"] = cambios["segmento_credito"]
            for p in self.productos.values():
                if p["id_tipo_credito"] == id_:
                    p["segmento_credito"] = cambios["segmento_credito"]

    def insertar_sub(
        self,
        _c: Any,
        id_producto: int,
        codigo: str,
        nombre: str,
        edad_minima: int | None = None,
        edad_maxima: int | None = None,
        **elegibilidad: Any,
    ) -> int:
        if any(s["codigo_sub_producto"] == codigo for s in self.subs.values()):
            raise _duplicado("UQ_SubProducto_Codigo")
        self.siguiente += 1
        self.subs[self.siguiente] = {
            "id_sub_producto": self.siguiente,
            "id_producto": id_producto,
            "codigo_sub_producto": codigo,
            "nombre_sub_producto": nombre,
            "estado": "I",
            "estado_catalogo": "Borrador",
            **elegibilidad,
            "fecha_registro": datetime(2026, 11, 15, 10, 0),
            "edad_minima": edad_minima,
            "edad_maxima": edad_maxima,
        }
        return self.siguiente

    def actualizar_sub(self, _c: Any, id_: int, cambios: dict[str, Any]) -> None:
        self.subs[id_].update(cambios)


@pytest.fixture
def bd(monkeypatch: pytest.MonkeyPatch) -> BdFalsa:
    falsa = BdFalsa()
    for nombre, funcion in {
        "listar_tipos": lambda _c: [
            {
                "id_tipo_producto": 1,
                "codigo": "CUENTA_AHORRO",
                "nombre": "Cuenta de ahorro",
                "tipo_producto": "Cuenta",
                "tipo_cuenta": "Ahorro",
            },
            {
                "id_tipo_producto": 2,
                "codigo": "CERTIFICADO_APORTACION",
                "nombre": "Certificado de aportacion",
                "tipo_producto": "Cuenta",
                "tipo_cuenta": "CERTIFICADO_APORTACION",
            },
            {
                "id_tipo_producto": 4,
                "codigo": "CREDITO",
                "nombre": "Credito",
                "tipo_producto": "Credito",
                "tipo_cuenta": None,
            },
            {
                "id_tipo_producto": 5,
                "codigo": "TARJETA",
                "nombre": "Tarjeta",
                "tipo_producto": "Tarjeta",
                "tipo_cuenta": None,
            },
            {
                "id_tipo_producto": 6,
                "codigo": "DEPOSITO_PLAZO",
                "nombre": "Depósito a plazo",
                "tipo_producto": "Inversion",
                "tipo_cuenta": None,
            },
        ],
        "obtener_producto": falsa.obtener,
        "listar_productos": falsa.listar,
        "listar_subproductos": falsa.listar_subs,
        "obtener_subproducto": falsa.obtener_sub,
        "insertar_producto": falsa.insertar,
        "actualizar_producto": falsa.actualizar,
        "insertar_subproducto": falsa.insertar_sub,
        "actualizar_subproducto": falsa.actualizar_sub,
        "existe_red_activa": lambda _c, i: i in falsa.redes,
        "listar_grupos": lambda _c, **_k: [dict(g) for g in falsa.grupos.values()],
        "obtener_grupo": lambda _c, i: falsa.grupos.get(i),
        "insertar_tipo_credito": falsa.insertar_tipo_credito,
        "listar_segmentos": lambda _c: [
            {
                "codigo": c,
                "nombre": c,
                "grupo": "CONSUMO",
                "segmento_contable": "CONSUMO",
                "orden": 1,
            }
            for c in SEGMENTOS
        ],
        "segmento_activo": lambda _c, c: c in SEGMENTOS,
        "sincronizar_tipo_credito": falsa.sincronizar_tipo_credito,
        "producto_en_uso": lambda _c, i: i in falsa.en_uso,
        "tiene_reglas_calendario": lambda _c, i: i in falsa.con_reglas_calendario,
        "eliminar_producto": lambda _c, i: falsa.productos.pop(i),
    }.items():
        monkeypatch.setattr(repo, nombre, funcion)
    # E3-06: la lista de activación se prueba aparte; aquí se da por completa.
    monkeypatch.setattr(activacion, "faltantes", lambda *_a: [])
    monkeypatch.setattr(activacion, "exigir_retiro", lambda *_a, **_k: None)
    return falsa


@pytest.fixture
def eventos(monkeypatch: pytest.MonkeyPatch) -> list[audit.EventoAuditoria]:
    lista: list[audit.EventoAuditoria] = []
    monkeypatch.setattr(audit, "registrar", lista.append)
    return lista


def _cliente(*roles: str) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, usuario_con_roles(*roles))
    # Contratos HTTP unitarios. La persistencia y WorkOS reales se verifican
    # por separado en SQL local y en las pruebas funcionales del navegador.
    actor = Actor(
        "user_unitario",
        "org_unitaria",
        "Persona QA",
        1,
        tuple(roles),
        frozenset({"prd-condicion"} if "ADMIN" in roles else set()),
        (),
    )
    app.dependency_overrides[apr.actual] = lambda: actor
    cola = MagicMock()
    cola.solicitar.return_value = 37
    app.dependency_overrides[apr.servicio] = lambda: cola
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def admin() -> Iterator[TestClient]:
    yield _cliente("ADMIN")


@pytest.fixture
def asesor() -> Iterator[TestClient]:
    yield _cliente("ASESOR")


AHORRO = {
    "codigoProducto": "AHO002",
    "nombreProducto": "Ahorro programado",
    "descripcion": "Ahorro con meta y plazo",
    "idGrupoProducto": 1,
    "tipoProducto": "Cuenta",
    "tipoCuenta": "Ahorro",
    "montoAperturaMinimo": 10,
}


def test_admin_crea_producto_inactivo_con_descripcion(bd, admin, eventos):
    r = admin.post(BASE, json=AHORRO)
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["estado"] == "I"
    assert cuerpo["descripcion"] == "Ahorro con meta y plazo"
    assert cuerpo["subproductos"] == []
    assert eventos[-1].resultado == "Exitoso" and eventos[-1].accion == "CREAR"


def test_asesor_consulta_pero_no_crea(bd, asesor):
    assert asesor.get(BASE).status_code == 200
    r = asesor.post(BASE, json=AHORRO)
    assert r.status_code == 403


@pytest.mark.parametrize(
    "rol", [r for r in ROLES if r not in PERMISOS["prd-consultar"]]
)
def test_sin_prd_consultar_no_consultan(bd, rol):
    assert _cliente(rol).get(BASE).status_code == 403


def test_codigo_duplicado_es_409(bd, admin):
    assert admin.post(BASE, json=AHORRO).status_code == 201
    r = admin.post(BASE, json=AHORRO)
    assert r.status_code == 409 and r.json()["code"] == "CODIGO_DUPLICADO"


@pytest.mark.parametrize(
    ("cuerpo", "status"),
    [
        ({**AHORRO, "tipoCuenta": None}, 422),  # Cuenta sin tipo de cuenta
        ({**AHORRO, "idRed": 2}, 422),  # campo de Tarjeta en una Cuenta
        ({**AHORRO, "estado": "A"}, 422),  # el estado no se elige al crear
        ({**AHORRO, "codigoProducto": "a$"}, 422),
        ({**AHORRO, "descripcion": "línea\u0001oculta"}, 422),
        (
            {
                "codigoProducto": "CRE009",
                "nombreProducto": "Crédito X",
                "idGrupoProducto": 3,
                "tipoProducto": "Credito",
            },
            422,
        ),
    ],
)
def test_validaciones_de_entrada(bd, admin, cuerpo, status):
    assert admin.post(BASE, json=cuerpo).status_code in (400, status)


def test_red_inexistente(bd, admin):
    r = admin.post(
        BASE,
        json={
            "codigoProducto": "TAR009",
            "nombreProducto": "Tarjeta X",
            "idGrupoProducto": 2,
            "tipoProducto": "Tarjeta",
            "idRed": 99,
            "tipoTarjeta": "Debito",
        },
    )
    assert r.status_code == 422 and r.json()["code"] == "RED_NO_EXISTE"


def test_activar_exige_subproducto_y_luego_se_activa(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    r = admin.patch(f"{BASE}/{id_}", json={"estado": "A"})
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_SIN_SUBPRODUCTOS"
    s = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={
            "codigoSubProducto": "AHO002-PN",
            "nombreSubProducto": "Programado natural",
        },
    )
    assert s.status_code == 201 and s.json()["estado"] == "I"
    r = admin.patch(f"{BASE}/{id_}", json={"estado": "A", "descripcion": None})
    assert r.status_code == 409 and r.json()["code"] == "APROBACION_REQUERIDA"
    manejador = estado_aprobacion.EstadoProducto()
    objetivo = Objetivo("Producto", str(id_), None)
    plan = manejador.preparar(MagicMock(), objetivo, {"estado": "Activo"}, date.today())
    assert plan.antes == {"estado": "Borrador"} and plan.despues == {"estado": "Activo"}
    manejador.aplicar(MagicMock(), objetivo, plan.contenido, "solicitante", 1)
    assert bd.productos[id_]["estado_catalogo"] == "Activo"


def test_aprobar_activacion_revalida_la_lista(bd, admin, monkeypatch):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    sub_id = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={"codigoSubProducto": "AHO002-QA", "nombreSubProducto": "Ahorros QA"},
    ).json()["idSubProducto"]
    objetivo = Objetivo("SubProducto", str(sub_id), None)
    manejador = estado_aprobacion.EstadoProducto()
    conn = MagicMock()
    plan = manejador.preparar(conn, objetivo, {"estado": "Activo"}, date.today())
    monkeypatch.setattr(
        activacion,
        "faltantes",
        lambda *_: [{"descripcion": "Cuentas contables", "detalle": "Falta CAPITAL"}],
    )

    with pytest.raises(HTTPException) as fallo:
        manejador.aplicar(conn, objetivo, plan.contenido, "solicitante", 1)

    assert fallo.value.status_code == 409
    assert "CAPITAL" in str(fallo.value.detail)
    assert bd.subs[sub_id]["estado_catalogo"] == "Borrador"


def test_codigo_solo_se_edita_en_borrador_y_el_tipo_nunca(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    # Inactivo y sin uso: el código se corrige
    r = admin.patch(f"{BASE}/{id_}", json={"codigoProducto": "AHO003"})
    assert r.status_code == 200 and bd.productos[id_]["codigo_producto"] == "AHO003"
    # Usado o activo: 409 PRODUCTO_NO_EDITABLE (E3-02 AC 4)
    bd.en_uso.add(id_)
    r = admin.patch(f"{BASE}/{id_}", json={"codigoProducto": "AHO004"})
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_NO_EDITABLE"
    bd.en_uso.clear()
    bd.productos[id_]["estado"] = "A"
    r = admin.patch(f"{BASE}/{id_}", json={"codigoProducto": "AHO004"})
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_NO_EDITABLE"
    assert admin.patch(
        f"{BASE}/{id_}", json={"tipoProducto": "Credito"}
    ).status_code in (400, 422)


def test_elegibilidad_por_edad(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    url = f"{BASE}/{id_}/subproductos"
    r = admin.post(
        url,
        json={
            "codigoSubProducto": "AHO002-MN",
            "nombreSubProducto": "Menores",
            "edadMinima": 18,
            "edadMaxima": 17,
        },
    )
    assert r.status_code == 422 and r.json()["code"] == "ELEGIBILIDAD_INVALIDA"
    r = admin.post(
        url,
        json={
            "codigoSubProducto": "AHO002-MN",
            "nombreSubProducto": "Menores",
            "edadMaxima": 17,
        },
    )
    assert r.status_code == 201 and r.json()["edadMaxima"] == 17
    sub = r.json()["idSubProducto"]
    r = admin.patch(f"{BASE}/subproductos/{sub}", json={"edadMinima": 20})
    assert r.status_code == 422 and r.json()["code"] == "ELEGIBILIDAD_INVALIDA"
    r = admin.patch(f"{BASE}/subproductos/{sub}", json={"edadMaxima": None})
    assert r.status_code == 200 and r.json()["edadMaxima"] is None


def test_eliminar_solo_en_borrador_sin_uso(bd, admin, asesor):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    assert asesor.delete(f"{BASE}/{id_}").status_code == 403
    bd.en_uso.add(id_)
    r = admin.delete(f"{BASE}/{id_}")
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_EN_USO"
    bd.en_uso.clear()
    bd.productos[id_]["estado"] = "A"
    r = admin.delete(f"{BASE}/{id_}")
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_ACTIVO"
    bd.productos[id_]["estado"] = "I"
    bd.con_reglas_calendario.add(id_)
    r = admin.delete(f"{BASE}/{id_}")
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_EN_USO"
    bd.con_reglas_calendario.clear()
    assert admin.delete(f"{BASE}/{id_}").status_code == 204
    assert id_ not in bd.productos
    assert admin.delete(f"{BASE}/{id_}").status_code == 404


def test_tipos_de_producto_vienen_con_el_software(bd, asesor):
    r = asesor.get(f"{BASE}/tipos")
    assert [t["codigo"] for t in r.json()] == [
        "CUENTA_AHORRO",
        "CERTIFICADO_APORTACION",
        "CREDITO",
        "TARJETA",
        "DEPOSITO_PLAZO",
    ]


def test_producto_admite_tipo_cuenta_certificado_aportacion():
    producto = ProductoCreate.model_validate(
        {
            "codigoProducto": "APO01",
            "nombreProducto": "Certificado de aportacion",
            "idGrupoProducto": 1,
            "tipoProducto": "Cuenta",
            "tipoCuenta": "CERTIFICADO_APORTACION",
        }
    )

    assert producto.tipo_cuenta == "CERTIFICADO_APORTACION"


@pytest.mark.parametrize(
    "clasificacion", [{"idTipoProducto": 2}, {"tipoCuenta": "CERTIFICADO_APORTACION"}]
)
def test_alta_certificado_persiste_solo_el_tipo_tecnico(admin, bd, clasificacion):
    bd.grupos[5] = {
        **bd.grupos[1],
        "id_grupo_producto": 5,
        "codigo": "APO",
        "nombre": "Aportaciones",
    }
    respuesta = admin.post(
        BASE,
        json={
            **AHORRO,
            "idGrupoProducto": 5,
            "codigoProducto": "APO01",
            "tipoCuenta": None,
            **clasificacion,
        },
    )
    assert respuesta.status_code == 201
    guardado = bd.productos[respuesta.json()["idProducto"]]
    assert guardado["id_tipo_producto"] == 2
    assert guardado["tipo_cuenta"] is None


def test_los_certificados_y_las_cuentas_ordinarias_tienen_grupos_separados(admin, bd):
    bd.grupos[5] = {
        **bd.grupos[1],
        "id_grupo_producto": 5,
        "codigo": "APO",
        "nombre": "Aportaciones",
    }
    certificado_en_cuentas = admin.post(
        BASE, json={**AHORRO, "tipoCuenta": None, "idTipoProducto": 2}
    )
    ahorro_en_aportaciones = admin.post(BASE, json={**AHORRO, "idGrupoProducto": 5})
    for respuesta in (certificado_en_cuentas, ahorro_en_aportaciones):
        assert respuesta.status_code == 422
        assert respuesta.json()["code"] == "TIPO_PRODUCTO_INVALIDO"


def test_alta_rechaza_certificado_con_tipo_cuenta_de_ahorro(admin, bd):
    respuesta = admin.post(
        BASE, json={**AHORRO, "codigoProducto": "APO01", "idTipoProducto": 2}
    )
    assert respuesta.status_code == 422
    assert respuesta.json()["code"] == "TIPO_PRODUCTO_INVALIDO"


def test_monto_solo_en_cuenta(bd, admin):
    id_ = admin.post(
        BASE,
        json={
            "codigoProducto": "TAR009",
            "nombreProducto": "Tarjeta X",
            "idGrupoProducto": 2,
            "tipoProducto": "Tarjeta",
            "idRed": 2,
            "tipoTarjeta": "Debito",
        },
    ).json()["idProducto"]
    r = admin.patch(f"{BASE}/{id_}", json={"montoAperturaMinimo": 5})
    assert r.status_code == 422 and r.json()["code"] == "CAMPO_NO_APLICA"


def test_subproducto_de_tarjeta_toma_el_tipo_del_producto(bd, admin):
    id_ = admin.post(
        BASE,
        json={
            "codigoProducto": "TAR009",
            "nombreProducto": "Tarjeta X",
            "idGrupoProducto": 2,
            "tipoProducto": "Tarjeta",
            "idRed": 2,
            "tipoTarjeta": "Debito",
        },
    ).json()["idProducto"]
    # Con TipoTarjeta en el producto, el código del modelo ya no necesita prefijo TDB/TCR
    r = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={"codigoSubProducto": "TVDB", "nombreSubProducto": "Visa Basic"},
    )
    assert r.status_code == 201 and r.json()["tipoTarjeta"] == "Debito"


def test_desactivar_subproducto(bd, admin, asesor):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    sub = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={
            "codigoSubProducto": "AHO002-PN",
            "nombreSubProducto": "Programado natural",
        },
    ).json()
    assert (
        asesor.patch(
            f"{BASE}/subproductos/{sub['idSubProducto']}", json={"estado": "I"}
        ).status_code
        == 403
    )
    assert (
        admin.patch(
            f"{BASE}/subproductos/{sub['idSubProducto']}", json={"estado": "A"}
        ).status_code
        == 409
    )
    bd.subs[sub["idSubProducto"]].update(estado="A", estado_catalogo="Activo")
    r = admin.patch(f"{BASE}/subproductos/{sub['idSubProducto']}", json={"estado": "I"})
    assert r.status_code == 409 and r.json()["code"] == "APROBACION_REQUERIDA"
    estado_aprobacion.EstadoProducto().aplicar(
        MagicMock(),
        Objetivo("SubProducto", str(sub["idSubProducto"]), None),
        {"estado": "Suspendido"},
        "solicitante",
        1,
    )
    assert bd.subs[sub["idSubProducto"]]["estado_catalogo"] == "Suspendido"


def test_activar_sin_cuentas_contables_es_422(bd, admin, monkeypatch):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    sub = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={"codigoSubProducto": "AHO009-PN", "nombreSubProducto": "Sin cuentas"},
    ).json()
    monkeypatch.setattr(
        activacion,
        "faltantes",
        lambda *_a: [
            {
                "codigo": "CUENTAS_CONTABLES",
                "descripcion": "Cuentas contables",
                "cumple": False,
                "detalle": "Faltan: CAPITAL.",
            }
        ],
    )
    r = admin.patch(
        f"{BASE}/subproductos/{sub['idSubProducto']}",
        json={"estadoCatalogo": "Activo"},
    )
    assert r.status_code == 409
    assert r.json()["code"] == "ACTIVACION_INCOMPLETA"
    assert "CAPITAL" in r.json()["detail"]


def test_producto_inexistente(bd, admin):
    assert admin.get(f"{BASE}/999").status_code == 404
    assert (
        admin.post(
            f"{BASE}/999/subproductos",
            json={"codigoSubProducto": "AAA-1", "nombreSubProducto": "Nada"},
        ).status_code
        == 404
    )


def test_parametros_de_consulta_desconocidos(bd, asesor):
    assert asesor.get(f"{BASE}?estado=A").status_code == 400


def _sub_de_credito(admin: TestClient) -> int:
    id_ = admin.post(
        BASE,
        json={
            "codigoProducto": "CRE009",
            "nombreProducto": "Crédito de consumo",
            "idGrupoProducto": 3,
            "tipoProducto": "Credito",
            "segmentoCredito": "CO",
        },
    ).json()["idProducto"]
    return admin.post(
        f"{BASE}/{id_}/subproductos",
        json={
            "codigoSubProducto": "CRE009-01",
            "nombreSubProducto": "Consumo hasta 10000",
        },
    ).json()["idSubProducto"]


# ---------- Cupos por canal y restricciones (cuentas y tarjetas) ----------

VENTANILLA = {
    "idCanal": 1,
    "cupoDiarioMaximo": 10000,
    "cupoMensualMaximo": 50000,
    "montoMaxTransaccion": 5000,
    "maxTransaccionesDia": 10,
}


@pytest.fixture
def cupos(bd: BdFalsa, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    estado: dict[str, Any] = {"cupos": {}, "personalizados": {}, "restricciones": {}}

    def listar(_c: Any, _id: int) -> list[dict[str, Any]]:
        return [
            {
                "id_canal": i,
                "codigo_canal": codigo,
                "nombre_canal": codigo.title(),
                "habilitado": i in estado["cupos"],
                **estado["cupos"].get(i, {}),
            }
            for i, codigo in ((1, "VENT"), (2, "ATM"))
        ]

    def guardar(_c: Any, _id: int, lista: list[dict[str, Any]]) -> None:
        estado["cupos"] = {
            c["id_canal"]: {k: v for k, v in c.items() if k != "id_canal"}
            for c in lista
        }

    def guardar_restriccion(
        _c: Any, _id: int, tipo: str, dias: Any, monto: Any, _d: str, _u: int
    ) -> None:
        estado["restricciones"][tipo] = dias if tipo == "SIN_RETIROS" else monto

    monkeypatch.setattr(repo, "listar_cupos", listar)
    monkeypatch.setattr(repo, "guardar_cupos", guardar)
    monkeypatch.setattr(repo, "canales_activos", lambda _c: {1, 2})
    monkeypatch.setattr(
        repo, "cupos_personalizados_maximos", lambda _c, _i: estado["personalizados"]
    )
    monkeypatch.setattr(repo, "guardar_restriccion", guardar_restriccion)
    monkeypatch.setattr(
        repo,
        "obtener_restricciones",
        lambda _c, _i: {
            "dias_sin_retiros": estado["restricciones"].get("SIN_RETIROS"),
            "saldo_minimo": estado["restricciones"].get("SALDO_MINIMO"),
        },
    )
    return estado


def _sub_de_cuenta(admin: TestClient) -> int:
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    return admin.post(
        f"{BASE}/{id_}/subproductos",
        json={"codigoSubProducto": "AHO002-PN", "nombreSubProducto": "Natural"},
    ).json()["idSubProducto"]


def test_admin_solicita_cupos_sin_habilitarlos_y_asesor_consulta(
    bd, cupos, admin, asesor
):
    sub = _sub_de_cuenta(admin)
    url = f"{BASE}/subproductos/{sub}/cupos"
    assert asesor.put(url, json={"cupos": [VENTANILLA]}).status_code == 403
    r = admin.put(url, json={"vigenciaDesde": "2099-01-01", "cupos": [VENTANILLA]})
    assert r.status_code == 202, r.text
    assert r.json() == {
        "idSolicitud": 37,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    assert cupos["cupos"] == {}
    assert asesor.get(url).status_code == 200


@pytest.mark.parametrize(
    ("cambio", "status"),
    [
        ({"cupoMensualMaximo": 100}, 422),  # mensual menor que el diario
        ({"montoMaxTransaccion": 20000}, 422),  # supera el diario
        ({"maxTransaccionesDia": 0}, 400),
    ],
)
def test_cupos_invalidos(bd, cupos, admin, cambio, status):
    from fastapi import HTTPException

    with pytest.raises((ValidationError, HTTPException)):
        datos = CuposNuevos.model_validate(
            {"vigenciaDesde": "2099-01-01", "cupos": [{**VENTANILLA, **cambio}]}
        )
        validar_cupos(datos.cupos)
    assert cupos["cupos"] == {}


def test_p7_reduccion_del_techo_se_solicita_sin_reescribir_personalizados(
    bd, cupos, admin
):
    sub = _sub_de_cuenta(admin)
    cupos["personalizados"] = {
        1: {"cupo_diario": 8000, "cupo_mensual": 9000, "monto_max_transaccion": 100}
    }
    url = f"{BASE}/subproductos/{sub}/cupos"
    r = admin.put(
        url,
        json={
            "vigenciaDesde": "2099-01-01",
            "cupos": [
                {**VENTANILLA, "cupoDiarioMaximo": 6000, "montoMaxTransaccion": 1000}
            ],
        },
    )
    assert r.status_code == 202
    assert cupos["personalizados"][1]["cupo_diario"] == 8000
    assert cupos["cupos"] == {}
    assert (
        admin.put(url, json={"vigenciaDesde": "2099-01-01", "cupos": []}).status_code
        == 202
    )


def test_cupos_no_aplican_a_creditos(bd, cupos, admin):
    sub = _sub_de_credito(admin)
    r = admin.get(f"{BASE}/subproductos/{sub}/cupos")
    assert r.status_code == 422 and r.json()["code"] == "CAMPO_NO_APLICA"


def test_restricciones_de_cuenta(bd, cupos, admin, asesor):
    sub = _sub_de_cuenta(admin)
    url = f"{BASE}/subproductos/{sub}/restricciones"
    r = admin.put(
        url,
        json={
            "vigenciaDesde": "2099-01-01",
            "tipoRestriccion": "SIN_RETIROS_DIAS",
            "dias": 30,
            "descripcion": "Reserva inicial",
        },
    )
    assert r.status_code == 202 and r.json()["requiereAprobacion"]
    assert cupos["restricciones"] == {}
    assert admin.put(
        url, json={"diasSinRetiros": 30, "saldoMinimo": 100}
    ).status_code in (400, 422)
    assert asesor.put(url, json={}).status_code == 403
    assert admin.put(url, json={"saldoMinimo": 0}).status_code in (400, 422)


@pytest.mark.parametrize("estado", ["Activo", "Suspendido", "Retirado"])
@pytest.mark.parametrize(
    "campo,valor",
    [
        ("codigoProducto", "AHO009"),
        ("nombreProducto", "Nombre nuevo"),
        ("descripcion", "Otra descripcion"),
        ("montoAperturaMinimo", 5),
        ("permiteOperacionesPresenciales", False),
    ],
)
def test_datos_dejan_de_ser_editables_tras_activar(bd, admin, estado, campo, valor):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    bd.productos[id_]["estado_catalogo"] = estado
    r = admin.patch(f"{BASE}/{id_}", json={campo: valor})
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_NO_EDITABLE"


def test_no_se_elimina_suspendido_ni_se_regresa_a_borrador(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    bd.productos[id_]["estado_catalogo"] = "Suspendido"
    assert admin.delete(f"{BASE}/{id_}").status_code == 409
    r = admin.patch(f"{BASE}/{id_}", json={"estadoCatalogo": "Borrador"})
    assert r.status_code == 409 and r.json()["code"] == "ESTADO_INVALIDO"


def test_subproducto_nace_borrador_y_guarda_elegibilidad(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    sub = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={
            "codigoSubProducto": "AHO-MN",
            "nombreSubProducto": "Menores",
            "edadMinima": 0,
            "edadMaxima": 17,
            "tipoClientePermitido": "Natural",
            "requiereTutor": True,
            "maximoPorCliente": 1,
        },
    ).json()
    assert sub["estadoCatalogo"] == "Borrador" and sub["estado"] == "I"
    assert sub["requiereTutor"] and sub["maximoPorCliente"] == 1
    url = f"{BASE}/subproductos/{sub['idSubProducto']}"
    bd.subs[sub["idSubProducto"]].update(estado="A", estado_catalogo="Activo")
    r = admin.patch(url, json={"edadMaxima": 18})
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_NO_EDITABLE"


def test_tipos_sin_ruta_de_alta(bd, admin):
    assert admin.post(f"{BASE}/tipos", json={"codigo": "NUEVO"}).status_code == 405


def test_estado_inconsistente_no_se_guarda(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    r = admin.patch(f"{BASE}/{id_}", json={"estado": "I", "estadoCatalogo": "Activo"})
    assert r.status_code == 422 and r.json()["code"] == "ESTADO_INVALIDO"


def test_consultar_lo_decide_prd_consultar_no_el_rol(bd):
    # ADMIN sin prd-consultar no consulta; CAJERO con prd-consultar sí
    from dataclasses import replace

    from app.core.security.auth import usuario_actual

    client = _cliente("ADMIN")
    overrides = cast(FastAPI, client.app).dependency_overrides
    overrides[usuario_actual] = lambda: replace(usuario_con_roles("ADMIN"), permisos=())
    assert client.get(BASE).status_code == 403
    overrides[usuario_actual] = lambda: replace(
        usuario_con_roles("CAJERO"), permisos=("prd-consultar",)
    )
    assert client.get(BASE).status_code == 200
    assert client.get(BASE + "/tipos").status_code == 200


@pytest.mark.parametrize(
    "metodo,path,body",
    [
        ("post", "", AHORRO),
        ("patch", "/1", {"nombreProducto": "Nuevo nombre"}),
        ("get", "/subproductos/1/ficha/imprimible", None),
    ],
)
def test_permiso_workos_exigido_aunque_sea_admin(bd, metodo, path, body):
    from dataclasses import replace

    from app.core.security.auth import usuario_actual

    client = _cliente("ADMIN")
    cast(FastAPI, client.app).dependency_overrides[usuario_actual] = lambda: replace(
        usuario_con_roles("ADMIN"), permisos=()
    )
    r = client.request(metodo, BASE + path, json=body)
    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"


def test_historial_central_conserva_antes_y_despues_sin_truncar(bd, admin, eventos):
    import json

    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    antes = dict(bd.productos[id_])
    descripcion = "Descripcion de producto " * 10
    r = admin.patch(f"{BASE}/{id_}", json={"descripcion": descripcion})
    assert r.status_code == 200
    partes = [e for e in eventos if e.accion == "PRD_PRODUCTO_EDITADO"]
    assert len(partes) > 1 and all(len(e.descripcion) <= 500 for e in partes)
    reconstruido = json.loads(
        "".join(e.descripcion.split(" datos=", 1)[1] for e in partes)
    )
    assert reconstruido["antes"]["descripcion"] == antes["descripcion"]
    assert reconstruido["despues"]["descripcion"] == descripcion.strip()
    assert all(e.id_registro == str(id_) and "ADMIN" in (e.roles or "") for e in partes)


def test_sql_elegibilidad_conserva_aliases_y_estados_del_producto(monkeypatch):
    consultas = []

    def rows(conn, sql, params=None):
        consultas.append(sql)
        return []

    monkeypatch.setattr(repo, "_rows", rows)
    assert repo.datos_elegibilidad(MagicMock(), 1, 2) is None
    sql = consultas[0]
    assert "p.Estado AS estado_producto" in sql
    assert "p.EstadoProducto AS estado_producto_nuevo" in sql
    assert "p.EstadoSubProducto" not in sql


def test_grupos_listan_las_pestanas(bd, asesor):
    r = asesor.get(f"{BASE}/grupos")
    assert r.status_code == 200
    assert [g["codigo"] for g in r.json()] == ["CTA", "TAR", "CRE", "INV"]
    assert r.json()[3]["naturaleza"] == "Inversion"


def test_el_grupo_fija_la_naturaleza_y_el_credito_crea_su_tipo(bd, admin):
    r = admin.post(
        BASE,
        json={
            "idGrupoProducto": 3,
            "codigoProducto": "CHI",
            "nombreProducto": "Hipotecarios",
            "segmentoCredito": "IN",
        },
    )
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["tipoProducto"] == "Credito" and cuerpo["codigoGrupo"] == "CRE"
    assert bd.tipos_credito[cuerpo["idTipoCredito"]] == {
        "codigo": "CHI",
        "segmento": "IN",
    }
    r = admin.patch(f"{BASE}/{cuerpo['idProducto']}", json={"segmentoCredito": "VI"})
    assert r.status_code == 200 and r.json()["segmentoCredito"] == "VI"


@pytest.mark.parametrize(
    ("cuerpo", "codigo"),
    [
        (
            {"idGrupoProducto": 9, "codigoProducto": "X01", "nombreProducto": "Nada"},
            "GRUPO_NO_EXISTE",
        ),
        (
            {
                "idGrupoProducto": 1,
                "codigoProducto": "X02",
                "nombreProducto": "Mal tipo",
                "tipoProducto": "Credito",
                "segmentoCredito": "CO",
            },
            "TIPO_PRODUCTO_INVALIDO",
        ),
        (
            {
                "idGrupoProducto": 3,
                "codigoProducto": "X03",
                "nombreProducto": "Sin segmento",
            },
            "DATOS_INVALIDOS",
        ),
    ],
)
def test_grupo_invalido_o_datos_que_no_corresponden(bd, admin, cuerpo, codigo):
    r = admin.post(BASE, json=cuerpo)
    assert r.status_code == 422 and r.json()["code"] == codigo


def test_inversion_toma_el_tipo_deposito_a_plazo(bd, admin):
    r = admin.post(
        BASE,
        json={
            "idGrupoProducto": 4,
            "codigoProducto": "IPF",
            "nombreProducto": "Plazo Fijo",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["tipoProducto"] == "Inversion" and r.json()["idTipoProducto"] == 6


def test_segmentos_de_credito_y_segmento_inexistente(bd, admin, asesor):
    r = asesor.get(f"{BASE}/segmentos-credito")
    assert r.status_code == 200 and len(r.json()) == 12
    r = admin.post(
        BASE,
        json={
            "idGrupoProducto": 3,
            "codigoProducto": "CPR",
            "nombreProducto": "Productivo",
            "segmentoCredito": "ZZ",
        },
    )
    assert r.status_code == 422 and r.json()["code"] == "SEGMENTO_NO_EXISTE"


def test_codigo_de_producto_admite_guion(bd, admin):
    r = admin.post(
        BASE,
        json={
            "idGrupoProducto": 1,
            "codigoProducto": "CTA-AHO",
            "nombreProducto": "Ahorros",
            "tipoCuenta": "Ahorro",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["codigoProducto"] == "CTA-AHO"


def test_codigo_del_subproducto_se_edita_solo_en_borrador(bd, admin):
    id_ = admin.post(BASE, json=AHORRO).json()["idProducto"]
    sub = admin.post(
        f"{BASE}/{id_}/subproductos",
        json={"codigoSubProducto": "CDA", "nombreSubProducto": "Cuenta Digital"},
    ).json()
    r = admin.patch(
        f"{BASE}/subproductos/{sub['idSubProducto']}",
        json={"codigoSubProducto": "CDA-01"},
    )
    assert r.status_code == 200 and r.json()["codigoSubProducto"] == "CDA-01"
    bd.subs[sub["idSubProducto"]]["estado_catalogo"] = "Activo"
    r = admin.patch(
        f"{BASE}/subproductos/{sub['idSubProducto']}",
        json={"codigoSubProducto": "CDA-02"},
    )
    assert r.status_code == 409 and r.json()["code"] == "PRODUCTO_NO_EDITABLE"


def test_selector_por_grupo_comercial(admin, bd):
    bd.grupos[5] = {**bd.grupos[1], "id_grupo_producto": 5, "codigo": "APO"}
    for grupo, codigo in [(1, "CUENTA_AHORRO"), (5, "CERTIFICADO_APORTACION")]:
        respuesta = admin.get(f"{BASE}/tipos?idGrupoProducto={grupo}")
        assert [t["codigo"] for t in respuesta.json()] == [codigo]
    assert admin.get(f"{BASE}/tipos?idGrupoProducto=999").status_code == 422
