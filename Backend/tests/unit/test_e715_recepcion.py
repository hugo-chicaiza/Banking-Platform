"""Invariantes de recepción, ejecución y cierre ante fallos."""

import hashlib
import json
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo
from app.modules.contabilidad.asientos import ErrorContable
from app.modules.interbancarias import archivo_recibido as archivo
from app.modules.interbancarias import finanzas, recepcion
from app.modules.interbancarias.aprobaciones import Recepcion
from app.modules.interbancarias.configuracion import Configuracion
from app.modules.interbancarias.correlacion import Decision
from app.modules.interbancarias.modelos import Intencion
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.interbancarias.trabajos import Trabajo

HOY = date(2026, 12, 12)
ACTOR = Actor("prepara", "org", None, 5, ("SUPERVISOR",), recepcion.LECTURA, ("001",))
CFG = {
    "I04": Configuracion("QA_C", "SIS", 4, "I04"),
    "I05": Configuracion("QA_T", "SIS", 4, "I05"),
}
BYTES = archivo.generar_individual("12345", Decimal(8), "QA", "ref-01")
ARCHIVO_SHA = hashlib.sha256(BYTES).digest()


def resultado(*filas, escalar=None):
    r = MagicMock()
    r.mappings.return_value.first.return_value = filas[0] if filas else None
    r.mappings.return_value.one_or_none.return_value = filas[0] if filas else None
    r.mappings.return_value.all.return_value = list(filas)
    r.scalar_one.return_value = escalar
    r.scalars.return_value = iter(filas)
    return r


@pytest.fixture
def preparacion(monkeypatch):
    conn = Mock()
    conn.scalar.return_value = 0
    monkeypatch.setattr(recepcion.nucleo, "reloj", lambda _: datetime(2026, 12, 12, 12))
    monkeypatch.setattr(recepcion.nucleo, "fecha_contable", lambda *_: 4)
    monkeypatch.setattr(
        recepcion.contabilidad, "obtener_por_id", lambda *_: {"fecha": HOY}
    )
    monkeypatch.setattr(recepcion, "verificar_funcion", Mock())
    monkeypatch.setattr(archivo, "valor", lambda *_: 100)
    monkeypatch.setattr(recepcion, "catalogo", lambda *_: CFG)
    encolar = Mock()
    monkeypatch.setattr(recepcion.trabajos, "encolar", encolar)
    return conn, encolar


@pytest.mark.parametrize("duplicada", [True, False])
def test_presentar_congela_el_csv_y_solo_envia_huellas_y_configuracion(
    preparacion, duplicada
):
    conn, encolar = preparacion
    conn.execute.side_effect = [
        resultado(),
        resultado(*(["REF-01"] if duplicada else [])),
        resultado(),
        resultado(escalar=14),
        resultado(),
        resultado(),
    ]
    assert recepcion.presentar(conn, ACTOR, "001", "clave", BYTES) == 14
    datos_lote = conn.execute.call_args_list[3].args[1]
    assert datos_lote["archivo"] == BYTES and datos_lote["hash"] == ARCHIVO_SHA
    assert datos_lote["estado"] == ("Rechazado" if duplicada else "Pendiente")
    [linea] = conn.execute.call_args_list[4].args[1]
    assert linea["Estado"] == ("Rechazada" if duplicada else "Pendiente")
    if duplicada:
        encolar.assert_not_called()
    else:
        _, intencion, tipo = encolar.call_args.args
        assert (
            tipo == "Publicar" and intencion.contenido["archivo"] == ARCHIVO_SHA.hex()
        )
        assert "ordenante" not in intencion.contenido and "12345" not in str(
            intencion.contenido
        )


def test_repeticion_y_conflicto_no_generan_lotes_o_trabajos(preparacion):
    conn, encolar = preparacion
    fila = {
        "IdLote": 14,
        "IdAgencia": "001",
        "Clave": "clave",
        "HashArchivo": ARCHIVO_SHA,
        "CreadoPor": ACTOR.sujeto,
    }
    conn.execute.side_effect = [resultado(fila), resultado(fila)]
    assert recepcion.presentar(conn, ACTOR, "001", "clave", BYTES) == 14
    with pytest.raises(HTTPException) as error:
        recepcion.presentar(conn, ACTOR, "001", "otra-clave", BYTES)
    assert error.value.status_code == 409
    encolar.assert_not_called()
    conn.scalar.return_value = -1
    with pytest.raises(HTTPException) as error:
        recepcion.presentar(conn, ACTOR, "001", "clave", BYTES)
    assert error.value.status_code == 409


