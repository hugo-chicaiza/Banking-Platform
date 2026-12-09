from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.modules.creditos import refinanciacion as revision
from app.modules.creditos import refinanciacion_api
from tests.sesion import simular_sesion, usuario_con_roles

FECHA = date(2026, 12, 9)


def _fila_credito():
    return SimpleNamespace(
        IdCliente=4,
        IdSolicitud=12,
        Estado="Vigente",
        FechaDesembolso=FECHA,
        IdSituacion=7,
        IdTipoCredito=2,
        IdSubProducto=5,
        SistemaAmortizacion="FRANCES",
    )


def _conexion(situacion):
    conn = Mock()
    conn.execute.side_effect = [
        Mock(**{"one_or_none.return_value": _fila_credito()}),
        Mock(**{"one_or_none.return_value": situacion}),
    ]
    return conn


@pytest.mark.parametrize("situacion", [None, 7, 9])
def test_no_reutiliza_evaluacion_original_ni_la_ultima_revision(situacion):
    datos = SimpleNamespace(IdSituacion=situacion) if situacion is not None else None
    with pytest.raises(HTTPException, match="SITUACION_FINANCIERA_NUEVA_REQUERIDA"):
        revision.cotizar(
            _conexion(datos),
            credito=1,
            agencia="001",
            fecha=FECHA,
            tipo=revision.TipoRevision.REFINANCIACION,
            plazo=6,
            capitalizar_interes=False,
            ultima_situacion=9,
        )


@pytest.mark.parametrize("capitalizar", [False, True])
def test_usa_interes_vencido_y_evalua_cuota_maxima(monkeypatch, capitalizar):
    situacion = SimpleNamespace(IdSituacion=10, CapacidadPago=Decimal(600))
    liquidacion = SimpleNamespace(
        total_exigible_vencido=Decimal(35),
        capital_pendiente=Decimal(100),
        interes_vencido=Decimal(5),
    )
    simular = Mock(
        return_value=SimpleNamespace(
            plan=[
                SimpleNamespace(valor=Decimal(10)),
                SimpleNamespace(valor=Decimal(20)),
            ]
        )
    )
    validar = Mock()
    monkeypatch.setattr(revision, "_validar_maximo", Mock())
    monkeypatch.setattr(
        revision, "calcular_liquidacion", Mock(return_value=liquidacion)
    )
    monkeypatch.setattr(revision.service, "simular", simular)
    monkeypatch.setattr(
        revision.pagos,
        "_cuotas_exigibles",
        Mock(
            return_value=[
                SimpleNamespace(vencimiento=date(2026, 12, 8), total=Decimal(35))
            ]
        ),
    )
    monkeypatch.setattr(revision.resolucion, "_validar_capacidad", validar)
    conn = _conexion(situacion)
    propuesta = revision.cotizar(
        conn,
        credito=1,
        agencia="001",
        fecha=FECHA,
        tipo=revision.TipoRevision.REESTRUCTURACION,
        plazo=6,
        capitalizar_interes=capitalizar,
    )
    interes = Decimal(5 if capitalizar else 0)
    assert propuesta.interes_capitalizado == interes
    assert simular.call_args.args[1].monto == Decimal(100) + interes
    validar.assert_called_once_with(conn, Decimal(20), Decimal(600), FECHA)


def test_rechaza_cuando_alcanza_maximo_configurado(monkeypatch):
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = 2
    monkeypatch.setattr(revision, "valor", Mock(return_value=2))
    with pytest.raises(HTTPException, match="MAX_REFINANCIACIONES_ALCANZADO"):
        revision._validar_maximo(conn, 12, FECHA)
    assert conn.execute.call_args.args[1] == {"solicitud": 12}


def test_cotizacion_exige_permiso_explicito():
    app = FastAPI()
    app.include_router(refinanciacion_api.router)
    asesor = replace(usuario_con_roles("ASESOR"), id_agencia="001")
    simular_sesion(app, asesor)
    with TestClient(app) as cliente:
        respuesta = cliente.post(
            "/creditos/7/refinanciaciones/cotizacion",
            json={"tipo": "Refinanciacion", "plazoMeses": 12},
        )
    assert respuesta.status_code == 403


SOLICITUD = revision.SolicitudCambio(
    UUID("68edbdee-e10a-4d0e-8d17-a902f373a847"),
    "Ampliación de plazo",
    revision.TipoRevision.REFINANCIACION,
    12,
    False,
)


def _solicitar(conn):
    return revision.solicitar(
        conn, credito=7, agencia="001", actor=8, fecha=FECHA, datos=SOLICITUD
    )


