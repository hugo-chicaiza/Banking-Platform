"""Flujos de error, auditoría e idempotencia de la resolución en tránsito."""

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo
from app.modules.contabilidad.asientos import ErrorContable
from app.modules.interbancarias import conciliacion_transito as conciliacion
from app.modules.interbancarias import finanzas, recepcion, transito
from app.modules.interbancarias import router as api
from app.modules.interbancarias.aprobaciones import ResolucionTransito
from app.modules.interbancarias.configuracion import Configuracion
from app.modules.interbancarias.contratos import (
    AsignarTransito,
    DevolverTransito,
    ResolucionTransitoDetalle,
)
from app.modules.interbancarias.correlacion import Decision
from app.modules.interbancarias.modelos import Intencion
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.interbancarias.trabajos import Trabajo

HOY = date(2026, 12, 12)
AHORA = datetime(2026, 12, 12, 10)
ACTOR = Actor("operador", "org", None, 5, ("SUPERVISOR",), recepcion.LECTURA, ("001",))
CFG = Configuracion("QA", "SIS", 4, "QA-I06")
BASE = {
    "IdRecibida": 8,
    "IdOrganizacion": "org",
    "IdAgencia": "001",
    "Estado": "EnTransito",
    "Monto": Decimal(10),
    "VersionNegocio": 2,
    "AsientoIngreso": 11,
    "FechaIngreso": HOY,
}
MOTIVO = "Devolución simulada"
CORR = uuid4()
DEVOLVER = {"cuenta": None, "motivo": MOTIVO, "referencia": "DEV-QA"}
ASIGNAR = {"cuenta": 12, "motivo": None, "referencia": None}
AUX = {"IdCuentaContable": 30, "LadoIngreso": "CREDITO"}


def resultado(*filas, valor=None):
    r = MagicMock(rowcount=1)
    r.mappings.return_value.one_or_none.return_value = filas[0] if filas else None
    r.mappings.return_value.first.return_value = filas[0] if filas else None
    r.mappings.return_value.all.return_value = list(filas)
    r.mappings.return_value.__iter__.return_value = iter(filas)
    r.scalar_one.return_value = valor
    r.scalars.return_value.all.return_value = list(filas)
    return r


