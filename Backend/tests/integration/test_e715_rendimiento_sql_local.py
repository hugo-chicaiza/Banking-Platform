"""Mide fases, consultas y bloqueo real sobre copias desechables. Nunca registra valores SQL."""

import json
import os
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event
from time import perf_counter

import pytest
from sqlalchemy import event, text

from app.modules.contabilidad import asientos
from app.modules.interbancarias import finanzas, recepcion
from app.modules.transacciones import nucleo, repository
from tests.integration.test_e715_sql_local import (
    APRUEBA,
    CSV,
    CTX,
    cuenta,
    estados,
    habilitar,
    presentar,
    publicar,
    saldo,
)
from tests.integration.test_e715_sql_local import (
    laboratorio as laboratorio_base,
)

laboratorio = laboratorio_base
pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1"
    or os.getenv("E7_TIB_RENDIMIENTO_LOCAL") != "1",
    reason="Medición explícita de volumen en SQL Server local",
)


@pytest.mark.parametrize("cantidad", [100, 500, 1000, 5000])
def test_perfil_de_lote_atomico(laboratorio, monkeypatch, cantidad):
    servicio, ahora = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: ahora)
    habilitar(servicio, "true")
    numero = str(930000 + cantidad)
    destino = cuenta(servicio, numero, "Activa")
    assert destino is not None
    inicio_creditos = Event()
    contender_listo = Event()
    termino_contendiente = Event()
    fase = ContextVar("fase", default="externa")
    conteos = Counter()
    tiempos: dict[str, float] = defaultdict(float)
    llamadas = Counter()

    @contextmanager
    def medir(nombre):
        token = fase.set(nombre)
        comienzo = perf_counter()
        llamadas[nombre] += 1
        try:
            yield
        finally:
            tiempos[nombre] += perf_counter() - comienzo
            fase.reset(token)

    def observar(_conn, _cursor, _stmt, _params, _ctx, muchos):
        conteos[fase.get()] += 1
        if muchos:
            conteos["ejecuciones_en_lote"] += 1

    def envolver(modulo, nombre, etapa, *, avisar=False):
        original = getattr(modulo, nombre)

        def medido(*args, **kwargs):
            with medir(etapa):
                valor = original(*args, **kwargs)
            if avisar:
                inicio_creditos.set()
            return valor

        monkeypatch.setattr(modulo, nombre, medido)

    envolver(recepcion, "cuentas", "cuentas")
    envolver(recepcion, "cuenta_contable", "capital")
    envolver(finanzas, "_lineas", "validar_plantilla")
    envolver(finanzas, "registrar", "credito", avisar=True)
    envolver(finanzas, "generar_asiento", "ac01")
    envolver(asientos.repository, "contabilizar_asiento", "contabilizar")

    def contender():
        assert inicio_creditos.wait(timeout=90)
        with servicio.cooperativa.begin() as conn:
            conn.exec_driver_sql("SET LOCK_TIMEOUT 900000")
            comienzo = perf_counter()
            contender_listo.set()
            with medir("peticion_concurrente"):
                assert repository.obtener_cuenta(conn, destino) is not None
            duracion = perf_counter() - comienzo
            termino_contendiente.set()
            return duracion

    def muestrear():
        assert contender_listo.wait(timeout=90)
        esperas = Counter()
        inicio = perf_counter()
        with servicio.cooperativa.connect() as conn:
            for _ in range(2400):
                registro = (
                    conn.execute(
                        text("""
                    SELECT r.wait_type
                    FROM sys.dm_exec_requests r
                    WHERE r.database_id=DB_ID() AND r.blocking_session_id<>0 AND r.wait_type IS NOT NULL
                    """)
                    )
                    .scalars()
                    .all()
                )
                esperas.update(registro)
                if termino_contendiente.wait(0.5):
                    break
        return {
            "esperas": dict(esperas),
            "muestreo_s": round(perf_counter() - inicio, 2),
        }

    lote_bytes = CSV + b"".join(
        f"{numero},1.00,QA,PERF-{cantidad}-{i}\r\n".encode() for i in range(cantidad)
    )
    event.listen(servicio.cooperativa, "before_cursor_execute", observar)
    event.listen(servicio.seguridad, "before_cursor_execute", observar)
    try:
        with medir("recepcion"):
            id_lote = presentar(servicio, lote_bytes)
        with medir("publicacion"):
            id_solicitud = publicar(servicio, id_lote)
        with ThreadPoolExecutor(2) as pool:
            peticion = pool.submit(contender)
            muestreo = pool.submit(muestrear)
            with medir("aprobacion_aplicacion"):
                servicio.aprobar(APRUEBA, id_solicitud, None, CTX)
            bloqueo = peticion.result()
            esperas = muestreo.result()
    finally:
        event.remove(servicio.cooperativa, "before_cursor_execute", observar)
        event.remove(servicio.seguridad, "before_cursor_execute", observar)
    assert estados(servicio, id_lote) == ["Aplicada"] * cantidad
    assert saldo(servicio, destino) == 100 + cantidad
    assert llamadas["ac01"] == cantidad
    print(
        "E715_PERFIL "
        + json.dumps(
            {
                "lineas": cantidad,
                "bloqueo_s": round(bloqueo, 3),
                "tiempos_s": {k: round(v, 3) for k, v in tiempos.items()},
                "consultas": {k: v for k, v in conteos.items() if k != "externa"},
                "llamadas": llamadas,
                **esperas,
            },
            sort_keys=True,
        )
    )