def test_solicitud_persiste_plan_y_regla_de_aprobacion(monkeypatch):
    conn = Mock()
    conn.execute.side_effect = [
        Mock(**{"one_or_none.return_value": _fila_credito()}),
        Mock(**{"one_or_none.return_value": None}),
        Mock(**{"one.return_value": SimpleNamespace(UltimaSituacion=9, Pendiente=0)}),
        Mock(**{"one_or_none.return_value": SimpleNamespace(VersionPlan=2)}),
        Mock(
            **{
                "one.return_value": SimpleNamespace(
                    IdRevision=41,
                    Estado="PENDIENTE",
                    NivelRequerido=3,
                    AprobacionesRequeridas=2,
                )
            }
        ),
    ]
    plan = Mock(**{"model_dump_json.return_value": "{}"})
    cotizar = Mock(
        return_value=revision.PropuestaRevision(10, Decimal(100), Decimal(0), plan)
    )
    regla = Mock(return_value=(3, 2))
    monkeypatch.setattr(revision, "cotizar", cotizar)
    monkeypatch.setattr(revision.resolucion, "regla", regla)

    recepcion, creada = _solicitar(conn)

    assert (
        creada
        and recepcion.id_revision == 41
        and recepcion.aprobaciones_requeridas == 2
    )
    assert cotizar.call_args.kwargs["ultima_situacion"] == 9
    regla.assert_called_once_with(conn, Decimal(100), FECHA, "001")
    persistido = conn.execute.call_args.args[1]
    assert (
        persistido["solicitud"],
        persistido["situacion"],
        persistido["version"],
    ) == (12, 10, 2)
    assert (persistido["nivel"], persistido["votos"], persistido["plan"]) == (
        3,
        2,
        "{}",
    )


@pytest.mark.parametrize(
    ("actor_existente", "motivo", "error"),
    [(8, SOLICITUD.motivo, None), (8, "Otro motivo", 409), (9, SOLICITUD.motivo, 404)],
)
def test_reintento_reutiliza_identidad_y_rechaza_cambios(
    monkeypatch, actor_existente, motivo, error
):
    conn = Mock()
    existente = SimpleNamespace(
        IdRevision=41,
        Estado="PENDIENTE",
        NivelRequerido=3,
        AprobacionesRequeridas=2,
        CreadoPor=actor_existente,
        Motivo=motivo,
        Tipo=SOLICITUD.tipo,
        CapitalizaInteres=False,
        PlazoMeses=12,
    )
    conn.execute.side_effect = [
        Mock(**{"one_or_none.return_value": _fila_credito()}),
        Mock(**{"one_or_none.return_value": existente}),
    ]
    cotizar = Mock()
    monkeypatch.setattr(revision, "cotizar", cotizar)
    if error is None:
        recepcion, creada = _solicitar(conn)
        assert not creada and recepcion.id_revision == 41
    else:
        with pytest.raises(HTTPException) as fallo:
            _solicitar(conn)
        assert fallo.value.status_code == error
    cotizar.assert_not_called()
    assert conn.execute.call_count == 2


def test_bloquea_segunda_solicitud_pendiente(monkeypatch):
    conn = Mock()
    conn.execute.side_effect = [
        Mock(**{"one_or_none.return_value": _fila_credito()}),
        Mock(**{"one_or_none.return_value": None}),
        Mock(
            **{"one.return_value": SimpleNamespace(UltimaSituacion=None, Pendiente=1)}
        ),
    ]
    cotizar = Mock()
    monkeypatch.setattr(revision, "cotizar", cotizar)
    with pytest.raises(HTTPException, match="REVISION_PENDIENTE"):
        _solicitar(conn)
    cotizar.assert_not_called()


def test_solicitud_exige_permiso_explicito():
    app = FastAPI()
    app.include_router(refinanciacion_api.router)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    with TestClient(app) as cliente:
        respuesta = cliente.post(
            "/creditos/7/refinanciaciones",
            json={
                "tipo": "Refinanciacion",
                "plazoMeses": 12,
                "referencia": str(SOLICITUD.referencia),
                "motivo": SOLICITUD.motivo,
            },
        )
    assert respuesta.status_code == 403


def test_plan_vigente_excluye_abonos_reversados_y_devuelve_documento(monkeypatch):
    conn = Mock()
    titular = Mock(return_value=SimpleNamespace(IdSolicitud=12))
    monkeypatch.setattr(revision, "_bloquear_credito", titular)
    documento = SimpleNamespace(VersionPlan=5, PlanEstructurado="{}")
    conn.execute.return_value.one_or_none.return_value = documento
    parsear = Mock(return_value=object())
    monkeypatch.setattr(revision.Simulacion, "model_validate_json", parsear)

    version, plan = revision.consultar_plan_vigente(conn, 7, "001")

    assert version == 5 and plan is parsear.return_value
    titular.assert_called_once_with(conn, 7, "001")
    parsear.assert_called_once_with("{}")
    consulta, parametros = conn.execute.call_args.args
    assert "a.ReversadoDesde IS NOT NULL" in str(consulta)
    assert parametros == {"solicitud": 12}


def test_plan_vigente_rechaza_documento_danado(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(
        revision,
        "_bloquear_credito",
        Mock(return_value=SimpleNamespace(IdSolicitud=12)),
    )
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        VersionPlan=5,
        PlanEstructurado="{}",
    )
    with pytest.raises(HTTPException, match="PLAN_VIGENTE_NO_DISPONIBLE"):
        revision.consultar_plan_vigente(conn, 7, "001")
