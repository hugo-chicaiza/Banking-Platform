"""Criterios E6-09 y límites de autorización del productor de redenciones."""

from contextlib import nullcontext
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, Mock, call

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.security.auth import usuario_actual
from app.core.security.operador import RegistroAuditado
from app.main import app
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth import agencias
from app.modules.cuentas import aportes, aportes_api, aportes_pago
from app.modules.cuentas import aportes_repository as repo
from app.modules.transacciones.contabilidad_ventanilla import ConfiguracionCanal
from app.modules.transacciones.dependencias import Numeracion
from tests.sesion import usuario_con_roles


@pytest.fixture(autouse=True)
def sin_matriz_de_oficina(monkeypatch: pytest.MonkeyPatch) -> None:
    """La matriz por oficina (PAR-I01) se prueba en test_par_i01_actividades."""
    monkeypatch.setattr(
        "app.modules.organizacion.actividades.verificar", lambda *_: None
    )


FECHA = date(2026, 12, 8)
OBJETIVO = Objetivo("Cuenta", "501", "001")


def _detalle(error: HTTPException) -> dict:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return detalle


@pytest.fixture
def conn():
    return MagicMock(spec=Connection)


@pytest.fixture
def cuenta(monkeypatch):
    datos = {
        "IdCuenta": 501,
        "IdCliente": 100,
        "Estado": "Activa",
        "EstadoCliente": "Activo",
        "ProductoActivo": True,
        "Saldo": Decimal("100.00"),
        "SaldoRetenido": Decimal("0.00"),
        "MontoAperturaAplicado": Decimal("20.00"),
        "TipoCliente": "Natural",
        "IdSubProducto": 9,
    }
    monkeypatch.setattr(repo, "cuenta", Mock(return_value=datos))
    monkeypatch.setattr(repo, "total_aportes_cliente", lambda *_: datos["Saldo"])
    monkeypatch.setattr(repo, "redencion", Mock(return_value=None))
    monkeypatch.setattr(repo, "retenciones_activas", Mock(return_value=False))
    monkeypatch.setattr(aportes, "fecha_contable", Mock(return_value=FECHA))
    monkeypatch.setattr(aportes, "_deudas", Mock(return_value=Decimal(0)))
    monkeypatch.setattr(
        aportes.general,
        "valor",
        Mock(return_value=[]),
    )
    return datos


def test_tope_usa_cierre_mensual_institucional(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "cierre_anterior", Mock(return_value=(2026, 11)))
    monkeypatch.setattr(repo, "grupo_capital", Mock(return_value=84))
    balance = Mock(
        return_value={
            "cuentas": [
                {"id_cuenta_contable": 84, "saldo_final": Decimal("3000.00")},
            ]
        }
    )
    monkeypatch.setattr(aportes.libros, "balance_comprobacion", balance)
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=Decimal(5)))
    aportes.validar_aporte(conn, 501, "001", Decimal("50.00"), FECHA)
    with pytest.raises(HTTPException) as error:
        aportes.validar_aporte(conn, 501, "001", Decimal("50.01"), FECHA)
    assert error.value.status_code == 422
    assert _detalle(error.value)["code"] == "TOPE_APORTES_EXCEDIDO"
    assert _detalle(error.value)["bloqueos"] == ["Monto permitido: USD 50.00"]
    balance.assert_called_with(conn, date(2026, 11, 1), date(2026, 11, 30), None, 4)


def test_primer_aporte_debe_alcanzar_minimo(conn, cuenta, monkeypatch):
    cuenta["Estado"] = "PendienteDeposito"
    cuenta["Saldo"] = Decimal("0.00")
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("150.00")))
    with pytest.raises(HTTPException) as error:
        aportes.validar_aporte(conn, 501, "001", Decimal("19.99"), FECHA)
    assert _detalle(error.value)["code"] == "MONTO_BAJO_APERTURA"
    aportes.validar_aporte(conn, 501, "001", Decimal("20.00"), FECHA)


