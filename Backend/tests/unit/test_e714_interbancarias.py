"""Controles de E7-14 con fronteras SQL y E0-08 sustituidas."""

import json
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import finanzas, ordenes, trabajos
from app.modules.interbancarias.aprobaciones import OPERACIONES
from app.modules.interbancarias.configuracion import Configuracion
from app.modules.interbancarias.contratos import AltaOrden
from app.modules.interbancarias.correlacion import Decision
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.interbancarias.trabajos import Trabajo

HOY = date(2026, 12, 12)
AHORA = datetime(2026, 12, 12, 10)
ACTOR = Actor(
    "usuario", "org", None, 5, ("ASESOR",), frozenset({ordenes.CREAR}), ("001",)
)
ALTA = Configuracion("QA_D", "LOCAL", 1, "d")
DEV = Configuracion("QA_C", "SIS", 2, "c")
FECHA = finanzas.FechaOperacion(AHORA, 3, HOY)
LINEAS = [["1", "CREDITO", "40.00"], ["2", "DEBITO", "40.00"]]
DATOS = AltaOrden.model_validate(
    {
        "idCuentaOrigen": 7,
        "idInstitucion": 2,
        "cuentaDestino": "00001",
        "tipoCuentaDestino": "AHORRO",
        "documentoBeneficiario": {"numero": "12345", "tipoDocumento": "PAS"},
        "nombreBeneficiario": "Prueba",
        "concepto": "Local",
        "monto": "40.00",
    }
)


def test_fecha_operativa_rechaza_periodo_y_cierre(monkeypatch):
    monkeypatch.setattr(finanzas.nucleo, "reloj", Mock(return_value=AHORA))
    monkeypatch.setattr(finanzas.nucleo, "fecha_contable", Mock(return_value=3))
    monkeypatch.setattr(
        finanzas.contabilidad, "obtener_por_id", Mock(return_value={"fecha": HOY})
    )
    periodo = Mock(return_value=False)
    cierre = Mock(return_value="EN_CIERRE")
    monkeypatch.setattr(finanzas.contabilidad, "periodo_abierto", periodo)
    monkeypatch.setattr(finanzas, "bloquear_dia", cierre)
    with pytest.raises(HTTPException) as error:
        finanzas.fecha_operacion(Mock())
    assert causa(error.value)[0] == "PERIODO_CONTABLE_NO_ABIERTO"
    periodo.return_value = True
    with pytest.raises(HTTPException) as error:
        finanzas.fecha_operacion(Mock())
    assert causa(error.value)[0] == "DIA_CERRADO"
    cierre.return_value = None
    assert finanzas.fecha_operacion(Mock()) == FECHA


@pytest.fixture
def autorizador(monkeypatch):
    conn = Mock()
    conn.scalar.side_effect = [2, 9]
    monkeypatch.setattr(finanzas.auxiliar, "instalada", Mock(return_value=False))
    monkeypatch.setattr(finanzas, "fecha_operacion", Mock(return_value=FECHA))
    monkeypatch.setattr(
        finanzas, "verificar_alta", Mock(return_value={"I01": ALTA, "I03": DEV})
    )
    monkeypatch.setattr(
        finanzas, "validar_documento", Mock(return_value={"Activo": True})
    )
    monkeypatch.setattr(
        finanzas.repository, "obtener_cuenta", Mock(return_value={"IdAgencia": "001"})
    )
    monkeypatch.setattr(finanzas.nucleo, "verificar_operable", Mock())
    monkeypatch.setattr(finanzas.nucleo, "grupos_limite", Mock(return_value=(2,)))
    monkeypatch.setattr(
        finanzas,
        "limite_institucional",
        Mock(return_value={"MontoRequiereAprobacion": 40}),
    )
    monkeypatch.setattr(
        finanzas.nucleo,
        "tipo_configurado",
        lambda _, tipo: {
            "Naturaleza": "D" if tipo == ALTA.tipo else "C",
            "AfectaSaldo": True,
        },
    )
    monkeypatch.setattr(finanzas, "cuenta_contable", Mock(return_value=1))
    monkeypatch.setattr(
        finanzas,
        "_lineas",
        lambda _, cfg, *args: [
            {
                "cuenta": 1,
                "lado": "DEBITO" if cfg == ALTA else "CREDITO",
                "monto": Decimal(40),
            },
            {
                "cuenta": 2,
                "lado": "CREDITO" if cfg == ALTA else "DEBITO",
                "monto": Decimal(40),
            },
        ],
    )
    return conn


