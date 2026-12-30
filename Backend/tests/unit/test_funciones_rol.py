"""Concesión real por función sin llamadas a WorkOS ni SQL compartido."""

import re
from dataclasses import replace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core.database.db import cooperativa, seguridad
from app.core.security.auth import ROLES, require_auth, require_permiso, require_roles
from app.core.security.secciones import RUTAS_POR_SECCION
from app.main import app
from app.modules.auth import service as sesion_service
from app.modules.productos import service as productos_service
from app.modules.seguridad import funciones, segregacion, service
from app.modules.seguridad.funciones_catalogo import (
    APROBAR_DESBLOQUEO_TARJETA,
    APROBAR_SOLICITUD_TARJETA,
    FUNCIONES,
    POR_ID,
    SECCIONES_LEGADAS,
    catalogo_valido,
    funcion_api,
)
from app.modules.seguridad.funciones_schemas import CambiosFunciones
from app.modules.seguridad.schemas import PestanasConfig
from tests.sesion import simular_sesion, usuario_con_roles
from tests.unit.test_autorizacion import ROLES_POR_RUTA


@pytest.fixture
def entorno(monkeypatch):
    ajustes = {}
    monkeypatch.setattr(funciones, "activa", lambda: True)
    monkeypatch.setattr(
        funciones, "efectivos", lambda u: funciones.resolver(ajustes, u)
    )
    yield ajustes
    app.dependency_overrides.clear()


def test_ids_de_funcion_cumplen_el_contrato_del_frontend():
    # El editor de Roles y accesos rechaza el catálogo entero si un id no cumple
    # este patrón (src/features/seguridad/api/funciones.api.ts): sin guion bajo.
    patron = re.compile(r"^[a-z][a-zA-Z0-9.]{0,79}$")
    invalidos = [
        id_
        for f in FUNCIONES
        for id_ in (f.id, *f.dependencias)
        if not patron.fullmatch(id_)
    ]
    assert not invalidos


def test_catalogo_completo_y_sin_ambiguedades():
    assert catalogo_valido()
    spec = app.openapi()["paths"]
    for funcion in FUNCIONES:
        for metodo, ruta in funcion.operaciones:
            assert metodo.lower() in spec[ruta]
            assert funcion_api(metodo, ruta) == funcion.id
    anteriores = {
        op
        for seccion, grupo in RUTAS_POR_SECCION.items()
        if seccion not in SECCIONES_LEGADAS
        for op in grupo
    }
    nuevas = {op for f in FUNCIONES for op in f.operaciones}
    plantillas = {
        op
        for f in FUNCIONES
        if f.id.startswith("contabilidad.plantillas.")
        for op in f.operaciones
    }
    assert anteriores | plantillas == nuevas
    funciones._validar_dependencias({}, set(ROLES))


@pytest.mark.parametrize(
    "revocada", ["clientes.registrar", "clientes.archivos.gestionar"]
)
def test_adjuntos_alta_requiere_registrar_y_gestionar_archivos(revocada):
    asesor = usuario_con_roles("ASESOR")
    assert "clientes.archivos.alta" in funciones.resolver({}, asesor).funciones
    assert (
        "clientes.archivos.alta"
        not in funciones.resolver({(revocada, "ASESOR"): False}, asesor).funciones
    )


@pytest.mark.parametrize("modelo_activo", [False, True])
def test_perfil_tarjetas_independiente_de_permisos_workos(
    entorno, monkeypatch, modelo_activo
):
    monkeypatch.setattr(funciones, "activa", lambda: modelo_activo)
    supervisor = replace(usuario_con_roles("SUPERVISOR"), permisos=())
    perfil = sesion_service.perfil(supervisor)
    assert {"tar-solicitar:aprobar", "tar-estado:aprobar"} <= set(perfil.permisos)
    if modelo_activo:
        assert perfil.autorizacion is not None
        assert {APROBAR_SOLICITUD_TARJETA, APROBAR_DESBLOQUEO_TARJETA} <= set(
            perfil.autorizacion.funciones
        )

    admin = replace(
        usuario_con_roles("ADMIN"),
        permisos=("prd-estado",),
    )
    permisos = sesion_service.perfil(admin).permisos
    assert "prd-estado" in permisos and "tar-estado" in permisos
    # ADMIN es superior al supervisor: aprueba por rol, sin permisos de WorkOS.
    assert {"tar-solicitar:aprobar", "tar-estado:aprobar"} <= set(permisos)


