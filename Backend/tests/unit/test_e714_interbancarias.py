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
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import aprobaciones, finanzas, ordenes, trabajos
from app.modules.interbancarias.aprobaciones import OPERACIONES
from app.modules.interbancarias.configuracion import Configuracion
from app.modules.interbancarias.contratos import AltaOrden
from app.modules.interbancarias.correlacion import Correlacion, Decision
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
    monkeypatch.setattr(finanzas.nucleo, "fijar_fecha_contable", Mock(return_value=3))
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
    monkeypatch.setattr(finanzas.actividades, "verificar", lambda *_: None)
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


@pytest.mark.parametrize(
    ("confirmada", "codigo_esperado"),
    [
        (Decision(321, "Cancelada"), None),
        (Decision(321, "Pendiente"), "DECISION_PENDIENTE"),
    ],
)
def test_cancelacion_concurrente_relee_la_decision_durable(
    recuperacion, monkeypatch, confirmada, codigo_esperado
):
    worker, servicio, trabajo, encolar, resolver = recuperacion
    t = trabajo("Cancelar")
    servicio.registro.obtener.return_value = SimpleNamespace(
        solicitud_correlacionada=True, cancelable_por_solicitante=True
    )
    servicio.resolver.side_effect = HTTPException(
        409, {"code": "SOLICITUD_YA_RESUELTA"}
    )
    monkeypatch.setattr(
        Correlacion,
        "cerrar_sin_publicar",
        Mock(return_value=Decision(321, "Pendiente")),
    )
    with patch.object(worker, "_decision", side_effect=[None, confirmada]):
        assert worker.procesar_uno("org")
    servicio.puede_solicitar.assert_called_once_with(
        ACTOR, servicio.registro.obtener.return_value, t.intencion.objetivo
    )
    assert servicio.resolver.call_args.args[:3] == (ACTOR, 321, "Cancelada")
    if codigo_esperado:
        assert resolver.call_args.kwargs["estado"] == "Pendiente"
        assert resolver.call_args.kwargs["codigo"] == codigo_esperado
        encolar.assert_not_called()
    else:
        assert resolver.call_args.kwargs["resultado"] == "Cancelada"
        assert encolar.call_args.args[1:] == (t.intencion, "Observar")


def test_cancelacion_no_autorizada_no_cierra_la_correlacion(recuperacion, monkeypatch):
    worker, servicio, trabajo, encolar, resolver = recuperacion
    trabajo("Cancelar")
    servicio.registro.obtener.return_value = SimpleNamespace(
        solicitud_correlacionada=True, cancelable_por_solicitante=False
    )
    cerrar = Mock()
    monkeypatch.setattr(Correlacion, "cerrar_sin_publicar", cerrar)
    with patch.object(worker, "_decision", return_value=None):
        assert worker.procesar_uno("org")
    assert resolver.call_args.kwargs["codigo"] == "SIN_PERMISO"
    assert resolver.call_args.kwargs["estado"] == "Revision"
    cerrar.assert_not_called()
    servicio.resolver.assert_not_called()
    encolar.assert_not_called()


def test_publicacion_ya_cancelada_no_crea_solicitud_y_permite_observar(recuperacion):
    worker, servicio, trabajo, encolar, resolver = recuperacion
    t = trabajo("Publicar")
    servicio.solicitar.side_effect = HTTPException(
        409, {"code": "CORRELACION_CANCELADA"}
    )
    with patch.object(worker, "_decision", return_value=None):
        assert worker.procesar_uno("org")
    assert resolver.call_args.kwargs == {
        "estado": "Hecho",
        "resultado": "Cancelada",
        "solicitud": None,
    }
    assert encolar.call_args.args[1:] == (t.intencion, "Observar")