@pytest.mark.parametrize(
    ("codigo", "umbral", "esperado"),
    [
        ("61", False, "LIMITE_EXCEDIDO"),
        ("51", True, "FONDOS_INSUFICIENTES"),
        ("00", False, "CONFIGURACION_INTERBANCARIA_INCOMPLETA"),
        ("00", True, None),
    ],
)
def test_autorizador_nunca_confunde_limite_duro_y_umbral(
    monkeypatch, autorizador, codigo, umbral, esperado
):
    validar = Mock(
        return_value=(
            {"CodigoRespuesta": codigo, "RequiereAprobacion": umbral, "Comision": 0},
            [],
        )
    )
    monkeypatch.setattr(finanzas.nucleo, "autorizar", validar)
    if esperado:
        with pytest.raises(HTTPException) as error:
            finanzas.preparar_debito(autorizador, ACTOR, "001", DATOS)
        assert causa(error.value)[0] == esperado
    else:
        plan = finanzas.preparar_debito(autorizador, ACTOR, "001", DATOS)
        assert plan.requiere_aprobacion
        assert plan.lineas_reintegro == LINEAS
    assert validar.call_args.kwargs["capas"].aplicar_limite_institucional
    assert validar.call_args.kwargs["capas"].id_agencia_limite == "001"


def _fila(datos=DATOS, *, monetaria=True, orden=None):
    cuerpo = datos.model_dump(mode="json")
    cuerpo["monto"] = f"{datos.monto:.2f}"
    contenido = congelar(cuerpo)
    return {
        "IdIntencion": str(uuid4()),
        "IdOrganizacion": ACTOR.organizacion,
        "IdAgencia": "001",
        "Clave": "clave",
        "Actor": ACTOR.sujeto,
        "IdActor": ACTOR.id_interno,
        "Contenido": contenido.texto,
        "Huella": contenido.huella,
        "RequiereMonetaria": monetaria,
        "IdOrden": orden,
        "CorrelacionOrden": str(uuid4()),
        "IdSolicitudMonetaria": 92,
    }