def test_catalogo_detiene_canal_ajeno_o_movimiento_sin_saldo(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(recepcion.configuracion, "cargar", Mock(return_value=CFG))
    canal = Mock()
    monkeypatch.setattr(recepcion, "configuracion_canal", canal)
    efectivo = Mock(return_value={"Naturaleza": "C", "AfectaSaldo": True})
    monkeypatch.setattr(recepcion.nucleo, "tipo_configurado", efectivo)
    monkeypatch.setattr(finanzas, "_lineas", Mock())
    assert recepcion.catalogo(conn, "org", "001", HOY) == CFG
    assert canal.call_count == 2
    efectivo.return_value = {"Naturaleza": "C", "AfectaSaldo": False}
    with pytest.raises(HTTPException):
        recepcion.catalogo(conn, "org", "001", HOY)
    monkeypatch.setattr(
        recepcion.configuracion,
        "cargar",
        lambda *_: CFG | {"I05": replace(CFG["I05"], canal="VENT")},
    )
    with pytest.raises(HTTPException):
        recepcion.catalogo(conn, "org", "001", HOY)


@pytest.fixture
def aplicacion(monkeypatch):
    conn = Mock()
    filas = [
        {
            "IdRecibida": 17,
            "NumeroLinea": 1,
            "CuentaDestino": "12345",
            "Monto": Decimal(8),
            "Ordenante": "QA",
            "Referencia": "REF-01",
            "Validacion": "CUENTA_ELEGIBLE",
            "Estado": "Pendiente",
        },
        {
            "IdRecibida": 18,
            "NumeroLinea": 2,
            "CuentaDestino": "67890",
            "Monto": Decimal(3),
            "Ordenante": "QA",
            "Referencia": "REF-02",
            "Validacion": "CUENTA_ELEGIBLE",
            "Estado": "Pendiente",
        },
    ]
    firma = recepcion.huella(filas)
    lote = {
        "Estado": "Pendiente",
        "HuellaValidacion": firma,
        "HashArchivo": ARCHIVO_SHA,
        "Cantidad": 2,
        "MontoTotal": Decimal(11),
        "IdAgencia": "001",
        "IdOrganizacion": "org",
        "IdLote": 14,
        "CreadoPor": "prepara",
        "IdFechaContable": 4,
    }
    datos = {
        "org": "org",
        "archivo": ARCHIVO_SHA.hex(),
        "huella": firma.hex(),
        "id_actor": 5,
        "configuracion": {key: asdict(cfg) for key, cfg in CFG.items()},
    }
    monkeypatch.setattr(
        finanzas,
        "fecha_operacion",
        lambda _: finanzas.FechaOperacion(datetime(2026, 12, 12), 4, HOY),
    )
    # La segunda cuenta era elegible durante la carga y cerró antes de la aplicación.
    conn.execute.side_effect = [
        resultado(
            {"NumeroCuenta": "12345", "IdCuenta": 8, "IdSubProducto": 6},
            {"NumeroCuenta": "67890", "IdCuenta": 9, "IdSubProducto": 6},
        ),
        resultado(),
        resultado(),
        resultado(),
        resultado(),
        resultado(),
    ]
    monkeypatch.setattr(
        recepcion,
        "cuenta_operable",
        lambda _conn, id_, *_args: (
            (True, []) if id_ == 8 else (False, ["CUENTA_NO_ACTIVA"])
        ),
    )
    monkeypatch.setattr(recepcion, "cuenta_contable", lambda *_: 44)
    conn.exec_driver_sql.return_value.scalar_one.return_value = 2
    monkeypatch.setattr(finanzas, "contexto_registro", Mock(return_value=object()))
    monkeypatch.setattr(finanzas, "bloquear_numeracion", Mock(return_value=True))
    acreditar = Mock(return_value=(111, 81))
    transito = Mock(return_value=82)
    monkeypatch.setattr(finanzas, "registrar", acreditar)
    monkeypatch.setattr(recepcion, "generar_asiento", transito)
    return conn, lote, filas, datos, acreditar, transito


def test_aplica_ac01_con_revalidacion_y_enlaza_el_lote(aplicacion):
    conn, lote, filas, datos, acreditar, transito = aplicacion
    recepcion.aplicar(conn, lote, filas, 5, 41, datos)
    assert acreditar.call_args.kwargs["cuenta"] == 8
    assert acreditar.call_args.kwargs["evento"] == "TIB:E:17:I04"
    assert transito.call_args.args[1].clave_evento == "TIB:E:18:I05"
    efectos = json.loads(conn.execute.call_args_list[1].args[1]["efectos"])
    assert [(e["estado"], e["tx"]) for e in efectos] == [
        ("Aplicada", 111),
        ("EnTransito", None),
    ]
    assert efectos[1]["motivo"] == "CUENTA_NO_ACTIVA"
    assert conn.execute.call_args_list[-2].args[1]["solicitud"] == 41


def test_fallo_contable_y_cambio_de_huella_no_marcan_efectos(aplicacion):
    conn, lote, filas, datos, acreditar, transito = aplicacion
    transito.side_effect = ErrorContable("QA")
    with pytest.raises(HTTPException) as error:
        recepcion.aplicar(conn, lote, filas, 5, 41, datos)
    assert error.value.status_code == 503
    assert conn.execute.call_count == 1
    acreditar.reset_mock()
    filas[0]["Referencia"] = "CAMBIO"
    with pytest.raises(HTTPException) as error:
        recepcion.aplicar(conn, lote, filas, 5, 41, datos)
    assert error.value.status_code == 409
    acreditar.assert_not_called()


@pytest.mark.parametrize(
    ("estado", "resuelto"),
    [("Cancelada", "Hecho"), ("Rechazada", "Hecho"), ("Fallida", "Revision")],
)
def test_observador_preserva_fallos_y_libera_solo_decisiones_confirmadas(
    monkeypatch, estado, resuelto
):
    conn = Mock()
    conn.execute.side_effect = [
        resultado({"Estado": "Pendiente", "IdFechaContable": 4}),
        resultado(),
        resultado(),
        resultado(),
    ]
    resolver = Mock()
    monkeypatch.setattr(recepcion.trabajos, "resolver", resolver)
    intencion = Intencion(
        "org",
        "001",
        uuid4(),
        recepcion.OPERACION,
        recepcion.OBJETIVO,
        "14",
        "prepara",
        HOY,
        {},
        False,
    )
    trabajo = Trabajo(1, "Observar", intencion, "qa", 0, b"")
    Recuperador._observar(conn, trabajo, Decision(41, estado))
    assert resolver.call_args.kwargs["estado"] == resuelto
    assert conn.execute.call_count == (0 if estado == "Fallida" else 4)


def test_e008_publica_vista_previa_sin_datos_personales_y_verifica_autor(
    aplicacion, monkeypatch
):
    conn, lote, filas, datos, _, _ = aplicacion
    monkeypatch.setattr(recepcion, "buscar", lambda *_: lote)
    monkeypatch.setattr(recepcion, "registros", lambda *_: filas)
    manejador = Recepcion()
    objetivo = Objetivo(recepcion.OBJETIVO, "14", "001")
    plan = manejador.preparar(conn, objetivo, datos, HOY)
    assert plan.despues == {
        "estado": "Aplicado",
        "lineasAdmitidas": 2,
        "montoAdmitido": "11",
    }
    with pytest.raises(HTTPException):
        manejador.aplicar(conn, objetivo, datos, "otro", 41)
    ejecucion = Mock()
    monkeypatch.setattr(recepcion, "aplicar", ejecucion)
    manejador.aplicar(conn, objetivo, datos, "prepara", 41)
    ejecucion.assert_called_once_with(conn, lote, filas, 5, 41, datos)