def test_liquidacion_rechaza_productos_vinculados(conn, cuenta, monkeypatch):
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=["CRE001"]))
    vinculados = Mock(return_value=True)
    monkeypatch.setattr(repo, "producto_vinculado", vinculados)
    with pytest.raises(HTTPException) as error:
        aportes.AprobarLiquidacion().preparar(
            conn, OBJETIVO, {"causa": "Exclusion"}, FECHA
        )
    assert error.value.status_code == 409
    assert _detalle(error.value)["code"] == "CLIENTE_CON_PRODUCTOS"
    vinculados.assert_called_once_with(conn, 100, ["CRE001"])


def test_aprobacion_guarda_neto_en_servidor(conn, cuenta, monkeypatch):
    monkeypatch.setattr(aportes, "_deudas", Mock(return_value=Decimal("10.00")))
    guardar = Mock()
    monkeypatch.setattr(repo, "guardar_redencion", guardar)
    operacion = registro_inicial().obtener(aportes.CODIGO, "Cuenta")
    assert operacion.permiso_aprobacion == "cuentas:aprobar"
    assert not operacion.solicitud_directa
    propuesta = {"causa": "Exclusion"}
    plan = operacion.manejador.preparar(conn, OBJETIVO, propuesta, FECHA)
    assert plan.despues["montoNeto"] == "90.00"
    operacion.manejador.aplicar(conn, OBJETIVO, propuesta, "asesor", 9)
    guardar.assert_called_once_with(
        conn, 501, 9, "Exclusion", Decimal("100.00"), Decimal("10.00"), FECHA
    )


def test_pago_voluntario_requiere_asamblea(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(
        repo, "redencion", Mock(return_value={"Causa": "RetiroVoluntario"})
    )
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=None))
    with pytest.raises(HTTPException) as error:
        aportes.preparar_pago(conn, 501, "001", FECHA)
    assert error.value.status_code == 409
    assert _detalle(error.value)["code"] == "BALANCES_NO_APROBADOS"


def test_asignacion_reparte_el_remanente_anual(conn, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=FECHA))
    monkeypatch.setattr(
        repo,
        "asignaciones_pendientes",
        Mock(
            return_value=[
                {"IdRedencion": 1, "Pendiente": Decimal("100.00")},
                {"IdRedencion": 2, "Pendiente": Decimal("300.00")},
            ]
        ),
    )
    monkeypatch.setattr(repo, "total_anual", Mock(return_value=Decimal("100.00")))
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("300.00")))
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=True))
    guardar = Mock()
    monkeypatch.setattr(repo, "guardar_asignaciones", guardar)
    respuesta = aportes.asignar_redenciones(conn, FECHA)
    assert respuesta.asignado == Decimal("200.00")
    guardar.assert_called_once_with(
        conn,
        [
            {"redencion": 1, "anio": 2026, "monto": Decimal("50.00")},
            {"redencion": 2, "anio": 2026, "monto": Decimal("150.00")},
        ],
    )