def test_alta_sobre_umbral_persiste_solicitud_y_no_llama_debito(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    crear = Mock()
    encolar = Mock()
    monkeypatch.setattr(ordenes, "_crear_orden", crear)
    monkeypatch.setattr(ordenes.trabajos, "encolar", encolar)
    monkeypatch.setattr(
        finanzas,
        "preparar_debito",
        Mock(return_value=finanzas.Debito(FECHA, ALTA, DEV, 1, LINEAS, True)),
    )
    fila = _fila()
    monkeypatch.setattr(ordenes, "buscar_intencion", Mock(return_value=fila))
    respuesta = ordenes.alta(conn, ACTOR, "001", "clave", DATOS)
    assert respuesta.estado == "AutorizacionMonetaria" and respuesta.id_orden is None
    assert encolar.call_args.args[1].operacion == ordenes.MONETARIA
    crear.assert_not_called()


def test_aplicacion_monetaria_revalida_y_vincula_la_solicitud(monkeypatch):
    conn = Mock()
    fila = _fila()
    crear = Mock()
    prepara = Mock(return_value=finanzas.Debito(FECHA, ALTA, DEV, 1, LINEAS, True))
    monkeypatch.setattr(ordenes, "buscar_intencion", Mock(return_value=fila))
    monkeypatch.setattr(ordenes, "_crear_orden", crear)
    monkeypatch.setattr(finanzas, "preparar_debito", prepara)
    with pytest.raises(HTTPException):
        ordenes.aplicar_monetaria(
            conn, ACTOR, "001", fila["IdIntencion"], "alterada", 92
        )
    crear.assert_not_called()
    ordenes.aplicar_monetaria(
        conn, ACTOR, "001", fila["IdIntencion"], fila["Huella"].hex(), 92
    )
    prepara.assert_called_once_with(conn, ACTOR, "001", DATOS)
    assert crear.call_args.args[-1] == 92


def test_debito_registra_orden_y_publicacion_juntos(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value.scalar_one.return_value = 22
    plan = finanzas.Debito(FECHA, ALTA, DEV, 1, LINEAS, False)
    fila = _fila(monetaria=False)
    registrar = Mock(return_value=(40, 41))
    verificar = Mock()
    encolar = Mock()
    monkeypatch.setattr(finanzas, "registrar", registrar)
    monkeypatch.setattr(finanzas, "verificar_asiento", verificar)
    monkeypatch.setattr(ordenes.trabajos, "encolar", encolar)
    assert ordenes._crear_orden(conn, ACTOR, fila, DATOS, plan) == 22
    assert registrar.call_args.kwargs["naturaleza"] == "D"
    verificar.assert_called_once_with(
        conn, 41, 40, "001", FECHA.id_dia, LINEAS, invertir=True
    )
    assert encolar.call_args.args[0] is conn
    assert encolar.call_args.args[1].operacion == ordenes.ORDEN
    assert encolar.call_args.args[1].obligacion is True


def test_cancelacion_ajena_no_crea_trabajo(monkeypatch):
    with pytest.raises(HTTPException):
        ordenes.cancelar(Mock(), replace(ACTOR, agencias=("002",)), "001", 42)
    monkeypatch.setattr(
        ordenes, "buscar_orden", Mock(return_value={"CreadoPor": "otro"})
    )
    encolar = Mock()
    monkeypatch.setattr(ordenes.trabajos, "encolar", encolar)
    with pytest.raises(HTTPException) as error:
        ordenes.cancelar(Mock(), ACTOR, "001", 42)
    assert error.value.status_code == 404
    encolar.assert_not_called()


def test_registro_en_misma_conexion_y_vinculo_del_reintegro(monkeypatch):
    conn = MagicMock()
    conn.in_transaction.return_value = True
    monkeypatch.setattr(finanzas, "pais_agencia", Mock(return_value="ECU"))
    monkeypatch.setattr(finanzas, "bloquear_numeracion", Mock(return_value=True))
    monkeypatch.setattr(
        finanzas,
        "configuracion_canal",
        Mock(return_value=SimpleNamespace(prefijo="TIB", procesamiento="400001")),
    )
    monkeypatch.setattr(
        finanzas,
        "numerar_transaccion",
        Mock(
            return_value=SimpleNamespace(
                numero_comprobante="TIB-1",
                secuencial="000001",
                numero_autorizacion=None,
                codigo_procesamiento="400001",
                stan="000001",
                rrn="000000000001",
            )
        ),
    )
    insertar = Mock(return_value=81)
    vinculo = Mock()
    movimiento = Mock()
    motor = Mock(return_value=38)
    monkeypatch.setattr(finanzas.repository, "insertar_transaccion", insertar)
    monkeypatch.setattr(finanzas.repository, "vincular_solicitud", vinculo)
    monkeypatch.setattr(finanzas.repository, "aplicar_movimiento_cuenta", movimiento)
    monkeypatch.setattr(finanzas.nucleo.cobro_ventanilla, "registrar", Mock())
    monkeypatch.setattr(finanzas, "generar_asiento", motor)
    assert finanzas.registrar(
        conn,
        cfg=DEV,
        fecha=FECHA,
        agencia="001",
        cuenta=7,
        monto=Decimal(40),
        id_actor=5,
        capital=1,
        evento="I03",
        naturaleza="C",
        original=59,
        solicitud=92,
    ) == (81, 38)
    assert insertar.call_args.args[1]["id_relacionada"] == 59
    vinculo.assert_called_once_with(conn, 81, 92)
    movimiento.assert_called_once_with(
        conn, 81, 7, "C", None, Decimal(40), FECHA.id_dia
    )
    assert motor.call_args.args[0] is conn
    assert motor.call_args.args[1].cuentas_por_rol == {("PRODUCTO", "CAPITAL"): 1}
    conn.commit.assert_not_called()


def test_reintegro_difiere_si_cuenta_fuera_de_alcance(monkeypatch):
    monkeypatch.setattr(
        finanzas.repository, "obtener_cuenta", Mock(return_value={"IdAgencia": "002"})
    )
    with pytest.raises(HTTPException) as error:
        finanzas.verificar_compensacion(
            Mock(), DEV, FECHA, 7, Decimal(40), 1, LINEAS, "001"
        )
    assert causa(error.value)[0] == "REINTEGRO_CUENTA_NO_OPERABLE"


def test_proyecta_reintegro_una_vez_y_conserva_autor_de_decision(monkeypatch):
    conn = MagicMock()
    corr = uuid4()
    fila = {
        "IdOrden": 22,
        "IdOrganizacion": ACTOR.organizacion,
        "IdAgencia": "001",
        "CorrelacionOrden": str(corr),
        "Estado": "Creada",
        "IdCuentaOrigen": 7,
        "IdTransaccionInicial": 40,
        "IdActor": ACTOR.id_interno,
        "Principal": Decimal(40),
        "VersionNegocio": 1,
        "Reintegro": json.dumps({"cfg": asdict(DEV), "capital": 1, "lineas": LINEAS}),
    }
    i = ordenes._corr_orden(ACTOR.organizacion, "001", 22, ACTOR.sujeto, corr, HOY)
    trabajo = Trabajo(101, "Reintegrar", i, "token", 0, i.parametros()["huella"])
    monkeypatch.setattr(ordenes, "buscar_orden", Mock(return_value=fila))
    monkeypatch.setattr(finanzas, "fecha_operacion", Mock(return_value=FECHA))
    validar = Mock()
    registrar = Mock(return_value=(42, 43))
    verificar = Mock()
    monkeypatch.setattr(finanzas, "verificar_compensacion", validar)
    monkeypatch.setattr(finanzas, "registrar", registrar)
    monkeypatch.setattr(finanzas, "verificar_asiento", verificar)
    conn.execute.return_value.rowcount = 1
    decision = Decision(42, "Rechazada", None, "revisor", 70)
    ordenes.reintegrar(conn, trabajo, decision)
    validar.assert_called_once_with(conn, DEV, FECHA, 7, Decimal(40), 1, LINEAS, "001")
    assert registrar.call_args.kwargs["id_actor"] == 70
    assert registrar.call_args.kwargs["naturaleza"] == "C"
    verificar.assert_called_once_with(conn, 43, 42, "001", FECHA.id_dia, LINEAS)
    fila["Estado"] = "Rechazada"
    conn.scalar.return_value = 21
    ordenes.reintegrar(conn, trabajo, decision)
    registrar.assert_called_once()


def test_aprobadores_monetario_y_de_envio_tienen_capacidades_distintas():
    monetaria, envio = OPERACIONES
    con_permiso = replace(ACTOR, permisos=frozenset({ordenes.APROBAR_MONETARIA}))
    assert monetaria.permite_aprobar(con_permiso)
    assert not envio.permite_aprobar(con_permiso)
    assert monetaria.tipo_objetivo != envio.tipo_objetivo
    assert all(op.agencia_asignada and not op.solicitud_directa for op in OPERACIONES)


def test_consulta_filtra_solicitante_y_reintento_compara_huella():
    conn = MagicMock()
    fila = _fila()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = fila
    mismo = ordenes.alta(conn, ACTOR, "001", "clave", DATOS)
    assert str(mismo.id_intencion) == fila["IdIntencion"]
    with pytest.raises(HTTPException) as error:
        ordenes.alta(
            conn, ACTOR, "001", "clave", DATOS.model_copy(update={"concepto": "nuevo"})
        )
    assert causa(error.value)[0] == "CLAVE_IDEMPOTENCIA_REUTILIZADA"


@pytest.fixture
def recuperacion(monkeypatch):
    intencion = ordenes._corr_orden(
        ACTOR.organizacion, "001", 22, ACTOR.sujeto, uuid4(), HOY
    )
    servicio = MagicMock()
    servicio.identidad_vigente.return_value = ACTOR
    servicio.solicitar.return_value = 321
    worker = Recuperador(servicio)
    tomar = Mock()
    vigente = Mock(return_value=True)
    encolar = Mock()
    resolver = Mock()
    for nombre, funcion in (
        ("tomar", tomar),
        ("vigente", vigente),
        ("encolar", encolar),
        ("resolver", resolver),
    ):
        monkeypatch.setattr(trabajos, nombre, funcion)

    def trabajo(tipo):
        t = Trabajo(101, tipo, intencion, "token", 0, intencion.parametros()["huella"])
        tomar.return_value = t
        return t

    return worker, servicio, trabajo, encolar, resolver


def test_publicacion_durable_y_repeticion_de_solicitud(recuperacion):
    worker, servicio, trabajo, encolar, resolver = recuperacion
    t = trabajo("Publicar")
    with patch.object(worker, "_decision", return_value=None):
        assert worker.procesar_uno("org")
    assert servicio.solicitar.call_args.args[1] == ordenes.ORDEN
    assert encolar.call_args.args[1:] == (t.intencion, "Observar")
    assert resolver.call_args.kwargs["solicitud"] == 321
    servicio.solicitar.reset_mock()
    with patch.object(worker, "_decision", return_value=Decision(321, "Rechazada")):
        assert worker.procesar_uno("org")
    servicio.solicitar.assert_not_called()
    assert resolver.call_args.kwargs["resultado"] == "Rechazada"


def test_observador_solo_enciende_reintegro_si_decision_persistida(recuperacion):
    worker, _, trabajo, encolar, resolver = recuperacion
    t = trabajo("Observar")
    with patch.object(worker, "_decision", return_value=Decision(321, "Pendiente")):
        assert worker.procesar_uno("org")
    assert resolver.call_args.kwargs["estado"] == "Pendiente"
    encolar.assert_not_called()
    with patch.object(worker, "_decision", return_value=Decision(321, "Rechazada")):
        worker.procesar_uno("org")
    assert encolar.call_args.args[1:] == (t.intencion, "Reintegrar")
    encolar.reset_mock()
    with patch.object(worker, "_decision", return_value=Decision(321, "Fallida")):
        worker.procesar_uno("org")
    assert resolver.call_args.kwargs["estado"] == "Revision"
    encolar.assert_not_called()


def test_trabajo_financiero_sin_cuenta_operable_permanece_en_revision(recuperacion):
    worker, _, trabajo, _, resolver = recuperacion
    trabajo("Reintegrar")
    worker.reintegrar = Mock(
        side_effect=HTTPException(409, {"code": "CUENTA_NO_ACTIVA"})
    )
    with patch.object(worker, "_decision", return_value=Decision(321, "Rechazada")):
        worker.procesar_uno("org")
    assert resolver.call_args.kwargs["estado"] == "Revision"
    assert resolver.call_args.kwargs["codigo"] == "CUENTA_NO_ACTIVA"
