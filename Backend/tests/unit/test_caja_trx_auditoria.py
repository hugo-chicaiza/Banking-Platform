"""Auditoría 2026-11-09 de Caja y Transacciones: una prueba por hallazgo corregido.

Sin BD: los repositorios se reemplazan con Contexto.fake. Cada prueba nombra el
hallazgo del INFORME_AUDITORIA_CAJA_TRX.md que protege.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.core.security.operador import auditar
from app.modules.caja import repository as caja_repo
from app.modules.caja import service as caja
from app.modules.caja.router import router as caja_router
from app.modules.caja.schemas import Desglose, Jornada
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones import reversos
from app.modules.transacciones.router import router as trx_router
from tests.caja_contexto import (
    BASE,
    CUADRE,
    ID_CAJERO,
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
    cuadre,
    usuario,
)
from tests.caja_ventanilla import (
    CUERPO_DEPOSITO,
    PRESENTANTE,
    preparar_ventanilla,
    solo_rechazos,
)
from tests.unit.test_trx03 import (
    MONTO,
    crear_fila_original,
    preparar_reverso,
    solicitar_reverso,
)

TRX = "/api/v1/transacciones"


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, caja_router)


@pytest.fixture
def trx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(
        monkeypatch,
        trx_router,
        trx_repo,
        roles=("SUPERVISOR",),
        id_interno=ID_SUPERVISOR,
    )


# --- H-01 · TRX sin require_auth ----------------------------------------------------


@pytest.mark.parametrize("ruta", [TRX, f"{TRX}/2001"])
def test_h01_trx_rechaza_usuario_no_registrado(trx: Contexto, ruta: str) -> None:
    """Un SUPERVISOR de WorkOS sin fila Activa en Organizacion.Usuarios no consulta."""
    trx.usuario = replace(usuario("SUPERVISOR"), id_interno=None)
    trx.fake("listar_transacciones", AssertionError("No debe consultar"))
    trx.fake("obtener_transaccion", AssertionError("No debe consultar"))

    r = trx.cliente.get(ruta)

    assert r.status_code == 403
    assert code(r) == "USUARIO_NO_REGISTRADO"


def test_h01_trx03_rechaza_usuario_no_registrado(trx: Contexto) -> None:
    preparar_reverso(trx)
    trx.usuario = replace(usuario("SUPERVISOR"), id_interno=None)

    r = solicitar_reverso(trx)

    assert r.status_code == 403
    assert code(r) == "USUARIO_NO_REGISTRADO"
    assert (
        "insertar_transaccion" not in trx.llamadas
        or not trx.llamadas["insertar_transaccion"]
    )


# --- H-02 · CAJ-17 autorizaba un conteo desactualizado -------------------------------


def _preparar_autorizacion(ctx: Contexto, totales_actuales: dict[str, Any]) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    contado = cuadre(
        SaldoFinalFisico=Decimal("150.00"),
        DiferenciaDinero=Decimal("0.00"),
        EstadoCuadre="CUADRADO",
    )
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("obtener_cuadre_de_jornada", contado)
    ctx.fake("calcular_totales", totales_actuales)
    ctx.fake("autorizar_cuadre", True)
    ctx.fake("obtener_cuadre", {**contado, "IdAutorizadoPor": ID_SUPERVISOR})


def test_h02_caj17_rechaza_conteo_desactualizado(ctx: Contexto) -> None:
    """Devolución después del conteo: autorizarlo dejaría la jornada sin cierre."""
    _preparar_autorizacion(
        ctx, {**TOTALES, "TotalDevolucionesBoveda": Decimal("150.00")}
    )

    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/cuadre/autorizacion",
        json={"autorizadoPor": ID_SUPERVISOR},
    )

    assert r.status_code == 409
    assert code(r) == "CUADRE_DESACTUALIZADO"
    assert not ctx.llamadas["autorizar_cuadre"]


def test_h02_caj17_autoriza_conteo_vigente(ctx: Contexto) -> None:
    _preparar_autorizacion(ctx, TOTALES)

    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/cuadre/autorizacion",
        json={"autorizadoPor": ID_SUPERVISOR},
    )

    assert r.status_code == 200, r.text
    assert ctx.llamadas["autorizar_cuadre"] == [(70, ID_SUPERVISOR, None)]


def test_h02_caj18_sigue_rechazando_cuadre_desactualizado(ctx: Contexto) -> None:
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake(
        "obtener_cuadre_de_jornada",
        cuadre(SaldoFinalFisico=Decimal("150.00"), DiferenciaDinero=Decimal(0)),
    )
    ctx.fake("calcular_totales", {**TOTALES, "TotalDepositos": Decimal("80.00")})
    ctx.fake("cerrar_jornada", AssertionError("No debe cerrar"))

    r = ctx.cliente.post(f"{BASE}/jornadas/55/cierre")

    assert r.status_code == 409
    assert code(r) == "CUADRE_DESACTUALIZADO"


def test_h04_caj15_cajero_con_custodio_no_habilitado(ctx: Contexto) -> None:
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("autorizadores_dotacion", [])
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/solicitudes-devolucion",
        headers={"Idempotency-Key": f"solicitud-{ID_CAJERO}"},
        json={
            "idCuadreCaja": 70,
            "idBovedaDestino": 2,
            "autorizadoPor": ID_SUPERVISOR,
            "desglose": [{"idDenominacion": 1, "cantidad": 3}],
        },
    )
    assert r.status_code == 403
    assert code(r) == "CUSTODIO_NO_HABILITADO"


# --- H-05 · ventanilla sin validar titular ni producto (CAJ-09 y CAJ-11) -------------


@pytest.mark.parametrize("ruta", ["depositos", "retiros"])
@pytest.mark.parametrize(
    ("restricciones", "codigo"),
    [
        (
            {"EstadoCliente": "Bloqueado", "PermiteOperacionesPresenciales": True},
            "CLIENTE_NO_ACTIVO",
        ),
        (
            {"EstadoCliente": "Suspendido", "PermiteOperacionesPresenciales": True},
            "CLIENTE_NO_ACTIVO",
        ),
        (None, "CLIENTE_NO_ACTIVO"),
        (
            {"EstadoCliente": "Activo", "PermiteOperacionesPresenciales": False},
            "PRODUCTO_SIN_OPERACION_PRESENCIAL",
        ),
    ],
)
def test_h05_ventanilla_rechaza_titular_o_producto(
    ctx: Contexto, ruta: str, restricciones: dict[str, Any] | None, codigo: str
) -> None:
    preparar_ventanilla(ctx, "Deposito" if ruta == "depositos" else "Retiro")
    if restricciones is not None:
        restricciones = {
            "EstadoCuenta": "Activa",
            "TipoCliente": "Natural",
            "FechaNacimiento": None,
            **restricciones,
        }
    ctx.fake("restricciones_cuenta", restricciones, trx_repo)
    ctx.fake("autorizar_operacion", AssertionError("No debe autorizar"), trx_repo)

    cuerpo = (
        CUERPO_DEPOSITO if ruta == "depositos" else {**CUERPO_DEPOSITO, **PRESENTANTE}
    )
    r = ctx.cliente.post(f"{BASE}/jornadas/55/{ruta}", json=cuerpo)

    assert r.status_code == 409
    assert code(r) == codigo
    solo_rechazos(ctx)
    assert not ctx.llamadas["aplicar_movimiento_cuenta"]


@pytest.mark.parametrize(
    ("naturaleza", "esperado"),
    [("C", (True, [])), ("D", (False, ["CUENTA_NO_ACTIVA"]))],
)
def test_e602_cuenta_bloqueada_admite_creditos(
    ctx: Contexto, naturaleza: str, esperado: tuple[bool, list[str]]
) -> None:
    from app.modules.cuentas.service import cuenta_operable

    ctx.fake(
        "restricciones_cuenta",
        {
            "EstadoCuenta": "Bloqueada",
            "EstadoCliente": "Activo",
            "TipoCliente": "Natural",
            "FechaNacimiento": None,
            "PermiteOperacionesPresenciales": True,
        },
        trx_repo,
    )
    assert cuenta_operable(ctx.conn, 501, naturaleza, "VENT") == esperado


@pytest.mark.parametrize("naturaleza", ["C", "D"])
def test_e609_certificado_no_usa_movimientos_genericos_de_caja(
    ctx: Contexto, naturaleza: str
) -> None:
    from app.modules.cuentas.service import cuenta_operable

    ctx.fake(
        "restricciones_cuenta",
        {
            "EstadoCuenta": "Activa",
            "EstadoCliente": "Activo",
            "TipoCliente": "Juridico",
            "FechaNacimiento": None,
            "PermiteOperacionesPresenciales": True,
            "TipoCuenta": None,
            "CodigoTipoProducto": "CERTIFICADO_APORTACION",
        },
        trx_repo,
    )

    assert cuenta_operable(ctx.conn, 501, naturaleza, "VENT") == (
        False,
        ["CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"],
    )


def test_h05_deposito_con_titular_activo_sigue_igual(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    assert r.status_code == 201, r.text
    assert ctx.llamadas["restricciones_cuenta"] == [(501,)]


def test_e602_deposito_rechazado_por_autorizador_no_mueve_dinero(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": "05", "Mensaje": "Restricción del producto", "Comision": 0},
        trx_repo,
    )
    respuesta = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)
    assert respuesta.status_code == 422
    assert code(respuesta) == "OPERACION_RECHAZADA"
    solo_rechazos(ctx)
    assert not ctx.llamadas["aplicar_movimiento_cuenta"]


def test_e602_retiro_de_menor_sin_tutor(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.cuentas import service as cuentas

    preparar_ventanilla(ctx, "Retiro")
    ctx.fake(
        "bloquear_cliente",
        {
            "estado": "Activo",
            "tipo_cliente": "Natural",
            "fecha_nacimiento": date(2016, 11, 24),
        },
        caja.clientes_repo,
    )
    monkeypatch.setattr(cuentas, "hoy", lambda: date(2026, 11, 24))
    monkeypatch.setattr(cuentas, "edad_mayoria", lambda *_: 18)
    monkeypatch.setattr(cuentas, "relacion_vigente", lambda *_: None)
    ctx.fake(
        "restricciones_cuenta",
        {
            "EstadoCuenta": "Activa",
            "EstadoCliente": "Activo",
            "IdCliente": 125,
            "TipoCliente": "Natural",
            "FechaNacimiento": date(2016, 11, 24),
            "PermiteOperacionesPresenciales": True,
        },
        trx_repo,
    )
    respuesta = ctx.cliente.post(
        f"{BASE}/jornadas/55/retiros", json={**CUERPO_DEPOSITO, **PRESENTANTE}
    )
    assert respuesta.status_code == 409
    assert code(respuesta) == "MENOR_SIN_TUTOR"
    solo_rechazos(ctx)


@pytest.mark.parametrize(
    "tipo,nacimiento,presentante,minimo",
    [
        ("Natural", date(2016, 1, 1), 125, None),
        ("Natural", date(2016, 1, 1), 128, None),
        ("Natural", None, 125, None),
        ("Juridico", None, 125, 1),
        ("Juridico", None, 127, 2),
    ],
)
def test_retiro_no_admite_titular_sin_capacidad_ni_firma_insuficiente(
    ctx, monkeypatch, tipo, nacimiento, presentante, minimo
):
    preparar_ventanilla(ctx, "Retiro")
    ctx.fake(
        "bloquear_cliente",
        {"estado": "Activo", "tipo_cliente": tipo, "fecha_nacimiento": nacimiento},
        caja.clientes_repo,
    )
    monkeypatch.setattr(
        caja.representacion_empresarial,
        "regla_empresarial_vigente",
        lambda *_: (9, minimo),
    )
    monkeypatch.setattr(
        caja.relaciones,
        "relacion_vigente",
        lambda *_: {"IdClienteRelacionado": 127, "IdRelacion": 8},
    )
    respuesta = ctx.cliente.post(
        f"{BASE}/jornadas/55/retiros",
        json={**CUERPO_DEPOSITO, **PRESENTANTE, "idClientePresentante": presentante},
    )
    assert respuesta.status_code == 422
    assert code(respuesta) == "PERSONA_NO_AUTORIZADA"
    solo_rechazos(ctx)


@pytest.mark.parametrize(
    "rol,version",
    [
        ("Tutor", None),
        ("RepresentanteLegal", None),
        ("RepresentanteLegal", 9),
        ("Firmante", None),
    ],
)
def test_retiro_acredita_vinculo_de_la_cuenta_y_vigencia(
    ctx, monkeypatch, rol, version
):
    preparar_ventanilla(ctx, "Retiro")
    fecha = date(2026, 11, 24)
    monkeypatch.setattr(caja, "hoy", lambda: fecha)
    empresa = rol == "RepresentanteLegal"
    ctx.fake(
        "bloquear_cliente",
        {
            "estado": "Activo",
            "tipo_cliente": "Juridico" if empresa else "Natural",
            "fecha_nacimiento": None
            if empresa
            else date(2016 if rol == "Tutor" else 1990, 1, 1),
        },
        caja.clientes_repo,
    )
    monkeypatch.setattr(
        caja.representacion_empresarial,
        "regla_empresarial_vigente",
        lambda *_: (version, 1) if version else None,
    )
    validar = MagicMock()
    monkeypatch.setattr(
        caja.representacion_empresarial, "validar_firmante_apertura", validar
    )
    monkeypatch.setattr(caja.relaciones, "validar_persona_relacionada", MagicMock())
    monkeypatch.setattr(
        caja.relaciones,
        "relacion_vigente",
        lambda *_: {"IdClienteRelacionado": 127, "IdRelacion": 8},
    )
    permiso = SimpleNamespace(id_cliente_autorizado=127, vigente=True, rol=rol)
    monkeypatch.setattr(
        caja.cuentas_service, "listar_autorizados", lambda *_: [permiso]
    )
    vigente = MagicMock(return_value=True)
    monkeypatch.setattr(caja_repo, "autorizacion_retiro_vigente", vigente)
    cuenta = {"IdCuenta": 501, "IdAgencia": "001"}
    ctx.fake("calcular_totales", TOTALES)
    ctx.fake(
        "restricciones_cuenta",
        {
            "IdCliente": 125,
            "EstadoCuenta": "Activa",
            "EstadoCliente": "Activo",
            "TipoCliente": "Juridico" if empresa else "Natural",
            "FechaNacimiento": None
            if empresa
            else date(2016 if rol == "Tutor" else 1990, 1, 1),
            "PermiteOperacionesPresenciales": True,
        },
        trx_repo,
    )
    monkeypatch.setattr(caja.cuentas_service, "hoy", lambda: fecha)
    monkeypatch.setattr(
        caja.cuentas_service, "relacion_vigente", caja.relaciones.relacion_vigente
    )
    monkeypatch.setattr(
        caja.persona_ventanilla,
        "presentante_retiro",
        MagicMock(
            return_value=caja.persona_ventanilla.PersonaVentanilla(
                "Autorizado", 127, "C", None, None, True, None
            )
        ),
    )
    respuesta = ctx.cliente.post(
        f"{BASE}/jornadas/55/retiros",
        json={
            **CUERPO_DEPOSITO,
            **PRESENTANTE,
            "idClientePresentante": 127,
            "monto": 100.0,
            "desglose": [{"idDenominacion": 1, "cantidad": 2}],
        },
    )
    assert respuesta.status_code == 201, respuesta.text
    assert len(ctx.llamadas["aplicar_movimiento_cuenta"]) == 1
    assert ctx.llamadas["aplicar_movimiento_cuenta"][0][2] == "D"
    assert ctx.llamadas["id_tipo_movimiento_caja"] == [("RET_E", "E")]
    vigente.assert_called_once_with(
        ctx.conn,
        501,
        127,
        rol,
        fecha,
        None if version or rol == "Firmante" else 8,
        version,
    )
    if version:
        validar.assert_called_once_with(ctx.conn, version, 127, fecha)
    vigente.return_value = False
    assert not caja._puede_retirar(ctx.conn, cuenta, 125, 127)
    vigente.return_value = True
    permiso.vigente = False
    assert not caja._puede_retirar(ctx.conn, cuenta, 125, 127)
    permiso.vigente = True
    permiso.rol = "Tutor" if rol == "Firmante" else "Firmante"
    assert not caja._puede_retirar(ctx.conn, cuenta, 125, 127)


# --- H-06 · CAJ-16 reescribía el conteo sin rastro -----------------------------------


def test_h06_caj16_audita_conteo_anterior(ctx: Contexto) -> None:
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake(
        "obtener_cuadre_de_jornada",
        cuadre(SaldoFinalFisico=Decimal("149.00"), EstadoCuadre="FALTANTE"),
    )
    ctx.fake("calcular_totales", TOTALES)
    ctx.fake("registrar_conteo", True)
    ctx.fake("obtener_cuadre", CUADRE)

    r = ctx.cliente.put(
        f"{BASE}/jornadas/55/cuadre/conteo", json={"saldoFinalFisico": 150}
    )

    assert r.status_code == 200, r.text
    descripcion = ctx.eventos[-1].descripcion
    assert "conteoAnterior=149.00 conteo=150 diferencia=0.00" in descripcion


def test_h06_detalle_extra_tambien_en_el_fallo() -> None:
    eventos: list[Any] = []
    with pytest.MonkeyPatch.context() as mp:
        from app.core.security import audit

        mp.setattr(audit, "registrar", eventos.append)
        with (
            pytest.raises(RuntimeError),
            auditar("X", "T", usuario("CAJERO"), "127.0.0.1", "jornada=1") as reg,
        ):
            reg.detalle = "conteoAnterior=None conteo=1"
            raise RuntimeError
    assert eventos[-1].descripcion == (
        "usuario=user_01PRUEBA jornada=1 conteoAnterior=None conteo=1"
        " motivo=RuntimeError"
    )


# --- H-07 · GETDATE() (UTC en Azure SQL) en cuadre y cierre --------------------------


def _sql_de(funcion: Any, *args: Any) -> str:
    conn = MagicMock()
    conn.execute.return_value.rowcount = 1
    conn.execute.return_value.first.return_value = (70,)
    funcion(conn, *args)
    return str(conn.execute.call_args.args[0])


@pytest.mark.parametrize(
    ("funcion", "args"),
    [
        (caja_repo.insertar_cuadre, (55, ID_CAJERO, TOTALES, 20261104, None)),
        (caja_repo.cerrar_jornada, (55,)),
    ],
)
def test_h07_fechas_de_cuadre_y_cierre_en_hora_de_ecuador(
    funcion: Any, args: tuple[Any, ...]
) -> None:
    sql = _sql_de(funcion, *args)

    assert "GETDATE()" not in sql.replace("GETDATE() es UTC", "")
    assert "AT TIME ZONE 'SA Pacific Standard Time'" in sql


# --- H-08 · TRX-03 sin guardas de reverso ---------------------------------------------


@pytest.mark.parametrize(
    "cambios",
    [
        {"TipoTransaccion": "Transferencia_Enviada", "IdCuentaDestino": None},
        {"TipoTransaccion": "Pago_Credito"},
        {"TipoTransaccion": "Desembolso_Credito"},
        {"TipoTransaccion": "Pago_Tarjeta"},
        {"IdTerminal": 12},
        {"IdTarjeta": 33},
        {"IdCuentaDestino": 502},
    ],
)
def test_h08_trx03_no_reversa_lo_que_no_sabe_deshacer(
    trx: Contexto, cambios: dict[str, Any]
) -> None:
    preparar_reverso(trx, crear_fila_original(**cambios))

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "REVERSO_NO_SOPORTADO"
    assert (
        "insertar_transaccion" not in trx.llamadas
        or not trx.llamadas["insertar_transaccion"]
    )


def test_h08_trx03_el_creador_puede_solicitar_sin_aplicar(trx: Contexto) -> None:
    preparar_reverso(trx, crear_fila_original(CreadoPor=ID_SUPERVISOR))
    assert solicitar_reverso(trx).status_code == 202
    assert not trx.llamadas["insertar_transaccion"]


def _reverso_de_deposito(trx: Contexto, **cuenta: Any) -> None:
    preparar_reverso(
        trx, crear_fila_original(TipoTransaccion="Deposito", IdJornadaCaja=55)
    )
    trx.fake(
        "movimientos_de_transaccion",
        [
            {
                "IdMovimiento": 1,
                "IdCuenta": 501,
                "TipoMovimiento": "C",
                "RolCuenta": None,
                "Monto": MONTO,
            }
        ],
    )
    trx.fake(
        "movimiento_caja_de_transaccion",
        {
            "IdJornadaCaja": 55,
            "IdAgencia": "001",
            "Monto": MONTO,
            "Codigo": "DEP_I",
            "Naturaleza": "I",
        },
    )
    trx.fake(
        "obtener_cuenta",
        {
            "IdCuenta": 501,
            "IdAgencia": "001",
            "Saldo": Decimal("1000.00"),
            "SaldoRetenido": Decimal("0.00"),
            "Estado": "Activa",
            **cuenta,
        },
    )


def test_reverso_de_ventanilla_fuera_de_corte_no_escribe(trx: Contexto) -> None:
    _reverso_de_deposito(trx)
    trx.fake(
        "id_fecha_contable",
        lambda conn, fecha=None: 1 if fecha == JORNADA["FechaHoraApertura"] else 2,
        caja_repo,
    )
    respuesta = solicitar_reverso(trx)
    assert respuesta.status_code == 409, respuesta.text
    assert code(respuesta) == "JORNADA_REQUERIDA"
    assert not trx.llamadas["insertar_transaccion"]
    assert not trx.llamadas["aplicar_movimiento_cuenta"]
    assert not trx.llamadas["insertar_movimiento_caja"]


def test_h08_reverso_de_deposito_sin_disponible_409(trx: Contexto) -> None:
    """Depósito 40, el cliente ya retiró: el reverso no deja la cuenta en negativo."""
    _reverso_de_deposito(trx, Saldo=Decimal("50.00"), SaldoRetenido=Decimal("20.00"))

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "SALDO_INSUFICIENTE_REVERSO"
    assert not trx.llamadas["insertar_transaccion"]
    assert not trx.llamadas["aplicar_movimiento_cuenta"]


def test_h08_reverso_de_deposito_con_disponible_exacto_202(trx: Contexto) -> None:
    _reverso_de_deposito(trx, Saldo=Decimal("40.00"))
    r = solicitar_reverso(trx, motivo="Cuenta equivocada")
    assert r.status_code == 202, r.text
    assert not trx.llamadas["aplicar_movimiento_cuenta"]
    assert not trx.llamadas["insertar_movimiento_caja"]


def test_reverso_deposito_protege_cancelacion_en_efectivo(trx: Contexto) -> None:
    _reverso_de_deposito(trx, Saldo=Decimal("40.00"))
    trx.conn.execute.return_value.scalar_one_or_none.return_value = 1

    respuesta = solicitar_reverso(trx)

    assert respuesta.status_code == 409
    assert code(respuesta) == "CANCELACION_EFECTIVO_VIGENTE"
    assert not trx.llamadas["aplicar_movimiento_cuenta"]


def test_e708_reintegro_de_comision_cubre_debito_del_deposito(trx: Contexto) -> None:
    _reverso_de_deposito(trx, Saldo=Decimal("39.50"))
    trx.fake("cobros_de", [{"IdCuenta": 501, "Monto": Decimal("0.50")}], reversos)
    assert solicitar_reverso(trx).status_code == 202
    assert not trx.llamadas["aplicar_movimiento_cuenta"]


@pytest.mark.parametrize("estado", ["Bloqueada", "Cerrada", "Inactiva"])
def test_h08_reverso_hacia_cuenta_no_activa_409(trx: Contexto, estado: str) -> None:
    preparar_reverso(trx)
    trx.fake(
        "obtener_cuenta",
        {"Saldo": Decimal(0), "SaldoRetenido": Decimal(0), "Estado": estado},
    )

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "CUENTA_NO_ACTIVA"
    assert not trx.llamadas["insertar_transaccion"]


def test_h08_reverso_de_deposito_sin_efectivo_en_caja_409(trx: Contexto) -> None:
    _reverso_de_deposito(trx)
    trx.fake(
        "calcular_totales",
        {**TOTALES, "TotalDevolucionesBoveda": Decimal("130.00")},  # esperado 20
        caja_repo,
    )

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "EFECTIVO_INSUFICIENTE_EN_CAJA"
    assert not trx.llamadas["insertar_transaccion"]


def test_h08_ventanilla_sin_movimiento_de_caja_409(trx: Contexto) -> None:
    preparar_reverso(trx, crear_fila_original(IdJornadaCaja=55))
    trx.fake("movimiento_caja_de_transaccion", None)

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "TRANSACCION_INCONSISTENTE"
    assert not trx.llamadas["insertar_transaccion"]


def test_h08_reverso_rechaza_movimientos_inconsistentes(trx: Contexto) -> None:
    _reverso_de_deposito(trx, Saldo=Decimal("70.00"))
    trx.fake(
        "movimientos_de_transaccion",
        [
            {
                "IdMovimiento": i,
                "IdCuenta": 501,
                "TipoMovimiento": "C",
                "RolCuenta": None,
                "Monto": MONTO,
            }
            for i in (1, 2)
        ],
    )

    r = solicitar_reverso(trx)

    assert r.status_code == 409
    assert code(r) == "TRANSACCION_INCONSISTENTE"


def test_h08_rechaza_motivo_excesivo(trx: Contexto) -> None:
    preparar_reverso(trx, crear_fila_original(IdJornadaCaja=55))

    r = solicitar_reverso(trx, motivo="x" * 501)

    assert r.status_code == 400, r.text
    assert not trx.llamadas["insertar_movimiento_caja"]


# --- H-09 · contratos de entrada y salida ---------------------------------------------


def test_h09_desglose_rechaza_campos_desconocidos(ctx: Contexto) -> None:
    preparar_ventanilla(ctx)
    cuerpo = {
        **CUERPO_DEPOSITO,
        "desglose": [{"idDenominacion": 1, "cantidad": 3, "valor": 999}],
    }

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=cuerpo)

    assert r.status_code == 400
    solo_rechazos(ctx)


def test_h09_desglose_sigue_sirviendo_de_salida() -> None:
    assert Desglose(id_denominacion=1, cantidad=2).model_dump(by_alias=True) == {
        "idDenominacion": 1,
        "cantidad": 2,
    }


def test_h09_jornada_sale_con_desfase_de_ecuador() -> None:
    jornada = Jornada(
        id_jornada_caja=55,
        id_usuario=ID_CAJERO,
        id_caja_fisica=3,
        id_agencia="001",
        fecha_hora_apertura=JORNADA["FechaHoraApertura"],
        fecha_hora_cierre=JORNADA["FechaHoraApertura"],
        dinero_inicial=Decimal(1),
        estado="CERRADA",
    ).model_dump(mode="json", by_alias=True)

    assert jornada["fechaHoraApertura"] == "2026-11-04T08:30:00-05:00"
    assert jornada["fechaHoraCierre"] == "2026-11-04T08:30:00-05:00"


def test_h09_caj02_id_usuario_fuera_de_int32_400(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    ctx.fake("listar_jornadas", AssertionError("No debe consultar"))

    r = ctx.cliente.get(f"{BASE}/jornadas", params={"idUsuario": 2_147_483_648})

    assert r.status_code == 400