def test_auditor_no_adquiere_acciones_operativas_de_tarjetas(entorno):
    funcion = "tarjetas.verSobrePin"
    entorno[(funcion, "AUDITOR")] = True
    auditor = usuario_con_roles("AUDITOR")
    assert funcion not in funciones.efectivos(auditor).funciones
    assert "tar-pin:entregar" not in sesion_service.perfil(auditor).permisos
    datos = CambiosFunciones.model_validate(
        {
            "version": funciones.version(entorno),
            "motivo": "Prueba de acceso al sobre",
            "cambios": [{"funcion": funcion, "rol": "AUDITOR", "permitido": True}],
        }
    )
    with pytest.raises(HTTPException) as error:
        funciones._validar_cambios(datos)
    assert error.value.status_code == 422


def test_parametros_conserva_guardas_del_equipo(entorno, monkeypatch):
    from app.core.security import secciones

    verificadas = []
    monkeypatch.setattr(
        secciones,
        "verificar_seccion",
        lambda request, usuario: verificadas.append(True),
    )
    prueba = FastAPI()

    @prueba.get(
        "/api/v1/parametros/QA",
        dependencies=[Depends(require_auth), Depends(require_roles("ADMIN"))],
    )
    def consultar():
        return {}

    with TestClient(prueba) as cliente:
        simular_sesion(prueba, usuario_con_roles("SUPERVISOR"))
        assert cliente.get("/api/v1/parametros/QA").status_code == 403
        simular_sesion(prueba, usuario_con_roles("ADMIN"))
        assert cliente.get("/api/v1/parametros/QA").status_code == 200
    assert len(verificadas) == 2


def test_valores_iniciales_preservan_la_matriz_de_operaciones_del_equipo():
    for funcion in FUNCIONES:
        for operacion in funcion.operaciones:
            if operacion in {
                ("POST", "/api/v1/catalogos/ciiu/importaciones"),
                ("POST", "/api/v1/catalogos/ciiu/importaciones/{id_carga}/aplicar"),
                ("POST", "/api/v1/catalogos/geografia/importaciones"),
                ("POST", "/api/v1/catalogos/oficiales/{catalogo}/importaciones"),
                (
                    "POST",
                    "/api/v1/catalogos/oficiales/importaciones/{id_carga}/aplicar",
                ),
                (
                    "POST",
                    "/api/v1/catalogos/geografia/importaciones/{id_carga}/aplicar",
                ),
            }:
                # La función no suplanta la concesión del proveedor de plataforma.
                assert funcion.id == "catalogos.crear"
                assert funcion.roles_iniciales == ("ADMIN",)
                continue
            permitidos = set(ROLES_POR_RUTA[operacion]) or set(ROLES)
            if operacion in {
                ("GET", "/api/v1/clientes/{idCliente}/campos-adicionales"),
                ("GET", "/api/v1/clientes/{idCliente}/consultas-externas"),
                ("GET", "/api/v1/clientes/{idCliente}/relaciones/firmantes"),
                ("GET", "/api/v1/clientes/{idCliente}/relaciones/personales"),
                ("GET", "/api/v1/clientes/{idCliente}/relaciones/tutor"),
                ("GET", "/api/v1/clientes/{idCliente}/relaciones/representacion"),
                ("GET", "/api/v1/clientes/{idCliente}/contacto-tutor"),
            }:
                # La ficha reducida de CAJERO excluye estas operaciones.
                assert set(funcion.roles_iniciales) - {"CAJERO"} == permitidos
                continue
            if funcion.id == "contabilidad.plantillas.consultar":
                # Ampliación acordada solo de lectura; apagado rige WorkOS anterior.
                permitidos = {"ADMIN", "SUPERVISOR", "AUDITOR", "CONTADOR"}
            if operacion == (
                "GET",
                "/api/v1/contabilidad/redenciones-aportes/control-anual",
            ):
                assert funcion.id == "contabilidad.cierreMensual.consultar"
                assert permitidos == {"ADMIN", "CONTADOR"}
                assert permitidos <= set(funcion.roles_iniciales)
                continue
            if operacion in {
                ("POST", "/api/v1/contabilidad/aprobacion-estados"),
                ("POST", "/api/v1/contabilidad/redenciones-aportes/asignacion"),
            }:
                # Las escrituras exigen además rol CONTADOR.
                assert funcion.id == "contabilidad.cierreMensual.solicitar"
                assert permitidos == {"CONTADOR"}
                assert permitidos <= set(funcion.roles_iniciales)
                continue
            assert set(funcion.roles_iniciales) == permitidos, operacion


