"""E0-08: clasificacion de fallos, tope de reintentos y resolucion administrativa."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.modules.aprobaciones import tareas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Operacion, Registro
from app.modules.aprobaciones.servicio import (
    FALLO_BD,
    RECUPERACION,
    Servicio,
    causa,
    es_definitivo,
)

CONTEXTO = ContextoAuditoria()
ORG = "org_qa"
SOLICITANTE = Actor("maker", ORG, None, 10, ("CAJERO",), frozenset(), ("001",))
APROBADOR = Actor(
    "checker", ORG, None, 11, ("SUPERVISOR",), frozenset({"qa:aprobar"}), ("001",)
)
ADMINISTRADOR = Actor(
    "otro", ORG, None, 12, ("SUPERVISOR",), frozenset({"qa:aprobar"}), ("001",)
)


def _operacion(manejador, **extra: Any) -> Operacion:
    return Operacion(
        "QA-OP",
        "Objetivo",
        "cooperativa",
        frozenset({"CAJERO"}),
        "qa:aprobar",
        manejador,
        **extra,
    )


@pytest.fixture
def cola():
    propuesta = congelar(
        {"cambio": {"x": 1}, "antes": {}, "despues": {}, "version": "v1"}
    )
    fila: dict[str, Any] = {
        "IdSolicitud": 5,
        "IdOrganizacion": ORG,
        "CodigoTransaccion": "QA-OP",
        "TipoObjetivo": "Objetivo",
        "IdObjetivo": "9",
        "IdAgencia": "001",
        "Estado": "Aprobada",
        "SolicitadoPor": SOLICITANTE.sujeto,
        "IdInternoSolicitante": SOLICITANTE.id_interno,
        "ResueltoPor": APROBADOR.sujeto,
        "NombreResolutor": None,
        "IdInternoResolutor": APROBADOR.id_interno,
        "VersionObjetivo": "v1",
        "Contenido": propuesta.texto,
        "HashContenido": propuesta.huella,
        "Intentos": 0,
        "CodigoError": None,
    }
    datos = SimpleNamespace(comprobante=None, eventos=[], auditoria=[], intentos=[])

    def ejecutar(sentencia, parametros: Any = None):
        sql = str(sentencia)
        resultado = MagicMock()
        if "sp_getapplock" in sql:
            resultado.scalar_one.return_value = 0
        elif "SELECT HashContenido" in sql:
            resultado.scalar.return_value = datos.comprobante
        elif "INSERT Seguridad.AprobacionAplicada" in sql:
            datos.comprobante = parametros["hash"]
        elif "Intentos=Intentos+1" in sql:
            datos.intentos.append(parametros["error"])
            if fila["Estado"] == "Aprobada":
                fila["Intentos"] += 1
                fila["CodigoError"] = parametros["error"]
        elif "SET Estado='Fallida'" in sql:
            if fila["Estado"] == "Aprobada":
                fila["Estado"] = "Fallida"
                fila["CodigoError"] = parametros["error"]
        elif "SET Estado='Ejecutada'" in sql:
            if fila["Estado"] == "Aprobada":
                fila["Estado"] = "Ejecutada"
        elif "INSERT Seguridad.SolicitudAprobacionEvento" in sql:
            datos.eventos.append(parametros)
        elif "INSERT Auditoria.EventoPendiente" in sql:
            datos.auditoria.append(parametros)
        else:
            resultado.mappings.return_value.first.return_value = dict(fila)
        return resultado

    conn = MagicMock()
    conn.execute.side_effect = ejecutar
    motor = MagicMock()
    motor.connect.return_value.__enter__.return_value = conn
    motor.begin.return_value.__enter__.return_value = conn
    manejador = MagicMock()
    manejador.version.return_value = "v1"
    actores = {a.sujeto: a for a in (SOLICITANTE, APROBADOR, ADMINISTRADOR)}

    def servicio(**extra: Any) -> Servicio:
        registro = Registro()
        registro.agregar(_operacion(manejador, **extra))
        return Servicio(motor, motor, registro, lambda sujeto, _: actores[sujeto])

    return SimpleNamespace(
        servicio=servicio, fila=fila, datos=datos, manejador=manejador
    )


def _auditoria(cola) -> list[str]:
    return [a["codigo"] for a in cola.datos.auditoria]


# --------------------------------------------------------------------------- #
# Clasificacion
# --------------------------------------------------------------------------- #


def test_causa_conserva_codigo_y_mensaje_fijo():
    assert causa(problema(409, "SALDO_INSUFICIENTE", "Sin saldo.")) == (
        "SALDO_INSUFICIENTE",
        "Sin saldo.",
    )


@pytest.mark.parametrize(
    "error",
    [
        HTTPException(409, "texto libre con datos"),
        HTTPException(409, {"code": "codigo con espacios", "message": "x"}),
        HTTPException(409, {"message": "sin codigo"}),
    ],
)
def test_causa_no_copia_texto_libre(error):
    assert causa(error) == ("APLICACION_RECHAZADA", None)


def test_causa_recorta_el_mensaje():
    _, mensaje = causa(problema(409, "X", "m" * 400))
    assert mensaje is not None and len(mensaje) == 300


@pytest.mark.parametrize(
    ("estado", "codigo", "transitorios", "definitivo"),
    [
        (409, "REVERSO_NO_SOPORTADO", frozenset(), True),
        (403, "SIN_PERMISO", frozenset(), True),
        (422, "CONTENIDO_INVALIDO", frozenset(), True),
        (404, "CUENTA_NO_ENCONTRADA", frozenset(), True),
        (503, "OPERACION_NO_CONFIGURADA", frozenset(), False),
        (429, "LIMITE", frozenset(), False),
        (401, "SESION", frozenset(), False),
        (409, "CONTENIDO_ALTERADO", frozenset(), False),
        (409, "USUARIO_EN_CONCILIACION", frozenset({"USUARIO_EN_CONCILIACION"}), False),
    ],
)
def test_clasifica_definitivos_y_transitorios(estado, codigo, transitorios, definitivo):
    operacion = _operacion(MagicMock(), rechazos_transitorios=transitorios)
    assert es_definitivo(operacion, problema(estado, codigo, "m")) is definitivo


# --------------------------------------------------------------------------- #
# Ejecucion
# --------------------------------------------------------------------------- #


def test_aplicada_correctamente_queda_ejecutada(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    assert servicio.ejecutar(5, ORG, None, CONTEXTO)["estado"] == "Ejecutada"
    assert cola.fila["Estado"] == "Ejecutada"
    assert cola.datos.comprobante == cola.fila["HashContenido"]
    cola.manejador.aplicar.assert_called_once()


def test_error_temporal_se_recupera_despues(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.manejador.aplicar.side_effect = problema(503, "CONTABILIDAD_OCUPADA", "m")
    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert error.value.status_code == 503
    assert causa(error.value)[0] == RECUPERACION
    assert cola.fila["Estado"] == "Aprobada"
    assert (cola.fila["Intentos"], cola.fila["CodigoError"]) == (
        1,
        "CONTABILIDAD_OCUPADA",
    )
    cola.manejador.aplicar.side_effect = None
    assert servicio.ejecutar(5, ORG, None, CONTEXTO)["estado"] == "Ejecutada"


def test_error_temporal_no_diferido_conserva_su_respuesta(cola):
    servicio = cola.servicio()
    cola.manejador.aplicar.side_effect = problema(503, "SERVICIO_OCUPADO", "m")
    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert causa(error.value)[0] == "SERVICIO_OCUPADO"
    assert cola.fila["Intentos"] == 1 and cola.fila["Estado"] == "Aprobada"


def test_error_sql_cuenta_el_intento(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.manejador.aplicar.side_effect = SQLAlchemyError("caida")
    with pytest.raises(HTTPException, match=RECUPERACION):
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert (cola.fila["Intentos"], cola.fila["CodigoError"]) == (1, FALLO_BD)


@pytest.mark.parametrize("diferido", [True, False])
def test_rechazo_definitivo_queda_fallida_con_su_motivo(cola, diferido):
    servicio = cola.servicio(aplicar_diferido=diferido)
    cola.manejador.aplicar.side_effect = problema(
        409, "REVERSO_NO_SOPORTADO", "La cuenta ya tiene una liquidación aprobada."
    )
    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert error.value.status_code == 409
    assert causa(error.value)[0] == "REVERSO_NO_SOPORTADO"
    assert cola.fila["Estado"] == "Fallida"
    assert cola.fila["CodigoError"] == "REVERSO_NO_SOPORTADO"
    assert cola.fila["Intentos"] == 0
    assert cola.datos.comprobante is None
    (evento,) = cola.datos.eventos
    assert (evento["anterior"], evento["nuevo"]) == ("Aprobada", "Fallida")
    assert evento["comentario"] == "La cuenta ya tiene una liquidación aprobada."
    (auditoria,) = cola.datos.auditoria
    assert auditoria["codigo"] == "APR_SOLICITUD_RESUELTA"
    assert '"codigo":"REVERSO_NO_SOPORTADO"' in auditoria["contenido"]
    assert '"resolucion":"Automatica"' in auditoria["contenido"]
    assert '"resultado":"Fallido"' in auditoria["contenido"]
    # Ya no se reintenta: la solicitud dejo de estar aprobada.
    with pytest.raises(HTTPException, match="SOLICITUD_NO_PENDIENTE"):
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    cola.manejador.aplicar.assert_called_once()


def test_rechazo_definitivo_con_comprobante_no_queda_fallida(cola):
    # Otro proceso aplico y confirmo el comprobante: se cierra como Ejecutada.
    servicio = cola.servicio(aplicar_diferido=True)

    def aplicar_y_rechazar(*_):
        cola.datos.comprobante = cola.fila["HashContenido"]
        raise problema(409, "SOLICITUD_DESACTUALIZADA", "m")

    cola.manejador.aplicar.side_effect = aplicar_y_rechazar
    assert servicio.ejecutar(5, ORG, None, CONTEXTO)["estado"] == "Ejecutada"
    assert cola.fila["Estado"] == "Ejecutada"


def test_efecto_externo_sin_confirmar_no_queda_fallida(cola):
    servicio = cola.servicio(
        aplicar_diferido=True, confirmar_sin_efecto=lambda *_: False
    )
    cola.manejador.aplicar.side_effect = problema(409, "USUARIO_NO_HABILITADO", "m")
    with pytest.raises(HTTPException, match=RECUPERACION):
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert cola.fila["Estado"] == "Aprobada"
    assert cola.fila["CodigoError"] == "USUARIO_NO_HABILITADO"


def test_contenido_alterado_nunca_cierra_como_fallida(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.datos.comprobante = bytes(32)
    with pytest.raises(HTTPException, match=RECUPERACION):
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    assert cola.fila["Estado"] == "Aprobada"
    assert cola.fila["CodigoError"] == "CONTENIDO_ALTERADO"


def test_solicitud_cerrada_en_paralelo_no_se_aplica(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    original = servicio._estado_vigente

    def cerrar_antes(*args):
        cola.fila["Estado"] = "Fallida"
        return original(*args)

    servicio._estado_vigente = cerrar_antes  # type: ignore[method-assign]
    with pytest.raises(HTTPException, match="SOLICITUD_NO_PENDIENTE"):
        servicio.ejecutar(5, ORG, None, CONTEXTO)
    cola.manejador.aplicar.assert_not_called()
    assert cola.datos.eventos == [] and cola.datos.intentos == []


# --------------------------------------------------------------------------- #
# Recuperacion con tope
# --------------------------------------------------------------------------- #


def _recuperar(cola, servicio, monkeypatch, maximo=3):
    monkeypatch.setattr(tareas, "maximo_intentos", lambda _s: maximo)
    seg = servicio.seguridad.connect.return_value.__enter__.return_value
    original = seg.execute.side_effect

    def ejecutar(sentencia, parametros: Any = None):
        if "Estado IN('Pendiente','Aprobada')" in str(sentencia):
            resultado = MagicMock()
            filas = [dict(cola.fila)] if cola.fila["Estado"] == "Aprobada" else []
            resultado.mappings.return_value.all.return_value = filas
            return resultado
        return original(sentencia, parametros)

    seg.execute.side_effect = ejecutar
    monkeypatch.setattr(
        "app.modules.tarjetas.aprobacion.reconciliar", lambda *_: (0, 0, 0)
    )
    try:
        return tareas.recuperar(servicio, ORG)
    finally:
        seg.execute.side_effect = original


def test_reintentos_agotados_no_vuelven_a_aplicar(cola, monkeypatch):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.manejador.aplicar.side_effect = problema(503, "SERVICIO_OCUPADO", "m")
    for _ in range(5):
        _recuperar(cola, servicio, monkeypatch)
    assert cola.manejador.aplicar.call_count == 3
    assert cola.fila["Intentos"] == 3 and cola.fila["Estado"] == "Aprobada"
    resultado = _recuperar(cola, servicio, monkeypatch)
    assert (resultado.modificados, resultado.errores) == (0, 1)


def test_reintentos_agotados_cierran_con_el_comprobante(cola, monkeypatch):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila["Intentos"] = 3
    cola.datos.comprobante = cola.fila["HashContenido"]
    resultado = _recuperar(cola, servicio, monkeypatch)
    assert resultado.modificados == 1 and cola.fila["Estado"] == "Ejecutada"
    cola.manejador.aplicar.assert_not_called()


def test_recuperacion_supera_el_error_transitorio(cola, monkeypatch):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.manejador.aplicar.side_effect = problema(503, "CONTABILIDAD_OCUPADA", "m")
    primera = _recuperar(cola, servicio, monkeypatch)
    assert (primera.modificados, primera.errores) == (0, 1)
    assert cola.fila["Estado"] == "Aprobada" and cola.fila["Intentos"] == 1
    cola.manejador.aplicar.side_effect = None
    segunda = _recuperar(cola, servicio, monkeypatch)
    assert (segunda.modificados, segunda.errores) == (1, 0)
    assert cola.fila["Estado"] == "Ejecutada"
    assert cola.manejador.aplicar.call_count == 2


def test_recuperacion_con_rechazo_definitivo_no_reintenta(cola, monkeypatch):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.manejador.aplicar.side_effect = problema(
        422, "LIMITE_INSTITUCIONAL_EXCEDIDO", "Supera el limite vigente."
    )
    resultado = _recuperar(cola, servicio, monkeypatch)
    assert resultado.errores == 1
    assert cola.fila["Estado"] == "Fallida"
    assert cola.fila["CodigoError"] == "LIMITE_INSTITUCIONAL_EXCEDIDO"
    assert cola.fila["Intentos"] == 0
    (evento,) = cola.datos.eventos
    assert evento["comentario"] == "Supera el limite vigente."
    siguiente = _recuperar(cola, servicio, monkeypatch)
    assert (siguiente.procesados, siguiente.errores) == (0, 0)
    cola.manejador.aplicar.assert_called_once()


def test_reintentos_agotados_con_resultado_incierto_no_cierran(cola, monkeypatch):
    # Comprobante distinto al contenido aprobado: no se aplica ni se cierra.
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila.update(Intentos=3, CodigoError="SERVICIO_OCUPADO")
    cola.datos.comprobante = bytes(32)
    resultado = _recuperar(cola, servicio, monkeypatch)
    assert (resultado.modificados, resultado.errores) == (0, 1)
    assert cola.fila["Estado"] == "Aprobada"
    # Se conserva el motivo original de los reintentos.
    assert cola.fila["CodigoError"] == "SERVICIO_OCUPADO"
    assert cola.datos.eventos == [] and cola.datos.auditoria == []
    cola.manejador.aplicar.assert_not_called()


def test_recuperacion_con_comprobante_no_duplica_la_aplicacion(cola, monkeypatch):
    # Fallo despues del commit destino: el comprobante ya existe.
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila.update(Intentos=1, CodigoError=FALLO_BD)
    cola.datos.comprobante = cola.fila["HashContenido"]
    resultado = _recuperar(cola, servicio, monkeypatch)
    assert resultado.modificados == 1 and cola.fila["Estado"] == "Ejecutada"
    assert _recuperar(cola, servicio, monkeypatch).procesados == 0
    cola.manejador.aplicar.assert_not_called()


def test_maximo_intentos_sin_catalogo_usa_el_tope(monkeypatch):
    def fallar(*_):
        raise SQLAlchemyError("sin tabla")

    monkeypatch.setattr(tareas.general, "valor", fallar)
    assert tareas.maximo_intentos(MagicMock()) == tareas.INTENTOS_PREDETERMINADOS


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [(5, 5), (0, 10), (True, 10), ("x", 10), (None, 10)],
)
def test_maximo_intentos_parametrizable(monkeypatch, valor, esperado):
    servicio = MagicMock()

    def leer(*_):
        if valor is None:
            raise problema(404, "PARAMETRO_NO_ENCONTRADO", "m")
        return valor

    monkeypatch.setattr(tareas.general, "valor", leer)
    assert tareas.maximo_intentos(servicio) == esperado


# --------------------------------------------------------------------------- #
# Resolucion administrativa
# --------------------------------------------------------------------------- #


def test_resolucion_administrativa_autorizada_y_auditada(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila.update(Intentos=10, CodigoError="SERVICIO_OCUPADO")
    resultado = servicio.cerrar_fallida(
        ADMINISTRADOR, 5, "  El cliente desistió  ", CONTEXTO
    )
    assert resultado == {"idSolicitud": 5, "estado": "Fallida"}
    assert cola.fila["Estado"] == "Fallida"
    assert cola.fila["CodigoError"] == "SERVICIO_OCUPADO"
    (evento,) = cola.datos.eventos
    assert evento["sujeto"] == ADMINISTRADOR.sujeto
    assert evento["comentario"] == "El cliente desistió"
    (auditoria,) = cola.datos.auditoria
    assert '"resolucion":"Administrativa"' in auditoria["contenido"]
    assert "desisti" not in auditoria["contenido"]
    cola.manejador.aplicar.assert_not_called()


@pytest.mark.parametrize(
    ("actor", "comentario", "estado", "codigo"),
    [
        (SOLICITANTE, "motivo", 403, "SIN_PERMISO"),
        (replace(ADMINISTRADOR, permisos=frozenset()), "motivo", 403, "SIN_PERMISO"),
        (ADMINISTRADOR, "   ", 422, "COMENTARIO_REQUERIDO"),
    ],
)
def test_resolucion_administrativa_rechazada(cola, actor, comentario, estado, codigo):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila["Intentos"] = 4
    with pytest.raises(HTTPException) as error:
        servicio.cerrar_fallida(actor, 5, comentario, CONTEXTO)
    assert (error.value.status_code, causa(error.value)[0]) == (estado, codigo)
    assert cola.fila["Estado"] == "Aprobada" and cola.datos.eventos == []


def test_resolucion_administrativa_fuera_de_alcance(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila["Intentos"] = 4
    with pytest.raises(HTTPException):
        servicio.cerrar_fallida(
            replace(ADMINISTRADOR, agencias=("002",)), 5, "motivo", CONTEXTO
        )
    assert cola.fila["Estado"] == "Aprobada"


@pytest.mark.parametrize(
    ("preparar", "codigo"),
    [
        ({"Estado": "Ejecutada", "Intentos": 1}, "SOLICITUD_NO_PENDIENTE"),
        ({"Intentos": 0}, "APLICACION_SIN_FALLOS"),
    ],
)
def test_resolucion_administrativa_solo_para_aprobadas_con_fallos(
    cola, preparar, codigo
):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila.update(preparar)
    with pytest.raises(HTTPException, match=codigo):
        servicio.cerrar_fallida(ADMINISTRADOR, 5, "motivo", CONTEXTO)


def test_resolucion_administrativa_no_cierra_lo_aplicado(cola):
    servicio = cola.servicio(aplicar_diferido=True)
    cola.fila["Intentos"] = 2
    cola.datos.comprobante = cola.fila["HashContenido"]
    with pytest.raises(HTTPException, match="APROBACION_APLICADA"):
        servicio.cerrar_fallida(ADMINISTRADOR, 5, "motivo", CONTEXTO)
    assert cola.fila["Estado"] == "Aprobada"


def test_resolucion_administrativa_no_cierra_lo_incierto(cola):
    servicio = cola.servicio(
        aplicar_diferido=True, confirmar_sin_efecto=lambda *_: False
    )
    cola.fila["Intentos"] = 2
    with pytest.raises(HTTPException, match="RESULTADO_INCIERTO"):
        servicio.cerrar_fallida(ADMINISTRADOR, 5, "motivo", CONTEXTO)
    assert cola.fila["Estado"] == "Aprobada"


def test_confirmacion_externa_que_falla_es_incierta(cola):
    def falla(*_):
        raise problema(503, "WORKOS_NO_DISPONIBLE", "m")

    servicio = cola.servicio(aplicar_diferido=True, confirmar_sin_efecto=falla)
    cola.fila["Intentos"] = 2
    with pytest.raises(HTTPException, match="RESULTADO_INCIERTO"):
        servicio.cerrar_fallida(ADMINISTRADOR, 5, "motivo", CONTEXTO)
