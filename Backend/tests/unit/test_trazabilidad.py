"""Herramienta común del traceId (app.core.trazabilidad)."""

import logging

from app.core import trazabilidad
from app.core.config.logs import trace_id_actual


def test_dentro_de_una_peticion_devuelve_el_trace_del_middleware():
    token = trace_id_actual.set("req-123")
    try:
        assert trazabilidad.trace_id() == "req-123"
    finally:
        trace_id_actual.reset(token)


def test_fuera_de_una_peticion_abre_uno_y_lo_mantiene():
    with trazabilidad.en_traza("tarea-1"):
        assert trazabilidad.trace_id() == "tarea-1"
    with trazabilidad.en_traza() as nuevo:
        assert trazabilidad.trace_id() == nuevo
        assert trazabilidad.trace_id() == nuevo
    assert trace_id_actual.get() != nuevo


def test_log_evento_una_linea_sin_campos_vacios(caplog):
    logger = logging.getLogger("prueba.trazabilidad")
    with caplog.at_level(logging.INFO, logger="prueba.trazabilidad"):
        trazabilidad.log_evento(
            logger, "PRUEBA", tipo=3, nota="dos palabras", vacio=None
        )
    assert caplog.messages == ["evento=PRUEBA tipo=3 nota=dos_palabras"]
