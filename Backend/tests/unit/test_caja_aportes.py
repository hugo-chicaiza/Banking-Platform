"""E7-10 · Aporte a certificados en ventanilla (unitarias; el flujo SQL está en
tests/integration/test_e710_sql_local.py)."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security.auth import id_usuario_auditoria, usuario_actual
from app.main import app
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import aportes, aprobacion_monetaria, service
from app.modules.caja.schemas import AporteVentanilla, Comprobante, DepositoVentanilla
from app.modules.transacciones import comprobantes, contabilidad_ventanilla, nucleo
from app.modules.transacciones.dependencias import DatosAsiento
from tests.sesion import usuario_con_roles

CERTIFICADO = "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"
CUERPO = {
    "idCuenta": 3,
    "monto": "60.00",
    "registroUnico": "E710QA000001",
    "desglose": [{"idDenominacion": 1, "cantidad": 6}],
}


def _detalle(error: HTTPException) -> dict:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return detalle


def _adaptador() -> aportes.AdaptadorAporte:
    return aportes.AdaptadorAporte(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        7,
        55,
        DepositoVentanilla.model_validate(CUERPO),
        aportes.TIPO,
        b"",
        "10.0.0.1",
    )


@pytest.mark.parametrize(
    ("operable", "motivos", "tolerados", "codigo"),
    [
        (True, [], frozenset(), None),
        (False, [CERTIFICADO], frozenset({CERTIFICADO}), None),
        (False, [CERTIFICADO], frozenset(), CERTIFICADO),
        (
            False,
            [CERTIFICADO, "CLIENTE_NO_ACTIVO"],
            frozenset({CERTIFICADO}),
            "CLIENTE_NO_ACTIVO",
        ),
        (
            False,
            ["CUENTA_NO_ENCONTRADA"],
            frozenset({CERTIFICADO}),
            "CLIENTE_NO_ACTIVO",
        ),
    ],
)
def test_verificar_operable_solo_omite_lo_tolerado(
    monkeypatch, operable, motivos, tolerados, codigo
):
    monkeypatch.setattr(
        nucleo, "cuenta_operable", MagicMock(return_value=(operable, motivos))
    )
    if codigo is None:
        nucleo.verificar_operable(MagicMock(), 3, "C", "VENT", tolerados)
        return
    with pytest.raises(HTTPException) as error:
        nucleo.verificar_operable(MagicMock(), 3, "C", "VENT", tolerados)
    assert error.value.status_code == 409
    assert _detalle(error.value)["code"] == codigo


def test_solo_el_aporte_tolera_la_cuenta_de_certificados():
    assert aportes.AdaptadorAporte.motivos_tolerados == frozenset({CERTIFICADO})
    assert service.AdaptadorVentanilla.motivos_tolerados == frozenset()
    assert {"TOPE_APORTES_EXCEDIDO", "CUENTA_SIN_APORTES"} <= (
        aportes.AdaptadorAporte.codigos_rechazo
    )
    adaptador = _adaptador()
    assert adaptador.ingreso
    assert adaptador.evento(aportes.TIPO) == "CAJ_APORTE"
    assert adaptador.evento("Deposito") == "REGISTRAR_DEPOSITO"
    assert service.FUNCION_VENTANILLA[aportes.TIPO] == "FUNCION_CAJA_APORTE"


def test_validar_delega_tope_y_activacion_en_e609(monkeypatch):
    base = MagicMock()
    monkeypatch.setattr(service.AdaptadorVentanilla, "validar", base)
    monkeypatch.setattr(
        aportes, "obtener_por_id", MagicMock(return_value={"fecha": date(2026, 12, 11)})
    )
    preparar = MagicMock()
    monkeypatch.setattr(aportes.certificados, "preparar_aporte", preparar)
    adaptador = _adaptador()
    adaptador.agencia = "001"
    conn = MagicMock()
    usuario = usuario_con_roles("CAJERO")
    peticion = nucleo.Peticion(usuario, 7, "10.0.0.1", "E710QA000001", b"")
    peticion.id_fecha_contable = 20261211

    adaptador.validar(conn, peticion, True)

    base.assert_called_once_with(conn, peticion, True)
    preparar.assert_called_once_with(
        conn,
        3,
        "001",
        Decimal("60.00"),
        date(2026, 12, 11),
        usuario=adaptador.usuario,
        actor=7,
        ip="10.0.0.1",
    )
    with pytest.raises(HTTPException) as error:
        adaptador.validar(conn, peticion, False)
    assert _detalle(error.value)["code"] == "CONFIGURACION_INCOMPLETA"
    assert preparar.call_count == 1


def test_aporte_contabiliza_con_su_familia(monkeypatch):
    plantilla = MagicMock(return_value=5)
    monkeypatch.setattr(
        contabilidad_ventanilla, "contabilizar_por_plantilla", plantilla
    )
    deps = contabilidad_ventanilla.dependencias_aporte(
        contabilidad_ventanilla.DependenciasNoConfiguradas()
    )
    assert isinstance(deps, contabilidad_ventanilla.DependenciasAporte)
    assert contabilidad_ventanilla._CATALOGO[aportes.TIPO] == (
        "DEPOSITO",
        "APORTE_CERTIFICADO",
    )
    datos = MagicMock(spec=DatosAsiento)
    datos.tipo_transaccion, datos.tipo_operacion = aportes.TIPO, "Normal"
    conn = MagicMock()
    assert deps.contabilizar(conn, datos) == 5
    plantilla.assert_called_once_with(conn, datos, "APORTE_CERTIFICADO")


def test_ruta_exige_cajero_y_responde_201_200_y_202(monkeypatch):
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    comprobante = Comprobante(
        id_transaccion=88,
        numero_comprobante="VEN-88",
        tipo_transaccion=aportes.TIPO,
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal(60),
        comision=Decimal(0),
        fecha_hora_sistema=datetime(2026, 12, 11, 10),
    )
    productor = MagicMock(
        side_effect=[
            (comprobante, False),
            (comprobante, True),
            aprobacion_monetaria.Pendiente(91),
        ]
    )
    monkeypatch.setattr(service, "operacion_ventanilla", productor)
    client = TestClient(app)
    ruta = "/api/v1/caja/jornadas/55/aportes"
    for rol in ("ASESOR", "SUPERVISOR"):
        monkeypatch.setitem(
            app.dependency_overrides, usuario_actual, lambda r=rol: usuario_con_roles(r)
        )
        assert client.post(ruta, json=CUERPO).status_code == 403
    productor.assert_not_called()

    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles("CAJERO")
    )
    creada = client.post(ruta, json=CUERPO)
    assert creada.status_code == 201, creada.text
    assert creada.json()["tipoTransaccion"] == aportes.TIPO
    repetida = client.post(ruta, json=CUERPO)
    assert repetida.status_code == 200
    assert repetida.headers["Idempotent-Replay"] == "true"
    pendiente = client.post(ruta, json=CUERPO)
    assert pendiente.status_code == 202
    assert pendiente.json()["idSolicitud"] == 91
    args, kwargs = productor.call_args
    assert args[7] == aportes.TIPO
    assert kwargs["clase"] is aportes.AdaptadorAporte
    assert isinstance(args[4], DepositoVentanilla)


def test_aporte_aprobado_se_aplica_con_el_productor_del_aporte(monkeypatch):
    usuario = replace(usuario_con_roles("CAJERO"), id_organizacion="org_e710")
    datos = AporteVentanilla.model_validate(CUERPO)
    contenido = aprobacion_monetaria._contenido(usuario, datos, aportes.TIPO, 1, "")
    actor = identidad.Actor(
        usuario.id_usuario,
        "org_e710",
        "Cajero",
        1,
        ("CAJERO",),
        frozenset(),
        ("001",),
    )
    monkeypatch.setattr(identidad, "vigente", lambda *_: actor)
    productor = MagicMock()
    monkeypatch.setattr(aportes, "aportar", productor)
    ventanilla = MagicMock()
    monkeypatch.setattr(service, "operacion_ventanilla", ventanilla)
    objetivo = Objetivo("OperacionVentanilla", "55:E710QA000001", "001")

    aprobacion_monetaria.Monetaria().aplicar(
        MagicMock(), objetivo, contenido, actor.sujeto, 71
    )

    ventanilla.assert_not_called()
    args, kwargs = productor.call_args
    assert args[2:4] == (1, 55)
    assert args[4] == datos
    assert isinstance(args[6], contabilidad_ventanilla.DependenciasAporte)
    assert kwargs == {"id_solicitud_aprobada": 71}


def test_comprobante_reimprime_el_aporte():
    assert comprobantes._OPERACIONES[aportes.TIPO] == "Aporte a certificados"
    assert aportes.TIPO in service.INGRESOS_VENTANILLA


@pytest.fixture
def motivos(monkeypatch):
    monkeypatch.setattr(aportes.certificados, "fecha_contable", MagicMock())
    monkeypatch.setattr(
        aportes.libro, "nombre_motivo", MagicMock(return_value="Aumentos")
    )


def _resumen(
    liquidacion: aportes.certificados.Liquidacion | None = None,
) -> MagicMock:
    return MagicMock(
        return_value=aportes.certificados.ResumenCertificados(
            bloqueos_redencion=[],
            estado="Activa",
            saldo_aportes=Decimal("60.00"),
            total_aportes_cliente=Decimal("60.00"),
            minimo_primer_aporte=Decimal("50.00"),
            tope_individual=Decimal("100.00"),
            monto_adicional_permitido=Decimal("40.00"),
            tope_anual_consumido=Decimal(0),
            liquidacion=liquidacion,
        )
    )


def test_certificados_solo_expone_al_cajero_lo_que_opera(monkeypatch, motivos):
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    resumen = _resumen()
    monkeypatch.setattr(aportes.certificados, "resumen", resumen)
    redencion = MagicMock(return_value=None)
    monkeypatch.setattr(aportes.repo_certificados, "redencion", redencion)
    client = TestClient(app)
    ruta = "/api/v1/caja/cuentas/3/certificados"
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles("ASESOR")
    )
    assert client.get(ruta).status_code == 403
    resumen.assert_not_called()

    cajero = usuario_con_roles("CAJERO")
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: cajero)
    respuesta = client.get(ruta)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {
        "estado": "Activa",
        "minimoPrimerAporte": 50.0,
        "montoAdicionalPermitido": 40.0,
        "redencionPorPagar": None,
        "motivo": {"codigo": "CA", "nombre": "Aumentos"},
    }
    assert respuesta.headers["cache-control"] == "no-store"
    resumen.assert_called_once_with(conn, 3, cajero.id_agencia)
    redencion.assert_not_called()
    assert client.get(ruta + "?extra=1").status_code == 400


@pytest.mark.parametrize(
    ("autorizado", "esperado"),
    [
        (Decimal("90.00"), {"idRedencion": 41, "montoAutorizado": 90.0}),
        (Decimal(0), None),
    ],
)
def test_certificados_muestra_la_redencion_por_pagar(
    monkeypatch, motivos, autorizado, esperado
):
    liquidacion = aportes.certificados.Liquidacion(
        causa="Exclusion",
        monto_aportes=Decimal("90.00"),
        monto_deudas=Decimal(0),
        monto_neto=Decimal("90.00"),
        monto_pagado=Decimal(0),
        monto_autorizado=autorizado,
        monto_en_cola=Decimal("90.00") - autorizado,
        fecha_aprobacion=date(2026, 12, 11),
        requiere_compensacion=False,
    )
    monkeypatch.setattr(aportes.certificados, "resumen", _resumen(liquidacion))
    monkeypatch.setattr(
        aportes.repo_certificados,
        "redencion",
        MagicMock(return_value={"IdRedencion": 41}),
    )
    datos = aportes.certificados_ventanilla(MagicMock(), usuario_con_roles("CAJERO"), 3)
    assert datos.model_dump(by_alias=True, mode="json")["redencionPorPagar"] == esperado
    serializado = datos.model_dump_json(by_alias=True)
    for campo in ("montoDeudas", "saldoAportes", "causa", "montoNeto"):
        assert campo not in serializado


def test_prevalidacion_valida_e609_sin_auditar_ni_activar(monkeypatch):
    monkeypatch.setattr(service.AdaptadorVentanilla, "validar", MagicMock())
    monkeypatch.setattr(
        aportes, "obtener_por_id", MagicMock(return_value={"fecha": date(2026, 12, 11)})
    )
    preparar = MagicMock()
    validar = MagicMock()
    monkeypatch.setattr(aportes.certificados, "preparar_aporte", preparar)
    monkeypatch.setattr(aportes.certificados, "validar_aporte", validar)
    adaptador = _adaptador()
    adaptador.agencia = "001"
    adaptador.prevalidacion = True
    conn = MagicMock()
    peticion = nucleo.Peticion(
        usuario_con_roles("CAJERO"), 7, "10.0.0.1", "E710QA000001", b""
    )
    peticion.id_fecha_contable = 20261211

    adaptador.validar(conn, peticion, True)

    # El mismo tope y la misma cuenta de E6-09, sin el rastro del envío.
    validar.assert_called_once_with(
        conn, 3, "001", Decimal("60.00"), date(2026, 12, 11)
    )
    preparar.assert_not_called()


@pytest.fixture
def prevalidacion(monkeypatch):
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles("CAJERO")
    )
    banderas: list[str] = []

    class Bandera:
        def __init__(self, nombre, *_):
            banderas.append(nombre)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    from app.modules.caja import router as rutas

    monkeypatch.setattr(rutas, "funcion_pendiente", Bandera)
    previsto = MagicMock(
        return_value=nucleo.Prevalidacion(
            comision=Decimal(0),
            total=Decimal(60),
            requiere_autorizacion=False,
            activa_cuenta=True,
            disponible=None,
            denominaciones_con_serie=[1],
        )
    )
    monkeypatch.setattr(service, "prevalidar_ventanilla", previsto)
    return TestClient(app), previsto, banderas


RUTA_PREVALIDACION = "/api/v1/caja/jornadas/55/operaciones/prevalidacion"
PREVIO = {k: v for k, v in CUERPO.items() if k != "registroUnico"}


def test_prevalidacion_del_aporte_usa_su_adaptador_bandera_y_politica(prevalidacion):
    client, previsto, banderas = prevalidacion
    r = client.post(RUTA_PREVALIDACION, json={"tipo": aportes.TIPO, **PREVIO})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "tipo": aportes.TIPO,
        "monto": 60.0,
        "comision": 0.0,
        "total": 60.0,
        "requiereAutorizacion": False,
        "activaCuenta": True,
        "denominacionesConSerie": [1],
    }
    assert banderas == ["FUNCION_CAJA_APORTE"]
    args = previsto.call_args.args
    assert isinstance(args[4], DepositoVentanilla)
    assert args[4].id_cuenta == 3
    assert args[6] == aportes.TIPO
    assert args[7] is aportes.AdaptadorAporte
    # Depósito y retiro siguen con su adaptador común y su bandera.
    for tipo, bandera in (
        ("Deposito", "FUNCION_CAJA_DEPOSITO"),
        ("Retiro", "FUNCION_CAJA_RETIRO"),
    ):
        cuerpo = {"tipo": tipo, "idCuenta": 3, "monto": "60.00"}
        assert client.post(RUTA_PREVALIDACION, json=cuerpo).status_code == 200
        assert banderas[-1] == bandera
        assert previsto.call_args.args[7] is None


@pytest.mark.parametrize(
    "extra",
    [
        {"tipoDocumentoVerificado": "CED"},
        {"piezas": []},
        {"registroUnico": "E710QA000001"},
    ],
)
def test_prevalidacion_del_aporte_rechaza_campos_ajenos(prevalidacion, extra):
    client, previsto, _ = prevalidacion
    r = client.post(RUTA_PREVALIDACION, json={"tipo": aportes.TIPO, **PREVIO, **extra})
    assert r.status_code == 400, r.text
    previsto.assert_not_called()


def test_comprobante_distingue_series_registradas_y_pendientes(monkeypatch):
    base = Comprobante(
        id_transaccion=88,
        numero_comprobante="VEN-88",
        estado="Completada",
        codigo_respuesta="00",
    )
    monkeypatch.setattr(service, "_comprobante", MagicMock(return_value=base))
    monkeypatch.setattr(aportes.libro, "de_transaccion", MagicMock(return_value=None))
    adaptador = aportes.AdaptadorAporte(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        7,
        55,
        DepositoVentanilla.model_validate(
            {
                **CUERPO,
                "desglose": [
                    {"idDenominacion": 1, "cantidad": 2},
                    {"idDenominacion": 2, "cantidad": 1},
                ],
                "piezas": [
                    {
                        "idDenominacion": 1,
                        "cantidadDeclarada": 2,
                        "series": ["A1", "A2"],
                    }
                ],
            }
        ),
        aportes.TIPO,
        b"",
        "10.0.0.1",
    )
    peticion = nucleo.Peticion(usuario_con_roles("CAJERO"), 7, "", "E710QA000001", b"")
    # Sin política: el comprobante no informa series.
    sin = adaptador.resultado(MagicMock(), peticion, {}, "")
    assert "seriesRegistradas" not in sin.model_dump(by_alias=True, exclude_none=True)

    adaptador.denominaciones_con_serie = [1, 2]
    hecho = adaptador.resultado(MagicMock(), peticion, {}, "")
    assert hecho.model_dump(
        mode="json",
        by_alias=True,
        include={"denominaciones_con_serie", "series_registradas", "series_pendientes"},
    ) == {
        "denominacionesConSerie": [1, 2],
        "seriesRegistradas": [{"idDenominacion": 1, "cantidad": 2}],
        "seriesPendientes": [2],
    }
