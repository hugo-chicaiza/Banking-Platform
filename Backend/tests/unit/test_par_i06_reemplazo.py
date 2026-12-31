"""PAR-I06: el reemplazo también decide fuera del motor de aprobaciones."""

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import encargos, identidad, reemplazo, router, servicio
from app.modules.aprobaciones.registro import Registro
from app.modules.boveda import service as boveda
from app.modules.caja import dotaciones
from app.modules.creditos import refinanciacion_api, solicitudes_api
from app.modules.parametros import service as parametros
from app.modules.seguridad import funciones, funciones_catalogo
from tests.niveles_credito import fijar
from tests.sesion import simular_sesion, usuario_con_roles
from tests.unit.test_par_i06_encargos import (
    ACTORES,
    ADMINISTRADOR,
    CAJERO,
    DESDE,
    HASTA,
    JEFE,
    REEMPLAZO,
    SEGUNDO,
    encargar,
    motor,
)

__all__ = ["motor"]
APROBACION = "/api/v1/boveda/arqueos/1/aprobacion"
# Antes de que conftest la sustituya en cada prueba
_REEMPLAZABA = reemplazo._reemplazaba


@pytest.fixture
def dia(motor, monkeypatch):
    reloj = {"hoy": DESDE}
    cola = servicio.Servicio(
        motor,
        motor,
        Registro(),
        lambda sujeto, _: ACTORES[sujeto],
        reloj=lambda: reloj["hoy"],
    )
    monkeypatch.setattr(router, "servicio", lambda: cola)
    monkeypatch.setattr(reemplazo, "_encargos_de", encargos.vigentes)
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, _: ACTORES[sujeto])
    monkeypatch.setattr(parametros, "hoy", lambda: reloj["hoy"])
    return reloj


def usuario(agencia="001", roles=("ASESOR",), interno=REEMPLAZO):
    sujeto = "user_reemplazo" if interno == REEMPLAZO else "user_asesor"
    return replace(
        usuario_con_roles(*roles),
        id_usuario=sujeto,
        id_organizacion="org_1",
        id_interno=interno,
        id_agencia=agencia,
    )


def peticion(ruta=APROBACION, metodo="POST"):
    return cast(
        "Request", SimpleNamespace(method=metodo, url=SimpleNamespace(path=ruta))
    )


@pytest.mark.parametrize(
    "cuando,puede",
    [
        (DESDE - timedelta(days=1), False),
        (DESDE, True),
        (HASTA, True),
        (HASTA + timedelta(days=1), False),
    ],
)
def test_solo_dentro_del_rango(motor, dia, cuando, puede):
    encargar(motor)
    dia["hoy"] = cuando
    quien = usuario()
    assert reemplazo.aplica(peticion(), quien) is puede
    assert bool(reemplazo.confirmar(quien)) is puede
    # No se le suman roles: actúa con su identidad
    assert quien.roles == ("ASESOR",)


@pytest.mark.parametrize(
    "quien,ruta,delegante",
    [
        # Fuera de las rutas delegables, en otra agencia o sin el rol en el delegante
        (usuario(), "/api/v1/boveda/solicitudes-movimiento/1/despacho", JEFE),
        (usuario(agencia="009"), APROBACION, JEFE),
        (usuario(), "/api/v1/creditos/solicitudes/1/resolucion", JEFE),
        (usuario(), APROBACION, CAJERO),
    ],
)
def test_no_concede_de_mas(motor, dia, quien, ruta, delegante):
    encargar(motor, delegante=delegante)
    assert not reemplazo.aplica(peticion(ruta), quien)


@pytest.mark.parametrize("participante", [JEFE, ADMINISTRADOR, SEGUNDO])
def test_no_decide_sobre_lo_del_delegante_ni_de_quien_encargo(motor, dia, participante):
    encargar(motor)
    quien = usuario()
    assert reemplazo.aplica(peticion(), quien)
    with pytest.raises(HTTPException, match="SEPARACION_FUNCIONES_ENCARGO"):
        reemplazo.exigir_ajeno(quien, [participante])
    reemplazo.exigir_ajeno(quien, [CAJERO, None])


def test_un_puesto_no_vota_dos_veces(motor, dia):
    encargar(motor)
    quien = usuario()
    assert reemplazo.aplica(peticion(), quien)
    assert reemplazo.puesto_libre(quien, REEMPLAZO, {CAJERO}) == JEFE
    # El jefe ya votó, o alguien ya votó por él: el reemplazo no suma otro voto
    with pytest.raises(HTTPException, match="DECISION_DUPLICADA"):
        reemplazo.puesto_libre(quien, REEMPLAZO, {JEFE})
    # Con su propio acceso vota una vez y sin delegante
    propio = usuario(roles=("APROBADOR_CREDITO",))
    assert reemplazo.puesto_libre(propio, REEMPLAZO, {JEFE}) is None
    with pytest.raises(HTTPException, match="DECISION_DUPLICADA"):
        reemplazo.puesto_libre(propio, REEMPLAZO, {REEMPLAZO})