def test_editor_rechaza_un_conflicto_entre_roles_del_mismo_usuario(
    entorno, monkeypatch
):
    conexion = MagicMock(spec=Connection)
    conexion.execute.return_value.scalar_one.return_value = 0
    conexion.execute.return_value.scalars.return_value = ["CAJERO,SUPERVISOR"]
    conexion.scalar.return_value = 0
    escribir = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, seguridad, lambda: conexion)
    monkeypatch.setattr(funciones, "_leer", lambda conn: entorno)
    monkeypatch.setattr(funciones.repo, "escribir", escribir)
    monkeypatch.setattr(segregacion, "activa", lambda: True)
    monkeypatch.setattr(
        segregacion,
        "_pares",
        lambda conn: [(APROBAR_SOLICITUD_TARJETA, "tarjetas.emitir")],
    )
    simular_sesion(app, usuario_con_roles("ADMIN"))

    with TestClient(app) as cliente:
        respuesta = cliente.patch(
            "/api/v1/seguridad/accesos/configuracion",
            json={
                "version": funciones.version(entorno),
                "motivo": "Prueba de segregación de tarjetas",
                "cambios": [
                    {"funcion": "tarjetas.emitir", "rol": "CAJERO", "permitido": True}
                ],
            },
        )

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["code"] == "PERMISOS_INCOMPATIBLES"
    escribir.assert_not_called()


def test_admin_esta_exento_de_la_incompatibilidad_de_asignacion(monkeypatch):
    leer_pares = MagicMock(
        return_value=[(APROBAR_SOLICITUD_TARJETA, "tarjetas.emitir")]
    )
    monkeypatch.setattr(segregacion, "activa", lambda: True)
    monkeypatch.setattr(segregacion, "_pares", leer_pares)
    conexion = MagicMock(spec=Connection)

    segregacion.validar_asignacion(conexion, ("ADMIN", "ASESOR", "SUPERVISOR"))

    leer_pares.assert_not_called()


def test_resolucion_grant_revoke_y_varios_roles(entorno):
    usuario = usuario_con_roles("SUPERVISOR")
    assert "clientes.registrar" not in funciones.resolver(entorno, usuario).funciones
    entorno[("clientes.registrar", "SUPERVISOR")] = True
    assert "clientes.registrar" in funciones.resolver(entorno, usuario).funciones
    entorno[("clientes.registrar", "SUPERVISOR")] = False
    assert "clientes.registrar" not in funciones.resolver(entorno, usuario).funciones
    assert (
        "clientes.registrar"
        in funciones.resolver(
            entorno, usuario_con_roles("SUPERVISOR", "ADMIN")
        ).funciones
    )


def test_no_concede_edicion_al_conceder_consulta(entorno):
    entorno[("clientes.consultar", "AUDITOR")] = True
    permisos = funciones.resolver(entorno, usuario_con_roles("AUDITOR")).funciones
    assert "clientes.consultar" in permisos
    assert "clientes.editar" not in permisos


def test_no_confunde_ruta_fija_con_id_variable():
    assert (
        funcion_api("POST", "/api/v1/clientes/validaciones/documento")
        == "clientes.registrar"
    )
    assert (
        funcion_api("POST", "/api/v1/clientes/reincorporaciones")
        == "clientes.registrar"
    )
    assert funcion_api("GET", "/api/v1/productos/tipos") == "productos.consultar"
    assert funcion_api("POST", "/api/v1/clientes/1") is None


def test_supervisor_concedido_supera_control_rol_sin_cambiar_roles(entorno):
    prueba = FastAPI()
    router = APIRouter(dependencies=[Depends(require_auth)])

    @router.post(
        "/api/v1/clientes", dependencies=[Depends(require_roles("ASESOR", "ADMIN"))]
    )
    def registrar():
        return {"ok": True}

    prueba.include_router(router)
    usuario = usuario_con_roles("SUPERVISOR")
    simular_sesion(prueba, usuario)
    with TestClient(prueba) as cliente:
        assert cliente.post("/api/v1/clientes").status_code == 403
        entorno[("clientes.registrar", "SUPERVISOR")] = True
        assert cliente.post("/api/v1/clientes").status_code == 200
        entorno[("clientes.registrar", "SUPERVISOR")] = False
        assert cliente.post("/api/v1/clientes").status_code == 403
    assert usuario.roles == ("SUPERVISOR",)


@pytest.mark.parametrize(
    "ruta,metodo,funcion,permiso",
    [
        ("/api/v1/productos", "POST", "productos.editar", "prd-editar"),
        (
            "/api/v1/contabilidad/cuentas/importaciones",
            "POST",
            "contabilidad.importaciones.preparar",
            "con-cuenta-editar",
        ),
    ],
)
def test_concesion_sustituye_permiso_workos_equivalente(
    entorno, ruta, metodo, funcion, permiso
):
    prueba = FastAPI()
    router = APIRouter(dependencies=[Depends(require_auth)])

    @router.api_route(
        ruta, methods=[metodo], dependencies=[Depends(require_permiso(permiso))]
    )
    def operar():
        return {"ok": True}

    prueba.include_router(router)
    usuario = replace(usuario_con_roles("SUPERVISOR"), permisos=())
    simular_sesion(prueba, usuario)
    entorno[(funcion, "SUPERVISOR")] = True
    for dependencia in POR_ID[funcion].dependencias:
        entorno[(dependencia, "SUPERVISOR")] = True
    with TestClient(prueba) as cliente:
        assert cliente.request(metodo, ruta).status_code == 200
        entorno[(funcion, "SUPERVISOR")] = False
        assert cliente.request(metodo, ruta).status_code == 403
    assert usuario.permisos == ()


