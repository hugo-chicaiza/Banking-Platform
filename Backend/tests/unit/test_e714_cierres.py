"""Fallos y comprobantes del corte y del cierre interbancario sin dependencias externas."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import cast
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones import router as aprobaciones_router
from app.modules.aprobaciones import scheduler, tareas
from app.modules.aprobaciones.identidad import Actor
from app.modules.interbancarias import finanzas, lotes, resultados, seguimiento
from app.modules.interbancarias import router as api
from app.modules.interbancarias.contratos import (
    CorteLote,
    ResultadoAceptado,
    ResultadoOrden,
)

ACTOR = Actor("operador", "org", None, 8, ("SUPERVISOR",), lotes.OPERAR, ("001",))
CICLO = scheduler.ciclo
CORTE = datetime(2026, 12, 12, 9, tzinfo=lotes.ECUADOR)
DIA = {"id_fecha_contable": 3, "es_dia_contable": True, "fecha": CORTE.date()}
META = {
    "IdLote": 12,
    "IdAgencia": "001",
    "FechaCorte": seguimiento.utc(CORTE.replace(tzinfo=None)),
    "VersionFormato": "TIB-SIM-1",
    "Cantidad": 1,
    "MontoTotal": Decimal(5),
    "HashArchivo": bytes(32),
    "Archivo": b"archivo original",
    "IdFechaContable": 3,
}
ORDEN = {
    "IdOrden": 7,
    "IdOrganizacion": "org",
    "IdAgencia": "001",
    "Principal": Decimal(5),
    "Estado": "Enviada",
    "FechaAlta": CORTE.date(),
    "Comision": Decimal(1),
    "Impuesto": Decimal(0),
}
RESULTADO = {
    "IdOrden": 7,
    "IdAgencia": "001",
    "Estado": "Pendiente",
    "Intentos": 0,
    "Clave": "clave",
    "Resultado": "Rechazada",
    "Referencia": None,
    "Motivo": "QA",
    "Actor": "operador",
    "IdActor": 8,
    "Correlacion": str(uuid4()),
}


def filas(*items):
    respuesta = Mock()
    respuesta.mappings.return_value.all.return_value = list(items)
    respuesta.mappings.return_value.one_or_none.return_value = (
        items[0] if items else None
    )
    if len(items) == 1:
        respuesta.mappings.return_value.one.return_value = items[0]
    return respuesta


@pytest.fixture
def conexion_corte(monkeypatch):
    monkeypatch.setattr(
        lotes.nucleo, "reloj", lambda _: CORTE.replace(hour=10, tzinfo=None)
    )
    monkeypatch.setattr(lotes.general, "verificar_funcion", Mock())
    monkeypatch.setattr(lotes.contabilidad, "obtener_por_fecha", lambda *_: DIA)
    monkeypatch.setattr(lotes, "cortes", lambda *_: {time(9)})
    conn = Mock()
    conn.scalar.side_effect = [0, None]
    return conn


def test_lote_publica_los_bytes_serializados_y_descarga_el_original(conexion_corte):
    conn = conexion_corte
    orden = {c: "texto" for c, _ in lotes.COLUMNAS} | {
        "IdOrden": 7,
        "Principal": Decimal(5),
    }
    archivo = lotes.serializar([orden])
    cambiado = Mock(rowcount=1)
    conn.execute.side_effect = [
        filas(),
        filas(orden),
        filas(META | {"Archivo": archivo}),
        cambiado,
        Mock(),
        Mock(),
    ]
    meta = lotes.generar(conn, ACTOR, "001", "clave", CORTE)
    assert (meta.id_lote, meta.cantidad, meta.monto_total) == (12, 1, Decimal(5))
    datos_lote = conn.execute.call_args_list[2].args[1]
    assert datos_lote["archivo"] == archivo and datos_lote["total"] == Decimal(5)
    datos_miembros = conn.execute.call_args_list[3].args[1]
    assert datos_miembros["ordenes"] == [7] and datos_miembros["id"] == 12
    assert conn.execute.call_args.args[1]["evento"] == "TIB_LOTE_GENERADO"

    conn.reset_mock(side_effect=True)
    conn.execute.side_effect = [filas(META), Mock()]
    assert lotes.descargar(conn, ACTOR, "001", 12) == (meta, b"archivo original")
    assert conn.execute.call_args.args[1]["evento"] == "TIB_LOTE_DESCARGADO"


def test_misma_clave_recupera_antes_de_admision_y_distinto_corte_es_conflicto(
    conexion_corte,
):
    conn = conexion_corte
    conn.scalar.side_effect = [0, 0]
    conn.execute.side_effect = [filas(META), filas(META)]
    assert lotes.generar(conn, ACTOR, "001", "clave", CORTE).id_lote == 12
    cast(Mock, lotes.general.verificar_funcion).assert_not_called()
    with pytest.raises(HTTPException) as error:
        lotes.generar(conn, ACTOR, "001", "clave", CORTE.replace(minute=30))
    assert error.value.status_code == 409


@pytest.mark.parametrize("motivo", ["sin_bloqueo", "futuro", "vacio", "ya_generado"])
def test_corte_no_crea_lote_en_conflicto(conexion_corte, motivo):
    conn = conexion_corte
    conn.scalar.side_effect = [
        -1 if motivo == "sin_bloqueo" else 0,
        12 if motivo == "ya_generado" else None,
    ]
    conn.execute.side_effect = [filas(), filas()]
    corte = CORTE.replace(hour=11) if motivo == "futuro" else CORTE
    with pytest.raises(HTTPException) as error:
        lotes.generar(conn, ACTOR, "001", "clave", corte)
    assert error.value.status_code == 409
    assert all(
        "INSERT" not in str(llamada.args[0]) for llamada in conn.execute.call_args_list
    )


@pytest.fixture
def resultado_db(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(resultados.ordenes, "buscar_orden", Mock(return_value=ORDEN))
    monkeypatch.setattr(resultados.ordenes, "_evento", Mock())
    monkeypatch.setattr(resultados.ordenes, "_transicion", Mock())
    monkeypatch.setattr(resultados.ordenes, "_efecto", Mock())
    monkeypatch.setattr(resultados.ordenes, "compensar", Mock())
    return conn


def test_reactivar_con_la_misma_decision_y_registrar_agotamiento(
    resultado_db, monkeypatch
):
    conn = resultado_db
    agotado = RESULTADO | {"Estado": "Revision", "Intentos": 8}
    monkeypatch.setattr(resultados, "obtener", Mock(return_value=agotado))
    solicitud = ResultadoOrden(resultado="Rechazada", motivo="QA")
    respuesta = resultados.solicitar(conn, ACTOR, "001", 7, "clave", solicitud)
    assert respuesta.estado == "Pendiente"
    assert "Intentos=0" in str(conn.execute.call_args.args[0])
    assert (
        cast(Mock, resultados.ordenes._evento).call_args.args[4]
        == "TIB_RESULTADO_REACTIVADO"
    )
    with pytest.raises(HTTPException) as error:
        resultados.solicitar(conn, ACTOR, "001", 7, "clave-nueva", solicitud)
    assert error.value.status_code == 409

    cast(Mock, resultados.obtener).return_value = RESULTADO | {"Intentos": 7}
    resultados.registrar_fallo(
        conn, "org", RESULTADO | {"Intentos": 7}, RuntimeError("no divulgar")
    )
    datos = conn.execute.call_args.args[1]
    assert datos["estado"] == "Revision" and datos["intentos"] == 8
    assert datos["codigo"] == "RuntimeError" and "no divulgar" not in str(datos)


def test_rechazo_recupera_principal_y_registra_revision_del_cobro(
    resultado_db, monkeypatch
):
    monkeypatch.setattr(resultados, "obtener", Mock(return_value=RESULTADO))
    assert resultados.aplicar(resultado_db, "org", RESULTADO)
    argumentos = cast(Mock, resultados.ordenes.compensar).call_args.args
    assert argumentos[2] == "Rechazada" and argumentos[-2:] == ("Enviada", "QA")
    assert (
        cast(Mock, resultados.ordenes._evento).call_args.args[4]
        == "TIB_COBRO_HISTORICO_REVISION"
    )
    assert "Estado='Hecho'" in str(resultado_db.execute.call_args.args[0])
    cast(Mock, resultados.obtener).return_value = RESULTADO | {"Estado": "Hecho"}
    assert not resultados.aplicar(resultado_db, "org", RESULTADO)


@pytest.mark.parametrize("neto", [-5, -4])
def test_i02_exige_liquidar_el_auxiliar_del_asiento_original(
    resultado_db, monkeypatch, neto
):
    conn = resultado_db
    conn.scalar.side_effect = [Decimal(5), Decimal(neto)]
    conn.execute.return_value = filas(
        {
            "CodigoTipo": "QA",
            "CodigoCanal": "QA",
            "CodigoPlantilla": "QA_I02",
            "IdCanal": 2,
        }
    )
    monkeypatch.setattr(resultados.auxiliar, "cuenta", Mock(return_value=42))
    fecha = finanzas.FechaOperacion(CORTE.replace(tzinfo=None), 3, CORTE.date())
    monkeypatch.setattr(finanzas, "fecha_operacion", Mock(return_value=fecha))
    asiento = Mock(return_value=12)
    monkeypatch.setattr(resultados, "generar_asiento", asiento)
    if neto == -5:
        resultados.liquidar(conn, ORDEN, RESULTADO)
        assert cast(Mock, resultados.ordenes._efecto).call_args.args[5:9] == (
            "I02",
            3,
            None,
            12,
        )
        assert (
            cast(Mock, resultados.ordenes._transicion).call_args.args[2] == "Confirmada"
        )
    else:
        with pytest.raises(HTTPException):
            resultados.liquidar(conn, ORDEN, RESULTADO)
        cast(Mock, resultados.ordenes._transicion).assert_not_called()
    assert asiento.call_args.args[1].importes == {"PRINCIPAL": Decimal(5)}


def test_conciliacion_persiste_los_dos_totales_sin_ajustarlos(monkeypatch):
    conn = Mock()
    conn.scalar.side_effect = [3, None, Decimal(9)]
    conn.execute.side_effect = [filas({"Cantidad": 2, "Total": Decimal(10)}), Mock()]
    monkeypatch.setattr(seguimiento.auxiliar, "cuenta", Mock(return_value=42))
    assert seguimiento.conciliar(conn, "org", "001", date(2026, 12, 12)) == -1
    datos = conn.execute.call_args.args[1]
    assert datos["ordenes"] == 10 and datos["saldo"] == 9 and datos["aux"] == 42
    assert datos["dia"] == 3 and datos["fecha"] == CORTE.date()
    conn.scalar.side_effect = [3, Decimal(-1)]
    conn.execute.reset_mock()
    assert seguimiento.conciliar(conn, "org", "001", CORTE.date()) == -1
    conn.execute.assert_not_called()


def test_descarga_preserva_bytes_y_metadatos_de_seguridad(monkeypatch):
    cola = MagicMock()
    usuario = Mock()
    usuario.agencia.return_value = "001"
    metadata = lotes.formatear(META)
    descarga = Mock(return_value=(metadata, META["Archivo"]))
    monkeypatch.setattr(lotes, "descargar", descarga)
    respuesta = api.archivo_lote(12, usuario, ACTOR, cola)
    assert respuesta.body == META["Archivo"]
    assert respuesta.headers["X-Content-SHA256"] == metadata.sha256
    assert respuesta.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert respuesta.headers["X-Content-Type-Options"] == "nosniff"
    assert descarga.call_args.args[1:] == (ACTOR, "001", 12)

    generador = Mock(return_value=metadata)
    monkeypatch.setattr(lotes, "generar", generador)
    assert (
        api.generar_lote(CorteLote(corte=CORTE), usuario, ACTOR, cola, "clave")
        == metadata
    )
    assert generador.call_args.args[1:] == (ACTOR, "001", "clave", CORTE)
    solicitud = ResultadoOrden(resultado="Rechazada", motivo="QA")
    acepta = ResultadoAceptado(id_orden=7, estado="Pendiente")
    solicitar = Mock(return_value=acepta)
    monkeypatch.setattr(resultados, "solicitar", solicitar)
    assert api.resultado_orden(7, solicitud, usuario, ACTOR, cola, "clave") == acepta
    assert solicitar.call_args.args[1:] == (ACTOR, "001", 7, "clave", solicitud)


@pytest.mark.asyncio
async def test_scheduler_dispara_tareas_tib_aunque_otra_falle(monkeypatch):
    reloj = iter([None, StopAsyncIteration])
    monkeypatch.setattr(scheduler.asyncio, "sleep", AsyncMock(side_effect=reloj))
    monkeypatch.setattr(scheduler, "get_organizacion_id", lambda: "org")
    cola = object()
    monkeypatch.setattr(aprobaciones_router, "servicio", lambda: cola)
    inicial = Mock(side_effect=RuntimeError("fallo anterior"))
    monkeypatch.setattr(scheduler, "ejecutar", inicial)
    ejecutadas = []

    def procesar(servicio, org, codigo):
        assert servicio is cola and org == "org"
        ejecutadas.append(codigo)
        if codigo == "TIB_RESULTADOS":
            raise RuntimeError("fallo aislado")

    monkeypatch.setattr(scheduler, "recuperar_interbancarias_si_instalada", procesar)
    with pytest.raises(StopAsyncIteration):
        await CICLO()
    assert set(ejecutadas) == tareas.TAREAS_TIB


def test_registro_de_tarea_impide_programar_un_trabajo_inactivo(monkeypatch):
    seguridad = MagicMock()
    conn = seguridad.connect.return_value.__enter__.return_value
    conn.scalar.side_effect = [None, 42, None, 42, 1]
    cola = MagicMock(seguridad=seguridad)
    ejecutar = Mock()
    monkeypatch.setattr(tareas, "ejecutar", ejecutar)
    tareas.recuperar_interbancarias_si_instalada(cola, "org", "TIB_RESULTADOS")
    tareas.recuperar_interbancarias_si_instalada(cola, "org", "TIB_RESULTADOS")
    ejecutar.assert_not_called()
    tareas.recuperar_interbancarias_si_instalada(cola, "org", "TIB_RESULTADOS")
    ejecutar.assert_called_once_with(cola, "org", "TIB_RESULTADOS")
