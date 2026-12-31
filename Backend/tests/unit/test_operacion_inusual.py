"""#845 · Regla, configuración y respuesta de las transferencias que esperan al cliente.

La reserva, la concurrencia y el aislamiento se prueban con SQL Server real en
tests/integration/test_operacion_inusual_sql.py.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.api.errors import problema
from app.core.config.logs import _AgregarTraceId
from app.core.database.db import cooperativa
from app.core.security import operador
from app.core.security.auth import id_usuario_auditoria, usuario_actual
from app.core.tareas.registro import TAREAS
from app.core.trazabilidad import en_traza
from app.main import app
from app.modules.caja import transferencias
from app.modules.caja.schemas import TransferenciaVentanilla
from app.modules.transacciones import confirmacion_cliente, inusuales, nucleo
from tests.sesion import usuario_con_roles

AHORA = datetime(2026, 12, 29, 12)
VALORES = {
    "TRX_INUSUAL_MULTIPLO": "5",
    "TRX_INUSUAL_VENTANA_DIAS": "90",
    "TRX_INUSUAL_MINIMO_HISTORIAL": "5",
    "TRX_INUSUAL_MONTO_MINIMO": "500",
    "TRX_INUSUAL_MONTO_SIN_HISTORIAL": "300",
    "TRX_INUSUAL_CANTIDAD_MINIMA": "10",
    "TRX_INUSUAL_PLAZO_HORAS": "24",
}
MIGRACIONES = Path(__file__).parents[2] / "migrations"


def _orden(monto: str) -> inusuales.Orden:
    return inusuales.Orden(
        id_cliente=11,
        id_cuenta=2,
        id_cuenta_destino=3,
        id_canal=4,
        tipo="Transferencia_Enviada",
        monto=Decimal(monto),
        comision=Decimal("0.50"),
        clave="INUSUAL00001",
        huella=b"h",
        contenido={"presentante": 11},
        id_cajero=1,
        id_jornada=55,
        agencia="001",
        id_solicitud=None,
        fecha_hora=AHORA,
    )


def _datos() -> TransferenciaVentanilla:
    return TransferenciaVentanilla.model_validate(
        {
            "idCuenta": 2,
            "idClientePresentante": 11,
            "monto": "80.00",
            "registroUnico": "INUSUAL00001",
            "numeroCuentaDestino": "AH000004",
        }
    )


def _dia(monkeypatch, monto: int = 0, cantidad: int = 0) -> None:
    dia = inusuales.Dia(Decimal(monto), cantidad)
    monkeypatch.setattr(inusuales, "_del_dia", MagicMock(return_value=dia))


@pytest.fixture
def regla(monkeypatch):
    """La regla con su perfil fijado; devuelve el doble que crea la reserva."""
    valores = dict(VALORES)
    monkeypatch.setattr(inusuales, "verificar_funcion", MagicMock())
    monkeypatch.setattr(inusuales, "valor", lambda _conn, clave, _f: valores[clave])
    monkeypatch.setattr(
        inusuales.cuentas_repo, "obtener_titular_cuenta", MagicMock(return_value=12)
    )
    monkeypatch.setattr(
        inusuales,
        "perfil",
        MagicMock(return_value=inusuales.Perfil(8, Decimal(200), 8)),
    )
    _dia(monkeypatch)
    monkeypatch.setattr(inusuales.retenciones, "cuenta", MagicMock(return_value={}))
    monkeypatch.setattr(inusuales.entidad, "id_actual", lambda: 1)
    monkeypatch.setattr(inusuales.eventos, "operacion_por_confirmar", MagicMock())
    reserva = MagicMock(return_value=70)
    monkeypatch.setattr(inusuales.retenciones, "crear_retencion", reserva)
    return valores, reserva


def _conn() -> MagicMock:
    conn = MagicMock()
    conn.execute.return_value.scalar_one.return_value = 9
    return conn


@pytest.mark.parametrize(
    ("cantidad", "promedio", "limite"),
    [
        (4, "9000", "300"),  # sin historial suficiente, el promedio no cuenta
        (5, "200", "1000"),
        (5, "20", "500"),  # el mínimo protege a quien mueve poco
        (5, "200.333", "1001.66"),
    ],
)
def test_limite_segun_el_historial(regla, cantidad, promedio, limite):
    config = inusuales.configuracion(MagicMock(), AHORA.date())
    perfil = inusuales.Perfil(cantidad, Decimal(promedio), 1)
    assert inusuales._limite(perfil, config) == Decimal(limite)


@pytest.mark.parametrize(
    ("cantidad", "dias", "limite"),
    [
        (0, 0, 10),  # sin historial no hay división
        (4, 1, 10),  # historial insuficiente: rige solo el mínimo
        (20, 20, 10),  # promedio bajo: el mínimo protege
        (60, 5, 60),  # 5 veces 12 por día
        (22, 7, 15),  # 15,71 se trunca
    ],
)
def test_limite_de_cantidad_segun_el_historial(regla, cantidad, dias, limite):
    config = inusuales.configuracion(MagicMock(), AHORA.date())
    perfil = inusuales.Perfil(cantidad, Decimal(1), dias)
    assert inusuales._limite_cantidad(perfil, config) == limite


def test_solo_se_retiene_por_encima_del_limite(regla):
    _, reserva = regla
    conn = _conn()
    assert inusuales.retener(conn, _orden("1000.00")) is None
    reserva.assert_not_called()

    pendiente = inusuales.retener(conn, _orden("1000.01"))
    assert pendiente is not None
    assert pendiente.id_operacion == 9
    assert pendiente.vence.replace(tzinfo=None) == AHORA + timedelta(hours=24)
    # Se reserva también la comisión, con una clave que distingue la entidad
    assert reserva.call_args.args[2].monto == Decimal("1000.51")
    assert reserva.call_args.kwargs["clave"] == "INUSUAL:1:4:INUSUAL00001"


def test_lo_enviado_en_el_dia_suma(regla, monkeypatch):
    _dia(monkeypatch, monto=900)
    assert inusuales.retener(_conn(), _orden("100")) is None
    assert inusuales.retener(_conn(), _orden("101")) is not None


def test_en_el_limite_de_cantidad_pasa_y_uno_mas_se_retiene(regla, monkeypatch):
    _, reserva = regla
    _dia(monkeypatch, cantidad=9)  # con la actual, 10
    assert inusuales.retener(_conn(), _orden("1")) is None
    reserva.assert_not_called()

    _dia(monkeypatch, cantidad=10)
    conn = _conn()
    assert inusuales.retener(conn, _orden("1")) is not None
    fila = conn.execute.call_args.args[1]
    # Retenida solo por cantidad: el monto queda bajo su límite
    assert (fila["cantidad_dia"], fila["limite_cantidad"]) == (11, 10)
    assert (fila["acumulado"], fila["limite"]) == (1, 1000)


def test_retenida_por_monto_tambien_guarda_la_cantidad(regla):
    conn = _conn()
    assert inusuales.retener(conn, _orden("5000")) is not None
    fila = conn.execute.call_args.args[1]
    assert (fila["cantidad_dia"], fila["limite_cantidad"]) == (1, 10)


def test_sin_el_parametro_de_cantidad_no_pasa_nada(regla, monkeypatch):
    valores, reserva = regla

    def valor(_conn, clave, _fecha):
        if clave == "TRX_INUSUAL_CANTIDAD_MINIMA":
            raise problema(404, "PARAMETRO_NO_ENCONTRADO", "No.")
        return valores[clave]

    monkeypatch.setattr(inusuales, "valor", valor)
    with pytest.raises(HTTPException, match="CONFIGURACION_INCOMPLETA") as error:
        inusuales.retener(_conn(), _orden("1"))
    assert error.value.status_code == 503
    reserva.assert_not_called()


def test_entre_cuentas_propias_no_calcula_nada(regla, monkeypatch):
    monkeypatch.setattr(
        inusuales.cuentas_repo, "obtener_titular_cuenta", MagicMock(return_value=11)
    )
    conn = _conn()
    assert inusuales.retener(conn, _orden("9000")) is None
    conn.execute.assert_not_called()


def test_sin_la_funcion_no_se_consulta_nada(regla, monkeypatch):
    apagada = MagicMock(side_effect=problema(404, "FUNCION_NO_HABILITADA", "No."))
    monkeypatch.setattr(inusuales, "verificar_funcion", apagada)
    conn = _conn()
    assert inusuales.retener(conn, _orden("9000")) is None
    conn.execute.assert_not_called()

    # Cualquier otro fallo del interruptor no se confunde con apagado
    apagada.side_effect = problema(503, "PARAMETRO_ERROR", "No.")
    with pytest.raises(HTTPException) as error:
        inusuales.retener(conn, _orden("9000"))
    assert error.value.status_code == 503


@pytest.mark.parametrize("clave", list(VALORES))
@pytest.mark.parametrize("malo", ["0", "-1", "NaN", "Infinity", "", "x", None])
def test_configuracion_invalida_detiene_la_operacion(regla, clave, malo):
    valores, reserva = regla
    valores[clave] = malo
    with pytest.raises(HTTPException, match="CONFIGURACION_INCOMPLETA") as error:
        inusuales.retener(_conn(), _orden("1"))
    assert error.value.status_code == 503
    reserva.assert_not_called()


@pytest.mark.parametrize(
    ("clave", "malo"),
    [
        ("TRX_INUSUAL_VENTANA_DIAS", "1"),
        ("TRX_INUSUAL_PLAZO_HORAS", "1.5"),
        ("TRX_INUSUAL_CANTIDAD_MINIMA", "10.5"),
    ],
)
def test_plazos_que_no_sirven_se_rechazan(regla, clave, malo):
    regla[0][clave] = malo
    with pytest.raises(HTTPException, match="CONFIGURACION_INCOMPLETA"):
        inusuales.configuracion(MagicMock(), AHORA.date())


def _guardada(**cambios) -> MagicMock:
    fila = {
        "IdOperacion": 9,
        "Huella": b"h",
        "IdCajero": 1,
        "IdJornadaCaja": 55,
        "Estado": "Pendiente",
        "Vence": AHORA,
    }
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        fila | cambios
    )
    return conn


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"Huella": b"otra"}, "REGISTRO_UNICO_REUTILIZADO"),
        ({"IdCajero": 2}, "REGISTRO_UNICO_REUTILIZADO"),
        ({"IdJornadaCaja": 56}, "REGISTRO_UNICO_REUTILIZADO"),
        ({"Estado": "Rechazada"}, "OPERACION_RECHAZADA_POR_CLIENTE"),
        ({"Estado": "Expirada"}, "OPERACION_EXPIRADA"),
        ({"Estado": "Fallida"}, "OPERACION_NO_COMPLETADA"),
    ],
)
def test_repetir_una_orden_cerrada_o_ajena_se_rechaza(cambios, codigo):
    with pytest.raises(HTTPException, match=codigo) as error:
        inusuales.recuperar(_guardada(**cambios), 4, "K", b"h", 1, 55)
    assert error.value.status_code == 409


def test_repetir_una_orden_pendiente_devuelve_la_misma():
    recuperada = inusuales.recuperar(_guardada(), 4, "K", b"h", 1, 55)
    assert recuperada == inusuales.OperacionPendiente(id_operacion=9, vence=AHORA)


def test_la_api_responde_202_con_cuerpo_propio(monkeypatch):
    cajero = usuario_con_roles("CAJERO")
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: cajero)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: MagicMock())
    pendiente = inusuales.OperacionPendiente(id_operacion=9, vence=AHORA)
    monkeypatch.setattr(
        transferencias,
        "transferir",
        MagicMock(side_effect=[(pendiente, False), (pendiente, True)]),
    )
    client = TestClient(app)
    ruta = "/api/v1/caja/jornadas/55/transferencias"
    cuerpo = {
        "idCuenta": 2,
        "idClientePresentante": 11,
        "monto": "80.00",
        "registroUnico": "INUSUAL00001",
        "numeroCuentaDestino": "AH000004",
    }
    primera = client.post(ruta, json=cuerpo)
    assert primera.status_code == 202, primera.text
    assert "Idempotent-Replay" not in primera.headers
    datos = primera.json()
    assert datetime.fromisoformat(datos.pop("vence")).replace(tzinfo=None) == AHORA
    assert datos == {
        "idOperacion": 9,
        "estado": "PendienteCliente",
        "requiereConfirmacionCliente": True,
    }
    repetida = client.post(ruta, json=cuerpo)
    assert repetida.status_code == 202
    assert repetida.headers["Idempotent-Replay"] == "true"
    assert repetida.json() == primera.json()


def test_no_hay_rutas_para_que_el_personal_responda_por_el_cliente():
    fuentes = (Path(__file__).parents[2] / "app").rglob("router*.py")
    assert not [r for r in fuentes if "confirmacion_cliente" in r.read_text("utf-8")]


def test_los_demas_canales_no_retienen():
    adaptador = nucleo.AdaptadorCanal(MagicMock())
    peticion = nucleo.Peticion(usuario_con_roles("CAJERO"), 1, "", "K", b"")
    assert (
        adaptador.retener(MagicMock(), peticion, "Retiro", Decimal(9000), Decimal(0))
        is None
    )
    assert adaptador.exige_horario


def test_el_destino_se_activa_al_mover_dinero_y_no_al_validar(monkeypatch):
    conn = MagicMock()
    adaptador = transferencias.AdaptadorTransferencia(
        MagicMock(), usuario_con_roles("CAJERO"), 1, 55, _datos(), b"", ""
    )
    adaptador.destino = 4
    adaptador.agencia = "001"
    peticion = nucleo.Peticion(adaptador.usuario, 1, "", "K", b"")
    peticion.fecha_hora = AHORA
    peticion.id_fecha_contable = 19
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "C"})
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    monkeypatch.setattr(
        nucleo, "autorizar", lambda *_, **__: ({"CodigoRespuesta": "00"}, [])
    )
    monkeypatch.setattr(adaptador, "_catalogo", MagicMock())
    activar = MagicMock(return_value=True)
    monkeypatch.setattr(transferencias, "activar_si_corresponde", activar)

    adaptador.verificar_custodio(conn, peticion, Decimal(80), False)
    activar.assert_called_once()
    conn.begin_nested.return_value.rollback.assert_called_once_with()

    adaptador.catalogar(conn)
    assert activar.call_count == 2

    # Un destino que ya estaba activo no se toca otra vez
    activar.return_value = False
    adaptador.verificar_custodio(conn, peticion, Decimal(80), False)
    adaptador.catalogar(conn)
    assert activar.call_count == 3


@pytest.mark.parametrize("retenida", [True, False])
def test_la_auditoria_no_registra_como_exitosa_una_transferencia_retenida(
    monkeypatch, retenida
):
    eventos = []
    monkeypatch.setattr(operador.audit, "registrar", eventos.append)
    with operador.auditar(
        "CAJ_TRANSFERENCIA",
        "Transacciones.Transaccion",
        usuario_con_roles("CAJERO"),
        "",
        "x",
    ) as registro:
        if retenida:
            registro.sustituir("TRX_INUSUAL_RETENIDA", inusuales.TABLA, "9")
    (evento,) = eventos
    assert (evento.accion, evento.tabla, evento.id_registro) == (
        ("TRX_INUSUAL_RETENIDA", inusuales.TABLA, "9")
        if retenida
        else ("CAJ_TRANSFERENCIA", "Transacciones.Transaccion", None)
    )


def test_un_error_al_vencer_se_registra_con_la_misma_traza_y_sigue(monkeypatch, caplog):
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.scalars.return_value.all.return_value = [1, 2, 3]
    monkeypatch.setattr(confirmacion_cliente, "get_engine", lambda _: engine)
    monkeypatch.setattr(confirmacion_cliente.nucleo, "reloj", lambda _: AHORA)
    vencer = MagicMock(side_effect=[RuntimeError("detalle interno"), True, False])
    monkeypatch.setattr(confirmacion_cliente, "vencer", vencer)
    filtro = _AgregarTraceId()
    caplog.handler.addFilter(filtro)
    try:
        with en_traza("traza-845"):
            conteo = confirmacion_cliente.vencer_pendientes()
    finally:
        caplog.handler.removeFilter(filtro)
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (3, 1, 1)
    [linea] = caplog.records
    assert linea.trace_id == "traza-845"
    assert "confirmar 1 " in linea.getMessage()
    assert "RuntimeError" in linea.getMessage()
    assert "detalle interno" not in caplog.text


def test_la_funcion_y_la_tarea_nacen_apagadas():
    assert "TRX_VENCER_INUSUALES" in TAREAS
    valores = (
        MIGRACIONES / "cooperativa/202612291601_trx_operacion_inusual_valores.up.sql"
    ).read_text("utf-8")
    valores += (
        MIGRACIONES
        / "cooperativa/202612311201_trx_operacion_inusual_frecuencia_valores.up.sql"
    ).read_text("utf-8")
    seguridad = (
        MIGRACIONES / "seguridad/202612291602_trx_operacion_inusual.up.sql"
    ).read_text("utf-8")
    assert f"('{inusuales.FUNCION}', N'false')" in valores
    for clave in VALORES:
        assert f"'{clave}'" in valores
    assert "TRX_VENCER_INUSUALES" in seguridad
    assert "v.VentanaEsperadaMin, 'I'\nFROM" in seguridad