def test_fallecimiento_autoriza_todo_lo_pendiente(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(
        repo,
        "redencion",
        Mock(
            return_value={
                "IdRedencion": 17,
                "Causa": "Fallecimiento",
                "MontoNeto": Decimal("100.00"),
                "MontoPagado": Decimal(0),
                "MontoDeudas": Decimal(0),
            }
        ),
    )
    pago = aportes.preparar_pago(conn, 501, "001", FECHA)
    assert pago.monto == Decimal("100.00")
    assert not pago.sujeto_a_tope


def test_montos_y_agencia_no_son_campos_editables():
    with pytest.raises(ValidationError):
        aportes.SolicitarLiquidacion.model_validate(
            {"causa": "Exclusion", "montoNeto": 1}
        )
    with pytest.raises(ValidationError):
        aportes_pago.RedimirEnAhorro.model_validate({"idCuentaDestino": "12"})
    with pytest.raises(ValidationError):
        aportes.RegistrarAsamblea.model_validate(
            {"anioEjercicio": 2025, "fechaAprobacion": 1234}
        )


@pytest.mark.parametrize("rol", ["AUDITOR", "CAJERO"])
def test_endpoint_escritura_rechaza_roles_sin_acceso(rol, conn, monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles(rol)
    )
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    resultado = TestClient(app).post(
        "/api/v1/cuentas/501/liquidacion-aportes", json={"causa": "Exclusion"}
    )
    assert resultado.status_code == 403


@pytest.mark.parametrize(
    "rol,matriz,estado",
    [
        ("ADMIN", True, 200),
        ("CONTADOR", True, 200),
        ("SUPERVISOR", True, 403),
        ("ADMIN", False, 403),
    ],
)
def test_control_anual_consulta_en_matriz_sin_requerir_contador(
    rol, matriz, estado, conn, monkeypatch
):
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles(rol)
    )
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _: matriz)
    monkeypatch.setattr(aportes, "fecha_contable", lambda _: FECHA)
    control = Mock(
        return_value=aportes.ControlAnualRedenciones(
            anio=2026,
            fecha_contable=FECHA,
            cierre_ejercicio_anterior=None,
            fecha_aprobacion_estados=None,
            estados_aprobados=False,
            aplica_tope=None,
            capital_referencia=None,
            porcentaje=None,
            tope_anual=None,
            monto_asignado=Decimal(0),
            monto_utilizado=Decimal(0),
            saldo_restante=None,
            saldo_por_asignar=None,
            distribucion_por_agencia=[],
            bloqueos=[],
        )
    )
    monkeypatch.setattr(aportes, "control_anual", control)
    respuesta = TestClient(app).get(
        "/api/v1/contabilidad/redenciones-aportes/control-anual"
    )
    assert respuesta.status_code == estado
    if estado == 200:
        assert respuesta.json()["anio"] == 2026
        control.assert_called_once_with(conn, FECHA)
    else:
        control.assert_not_called()


def test_admin_no_registra_asamblea_ni_distribuye_el_tope(conn, monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles("ADMIN")
    )
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _: True)
    # La función compartida de cierre mensual no basta para escribir redenciones.
    monkeypatch.setattr(
        "app.modules.seguridad.funciones.autorizar_operacion", lambda *_: True
    )
    cliente = TestClient(app)
    asamblea = cliente.post(
        "/api/v1/contabilidad/aprobacion-estados",
        json={
            "anioEjercicio": 2025,
            "fechaAprobacion": "2026-05-12",
        },
    )
    asignacion = cliente.post("/api/v1/contabilidad/redenciones-aportes/asignacion")
    assert asamblea.status_code == asignacion.status_code == 403
    conn.begin.assert_not_called()


def test_repositorio_acota_la_cuenta_a_la_agencia(conn):
    conn.execute.return_value.mappings.return_value.first.return_value = None
    with pytest.raises(HTTPException) as error:
        repo.cuenta(conn, 501, "002")
    assert error.value.status_code == 404
    sql, parametros = conn.execute.call_args.args
    assert "c.IdAgencia=:agencia" in str(sql)
    assert parametros == {"cuenta": 501, "agencia": "002"}