def test_no_recibe_una_funcion_retirada_al_jefe(motor, dia, monkeypatch):
    encargar(motor)
    habilitadas: set[str] = set()
    monkeypatch.setattr(funciones, "activa", lambda: True)
    monkeypatch.setattr(
        funciones, "efectivos", lambda _: SimpleNamespace(funciones=habilitadas)
    )
    # Hoy ninguna ruta delegable está en el catálogo de funciones: se simula una
    monkeypatch.setattr(funciones_catalogo, "funcion_api", lambda *_: "boveda")
    assert not reemplazo.aplica(peticion(), usuario())
    habilitadas.add("boveda")
    assert reemplazo.aplica(peticion(), usuario())


def test_un_reemplazo_cajero_lee_lo_que_debe_decidir(motor, dia):
    quien = usuario(roles=("CAJERO",))
    reemplazo.para_leer(quien, reemplazo.VER_CUADRE)
    assert not reemplazo.usadas(quien)
    encargar(motor)
    quien = usuario(roles=("CAJERO",))
    reemplazo.para_leer(quien, reemplazo.VER_CUADRE)
    assert reemplazo.usadas(quien)


def test_el_reemplazo_aprueba_el_arqueo_por_la_api(motor, dia, monkeypatch):
    llamadas = []

    def aprobar(conn, quien, *args):
        llamadas.append(reemplazo.confirmar(quien))
        raise HTTPException(418, {"code": "LLEGO", "message": "Llegó."})

    monkeypatch.setattr(boveda, "aprobar_arqueo", aprobar)
    app.dependency_overrides[cooperativa] = lambda: None
    simular_sesion(app, usuario())
    try:
        with TestClient(app, raise_server_exceptions=False) as cliente:
            assert cliente.post(APROBACION).status_code == 403
            encargar(motor)
            assert cliente.post(APROBACION).status_code == 418
            dia["hoy"] = HASTA + timedelta(days=1)
            assert cliente.post(APROBACION).status_code == 403
    finally:
        app.dependency_overrides.clear()
    assert llamadas == [[{"idEncargo": 1, "enNombreDe": "user_jefe"}]]


def _solicitud(solicitante=CAJERO, autorizador=JEFE):
    return {
        "SolicitadoPor": solicitante,
        "AutorizadoPor": autorizador,
        "IdAgencia": "001",
    }


def test_confirma_la_dotacion_asignada_al_jefe(motor, dia, monkeypatch):
    habilitados = []
    monkeypatch.setattr(
        dotaciones.repo,
        "autorizadores_dotacion",
        lambda agencia, solicitante, autorizado: habilitados.append(autorizado) or [1],
    )
    # Un supervisor no basta: la solicitud es de otra persona
    with pytest.raises(HTTPException, match="AUTORIZADOR_NO_ASIGNADO"):
        dotaciones._supervisor(usuario(roles=("SUPERVISOR",)), REEMPLAZO, _solicitud())
    encargar(motor)
    dotaciones._supervisor(usuario(roles=("SUPERVISOR",)), REEMPLAZO, _solicitud())
    assert habilitados == [JEFE]
    # Lo que pidió quien aprobó el encargo no se decide por encargo
    with pytest.raises(HTTPException, match="SEPARACION_FUNCIONES_ENCARGO"):
        dotaciones._supervisor(
            usuario(roles=("SUPERVISOR",)), REEMPLAZO, _solicitud(solicitante=SEGUNDO)
        )


def test_el_delegante_no_recibe_lo_que_aprobo_su_reemplazo(motor, dia, monkeypatch):
    monkeypatch.setattr(reemplazo, "_reemplazaba", _REEMPLAZABA)
    aprobado = datetime.combine(DESDE, datetime.min.time())
    reemplazo.exigir_otro_custodio(JEFE, REEMPLAZO, aprobado)  # sin encargo
    encargar(motor)
    with pytest.raises(HTTPException, match="SEPARACION_FUNCIONES_ENCARGO"):
        reemplazo.exigir_otro_custodio(JEFE, REEMPLAZO, aprobado)
    # Otra persona sí, y también el jefe fuera de las fechas del encargo
    reemplazo.exigir_otro_custodio(CAJERO, REEMPLAZO, aprobado)
    reemplazo.exigir_otro_custodio(
        JEFE, REEMPLAZO, aprobado + (HASTA - DESDE) + timedelta(days=1)
    )


def test_sin_proveedor_de_identidad_conserva_sus_lecturas(motor, dia, monkeypatch):
    encargar(motor)

    def caido(*_):
        raise HTTPException(503, {"code": "IDENTIDAD_NO_DISPONIBLE"})

    monkeypatch.setattr(identidad, "vigente", caido)
    quien = usuario(roles=("CAJERO",))
    reemplazo.para_leer(quien, reemplazo.VER_CUADRE)
    assert not reemplazo.usadas(quien)
    assert reemplazo.jefes(quien, reemplazo.VER_DOTACIONES) == []


@pytest.mark.parametrize("ruta", ["/api/v1/caja/jornadas", "/api/v1/boveda/bovedas"])
def test_el_reemplazo_lista_lo_que_puede_decidir(motor, dia, ruta):
    encargar(motor)
    assert reemplazo.aplica(peticion(ruta, "GET"), usuario())


