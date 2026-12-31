"""PAR-I06: el reemplazo sin rol de jefe, por las rutas reales y con el servicio real."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.security import operador
from app.core.security.auth import usuario_actual
from app.core.security.operador import resolver_id_interno
from app.main import app
from app.modules.aprobaciones import identidad, reemplazo, router
from app.modules.caja import recuento, service
from app.modules.caja import repository as caja_repo
from app.modules.caja.router import router as caja_router
from app.modules.creditos import refinanciacion_api, resolucion, solicitudes_api
from tests.boveda_contexto import BASE as BOVEDA
from tests.boveda_contexto import BovedaContexto
from tests.caja_contexto import BASE as CAJA_BASE
from tests.caja_contexto import CAJA, JORNADA, TOTALES, crear_contexto, cuadre
from tests.niveles_credito import fijar
from tests.sesion import simular_sesion
from tests.unit.test_creditos_resolucion import FECHA, solicitud
from tests.unit.test_par_i06_encargos import (
    ACTORES,
    HASTA,
    JEFE,
    REEMPLAZO,
    SEGUNDO,
    encargar,
    motor,
)
from tests.unit.test_par_i06_reemplazo import MIOS, dia, usuario

__all__ = ["dia", "motor", "solicitud"]
# Antes de que la fixture de crédito la sustituya
SOLICITUD_REAL = resolucion.solicitud_en_revision
CAJERO_VENTANILLA = 70
VENCIDO = HASTA + timedelta(days=1)


def sustituto():
    """Una sesión nueva por petición: el encargo leído se guarda en el usuario."""
    return usuario()


# --- Caja -------------------------------------------------------------------


@pytest.fixture
def cambios(monkeypatch):
    return bandeja(monkeypatch)


@pytest.fixture
def caja(motor, dia, monkeypatch):
    encargar(motor)
    ctx = crear_contexto(monkeypatch, caja_router)
    ctx.app.dependency_overrides[usuario_actual] = sustituto
    ctx.id_interno = REEMPLAZO
    ctx.app.dependency_overrides[resolver_id_interno] = lambda: REEMPLAZO
    return ctx


def bandeja(monkeypatch):
    """Lo que queda en la bandeja de auditoría, donde va el delegante."""
    escritos = []
    encolar = operador.encolar_evento

    def espiar(conn, **evento):
        escritos.append(evento["cambios"])
        return encolar(conn, **evento)

    monkeypatch.setattr(operador, "encolar_evento", espiar)
    return escritos


def delegantes(cambios):
    return [e["enNombreDe"] for e in cambios["encargos"]]


def test_cuadre_por_encargo(caja, cambios, dia):
    jornada = {**JORNADA, "IdUsuario": CAJERO_VENTANILLA}
    contado = cuadre(
        IdUsuario=CAJERO_VENTANILLA,
        SaldoFinalFisico=Decimal("149.99"),
        DiferenciaDinero=Decimal("-0.01"),
        EstadoCuadre="FALTANTE",
    )
    caja.fake("obtener_jornada", jornada)
    caja.fake("obtener_cuadre_de_jornada", contado)
    caja.fake("autorizar_cuadre", True)
    caja.fake("generar_asiento", 701, service)
    caja.fake("buscar_asiento_evento", None, recuento.contable)
    caja.fake("calcular_totales", TOTALES)
    caja.fake("obtener_cuadre", {**contado, "IdAutorizadoPor": REEMPLAZO})
    ruta = f"{CAJA_BASE}/jornadas/55/cuadre/autorizacion"
    cuerpo = {"observaciones": "Diferencia verificada"}

    r = caja.cliente.post(ruta, json=cuerpo)
    assert r.status_code == 200, r.text
    assert caja.llamadas["autorizar_cuadre"] == [
        (70, REEMPLAZO, cuerpo["observaciones"])
    ]
    assert delegantes(cambios[-1]) == ["user_jefe"]

    dia["hoy"] = VENCIDO
    assert caja.cliente.post(ruta, json=cuerpo).status_code == 403
    assert len(caja.llamadas["autorizar_cuadre"]) == 1


def test_devolucion_por_encargo(caja, cambios, dia):
    cuerpo = {
        "idCuadreCaja": 70,
        "idBovedaDestino": 2,
        "autorizadoPor": JEFE,
        "desglose": [{"idDenominacion": 1, "cantidad": 15}],
    }
    datos = service.DevolucionRequest.model_validate(cuerpo)
    clave = {"Idempotency-Key": "devolucion-encargo"}
    caja.fake("obtener_jornada", {**JORNADA, "IdUsuario": CAJERO_VENTANILLA})
    caja.fake("autorizadores_dotacion", [{"UsuarioID": JEFE}])
    caja.fake("valores_denominaciones", {1: Decimal(10)})
    caja.fake(
        "obtener_solicitud_devolucion",
        {
            "SolicitadoPor": CAJERO_VENTANILLA,
            "AutorizadoPor": JEFE,
            "Datos": service._datos_devolucion(datos, JEFE),
            "Cancelada": False,
            "Resultado": None,
            "Monto": Decimal(150),
            "Clave": clave["Idempotency-Key"],
        },
    )
    caja.fake("completar_solicitud_devolucion")
    caja.fake("calcular_totales", TOTALES)
    caja.fake("vincular_asiento_devolucion")
    caja.fake(
        "obtener_cuadre_de_jornada",
        cuadre(SaldoFinalFisico=Decimal("150.00"), DiferenciaDinero=Decimal(0)),
    )
    caja.fake(
        "registrar_devolucion",
        {"IdDevolucionCaja": 33, "IdMovimientoBoveda": 9100, "SuperaLimiteMaximo": 0},
    )
    caja.fake(
        "obtener_devolucion",
        {
            "IdDevolucionCaja": 33,
            "IdJornadaCaja": 55,
            "IdCuadreCaja": 70,
            "IdBovedaDestino": 2,
            "Monto": Decimal("150.00"),
            "IdMovimientoBoveda": 9100,
            "Estado": "REGISTRADA",
            "IdFechaContable": 5,
        },
    )
    caja.fake("generar_asiento", 701, service)
    caja.fake("vincular_asiento", None, service)
    ruta = f"{CAJA_BASE}/jornadas/55/devoluciones"

    r = caja.cliente.post(ruta, json=cuerpo, headers=clave)
    assert r.status_code == 201, r.text
    assert delegantes(cambios[-1]) == ["user_jefe"]

    dia["hoy"] = VENCIDO
    assert caja.cliente.post(ruta, json=cuerpo, headers=clave).status_code == 403
    assert len(caja.llamadas["registrar_devolucion"]) == 1


def test_cajas_fisicas_solo_lectura_en_la_agencia_del_reemplazo(caja, dia):
    caja.fake("listar_cajas_fisicas", [CAJA], caja_repo)
    ruta = f"{CAJA_BASE}/cajas-fisicas"
    r = caja.cliente.get(ruta)
    assert r.status_code == 200, r.text
    assert caja.llamadas["listar_cajas_fisicas"] == [("001", None)]
    # Autorizado además en la 002, pero el encargo se ejerce en la activa
    caja.app.dependency_overrides[usuario_actual] = lambda: replace(
        usuario(), id_agencias=("001", "002")
    )
    assert caja.cliente.get(ruta, params={"idAgencia": "002"}).status_code == 403
    assert caja.cliente.post(ruta, json={}).status_code == 403
    assert caja.cliente.patch(f"{ruta}/3/estado", json={}).status_code == 403
    dia["hoy"] = VENCIDO
    assert caja.cliente.get(ruta).status_code == 403
    assert len(caja.llamadas["listar_cajas_fisicas"]) == 1


# --- Bóveda -----------------------------------------------------------------


def test_movimiento_de_boveda_por_encargo(motor, dia, monkeypatch):
    encargar(motor)
    ctx = BovedaContexto(monkeypatch)
    ctx.como("CAJERO", actor=CAJERO_VENTANILLA)
    for _ in range(2):
        creada = ctx.client.post(
            f"{BOVEDA}/bovedas/1/solicitudes-movimiento",
            json=ctx.movimiento(tipo="Traslado", idBovedaContraparte=2),
        )
        assert creada.status_code == 201, creada.text
        ctx.state["cupos_solicitudes"].clear()
    ctx.app.dependency_overrides[usuario_actual] = sustituto
    cambios = bandeja(monkeypatch)
    ruta = f"{BOVEDA}/solicitudes-movimiento"

    r = ctx.client.post(f"{ruta}/1/aprobacion")
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "APROBADO"
    assert r.json()["idUsuarioResolucion"] == REEMPLAZO
    assert delegantes(cambios[-1]) == ["user_jefe"]

    dia["hoy"] = VENCIDO
    assert ctx.client.post(f"{ruta}/2/aprobacion").status_code == 403
    assert ctx.state["solicitudes"][2]["estado"] == "PENDIENTE"


def _dos_agencias():
    """Autorizado además en la 002; el jefe reemplazado solo cubre la 001."""
    return replace(usuario(), id_agencias=("001", "002"))


@pytest.mark.parametrize(
    "ruta",
    [
        f"{BOVEDA}/bovedas?idAgencia=002",
        f"{BOVEDA}/bovedas/2",
        f"{BOVEDA}/bovedas/2/arqueos",
        f"{BOVEDA}/solicitudes-movimiento?idAgencia=002",
        f"{BOVEDA}/solicitudes-movimiento/1",
        f"{CAJA_BASE}/jornadas?idAgencia=002",
        f"{CAJA_BASE}/jornadas/55",
        f"{CAJA_BASE}/cajas-fisicas?idAgencia=002",
    ],
)
def test_el_encargo_no_abre_otra_agencia(motor, dia, monkeypatch, ruta):
    monkeypatch.setitem(
        ACTORES, "user_jefe", replace(ACTORES["user_jefe"], agencias=("001",))
    )
    encargar(motor)
    if ruta.startswith(BOVEDA):
        ctx = BovedaContexto(monkeypatch)
        ctx.como("CAJERO", actor=CAJERO_VENTANILLA, agencia="002")
        # Sin bóveda destino en la 001, que sí la haría visible
        creada = ctx.client.post(
            f"{BOVEDA}/bovedas/2/solicitudes-movimiento",
            json=ctx.movimiento(tipo="ProvisionExterna"),
        )
        assert creada.status_code == 201, creada.text
        aplicacion, cliente = ctx.app, ctx.client
    else:
        ctx = crear_contexto(monkeypatch, caja_router)
        ctx.id_interno = REEMPLAZO
        ctx.app.dependency_overrides[resolver_id_interno] = lambda: REEMPLAZO
        ctx.fake("obtener_jornada", {**JORNADA, "IdAgencia": "002"})
        aplicacion, cliente = ctx.app, ctx.cliente
    aplicacion.dependency_overrides[usuario_actual] = _dos_agencias
    r = cliente.get(ruta)
    assert r.status_code in (403, 404), r.text
    if ruta.endswith("/solicitudes-movimiento/1"):
        assert cliente.post(f"{ruta}/aprobacion").status_code == 403


# --- Crédito ----------------------------------------------------------------


@pytest.fixture
def credito(motor, dia, monkeypatch):
    fijar(monkeypatch)
    aprobador = replace(
        ACTORES["user_jefe"],
        roles=("APROBADOR_CREDITO",),
        permisos=frozenset({"cre-solicitar:aprobar"}),
    )
    monkeypatch.setitem(ACTORES, "user_jefe", aprobador)
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, _: ACTORES[sujeto])
    monkeypatch.setattr(
        solicitudes_api.politica_roles,
        "vigente",
        lambda: MagicMock(niveles={"APROBADOR_CREDITO": 3}),
    )
    monkeypatch.setattr(solicitudes_api.registro, "hoy", lambda: FECHA)
    encargar(motor)
    yield TestClient(app)
    app.dependency_overrides.clear()


def _sesion(conn, quien=None):
    simular_sesion(app, quien or usuario())
    app.dependency_overrides[cooperativa] = lambda: conn


def test_resolucion_de_credito_por_encargo(credito, dia, solicitud):
    conn, votos, _ = solicitud
    ruta = "/api/v1/creditos/solicitudes/7/resolucion"
    cuerpo = {"decision": "APROBAR", "observacion": "QA"}

    # La fixture la registra JEFE: aquí la crea un tercero
    cast("dict", resolucion.solicitud_en_revision(conn, 7, "002"))["CreadoPor"] = 8
    _con_voto(conn)
    _sesion(conn)
    r = credito.post(ruta, json=cuerpo)
    assert r.status_code == 200, r.text
    assert votos == [
        {
            "UsuarioID": REEMPLAZO,
            "Decision": "APROBAR",
            "IdDelegante": JEFE,
            "NivelJerarquia": 3,
            "Organo": None,
            "Ponderacion": 1,
        }
    ]

    dia["hoy"] = VENCIDO
    _sesion(conn)
    assert credito.post(ruta, json=cuerpo).status_code == 403
    assert len(votos) == 1


@pytest.mark.parametrize("roles", [("ASESOR",), ("CAJERO",)])
@pytest.mark.parametrize("editor", [False, True])
def test_la_lista_de_credito_no_sale_vacia(credito, dia, monkeypatch, roles, editor):
    monkeypatch.setattr(get_settings(), "editor_funciones_activo", editor)
    monkeypatch.setattr(
        solicitudes_api.expediente, "documento_operador", lambda _: "QA"
    )
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    _sesion(conn, usuario(roles=roles))
    r = credito.get("/api/v1/creditos/solicitudes")
    assert r.status_code == 200, r.text
    enviados = conn.execute.call_args.args[1]
    assert (enviados["revisor"], enviados["nivel"], enviados["documento"]) == (
        1,
        3,
        "QA",
    )


# --- Mis encargos con el proveedor de identidad caído -----------------------


def _caido(*caidos):
    def vigente(sujeto, _):
        if sujeto in caidos:
            raise HTTPException(503, {"code": "IDENTIDAD_NO_DISPONIBLE"})
        return ACTORES[sujeto]

    return vigente


def test_mis_encargos_con_el_proveedor_caido(motor, dia, monkeypatch):
    encargar(motor)
    segundo = replace(ACTORES["user_segundo"], sujeto="user_segundo")
    monkeypatch.setitem(ACTORES, "user_segundo", segundo)
    encargar(motor, delegante=SEGUNDO)

    def mios():
        simular_sesion(app, usuario())
        try:
            with TestClient(app) as cliente:
                respuesta = cliente.get(MIOS)
        finally:
            app.dependency_overrides.clear()
        if respuesta.status_code != 200:
            return respuesta.status_code
        return [e["idDelegante"] for e in respuesta.json()]

    # Falla un delegante: queda lo que sí se puede verificar
    cola = router.servicio()
    monkeypatch.setattr(cola, "identidad_vigente", _caido("user_jefe"))
    assert mios() == [SEGUNDO]
    monkeypatch.setattr(identidad, "vigente", _caido("user_reemplazo"))
    # La propia sí se informa: el front conserva lo último que recibió
    assert mios() == 503
    # Al decidir tampoco se calla: se informa la caída
    with pytest.raises(HTTPException) as error:
        reemplazo.aplica(
            MagicMock(
                method="POST", url=MagicMock(path="/api/v1/boveda/arqueos/1/aprobacion")
            ),
            usuario(),
        )
    assert error.value.status_code == 503


# --- puedeDecidir -----------------------------------------------------------


def _con_voto(conn):
    ejecutar = conn.execute.side_effect

    def con_voto(sentencia, parametros):
        respuesta = ejecutar(sentencia, parametros)
        if "SELECT IdAprobacion" in str(sentencia):
            respuesta.one.return_value = MagicMock(
                IdAprobacion=1, NivelJerarquia=3, Organo=None, Ponderacion=1
            )
        return respuesta

    conn.execute.side_effect = con_voto


@pytest.mark.parametrize(
    "caso,esperado",
    [
        ("sin_conflicto", True),
        ("propia", False),
        ("del_delegante", False),
        ("de_quien_encargo", False),
        ("delegante_ya_voto", False),
        ("nivel", False),
        ("sin_encargo", False),
        ("con_su_rol", True),
    ],
)
def test_puede_decidir_coincide_con_la_decision(
    credito, dia, solicitud, monkeypatch, caso, esperado
):
    """La misma solicitud: lo que anuncia puedeDecidir es lo que hace el POST."""
    conn, votos, _ = solicitud
    fila = cast("dict", resolucion.solicitud_en_revision(conn, 7, "001"))
    # El encargo lo registra ADMINISTRADOR y lo aprueba SEGUNDO
    autor = {"propia": REEMPLAZO, "del_delegante": JEFE, "de_quien_encargo": SEGUNDO}
    fila["CreadoPor"] = autor.get(caso, 8)
    if caso == "delegante_ya_voto":
        votos.append(
            {
                "UsuarioID": JEFE,
                "Decision": "APROBAR",
                "IdDelegante": None,
                "NivelJerarquia": 3,
                "Organo": None,
                "Ponderacion": 1,
            }
        )
    if caso in ("sin_encargo", "con_su_rol"):
        dia["hoy"] = VENCIDO

    def quien():
        if caso != "con_su_rol":
            return usuario()
        return replace(
            usuario(roles=("APROBADOR_CREDITO",)), permisos=("cre-solicitar:aprobar",)
        )

    if caso == "con_su_rol":
        propio = replace(
            ACTORES["user_reemplazo"],
            roles=("APROBADOR_CREDITO",),
            permisos=frozenset({"cre-solicitar:aprobar"}),
        )
        monkeypatch.setitem(ACTORES, "user_reemplazo", propio)
    nivel = 2 if caso == "nivel" else 3
    monkeypatch.setattr(
        solicitudes_api.politica_roles,
        "vigente",
        lambda: MagicMock(niveles={"APROBADOR_CREDITO": nivel}),
    )
    consultante = quien()
    delegaciones = reemplazo.acceso_de_credito(
        consultante, "creditos.solicitud.resolver"
    )
    previos = len(votos)

    anunciado = resolucion.puede_decidir(
        conn, 7, "001", consultante, delegaciones, nivel, FECHA
    )
    assert anunciado is esperado
    # Consultar no registra votos
    assert len(votos) == previos

    _con_voto(conn)
    _sesion(conn, quien())
    r = credito.post(
        "/api/v1/creditos/solicitudes/7/resolucion",
        json={"decision": "APROBAR", "observacion": "QA"},
    )
    assert r.status_code in ((200,) if esperado else (403, 409)), r.text


@pytest.mark.parametrize("creado_por,esperado", [(8, True), (JEFE, False)])
def test_el_expediente_devuelve_puede_decidir(
    credito, dia, solicitud, monkeypatch, creado_por, esperado
):
    conn, _, _ = solicitud
    fila = cast("dict", resolucion.solicitud_en_revision(conn, 7, "001"))
    fila["CreadoPor"] = creado_por
    expediente = solicitudes_api.expediente.Expediente(
        monto=Decimal(1000),
        plazo_meses=12,
        cuota_referencial=Decimal(90),
        capacidad_evaluada=None,
        nivel_requerido=3,
        ingreso_mensual=None,
        gasto_mensual=None,
        cuota_deuda_externa=None,
        fecha_declaracion=None,
        score=None,
        dias_mora=None,
        deuda_sistema=None,
        fecha_reporte=None,
        garantes=[],
        historial=[],
    )
    monkeypatch.setattr(
        solicitudes_api.expediente, "consultar", lambda *a, **k: expediente
    )
    _sesion(conn)
    r = credito.get("/api/v1/creditos/solicitudes/7/expediente-aprobacion")
    assert r.status_code == 200, r.text
    assert r.json()["puedeDecidir"] is esperado


@pytest.mark.parametrize(
    "creado_por,estado,esperado",
    [
        (8, "PENDIENTE", True),
        (JEFE, "PENDIENTE", False),
        (REEMPLAZO, "PENDIENTE", False),
        (8, "PENDIENTE_APLICACION", False),
    ],
)
def test_las_refinanciaciones_pendientes_dicen_si_puede(
    credito, dia, monkeypatch, creado_por, estado, esperado
):
    for modulo in (refinanciacion_api.expediente, resolucion.expediente):
        monkeypatch.setattr(modulo, "documento_operador", lambda _: "QA")
    monkeypatch.setattr(
        refinanciacion_api.configuracion, "fecha_contable", lambda _: FECHA
    )
    fijar(monkeypatch, 3, 1)
    monkeypatch.setattr(
        refinanciacion_api.politica_roles,
        "vigente",
        lambda: MagicMock(niveles={"APROBADOR_CREDITO": 3}),
    )
    fila = {
        "id_credito": 1,
        "id_revision": 2,
        "numero_credito": "C-1",
        "tipo": next(iter(refinanciacion_api.refinanciacion.TipoRevision)),
        "estado": estado,
        "capital": Decimal(100),
        "plazo_meses": 12,
        "cuota_propuesta": Decimal(10),
        "interes_capitalizado": Decimal(0),
        "motivo": "QA",
        "CreadoPor": creado_por,
        "IdSolicitud": 7,
        "NivelRequerido": 3,
        "IdGarante": None,
        "Identificacion": "DEUDOR",
    }
    conn = MagicMock()

    def ejecutar(sentencia, _=None):
        respuesta = MagicMock()
        respuesta.mappings.return_value.all.return_value = [fila]
        respuesta.all.return_value = []
        return respuesta

    conn.execute.side_effect = ejecutar
    _sesion(conn)
    r = credito.get("/api/v1/creditos/refinanciaciones/pendientes")
    assert r.status_code == 200, r.text
    assert r.json()[0]["puedeDecidir"] is esperado


def test_puede_decidir_no_retiene_filas(credito, dia, solicitud, monkeypatch):
    conn, _, _ = solicitud
    original = resolucion.solicitud_en_revision(conn, 7, "001")
    monkeypatch.setattr(resolucion, "solicitud_en_revision", SOLICITUD_REAL)
    cast("dict", original).update(CreadoPor=8, Estado="REVISION_MANUAL")
    ejecutar = conn.execute.side_effect
    leidas = []

    def anotar(sentencia, parametros):
        leidas.append(str(sentencia))
        respuesta = ejecutar(sentencia, parametros)
        if sentencia is resolucion._SOLICITUD_LECTURA:
            respuesta.mappings.return_value.one_or_none.return_value = original
        return respuesta

    conn.execute.side_effect = anotar
    quien = usuario()
    delegaciones = reemplazo.acceso_de_credito(quien, "creditos.solicitud.resolver")
    argumentos = (conn, 7, "001", quien, delegaciones, 3, FECHA)
    assert resolucion.puede_decidir(*argumentos)
    assert leidas and not any("LOCK" in consulta for consulta in leidas)
    # Un fallo de la base solo apaga el aviso
    conn.execute.side_effect = SQLAlchemyError("caida")
    assert resolucion.puede_decidir(*argumentos) is False