def test_reintento_recupera_el_abono_sin_nuevo_pago(conn, monkeypatch):
    conn.execute.return_value.scalar_one_or_none.return_value = 7
    monkeypatch.setattr(
        aportes_pago,
        "configuracion_canal",
        Mock(
            return_value=ConfiguracionCanal("400000", aportes_pago.PLANTILLA, "", "RED")
        ),
    )
    monkeypatch.setattr(
        aportes_pago.repository,
        "buscar_por_clave",
        Mock(
            return_value={
                "TipoTransaccion": aportes_pago.TIPO,
                "IdCuenta": 501,
                "IdAgencia": "001",
                "IdTransaccion": 9,
            }
        ),
    )
    recuperar = Mock(return_value='{"numeroComprobante":"RED-001","monto":"100.00"}')
    monkeypatch.setattr(aportes_pago.idempotencia, "recuperar", recuperar)
    preparar = Mock()
    monkeypatch.setattr(aportes, "preparar_pago", preparar)
    resultado = aportes_pago.pagar_en_ahorro(
        conn, 501, 502, "001", 10, "clave_abc", "", RegistroAuditado()
    )
    assert resultado.numero_comprobante == "RED-001"
    preparar.assert_not_called()
    assert recuperar.call_args.args[:2] == (conn, 9)


@pytest.fixture
def abono_configurado(conn, monkeypatch):
    conn.execute.return_value.scalar_one_or_none.side_effect = [7, 91]
    monkeypatch.setattr(
        aportes_pago,
        "configuracion_canal",
        Mock(
            return_value=ConfiguracionCanal("400000", aportes_pago.PLANTILLA, "", "RED")
        ),
    )
    monkeypatch.setattr(
        aportes_pago.repository, "buscar_por_clave", Mock(return_value=None)
    )
    monkeypatch.setattr(
        aportes_pago.repository, "buscar_por_registro_unico", Mock(return_value=None)
    )
    monkeypatch.setattr(
        aportes_pago.nucleo, "reloj", Mock(return_value=datetime(2026, 12, 8, 9))
    )
    monkeypatch.setattr(
        aportes_pago.nucleo, "fijar_fecha_contable", Mock(return_value=202)
    )
    monkeypatch.setattr(
        aportes_pago.contabilidad_repo,
        "obtener_por_id",
        Mock(return_value={"fecha": FECHA}),
    )
    monkeypatch.setattr(
        aportes,
        "preparar_pago",
        Mock(
            return_value=aportes.PagoRedencion(
                17, 501, 100, 9, 2026, True, Decimal("80.00")
            )
        ),
    )
    monkeypatch.setattr(aportes_pago.nucleo, "verificar_operable", Mock())
    monkeypatch.setattr(
        aportes_pago.nucleo, "tipo_configurado", Mock(return_value={"Naturaleza": "D"})
    )
    monkeypatch.setattr(aportes_pago, "bloquear_numeracion", Mock(return_value=True))
    monkeypatch.setattr(
        aportes_pago,
        "numerar_transaccion",
        Mock(return_value=Numeracion("RED-001", "000001", "400000", None, None, None)),
    )
    monkeypatch.setattr(aportes_pago, "cuenta_contable", Mock(side_effect=[3103, 2101]))
    efectos = Mock()
    efectos.insertar.return_value = 9
    monkeypatch.setattr(
        aportes_pago.repository, "insertar_transaccion", efectos.insertar
    )
    monkeypatch.setattr(aportes_pago.repository, "vincular_clave", efectos.vincular)
    monkeypatch.setattr(
        aportes_pago.repository, "aplicar_movimiento_cuenta", efectos.movimiento
    )
    monkeypatch.setattr(aportes_pago, "generar_asiento", efectos.asiento)
    monkeypatch.setattr(repo, "registrar_pago", efectos.registrar)
    monkeypatch.setattr(repo, "redencion", Mock(return_value=None))
    monkeypatch.setattr(aportes_pago.idempotencia, "guardar", efectos.reintento)
    auditoria = RegistroAuditado()
    monkeypatch.setattr(auditoria, "confirmar", efectos.auditar)
    return efectos, auditoria


