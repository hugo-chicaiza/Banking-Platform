from dataclasses import replace
from datetime import date
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones import identidad
from app.modules.aprobaciones import router as rutas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.registro import Objetivo, Registro
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import aprobacion_monetaria as modulo
from app.modules.caja import router as rutas_caja
from app.modules.caja import service
from app.modules.caja.schemas import RetiroVentanilla
from tests.caja_contexto import usuario

ORG = "org_prueba"
CAJERO = replace(usuario("CAJERO"), id_organizacion=ORG)
ACTOR = identidad.Actor(
    CAJERO.id_usuario, ORG, "Cajero", 7, ("CAJERO",), frozenset(), ("001",)
)
DATOS = RetiroVentanilla.model_validate(
    {
        "idCuenta": 44,
        "idClientePresentante": 6,
        "monto": "20",
        "registroUnico": "CAJ000000001",
    }
)


def test_solicita_con_el_cajero_y_la_conexion_que_bloqueo_jornada(monkeypatch):
    conn = MagicMock()
    cola = Mock()
    cola.solicitar.return_value = 12
    monkeypatch.setattr(rutas, "servicio", lambda: cola)
    monkeypatch.setattr(rutas, "actual", lambda usuario: ACTOR)
    with pytest.raises(modulo.Pendiente) as pendiente:
        modulo.solicitar(
            conn, CAJERO, 5, DATOS, "Retiro", 7, "001", date(2026, 12, 1), "127.0.0.1"
        )
    assert pendiente.value.respuesta.id_solicitud == 12
    assert cola.solicitar.call_args.kwargs["conexion_objetivo"] is conn
    objetivo, cuerpo = cola.solicitar.call_args.args[2:4]
    plan = modulo.Monetaria().preparar(conn, objetivo, cuerpo, date(2026, 12, 1))
    assert plan.despues == {
        "tipo": "Retiro",
        "idCuenta": 44,
        "monto": "20.00",
        "idJornada": 5,
    }
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        modulo.solicitar(
            conn, CAJERO, 5, DATOS, "Retiro", 8, "001", date(2026, 12, 1), ""
        )


def test_reutiliza_pendiente_solamente_para_igual_peticion_y_cajero(monkeypatch):
    cola = MagicMock()
    monkeypatch.setattr(rutas, "servicio", lambda: cola)
    abrir = cola.seguridad.connect.return_value.__enter__.return_value
    elegir = abrir.execute.return_value.mappings.return_value.first
    elegir.return_value = None
    modulo.recuperar_pendiente(CAJERO, 5, DATOS, "Retiro", 7, "001")
    congelado = congelar({"cambio": modulo._contenido(CAJERO, DATOS, "Retiro", 7, "")})
    elegir.return_value = {
        "IdSolicitud": 15,
        "IdObjetivo": "5:CAJ000000001",
        "IdAgencia": "001",
        "Contenido": congelado.texto,
        "HashContenido": congelado.huella,
        "SolicitadoPor": CAJERO.id_usuario,
    }
    with pytest.raises(modulo.Pendiente) as pendiente:
        modulo.recuperar_pendiente(CAJERO, 5, DATOS, "Retiro", 7, "001")
    assert pendiente.value.respuesta.id_solicitud == 15
    with pytest.raises(HTTPException, match="REGISTRO_UNICO_REUTILIZADO"):
        modulo.recuperar_pendiente(CAJERO, 6, DATOS, "Retiro", 7, "001")
    abrir.execute.return_value.scalar.return_value = 1
    with pytest.raises(HTTPException, match="SOLICITUDES_PENDIENTES"):
        modulo.verificar_sin_pendientes(ORG, 5)


def test_ejecutor_revalida_identidad_y_pasa_id_de_solicitud_al_nucleo(monkeypatch):
    conn = MagicMock()
    ejecutar = Mock()
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, organizacion: ACTOR)
    monkeypatch.setattr(service, "operacion_ventanilla", ejecutar)
    objetivo = Objetivo(modulo.TIPO_OBJETIVO, "5:CAJ000000001", "001")
    contenido = modulo._contenido(CAJERO, DATOS, "Retiro", 7, "")
    modulo.Monetaria().aplicar(conn, objetivo, contenido, CAJERO.id_usuario, 11)
    assert ejecutar.call_args.args[0] is conn
    assert ejecutar.call_args.args[3] == 5
    assert ejecutar.call_args.kwargs == {"id_solicitud_aprobada": 11}
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        modulo.Monetaria().aplicar(
            conn, objetivo, {**contenido, "cajero": 8}, CAJERO.id_usuario, 11
        )


def test_e0_guarda_plan_y_auditoria_bajo_el_bloqueo_de_ventanilla():
    seguridad, cooperativa, conn = MagicMock(), MagicMock(), MagicMock()
    seg = seguridad.begin.return_value.__enter__.return_value
    ejecutar = seg.execute.return_value
    ejecutar.mappings.return_value.first.return_value = {
        "BaseObjetivo": "cooperativa",
        "PermisoAprobacion": "caja:aprobar-monetaria",
        "RolesEjecucion": '["CAJERO"]',
    }
    ejecutar.scalar.return_value = None
    ejecutar.scalar_one.return_value = 21
    registro = Registro()
    registro.agregar(modulo.OPERACION)
    cola = Servicio(seguridad, cooperativa, registro)
    objetivo = Objetivo(modulo.TIPO_OBJETIVO, "5:CAJ000000001", "001")
    contenido = modulo._contenido(CAJERO, DATOS, "Retiro", 7, "")
    assert (
        cola.solicitar(
            ACTOR,
            modulo.CODIGO,
            objetivo,
            contenido,
            date(2026, 12, 1),
            ContextoAuditoria(),
            conexion_objetivo=conn,
        )
        == 21
    )
    cooperativa.begin.assert_not_called()
    sql = [str(llamada.args[0]) for llamada in seg.execute.call_args_list]
    assert any("INSERT Seguridad.SolicitudAprobacion" in comando for comando in sql)
    assert any("Auditoria.EventoPendiente" in comando for comando in sql)
    ejecutar.scalar.return_value = 21
    with pytest.raises(HTTPException, match="SOLICITUD_YA_PENDIENTE"):
        cola.solicitar(
            ACTOR,
            modulo.CODIGO,
            objetivo,
            contenido,
            date(2026, 12, 1),
            ContextoAuditoria(),
            conexion_objetivo=conn,
        )


def test_consulta_de_caja_preserva_alcance_y_tipo_del_objetivo(monkeypatch):
    detalle = Mock(codigo_transaccion=modulo.CODIGO, id_agencia="001")
    consultar = Mock(return_value=detalle)
    monkeypatch.setattr(rutas_caja.lecturas_aprobaciones, "detalle", consultar)
    assert rutas_caja.consultar_solicitud_monetaria(4, ACTOR, Mock(), CAJERO) is detalle
    otra_agencia = replace(CAJERO, id_agencia="002")
    with pytest.raises(HTTPException, match="SOLICITUD_NO_ENCONTRADA"):
        rutas_caja.consultar_solicitud_monetaria(4, ACTOR, Mock(), otra_agencia)
    detalle.codigo_transaccion = "PAR-EDITAR"
    with pytest.raises(HTTPException, match="SOLICITUD_NO_ENCONTRADA"):
        rutas_caja.consultar_solicitud_monetaria(4, ACTOR, Mock(), CAJERO)
