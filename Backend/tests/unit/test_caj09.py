"""CAJ-09 · POST /api/v1/caja/jornadas/{idJornada}/depositos (pruebas sin BD)."""

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import Mock

import pytest

from app.core.api.errors import problema
from app.modules.caja import aprobacion_monetaria, service
from app.modules.caja.router import router
from app.modules.caja.schemas import OperacionVentanilla
from app.modules.transacciones import contabilidad_ventanilla, nucleo
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones.dependencias import DatosAsiento
from tests.caja_contexto import (
    BASE,
    CUADRE,
    ID_CAJERO,
    JORNADA,
    TRANSACCION,
    Contexto,
    code,
    crear_contexto,
    usuario,
)
from tests.caja_ventanilla import (
    CUERPO_DEPOSITO,
    PRESENTANTE,
    preparar_ventanilla,
    solo_rechazos,
)

nucleo_reloj_real = nucleo.reloj


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


def test_caj09_funcion_apagada_responde_404_antes_del_catalogo(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin bandera vigente: 404 sin mover nada.

    D10: el envío intenta resolver el canal solo para devolver una operación ya
    registrada; si el catálogo falla, la respuesta sigue siendo el 404 de la función.
    """
    ctx.conn.execute.return_value.mappings.return_value.first.return_value = None
    ctx.fake("buscar_por_registro_unico", None, trx_repo)
    catalogo = Mock(
        side_effect=problema(503, "CONFIGURACION_INCOMPLETA", "Catálogo incompleto.")
    )
    monkeypatch.setattr(
        contabilidad_ventanilla.catalogo_operacion, "id_canal", catalogo
    )
    monkeypatch.setattr(
        contabilidad_ventanilla.catalogo_operacion, "pais_agencia", catalogo
    )
    for ruta, cuerpo in (
        ("depositos", CUERPO_DEPOSITO),
        (
            "operaciones/prevalidacion",
            {
                **{k: v for k, v in CUERPO_DEPOSITO.items() if k != "registroUnico"},
                "tipo": "Deposito",
            },
        ),
    ):
        r = ctx.cliente.post(f"{BASE}/jornadas/55/{ruta}", json=cuerpo)
        assert r.status_code == 404, r.json()
        assert code(r) == "FUNCION_NO_DISPONIBLE"
    assert not ctx.llamadas["buscar_por_registro_unico"]
    assert not ctx.llamadas.get("insertar_transaccion")
    assert ctx.resultado_auditoria() == "Fallido"


def test_caj09_deposito_completo(ctx: Contexto) -> None:
    deps = preparar_ventanilla(ctx)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["numeroComprobante"] == "COMP-000123"
    assert cuerpo["codigoRespuesta"] == "00"
    assert "saldoDisponible" not in cuerpo
    assert cuerpo["denominaciones"] is None
    assert "idempotent-replay" not in r.headers
    datos = ctx.llamadas["insertar_transaccion"][0][0]
    assert datos["mti"] == "0200"
    assert datos["creado_por"] == ID_CAJERO
    assert datos["monto"] == Decimal("150.0")
    assert datos["id_jornada"] == 55
    assert ctx.llamadas["aplicar_movimiento_cuenta"] == [
        (5001, 501, "C", None, Decimal("150.0"), 20261104)
    ]
    assert deps.asientos[0].tipo_transaccion == "Deposito"
    assert ctx.llamadas["id_tipo_movimiento_caja"] == [("DEP_I", "I")]
    assert ctx.llamadas["insertar_movimiento_caja"][0][6] == 777  # id del asiento


@pytest.mark.parametrize(
    ("respuesta", "modo"),
    [
        ("00", "normal"),
        ("05", "normal"),
        ("00", "aprobada"),
        ("00", "pendiente"),
        ("00", "sin_cuenta"),
        ("00", "jornada_cerrada"),
    ],
)
def test_caj09_invoca_adaptador_configurado(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch, respuesta: str, modo: str
) -> None:
    preparar_ventanilla(ctx)
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": respuesta, "Comision": 0, "Mensaje": "Resultado"},
        trx_repo,
    )
    real = contabilidad_ventanilla.DependenciasDeposito()
    # Canal y país salen del catálogo, nunca del entorno.
    monkeypatch.setattr(
        contabilidad_ventanilla.catalogo_operacion, "id_canal", Mock(return_value=4)
    )
    monkeypatch.setattr(
        contabilidad_ventanilla.catalogo_operacion,
        "pais_agencia",
        Mock(return_value="ECU"),
    )
    ctx.app.dependency_overrides[contabilidad_ventanilla.dependencias_deposito] = (
        lambda: real
    )
    reloj = datetime(2026, 11, 4, 10)
    ctx.conn.execute.return_value.scalar_one.return_value = reloj
    # Este caso usa el reloj SQL real del núcleo (scalar_one de la conexión).
    monkeypatch.setattr(nucleo, "reloj", nucleo_reloj_real)
    ctx.conn.execute.return_value.mappings.return_value.one.return_value = {
        "IdSubProducto": 501,
        "CreadoPor": ID_CAJERO,
        "FechaHoraSistema": reloj,
    }
    ctx.conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "CodigoProcesamiento": "210001",
        "CodigoTipoAsiento": "CAJA_DEPOSITO",
        "CodigoMovimientoCaja": "DEPOSITO",
        "PrefijoComprobante": "VEN",
    }
    verificar = Mock()
    motor = Mock(return_value=777)
    monkeypatch.setattr(service, "verificar_funcion", verificar)
    monkeypatch.setattr(
        service.persona_ventanilla,
        "umbral_origen_fondos",
        Mock(return_value=Decimal("10000.00")),
    )
    monkeypatch.setattr(service, "_excedente_efectivo", Mock(return_value=None))
    monkeypatch.setattr(service.reintentos, "recuperar_sin_cuenta", Mock())
    monkeypatch.setattr(service.nucleo, "calcular_comisiones", Mock(return_value=[]))
    monkeypatch.setattr(contabilidad_ventanilla, "contabilizar_deposito", motor)
    monkeypatch.setattr(
        contabilidad_ventanilla, "bloquear_numeracion", lambda conn: True
    )
    comprobante = "VEN-001-0000001"
    reservar = Mock(return_value=comprobante)
    monkeypatch.setattr(
        contabilidad_ventanilla, "reservar_comprobante_ventanilla", reservar
    )
    secuencia = contabilidad_ventanilla.Numeracion(
        comprobante, "000001", "210001", "000001", "261104000001", None
    )
    numerar = Mock(return_value=secuencia)
    monkeypatch.setattr(contabilidad_ventanilla, "numerar_transaccion", numerar)

    if modo == "aprobada":
        ctx.conn.in_transaction.return_value = False
        peticion = OperacionVentanilla.model_validate(CUERPO_DEPOSITO)
        with pytest.raises(RuntimeError, match="transaccion de E0-08"):
            service.operacion_ventanilla(
                ctx.conn,
                usuario("CAJERO"),
                ID_CAJERO,
                55,
                peticion,
                "127.0.0.1",
                real,
                "Deposito",
                id_solicitud_aprobada=52,
            )
        ctx.conn.in_transaction.return_value = True
        comprobante_real, replay = service.operacion_ventanilla(
            ctx.conn,
            usuario("CAJERO"),
            ID_CAJERO,
            55,
            peticion,
            "127.0.0.1",
            real,
            "Deposito",
            id_solicitud_aprobada=52,
        )
        assert comprobante_real.id_transaccion == 5001 and not replay
        assert ctx.llamadas["vincular_solicitud"] == [(5001, 52)]
        return
    if modo == "pendiente":
        # El autorizador informa que supera el umbral de segunda persona (E1-11).
        ctx.fake(
            "autorizar_operacion",
            {
                "CodigoRespuesta": "00",
                "Comision": 0,
                "Mensaje": "Resultado",
                "RequiereAprobacion": True,
            },
            trx_repo,
        )
        monkeypatch.setattr(
            aprobacion_monetaria,
            "solicitar",
            Mock(side_effect=aprobacion_monetaria.Pendiente(17)),
        )
    if modo == "sin_cuenta":
        ctx.fake("obtener_cuenta", None, trx_repo)
        monkeypatch.setattr(
            service.reintentos, "guardar_sin_cuenta", Mock(return_value=9)
        )
    if modo == "jornada_cerrada":
        ctx.fake("obtener_jornada", {**JORNADA, "Estado": "CANCELADA"})
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    if modo == "pendiente":
        assert r.status_code == 202 and r.json()["idSolicitud"] == 17
        assert not ctx.llamadas["insertar_transaccion"]
        return
    if modo == "sin_cuenta":
        assert r.status_code == 422 and code(r) == "CUENTA_NO_ENCONTRADA"
        assert not ctx.llamadas["insertar_transaccion"]
        return
    if modo == "jornada_cerrada":
        assert r.status_code == 409 and code(r) == "JORNADA_NO_ABIERTA"
        assert ctx.llamadas["insertar_transaccion"][0][0]["estado"] == "Rechazada"
        return
    if respuesta == "05":
        assert r.status_code == 422, r.text
        assert code(r) == "OPERACION_RECHAZADA"
        assert ctx.llamadas["insertar_transaccion"][0][0]["estado"] == "Rechazada"
        assert not ctx.llamadas["aplicar_movimiento_cuenta"]
        motor.assert_not_called()
        return
    assert r.status_code == 201, r.text
    verificar.assert_called_once_with(
        ctx.conn, "FUNCION_CAJA_DEPOSITO", reloj.date(), "001"
    )
    reservar.assert_called_once_with(ctx.conn, "001", 4, "VEN")
    numerar.assert_called_once_with(ctx.conn, reloj, "VEN", "210001", comprobante)
    assert motor.call_args.args == (ctx.conn,)
    assert motor.call_args.kwargs["id_subproducto"] == 501
    assert ctx.llamadas["insertar_movimiento_caja"][0][6] == 777


@pytest.mark.parametrize("hora", ["18:59:59", "19:00:00"])
def test_deposito_comparte_instante_con_el_calendario(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch, hora: str
) -> None:
    preparar_ventanilla(ctx)
    instante = datetime.fromisoformat(f"2026-11-06T{hora}")
    reloj = Mock(side_effect=[instante, AssertionError("Se volvió a leer el reloj")])
    monkeypatch.setattr(service, "ahora_ecuador", reloj)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    assert r.status_code == 201, r.text
    reloj.assert_called_once_with()
    assert ctx.llamadas["resolver_id_fecha_contable"] == [(instante,)]
    datos = ctx.llamadas["insertar_transaccion"][0][0]
    assert datos["fecha_hora"] == instante


def test_caj09_reintento_idempotente_200(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)
    ctx.fake("buscar_por_clave", TRANSACCION, trx_repo)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 200
    assert r.headers["idempotent-replay"] == "true"
    assert r.json()["idTransaccion"] == 5001
    assert "saldoDisponible" not in r.json()
    assert not ctx.llamadas["insertar_transaccion"]


@pytest.mark.parametrize(
    "previa",
    [
        {**TRANSACCION, "Monto": Decimal("151.00")},
        {**TRANSACCION, "IdCuenta": 502},
        {**TRANSACCION, "CreadoPor": 8},
        {**TRANSACCION, "IdAgencia": "002"},
        {**TRANSACCION, "TipoTransaccion": "Retiro"},
    ],
)
def test_caj09_registro_unico_reutilizado_409(
    ctx: Contexto, previa: dict[str, Any]
) -> None:
    preparar_ventanilla(ctx)
    ctx.fake("buscar_por_clave", previa, trx_repo)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 409
    assert code(r) == "REGISTRO_UNICO_REUTILIZADO"


@pytest.mark.parametrize(
    ("cambio", "fake", "status", "codigo"),
    [
        ({"desglose": None}, None, 422, "DESGLOSE_REQUERIDO"),
        (
            {"desglose": [{"idDenominacion": 1, "cantidad": 2}]},
            None,
            422,
            "DESGLOSE_NO_COINCIDE_CON_MONTO",
        ),
        ({}, ("valores_denominaciones", {}), 422, "DENOMINACION_NO_ENCONTRADA"),
        (
            {},
            ("obtener_jornada", {**JORNADA, "Estado": "CERRADA"}),
            409,
            "JORNADA_NO_ABIERTA",
        ),
        ({}, ("dotacion_inicial_registrada", False), 409, "DOTACION_INICIAL_PENDIENTE"),
        ({}, ("obtener_cuadre_de_jornada", CUADRE), 409, "JORNADA_EN_CUADRE"),
    ],
)
def test_caj09_reglas(
    ctx: Contexto, cambio: dict[str, Any], fake: Any, status: int, codigo: str
) -> None:
    preparar_ventanilla(ctx)
    if fake:
        ctx.fake(*fake)
    cuerpo = {k: v for k, v in {**CUERPO_DEPOSITO, **cambio}.items() if v is not None}
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=cuerpo)
    assert r.status_code == status
    assert code(r) == codigo
    solo_rechazos(ctx)


def test_caj09_cuenta_cerrada_o_inexistente(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)
    ctx.fake("obtener_cuenta", {"Estado": "Cerrada"}, trx_repo)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert (r.status_code, code(r)) == (409, "CUENTA_NO_ACTIVA")
    ctx.fake("obtener_cuenta", None, trx_repo)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert (r.status_code, code(r)) == (422, "CUENTA_NO_ENCONTRADA")


@pytest.mark.parametrize("estado", ["Bloqueada", "Inactiva"])
def test_caj09_cuenta_admite_depositos_sin_reactivarse(
    ctx: Contexto, estado: str
) -> None:
    preparar_ventanilla(ctx)
    ctx.fake("obtener_cuenta", {"Estado": estado}, trx_repo)
    respuesta = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert respuesta.status_code == 201
    assert ctx.llamadas["insertar_transaccion"]


def test_caj09_falla_del_asiento_revierte_todo(ctx: Contexto) -> None:
    deps = preparar_ventanilla(ctx)

    def sin_plantilla(conn: Any, datos: DatosAsiento) -> int:
        raise RuntimeError("sin plantilla contable")

    deps.contabilizar = sin_plantilla  # type: ignore[method-assign]
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 500
    assert ctx.conn.begin.return_value.__exit__.call_args.args[0] is RuntimeError
    assert not ctx.llamadas["insertar_movimiento_caja"]


def test_caj09_proveedor_sin_asiento_revierte_ventanilla(ctx: Contexto) -> None:
    deps = preparar_ventanilla(ctx)
    deps.contabilizar = lambda conn, datos: None  # type: ignore[method-assign, assignment]
    respuesta = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert (respuesta.status_code, code(respuesta)) == (500, "ASIENTO_NO_GENERADO")
    assert ctx.conn.begin.return_value.__exit__.call_args.args[0] is not None
    assert ctx.llamadas["insertar_transaccion"]
    assert not ctx.llamadas["insertar_movimiento_caja"]


@pytest.mark.parametrize(
    "cambio",
    [
        {"registroUnico": "CORTO"},
        {"registroUnico": "A1B2C3D4E5F6X"},
        {"registroUnico": "A1B2-3D4E5F6"},
        {"monto": 0},
        {"monto": 1.001},
        {"monto": "1e30"},
        {"observacion": "x" * 301},
    ],
)
def test_caj09_validacion_400(ctx: Contexto, cambio: dict[str, Any]) -> None:
    preparar_ventanilla(ctx)
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/depositos", json={**CUERPO_DEPOSITO, **cambio}
    )
    assert r.status_code == 400


def test_caj09_tipo_de_transaccion_no_configurado_falla_cerrado(ctx: Contexto) -> None:
    # La naturaleza contable sale de Transacciones.TipoTransaccion; sin el tipo activo no
    # se mueve dinero.
    preparar_ventanilla(ctx)
    ctx.fake("tipo_transaccion", None, trx_repo)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 503
    assert code(r) == "CONFIGURACION_INCOMPLETA"
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")


def test_caj09_naturaleza_desde_la_base(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)
    ctx.fake(
        "tipo_transaccion",
        {
            "CodigoTipo": "Deposito",
            "Naturaleza": "C",
            "AfectaSaldo": True,
            "Estado": "A",
        },
        trx_repo,
    )
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 201, r.text
    assert ctx.llamadas["aplicar_movimiento_cuenta"][0][2] == "C"


@pytest.mark.parametrize("ruta", ["depositos", "retiros", "operaciones/prevalidacion"])
def test_ventanilla_no_opera_con_el_canal_sis(ctx: Contexto, ruta: str) -> None:
    """Si la configuración apunta al Id de SIS, nada se registra: SIS no tiene cupos."""
    preparar_ventanilla(ctx)
    ctx.fake("codigo_canal", "SIS", trx_repo)
    cuerpo = (
        {**CUERPO_DEPOSITO, **PRESENTANTE} if ruta == "retiros" else CUERPO_DEPOSITO
    )
    if ruta.startswith("operaciones"):
        cuerpo = {
            "tipo": "Deposito",
            **{k: v for k, v in CUERPO_DEPOSITO.items() if k != "registroUnico"},
        }
    r = ctx.cliente.post(f"{BASE}/jornadas/55/{ruta}", json=cuerpo)
    assert (r.status_code, code(r)) == (503, "CONFIGURACION_INCOMPLETA")
    assert not ctx.llamadas.get("insertar_transaccion")
    assert not ctx.llamadas.get("autorizar_operacion")
    assert not ctx.llamadas.get("obtener_cuenta")


def test_el_cuerpo_no_elige_el_canal() -> None:
    from pydantic import ValidationError

    from app.modules.caja.schemas import DepositoVentanilla, RetiroVentanilla

    for modelo in (DepositoVentanilla, RetiroVentanilla):
        with pytest.raises(ValidationError):
            modelo.model_validate({**CUERPO_DEPOSITO, "idCanal": 6})


def test_caj09_oficina_sin_permiso_rechaza_con_motivo(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PAR-006: el servicio rechaza y deja la operación Rechazada; no mueve saldo."""
    preparar_ventanilla(ctx)
    motivo = "La oficina AGENCIA-NORTE (Ventanilla) no tiene permitida la transacción."
    monkeypatch.setattr(
        nucleo.actividades,
        "verificar",
        Mock(
            side_effect=problema(409, "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA", motivo)
        ),
    )
    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert r.status_code == 409, r.text
    assert code(r) == "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA"
    assert ctx.llamadas["insertar_transaccion"][0][0]["estado"] == "Rechazada"
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")