def test_abono_debita_certificados_y_acredita_ahorro_antes_de_confirmar(
    conn, abono_configurado, monkeypatch
):
    efectos, auditoria = abono_configurado
    monkeypatch.setattr(
        aportes_api, "auditar", Mock(return_value=nullcontext(auditoria))
    )
    resultado = aportes_api.pagar_en_ahorro(
        501,
        aportes_pago.RedimirEnAhorro(id_cuenta_destino=502),
        usuario_con_roles("ASESOR"),
        conn,
        10,
        Request({"type": "http", "headers": [(b"idempotency-key", b"clave_abc")]}),
        "clave_abc",
    )
    conn.begin.return_value.__exit__.assert_called_once_with(None, None, None)
    monto = Decimal("80.00")
    assert resultado.model_dump() == {"numero_comprobante": "RED-001", "monto": "80.00"}
    assert efectos.movimiento.call_args_list == [
        call(conn, 9, 501, "D", "Origen", monto, 202),
        call(conn, 9, 502, "C", "Destino", monto, 202),
    ]
    asiento = efectos.asiento.call_args.args[1]
    assert asiento.importes == {"PRINCIPAL": monto}
    assert asiento.cuentas_por_rol == {
        ("PRODUCTO", "CAPITAL"): 3103,
        ("CONTRAPRODUCTO", "CAPITAL"): 2101,
    }
    assert [paso[0] for paso in efectos.mock_calls] == [
        "insertar",
        "vincular",
        "movimiento",
        "movimiento",
        "asiento",
        "registrar",
        "auditar",
        "reintento",
    ]
    efectos.registrar.assert_called_once_with(
        conn, 17, 9, monto, 2026, sujeto_a_tope=True
    )
    consulta, parametros = conn.execute.call_args.args
    assert "c.IdCliente=:titular AND c.IdAgencia=:agencia" in str(consulta)
    assert parametros == {"cuenta": 502, "titular": 100, "agencia": "001"}


def test_abono_no_confirma_redencion_si_falla_el_asiento(conn, abono_configurado):
    efectos, auditoria = abono_configurado
    efectos.asiento.side_effect = aportes_pago.ErrorContable("Plantilla no disponible")
    with pytest.raises(HTTPException) as error:
        aportes_pago.pagar_en_ahorro(
            conn, 501, 502, "001", 10, "clave_abc", "", auditoria
        )
    assert _detalle(error.value)["code"] == "CONTABILIZACION_REDENCION_RECHAZADA"
    efectos.registrar.assert_not_called()
    efectos.auditar.assert_not_called()
    efectos.reintento.assert_not_called()


def test_abono_rechaza_cuenta_ajena_o_de_otra_agencia(conn, abono_configurado):
    efectos, auditoria = abono_configurado
    conn.execute.return_value.scalar_one_or_none.side_effect = [7, None]
    with pytest.raises(HTTPException) as error:
        aportes_pago.pagar_en_ahorro(
            conn, 501, 502, "001", 10, "clave_abc", "", auditoria
        )
    assert _detalle(error.value)["code"] == "CUENTA_DESTINO_INVALIDA"
    efectos.insertar.assert_not_called()


def test_el_resumen_distingue_pago_autorizado_y_saldo_en_cola(
    conn, cuenta, monkeypatch
):
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("200.00")))
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=True))
    monkeypatch.setattr(aportes, "_exigir_cliente_sin_productos", Mock())
    monkeypatch.setattr(repo, "retenciones_activas", Mock(return_value=False))
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=FECHA))
    monkeypatch.setattr(repo, "total_anual", Mock(return_value=Decimal("10.00")))
    monkeypatch.setattr(
        repo, "disponible_redencion", Mock(return_value=Decimal("45.00"))
    )
    monkeypatch.setattr(
        repo,
        "redencion",
        Mock(
            return_value={
                "IdRedencion": 17,
                "Causa": "RetiroVoluntario",
                "MontoAportes": Decimal("100.00"),
                "MontoDeudas": Decimal(0),
                "MontoNeto": Decimal("100.00"),
                "MontoPagado": Decimal("10.00"),
                "FechaAprobacion": FECHA,
            }
        ),
    )
    resumen = aportes.resumen(conn, 501, "001")
    assert resumen.tope_anual_consumido == Decimal("10.00")
    assert resumen.monto_adicional_permitido == 0
    liquidacion = resumen.liquidacion
    assert liquidacion is not None
    assert liquidacion.monto_autorizado == liquidacion.monto_en_cola == Decimal("45.00")