def test_reintegro_valida_decision_y_token_antes_de_pagar(recuperacion, monkeypatch):
    worker, _, trabajo, _, resolver = recuperacion
    t = trabajo("Reintegrar")
    compensar = Mock()
    vigente = Mock(side_effect=[False, True])
    monkeypatch.setattr(trabajos, "vigente", vigente)
    with patch.object(worker, "_decision", return_value=Decision(321, "Ejecutada")):
        assert worker.procesar_uno("org")
    assert resolver.call_args.kwargs["codigo"] == "REINTEGRO_SIN_DECISION"
    vigente.assert_not_called()
    decision = Decision(321, "Rechazada")
    with patch.object(worker, "_decision", return_value=decision):
        assert worker.procesar_uno("org")
        assert resolver.call_args.kwargs["codigo"] == "REINTEGRO_NO_CONFIGURADO"
        worker.reintegrar = compensar
        resolver.reset_mock()
        assert worker.procesar_uno("org")
        compensar.assert_not_called()
        resolver.assert_not_called()
        assert worker.procesar_uno("org")
    assert compensar.call_args.args[1:] == (t, decision)
    assert resolver.call_args.kwargs == {"estado": "Hecho", "resultado": "Rechazada"}


def test_monetaria_revalida_huella_y_banderas_al_aplicar(monkeypatch):
    objetivo = Objetivo(ordenes.TIPO_INTENCION, "intencion", "001")
    contenido = {"org": "org", "huella": "12"}
    buscar = Mock(
        return_value={"IdOrden": None, "RequiereMonetaria": True, "Huella": b"\x12"}
    )
    monkeypatch.setattr(ordenes, "buscar_intencion", buscar)
    manejador = aprobaciones.Monetaria()
    conn = Mock()
    assert manejador.preparar(conn, objetivo, contenido, HOY).despues == {
        "idIntencion": "intencion"
    }
    buscar.return_value = buscar.return_value | {"Huella": b"\x13"}
    with pytest.raises(HTTPException) as error:
        manejador.preparar(conn, objetivo, contenido, HOY)
    assert causa(error.value)[0] == "SOLICITUD_DESACTUALIZADA"
    monkeypatch.setattr(aprobaciones.identidad, "vigente", Mock(return_value=ACTOR))
    aplicar = Mock(side_effect=HTTPException(404, {"code": "FUNCION_NO_DISPONIBLE"}))
    monkeypatch.setattr(ordenes, "aplicar_monetaria", aplicar)
    with pytest.raises(HTTPException) as error:
        manejador.aplicar(conn, objetivo, contenido, ACTOR.sujeto, 321)
    assert causa(error.value)[0] == "SOLICITUD_DESACTUALIZADA"
    aplicar.assert_called_once_with(conn, ACTOR, "001", "intencion", "12", 321)
    fallo = HTTPException(503, {"code": "DEPENDENCIA_NO_DISPONIBLE"})
    aplicar.side_effect = fallo
    with pytest.raises(HTTPException) as error:
        manejador.aplicar(conn, objetivo, contenido, ACTOR.sujeto, 321)
    assert error.value is fallo