def test_endpoint_real_productos_usa_funcion_no_permiso_remoto(entorno, monkeypatch):
    simular_sesion(app, replace(usuario_con_roles("SUPERVISOR"), permisos=()))
    app.dependency_overrides[cooperativa] = lambda: object()
    monkeypatch.setattr(productos_service, "listar_productos", lambda conn: [])
    with TestClient(app) as cliente:
        assert cliente.get("/api/v1/productos").status_code == 200
        entorno[("productos.consultar", "SUPERVISOR")] = False
        assert cliente.get("/api/v1/productos").status_code == 403


def test_fuera_catalogo_no_se_abre_por_ser_modelo_nuevo(entorno):
    prueba = FastAPI()

    @prueba.get("/externo", dependencies=[Depends(require_roles("ADMIN"))])
    def externo():
        return {}

    simular_sesion(prueba, usuario_con_roles("SUPERVISOR"))
    with TestClient(prueba) as cliente:
        assert cliente.get("/externo").status_code == 403


def test_administracion_protegida_y_no_admin_sin_editor(entorno):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    app.dependency_overrides[seguridad] = lambda: object()
    with TestClient(app) as cliente:
        assert cliente.get("/api/v1/seguridad/accesos/configuracion").status_code == 403
        assert cliente.put("/api/v1/usuarios/1/roles", json={}).status_code == 403


def test_desactivado_conserva_reglas_previas(entorno, monkeypatch):
    monkeypatch.setattr(funciones, "activa", lambda: False)
    prueba = FastAPI()

    @prueba.post(
        "/api/v1/clientes", dependencies=[Depends(require_roles("ADMIN", "ASESOR"))]
    )
    def registrar():
        return {}

    simular_sesion(prueba, usuario_con_roles("SUPERVISOR"))
    entorno[("clientes.registrar", "SUPERVISOR")] = True
    with TestClient(prueba) as cliente:
        assert cliente.post("/api/v1/clientes").status_code == 403


def test_sesion_publica_funciones_y_protege_editor_anterior(entorno):
    perfil = sesion_service.perfil(usuario_con_roles("ADMIN"))
    assert perfil.autorizacion is not None
    assert "usuarios.administrar" in perfil.autorizacion.funciones
    with pytest.raises(HTTPException) as exc:
        service.guardar_pestanas(
            cast(Connection, object()),
            PestanasConfig(pestanas=[]),
            usuario_con_roles("ADMIN"),
            1,
            "127.0.0.1",
        )
    assert exc.value.status_code == 409


@pytest.mark.parametrize(
    "cambios",
    [
        [{"funcion": "no.existe", "rol": "SUPERVISOR", "permitido": True}],
        [{"funcion": "usuarios.administrar", "rol": "SUPERVISOR", "permitido": True}],
        [{"funcion": "clientes.registrar", "rol": "SUPERVISOR", "permitido": True}] * 2,
    ],
)
def test_rechaza_desconocidos_protegidos_duplicados(cambios):
    datos = CambiosFunciones.model_validate(
        {
            "version": "a" * 64,
            "motivo": "Validar configuración segura",
            "cambios": cambios,
        }
    )
    with pytest.raises(HTTPException) as exc:
        funciones._validar_cambios(datos)
    assert exc.value.status_code == 422


def test_dependencias_y_schema_estricto():
    with pytest.raises(HTTPException):
        funciones._validar_dependencias(
            {("clientes.consultar", "ASESOR"): False}, {"ASESOR"}
        )
    with pytest.raises(ValidationError):
        CambiosFunciones.model_validate(
            {
                "version": "a" * 64,
                "motivo": "Motivo válido de prueba",
                "cambios": [
                    {
                        "funcion": "clientes.registrar",
                        "rol": "SUPERVISOR",
                        "permitido": "true",
                    }
                ],
            }
        )


def test_no_acepta_guardado_interno_de_no_admin():
    datos = CambiosFunciones.model_validate(
        {
            "version": "a" * 64,
            "motivo": "Intento de guardado de prueba",
            "cambios": [
                {
                    "funcion": "clientes.registrar",
                    "rol": "SUPERVISOR",
                    "permitido": True,
                }
            ],
        }
    )
    with pytest.raises(HTTPException) as exc:
        funciones.guardar(
            cast(Connection, object()), datos, usuario_con_roles("SUPERVISOR"), 1, None
        )
    assert exc.value.status_code == 403