def test_control_anual_calcula_saldos_y_distribucion(conn, monkeypatch):
    monkeypatch.setattr(repo, "cierre_anterior", Mock(return_value=(2025, 12)))
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=None))
    monkeypatch.setattr(
        aportes, "_capital_referencia", Mock(return_value=Decimal("1000.05"))
    )
    monkeypatch.setattr(aportes, "_aplica_tope_anual", Mock(return_value=True))
    monkeypatch.setattr(aportes, "_porcentaje", Mock(return_value=Decimal(5)))
    monkeypatch.setattr(aportes, "capital_social", Mock(return_value=None))
    monkeypatch.setattr(
        repo,
        "distribucion_anual",
        Mock(
            return_value=[
                {
                    "id_agencia": "001",
                    "solicitudes": 1,
                    "asignado": Decimal(10),
                    "pagado": Decimal(8),
                },
                {
                    "id_agencia": "002",
                    "solicitudes": 2,
                    "asignado": Decimal(25),
                    "pagado": Decimal(20),
                },
            ]
        ),
    )

    control = aportes.control_anual(conn, FECHA)

    assert control.cierre_ejercicio_anterior == date(2025, 12, 31)
    assert control.tope_anual == Decimal("50.00")
    assert control.monto_utilizado == Decimal("28.00")
    assert control.saldo_restante == Decimal("22.00")
    assert control.saldo_por_asignar == Decimal("15.00")
    assert [fila.id_agencia for fila in control.distribucion_por_agencia] == [
        "001",
        "002",
    ]
    assert [motivo.codigo for motivo in control.bloqueos] == ["BALANCES_NO_APROBADOS"]


def test_asamblea_se_registra_una_vez_y_conserva_la_fecha(conn, monkeypatch):
    bloqueo = Mock()
    fecha_asamblea = Mock(side_effect=[None, FECHA, date(2026, 12, 7)])
    guardar = Mock()
    monkeypatch.setattr(repo, "bloquear_anio", bloqueo)
    monkeypatch.setattr(repo, "fecha_asamblea", fecha_asamblea)
    monkeypatch.setattr(repo, "guardar_asamblea", guardar)
    datos = aportes.RegistrarAsamblea.model_validate(
        {
            "anioEjercicio": 2025,
            "fechaAprobacion": FECHA.isoformat(),
        }
    )
    assert aportes.registrar_asamblea(conn, datos, 10, FECHA)
    assert not aportes.registrar_asamblea(conn, datos, 10, FECHA)
    with pytest.raises(HTTPException) as error:
        aportes.registrar_asamblea(conn, datos, 10, FECHA)
    assert _detalle(error.value)["code"] == "ESTADOS_YA_APROBADOS"
    guardar.assert_called_once_with(conn, 2025, FECHA, 10)
    assert bloqueo.call_args_list == [call(conn, 2026)] * 3


def test_rechazo_por_tope_se_audita_sin_activar_cuenta(conn, cuenta, monkeypatch):
    from app.modules.cuentas import service

    activar = Mock()
    registrar = Mock()
    monkeypatch.setattr(service, "activar_si_corresponde", activar)
    monkeypatch.setattr(aportes.audit, "registrar", registrar)
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("150.00")))
    usuario = usuario_con_roles("CAJERO")
    with pytest.raises(HTTPException) as error:
        aportes.preparar_aporte(
            conn,
            501,
            "001",
            Decimal("50.01"),
            FECHA,
            usuario=usuario,
            actor=10,
            ip="",
        )
    assert _detalle(error.value)["code"] == "TOPE_APORTES_EXCEDIDO"
    evento = registrar.call_args.args[0]
    assert evento.accion == "APO_APORTE_RECHAZADO_TOPE"
    assert evento.agencia == "001"
    assert evento.sujeto == usuario.id_usuario
    activar.assert_not_called()