def test_aprobacion_y_cancelacion_protegen_al_autor_y_el_alcance(monkeypatch):
    conn = MagicMock()
    fila = {
        "IdOrden": 22,
        "IdOrganizacion": "org",
        "IdAgencia": "001",
        "Estado": "Creada",
        "CreadoPor": ACTOR.sujeto,
        "IdActor": ACTOR.id_interno,
        "VersionNegocio": 1,
        "CorrelacionOrden": uuid4(),
        "FechaAlta": HOY,
        "Principal": Decimal(40),
    }
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = fila
    conn.execute.return_value.rowcount = 1
    encolar = Mock(return_value=50)
    monkeypatch.setattr(trabajos, "encolar", encolar)
    assert ordenes.cancelar(conn, ACTOR, "001", 22) == 50
    assert encolar.call_args.args[1].correlacion == fila["CorrelacionOrden"]
    assert encolar.call_args.args[2] == "Cancelar"
    with pytest.raises(HTTPException) as error:
        ordenes.cancelar(conn, replace(ACTOR, id_interno=55), "001", 22)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        ordenes.cancelar(conn, ACTOR, "002", 22)
    assert error.value.status_code == 403
    encolar.assert_called_once()
    manejador = aprobaciones.Envio()
    objetivo = Objetivo(ordenes.TIPO_ORDEN, "22", "001")
    assert (
        manejador.preparar(conn, objetivo, {"org": "org"}, HOY).despues["estado"]
        == "Aprobada"
    )
    with pytest.raises(HTTPException) as error:
        manejador.aplicar(conn, objetivo, {"org": "org"}, "otro", 123)
    assert causa(error.value)[0] == "SOLICITUD_DESACTUALIZADA"
    manejador.aplicar(conn, objetivo, {"org": "org"}, ACTOR.sujeto, 123)
    assert conn.execute.call_args_list[-2].args[1]["nuevo"] == "Aprobada"
    assert conn.execute.call_args.args[1]["evento"] == "TIB_ORDEN_ESTADO"
    fila["Estado"] = "Aprobada"
    conn.scalar.return_value = None
    with pytest.raises(HTTPException) as error:
        ordenes.cancelar(conn, ACTOR, "001", 22)
    assert causa(error.value)[0] == "ORDEN_NO_CREADA"
    conn.scalar.return_value = 50
    assert ordenes.cancelar(conn, ACTOR, "001", 22) == 50
    encolar.assert_called_once()


def test_listado_y_detalle_preservan_privacidad_y_estado_de_recuperacion(monkeypatch):
    conn = Mock()
    fila = {
        "IdOrden": 22,
        "Estado": "Creada",
        "IdAgencia": "001",
        "IdInstitucion": 2,
        "Principal": Decimal(40),
        "FechaCreacion": AHORA,
        "IdTransaccionInicial": 7,
        "CreadoPor": "otro",
        "IdLote": None,
        "CorrelacionOrden": uuid4(),
    }
    cursor = conn.execute.return_value
    cursor.mappings.return_value = [fila]
    assert ordenes.listar(conn, ACTOR, "001", 20)[0].id_orden == 22
    assert conn.execute.call_args.args[1] == {
        "org": "org",
        "agencia": "001",
        "desde": 20,
        "actor": ACTOR.sujeto,
        "todas": False,
    }
    monkeypatch.setattr(ordenes, "buscar_orden", Mock(return_value=fila))
    conn.execute.reset_mock()
    with pytest.raises(HTTPException) as error:
        ordenes.detalle(conn, ACTOR, "001", 22)
    assert error.value.status_code == 404
    conn.execute.assert_not_called()

    supervisor = replace(ACTOR, permisos=frozenset({ordenes.APROBAR_ORDEN}))
    cursor_eventos, cursor_cola = Mock(), Mock()
    cursor_eventos.mappings.return_value.all.return_value = [
        {"evento": "TIB_ORDEN_ESTADO", "estado_nuevo": "Creada", "fecha_utc": AHORA}
    ]
    cursor_cola.mappings.return_value = [
        {"Tipo": "Publicar", "Estado": "Hecho", "IdSolicitud": 321},
        {"Tipo": "Observar", "Estado": "Pendiente", "IdSolicitud": 321},
        {"Tipo": "Cancelar", "Estado": "EnCurso"},
    ]
    conn.execute.side_effect = [cursor_eventos, cursor_cola]
    conn.scalar.side_effect = [1, "Revision"]
    detalle = ordenes.detalle(conn, supervisor, "001", 22)
    assert detalle.id_solicitud == 321 and detalle.estado_recuperacion == "Pendiente"
    assert (
        detalle.estado_resultado == "Revision"
        and detalle.estado_cancelacion == "EnCurso"
    )
    assert detalle.historial[0].evento == "TIB_ORDEN_ESTADO"
    assert conn.execute.call_args.args[1] == {
        "org": "org",
        "agencia": "001",
        "corr": str(fila["CorrelacionOrden"]),
    }