def test_la_decision_de_refinanciacion_deja_el_delegante(monkeypatch):
    eventos = []
    monkeypatch.setattr(
        refinanciacion_api.identidad, "vigente", lambda *_: MagicMock(id_interno=1)
    )
    monkeypatch.setattr(refinanciacion_api.reemplazo, "usadas", lambda _: [object()])
    monkeypatch.setattr(
        refinanciacion_api.reemplazo, "confirmar", lambda _: [{"idEncargo": 1}]
    )
    monkeypatch.setattr(
        refinanciacion_api.politica_roles, "vigente", lambda: MagicMock(niveles={})
    )
    monkeypatch.setattr(
        refinanciacion_api.configuracion, "fecha_contable", lambda _: DESDE
    )
    monkeypatch.setattr(
        refinanciacion_api.refinanciacion_decision,
        "decidir",
        lambda *_, **__: MagicMock(estado="APROBADA"),
    )
    monkeypatch.setattr(
        refinanciacion_api, "encolar_evento", lambda *_, **kw: eventos.append(kw)
    )
    monkeypatch.setattr(refinanciacion_api, "ip_cliente", lambda _: "")
    refinanciacion_api.decidir(
        7, 41, MagicMock(), MagicMock(), usuario(), MagicMock(), MagicMock()
    )
    assert eventos[0]["cambios"]["encargos"] == [{"idEncargo": 1}]


_DEL_JEFE = MagicMock(delegante=MagicMock(id_interno=JEFE))


@pytest.mark.parametrize(
    "roles,delegaciones,esperado",
    [
        (("ASESOR",), [], (1, 0)),
        (("ASESOR",), [_DEL_JEFE], (1, 1)),  # suma lo del jefe sin perder lo suyo
        (("CAJERO",), [_DEL_JEFE], (0, 1)),
    ],
)
def test_el_reemplazo_ve_las_solicitudes_de_credito(
    monkeypatch, roles, delegaciones, esperado
):
    monkeypatch.setattr(
        solicitudes_api.reemplazo, "jefes_de_credito", lambda *_: delegaciones
    )
    monkeypatch.setattr(
        solicitudes_api.expediente, "documento_operador", lambda _: "QA"
    )
    monkeypatch.setattr(
        solicitudes_api.politica_roles,
        "vigente",
        lambda: MagicMock(niveles={"APROBADOR_CREDITO": 3}),
    )
    monkeypatch.setattr(solicitudes_api.registro, "hoy", lambda: DESDE)
    fijar(monkeypatch)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    solicitudes_api._buscar(conn, usuario(roles=roles), None, 1, 25)
    enviados = conn.execute.call_args.args[1]
    assert (enviados["propias"], enviados["revisor"]) == esperado
    assert enviados["nivel"] == (3 if esperado[1] else 0)


MIOS = "/api/v1/organizacion/encargos/mios-vigentes"


def _mios(quien):
    simular_sesion(app, quien)
    try:
        with TestClient(app) as cliente:
            respuesta = cliente.get(MIOS)
    finally:
        app.dependency_overrides.clear()
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def test_mis_encargos_dicen_quien_hasta_cuando_y_que(motor, dia):
    encargar(motor)
    # El jefe supervisa: bóveda y caja, no crédito
    assert _mios(usuario()) == [
        {
            "idEncargo": 1,
            "idDelegante": JEFE,
            "delegante": "user_jefe",
            "hasta": HASTA.isoformat(),
            "acciones": [a for a in reemplazo.ACCIONES if not a.startswith("cred")],
        }
    ]


def test_el_encargo_de_un_aprobador_de_credito_solo_delega_credito(
    motor, dia, monkeypatch
):
    aprobador = replace(
        ACTORES["user_jefe"],
        roles=("APROBADOR_CREDITO",),
        permisos=frozenset({"cre-solicitar:aprobar"}),
    )
    monkeypatch.setitem(ACTORES, "user_jefe", aprobador)
    encargar(motor)
    assert _mios(usuario())[0]["acciones"] == [
        "creditos.solicitud.resolver",
        "creditos.refinanciacion.decidir",
    ]


@pytest.mark.parametrize(
    "caso", ["ajeno", "vencido", "futuro", "otra_entidad", "otra_agencia"]
)
def test_mis_encargos_no_muestran_lo_que_no_rige(motor, dia, monkeypatch, caso):
    encargar(motor)
    quien = usuario()
    if caso == "ajeno":
        quien = usuario(interno=9)
    elif caso == "vencido":
        dia["hoy"] = HASTA + timedelta(days=1)
    elif caso == "futuro":
        dia["hoy"] = DESDE - timedelta(days=1)
    elif caso == "otra_entidad":
        monkeypatch.setattr(encargos, "id_actual", lambda: 2)
    else:
        quien = usuario(agencia="009")
    assert _mios(quien) == []


def test_cada_accion_es_una_ruta_delegable():
    for metodo, ruta in reemplazo.ACCIONES.values():
        assert any(
            m == metodo and patron.fullmatch(ruta) for m, patron, *_ in reemplazo.RUTAS
        )