@pytest.mark.parametrize(
    ("tope_activo", "esperado"), [(True, "15.00"), (False, "90.00")]
)
def test_pago_voluntario_respeta_el_tope_vigente(
    conn, cuenta, monkeypatch, tope_activo, esperado
):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=FECHA))
    monkeypatch.setattr(
        aportes.general,
        "valor",
        lambda _conn, clave, _fecha: (
            tope_activo if clave == "CTA_REDENCION_TOPE_ACTIVO" else []
        ),
    )
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("40.00")))
    monkeypatch.setattr(repo, "total_anual", Mock(return_value=Decimal("25.00")))
    monkeypatch.setattr(
        repo, "disponible_redencion", Mock(return_value=Decimal("30.00"))
    )
    monkeypatch.setattr(
        repo,
        "redencion",
        Mock(
            return_value={
                "IdRedencion": 17,
                "Causa": "RetiroVoluntario",
                "MontoNeto": Decimal("100.00"),
                "MontoPagado": Decimal("10.00"),
                "MontoDeudas": Decimal(0),
            }
        ),
    )
    ampliar = Mock()
    monkeypatch.setattr(repo, "ampliar_asignacion", ampliar)

    pago = aportes.preparar_pago(conn, 501, "001", FECHA)

    assert pago.monto == Decimal(esperado)
    assert pago.sujeto_a_tope
    if tope_activo:
        ampliar.assert_not_called()
    else:
        ampliar.assert_called_once_with(conn, 17, 2026, Decimal(esperado))


def test_api_asamblea_audita_el_registro_en_la_transaccion(conn, monkeypatch):
    registro = Mock()
    monkeypatch.setattr(
        aportes_api, "auditar", Mock(return_value=nullcontext(registro))
    )
    monkeypatch.setattr(aportes_api, "hoy", Mock(return_value=FECHA))
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=None))
    guardar = Mock()
    monkeypatch.setattr(repo, "guardar_asamblea", guardar)
    datos = aportes.RegistrarAsamblea.model_validate(
        {"anioEjercicio": 2025, "fechaAprobacion": FECHA.isoformat()}
    )

    respuesta = aportes_api.registrar_aprobacion_estados(
        datos, conn, usuario_con_roles("CONTADOR"), 10, Request({"type": "http"})
    )

    assert respuesta.status_code == 204
    guardar.assert_called_once_with(conn, 2025, FECHA, 10)
    registro.confirmar.assert_called_once_with(
        conn, cambios={"fechaAprobacion": FECHA.isoformat()}
    )
    conn.begin.return_value.__exit__.assert_called_once_with(None, None, None)


def test_api_asignacion_confirma_auditoria_y_reserva_en_la_misma_transaccion(
    conn, monkeypatch
):
    registro = Mock()
    monkeypatch.setattr(
        aportes_api, "auditar", Mock(return_value=nullcontext(registro))
    )
    monkeypatch.setattr(aportes, "fecha_contable", Mock(return_value=FECHA))
    asignacion = aportes.AsignacionAnual(
        anio=2026, solicitudes=2, asignado=Decimal("45.00")
    )
    asignar = Mock(return_value=asignacion)
    monkeypatch.setattr(aportes, "asignar_redenciones", asignar)

    respuesta = aportes_api.asignar_redenciones(
        conn, usuario_con_roles("CONTADOR"), 10, Request({"type": "http"})
    )

    assert respuesta == asignacion
    asignar.assert_called_once_with(conn, FECHA)
    registro.confirmar.assert_called_once_with(
        conn,
        id_objetivo="2026",
        cambios={"anio": 2026, "solicitudes": 2, "asignado": "45.00"},
    )
    conn.begin.return_value.__exit__.assert_called_once_with(None, None, None)