@pytest.fixture
def preparacion(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(transito.nucleo, "reloj", lambda _: AHORA)
    monkeypatch.setattr(transito.nucleo, "fecha_contable", lambda *_: 4)
    monkeypatch.setattr(
        transito.contabilidad, "obtener_por_id", lambda *_: {"fecha": HOY}
    )
    monkeypatch.setattr(transito, "auxiliar_vigente", lambda *_: AUX)
    monkeypatch.setattr(transito, "neto_asiento", lambda *_: Decimal(10))
    monkeypatch.setattr(
        transito.configuracion, "cargar", lambda *_: {"I06A": CFG, "I06D": CFG}
    )
    monkeypatch.setattr(transito, "configuracion_canal", Mock())
    monkeypatch.setattr(
        transito.nucleo,
        "tipo_configurado",
        lambda *_: {"Naturaleza": "C", "AfectaSaldo": True},
    )
    monkeypatch.setattr(transito, "cuenta_contable", lambda *_: 31)
    monkeypatch.setattr(
        transito.transacciones, "obtener_cuenta", lambda *_: {"IdAgencia": "001"}
    )
    monkeypatch.setattr(transito, "cuenta_operable", lambda *_: (True, []))
    monkeypatch.setattr(
        finanzas,
        "_lineas",
        lambda *_: [
            {"cuenta": 30, "monto": Decimal(10), "lado": "DEBITO"},
            {"cuenta": 31, "monto": Decimal(10), "lado": "CREDITO"},
        ],
    )
    encolar = Mock()
    monkeypatch.setattr(transito.trabajos, "encolar", encolar)
    return conn, encolar


@pytest.mark.parametrize("datos", [DEVOLVER, ASIGNAR])
def test_preparar_congela_y_no_hace_asientos(preparacion, datos):
    conn, encolar = preparacion
    resultados = [resultado(BASE), resultado()]
    if datos is ASIGNAR:
        resultados.append(resultado(valor=6))
    conn.execute.side_effect = [*resultados, resultado(valor=41), resultado()]
    assert transito.preparar(conn, ACTOR, "001", 8, "clave", datos) == 41
    solicitud = encolar.call_args.args[1]
    assert solicitud.id_objetivo == "41" and solicitud.agencia == "001"
    assert (
        solicitud.contenido["asiento"] == 11 and solicitud.contenido["monto"] == "10.00"
    )
    persistencia = conn.execute.call_args_list[-2].args[1]
    assert persistencia["motivo"] == datos["motivo"]
    assert solicitud.contenido["huella"] == persistencia["huella"].hex()
    assert all(
        "MovimientosContables" not in str(c.args[0])
        for c in conn.execute.call_args_list
    )


def test_repeticion_no_necesita_configuracion_y_conflicto_no_sustituye(preparacion):
    conn, encolar = preparacion
    forma = DEVOLVER | {"tipo": "Devolucion"}
    anterior = {
        "IdResolucion": 41,
        "Clave": "clave",
        "Actor": ACTOR.sujeto,
        "Huella": transito.congelar(forma).huella,
    }
    conn.execute.side_effect = [resultado(BASE), resultado(anterior)] * 2
    assert transito.preparar(conn, ACTOR, "001", 8, "clave", DEVOLVER) == 41
    with pytest.raises(HTTPException) as error:
        transito.preparar(conn, ACTOR, "001", 8, "otra", ASIGNAR)
    assert error.value.status_code == 409
    encolar.assert_not_called()


def test_preparar_falla_cerrada_si_la_contabilidad_no_corresponde(
    preparacion, monkeypatch
):
    conn, encolar = preparacion
    conn.execute.side_effect = [resultado(BASE), resultado()]
    monkeypatch.setattr(transito, "neto_asiento", lambda *_: Decimal(9))
    with pytest.raises(HTTPException) as error:
        transito.preparar(conn, ACTOR, "001", 8, "clave", DEVOLVER)
    assert error.value.status_code == 503
    encolar.assert_not_called()


def _datos(cuenta):
    res = {
        "IdRecibida": 8,
        "IdResolucion": 41,
        "Estado": "Pendiente",
        "Tipo": "Asignacion" if cuenta else "Devolucion",
        "IdCuentaDestino": cuenta,
        "Correlacion": CORR,
        "Actor": ACTOR.sujeto,
        "Huella": bytes(32),
    }
    contenido = {
        "org": "org",
        "recibida": 8,
        "auxiliar": 30,
        "id_actor": 5,
        "ingreso": "10.00",
        "version": 2,
        "monto": "10.00",
        "asiento": 11,
        "configuracion": asdict(CFG),
        "cuenta": cuenta,
        "tipo": res["Tipo"],
        "huella": bytes(32).hex(),
    }
    return res, contenido


@pytest.mark.parametrize("cuenta", [12, None])
def test_aplicar_confirma_un_solo_efecto_y_registra_transicion(
    preparacion, cuenta, monkeypatch
):
    conn, _ = preparacion
    conn.execute.return_value = resultado(valor=6)
    monkeypatch.setattr(
        finanzas, "fecha_operacion", lambda _: finanzas.FechaOperacion(AHORA, 4, HOY)
    )
    monkeypatch.setattr(
        transito,
        "neto_asiento",
        lambda _, asiento, cuenta, _agencia: Decimal(
            10 if asiento == 11 or cuenta == 31 else -10
        ),
    )
    registrar = Mock(return_value=(70, 71))
    asiento = Mock(return_value=72)
    monkeypatch.setattr(finanzas, "registrar", registrar)
    monkeypatch.setattr(transito, "generar_asiento", asiento)
    res, contenido = _datos(cuenta)
    transito.aplicar(conn, BASE, res, contenido, 42)
    registro = conn.execute.call_args_list[-4].args[1]
    if cuenta is not None:
        assert registro["tx"] == 70 and registro["hito"] == "I06A"
        assert registrar.call_args.kwargs["cuenta"] == cuenta
        asiento.assert_not_called()
    else:
        assert registro["tx"] is None and registro["hito"] == "I06D"
        assert asiento.call_args.args[1].importes == {"PRINCIPAL": Decimal(10)}
        registrar.assert_not_called()
    assert conn.execute.call_args.args[1]["nuevo"] == (
        "Asignada" if cuenta else "Devuelta"
    )

    monkeypatch.setattr(transito, "neto_asiento", lambda *_: Decimal(10))
    conn.execute.reset_mock()
    with pytest.raises(HTTPException) as error:
        transito.aplicar(conn, BASE, res, contenido, 42)
    assert error.value.status_code == 503
    assert all("INSERT" not in str(c.args[0]) for c in conn.execute.call_args_list)


def test_devolucion_contable_fallida_no_deja_estado_terminal(preparacion, monkeypatch):
    conn, _ = preparacion
    res, contenido = _datos(None)
    monkeypatch.setattr(
        finanzas, "fecha_operacion", lambda _: finanzas.FechaOperacion(AHORA, 4, HOY)
    )
    monkeypatch.setattr(
        transito, "generar_asiento", Mock(side_effect=ErrorContable("QA"))
    )
    with pytest.raises(HTTPException) as error:
        transito.aplicar(conn, BASE, res, contenido, 42)
    assert error.value.status_code == 503
    conn.execute.assert_not_called()


def test_e008_verifica_version_y_autor_antes_de_aplicar(preparacion, monkeypatch):
    conn, _ = preparacion
    res, contenido = _datos(None)
    conn.execute.side_effect = [resultado(BASE), resultado(res)] * 3 + [
        resultado(BASE | {"VersionNegocio": 3}),
        resultado(res),
    ]
    objetivo = Objetivo(transito.OBJETIVO, "41", "001")
    manejador = ResolucionTransito()
    plan = manejador.preparar(conn, objetivo, contenido, HOY)
    assert plan.despues == {"resolucion": "Devolucion", "idRecibida": 8}
    ejecutar = Mock()
    monkeypatch.setattr(transito, "aplicar", ejecutar)
    with pytest.raises(HTTPException):
        manejador.aplicar(conn, objetivo, contenido, "ajeno", 42)
    manejador.aplicar(conn, objetivo, contenido, ACTOR.sujeto, 42)
    ejecutar.assert_called_once_with(conn, BASE, res, contenido, 42)
    with pytest.raises(HTTPException):
        manejador.preparar(conn, objetivo, contenido, HOY)


@pytest.mark.parametrize(
    ("estado", "codigo", "esperado"),
    [
        ("Cancelada", None, "Hecho"),
        ("Fallida", transito.CUENTA_INVALIDA, "Hecho"),
        ("Fallida", "INCIERTO", "Revision"),
    ],
)
def test_observador_reserva_el_caso_incierto(monkeypatch, estado, codigo, esperado):
    conn = Mock()
    conn.execute.return_value = resultado()
    resolver = Mock()
    monkeypatch.setattr(transito.trabajos, "resolver", resolver)
    intencion = Intencion(
        "org",
        "001",
        CORR,
        transito.OPERACION,
        transito.OBJETIVO,
        "41",
        "operador",
        HOY,
        {"recibida": 8},
        False,
    )
    trabajo = Trabajo(1, "Observar", intencion, "QA", 0, b"")
    Recuperador._observar(conn, trabajo, Decision(42, estado, codigo=codigo))
    assert resolver.call_args.kwargs["estado"] == esperado
    assert conn.execute.call_args_list[0].args[1]["activa"] is (esperado == "Revision")
    assert conn.execute.call_args.args[1]["nuevo"] == "EnTransito"


@pytest.mark.parametrize(
    ("aux", "externos", "saldo", "esperado"),
    [
        (None, [], None, "NoCertificable"),
        (AUX, [98], Decimal(10), "NoCertificable"),
        (AUX, [], Decimal(9), "Diferencia"),
        (AUX, [], Decimal(10), "Cuadrada"),
    ],
)
def test_conciliacion_audita_inconsistencias_incluso_si_los_importes_cuadran(
    monkeypatch, aux, externos, saldo, esperado
):
    conn = Mock()
    conn.scalar.side_effect = [4, None, saldo]
    estados = [resultado({"IdRecibida": 8, "Monto": Decimal(10)})]
    if aux is not None:
        estados += [resultado(*externos), resultado()]
    conn.execute.side_effect = [*estados, resultado(valor=17), resultado()]
    monkeypatch.setattr(transito, "auxiliar_vigente", lambda *_: aux)
    assert conciliacion.conciliar(conn, "org", "001", HOY) == esperado
    persistencia = conn.execute.call_args_list[len(estados)].args[1]
    assert persistencia["principal"] == Decimal(10)
    assert persistencia["revision"] == (
        "NoAplica" if esperado == "Cuadrada" else "Pendiente"
    )
    if externos:
        assert conn.execute.call_args.args[1][0]["asiento"] == 98


def test_nocturna_cuenta_solo_cortes_realizados():
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.side_effect = [resultado({"IdAgencia": "001", "Fecha": HOY})]
    engine.begin.return_value.__enter__.return_value.scalar.side_effect = [
        4,
        "Cuadrada",
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(conciliacion.nucleo, "reloj", lambda _: AHORA)
        assert conciliacion.nocturna(engine, "org") == (1, 0)


def test_rutas_exigen_motivo_valido_y_no_exponen_la_referencia(monkeypatch):
    cola, usuario = MagicMock(), Mock()
    usuario.agencia.return_value = "001"
    detalle = ResolucionTransitoDetalle(
        id_resolucion=41, id_recibida=8, tipo="Asignacion", estado="Pendiente"
    )
    capa = Mock(return_value=detalle)
    monkeypatch.setattr(api, "_preparar_resolucion", capa)
    assert (
        api.asignar_recibida(
            8, AsignarTransito(id_cuenta_destino=12), usuario, ACTOR, cola, "clave"
        )
        == detalle
    )
    assert capa.call_args.args[-1]["cuenta"] == 12
    datos = DevolverTransito.model_validate({"motivo": MOTIVO, "referencia": "DEV"})
    api.devolver_recibida(8, datos, usuario, ACTOR, cola, "otra")
    assert capa.call_args.args[-1] == {
        "motivo": MOTIVO,
        "referencia": "DEV",
        "cuenta": None,
    }
    for motivo in (" ", "Línea\npartida", "🧪" * 126):
        with pytest.raises(ValidationError):
            DevolverTransito.model_validate({"motivo": motivo, "referencia": "DEV"})
