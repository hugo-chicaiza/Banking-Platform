"""E7-03: prevalidación del depósito y del retiro sin efectos."""

from collections.abc import Iterator
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.modules.caja import aprobacion_monetaria, service
from app.modules.caja.router import router
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx_repo
from tests.caja_contexto import BASE, ID_CAJERO, Contexto, code, crear_contexto
from tests.caja_ventanilla import CUERPO_DEPOSITO, PRESENTANTE, preparar_ventanilla

RUTA = f"{BASE}/jornadas/55/operaciones/prevalidacion"
DEPOSITO = {k: v for k, v in CUERPO_DEPOSITO.items() if k != "registroUnico"}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    contexto = crear_contexto(monkeypatch, router)
    preparar_ventanilla(contexto)
    yield contexto


def sin_efectos(ctx: Contexto) -> None:
    for nombre in (
        "insertar_transaccion",
        "aplicar_movimiento_cuenta",
        "insertar_movimiento_caja",
        "vincular_clave",
    ):
        assert not ctx.llamadas.get(nombre), nombre
    assert not nucleo.idempotencia.guardar.called  # type: ignore[attr-defined]
    assert not nucleo.idempotencia.guardar_rechazo.called  # type: ignore[attr-defined]
    ctx.conn.begin.return_value.rollback.assert_called_once_with()
    ctx.conn.begin.return_value.commit.assert_not_called()


def test_prevalida_deposito_sin_registrar(ctx: Contexto) -> None:
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "tipo": "Deposito",
        "monto": 150.0,
        "comision": 0.0,
        "total": 150.0,
        "requiereAutorizacion": False,
        "activaCuenta": False,
    }
    sin_efectos(ctx)


def test_prevalida_deposito_e_indica_las_denominaciones_con_serie(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    politica = Mock(return_value=[1])
    monkeypatch.setattr(service, "_denominaciones_con_serie", politica)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 200, r.text
    assert r.json()["denominacionesConSerie"] == [1]
    politica.assert_called_once()
    sin_efectos(ctx)


# Totales de la jornada abierta: $1.000 de saldo inicial sin movimientos.
TOTALES_CAJA = {
    "SaldoInicial": 1000,
    "TotalDotaciones": 0,
    "TotalDepositos": 0,
    "TotalPagos": 0,
    "TotalRetiros": 0,
    "TotalDevolucionesBoveda": 0,
}


def test_prevalida_retiro_con_comision_y_disponible(ctx: Contexto) -> None:
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": "00", "Mensaje": "Aprobada", "Comision": Decimal("0.45")},
        trx_repo,
    )
    ctx.fake("calcular_totales", TOTALES_CAJA)
    r = ctx.cliente.post(RUTA, json={"tipo": "Retiro", **DEPOSITO, **PRESENTANTE})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert (cuerpo["comision"], cuerpo["total"], cuerpo["saldoDisponible"]) == (
        0.45,
        150.45,
        1150.0,
    )
    sin_efectos(ctx)


def test_prevalida_umbral_sin_crear_solicitud(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx.fake(
        "autorizar_operacion",
        {
            "CodigoRespuesta": "00",
            "Mensaje": "Aprobada",
            "Comision": Decimal(0),
            "RequiereAprobacion": True,
        },
        trx_repo,
    )
    solicitar = Mock()
    pendiente = Mock()
    monkeypatch.setattr(aprobacion_monetaria, "solicitar", solicitar)
    monkeypatch.setattr(aprobacion_monetaria, "recuperar_pendiente", pendiente)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 200 and r.json()["requiereAutorizacion"] is True
    solicitar.assert_not_called()
    pendiente.assert_not_called()
    sin_efectos(ctx)


def test_prevalida_activacion_sin_activar(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx.fake(
        "obtener_cuenta", {"IdCuenta": 501, "Estado": "PendienteDeposito"}, trx_repo
    )
    activar = Mock(return_value=True)
    monkeypatch.setattr(nucleo, "activar_si_corresponde", activar)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 200 and r.json()["activaCuenta"] is True
    activar.assert_called_once()
    # La activación de E6 corre en un punto de guardado revertido.
    ctx.conn.begin_nested.return_value.rollback.assert_called_once_with()
    sin_efectos(ctx)


def test_prevalida_rechazo_sin_registrar_rechazada(ctx: Contexto) -> None:
    ctx.fake("obtener_cuenta", {"IdCuenta": 501, "Estado": "Cerrada"}, trx_repo)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert (r.status_code, code(r)) == (409, "CUENTA_NO_ACTIVA")
    sin_efectos(ctx)


def test_no_deposita_mas_billetes_serializados_de_los_que_caj10_admite(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "_denominaciones_con_serie", Mock(return_value=[1]))
    monkeypatch.setattr(service, "monto_de_desglose", Mock(return_value=Decimal(1001)))
    datos = {
        **DEPOSITO,
        "monto": 1001,
        "desglose": [{"idDenominacion": 1, "cantidad": 1001}],
    }
    revision = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **datos})
    assert (revision.status_code, code(revision)) == (422, "LIMITE_SERIES_SUPERADO")
    sin_efectos(ctx)

    envio = ctx.cliente.post(
        f"{BASE}/jornadas/55/depositos",
        json={**datos, "registroUnico": CUERPO_DEPOSITO["registroUnico"]},
    )
    assert (envio.status_code, code(envio)) == (422, "LIMITE_SERIES_SUPERADO")
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")
    assert not ctx.llamadas.get("insertar_movimiento_caja")


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"tipo": "Deposito", **DEPOSITO, **PRESENTANTE},
        {"tipo": "Retiro", **DEPOSITO, "declaracionOrigenFondos": "Ahorros propios"},
        {"tipo": "Deposito", **DEPOSITO, "registroUnico": "A1B2C3D4E5F6"},
        {"tipo": "Deposito", **DEPOSITO, "comision": "0.00"},
    ],
)
def test_prevalidacion_rechaza_campos_ajenos(ctx: Contexto, cuerpo: dict) -> None:
    assert ctx.cliente.post(RUTA, json=cuerpo).status_code in (400, 422)
    assert not ctx.llamadas.get("obtener_jornada")


# --- Acceso: solo el CAJERO dueño de la jornada --------------------------------------


@pytest.mark.parametrize(
    "roles",
    [
        ("SUPERVISOR",),
        ("ADMIN",),
        ("CONTADOR",),
        ("AUDITOR",),
        ("ASESOR",),
        ("SUPERVISOR", "ADMIN", "CONTADOR"),
    ],
)
def test_prevalidacion_rol_no_autorizado_403(
    ctx: Contexto, roles: tuple[str, ...]
) -> None:
    ctx.como(*roles, id_interno=ID_CAJERO)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert (r.status_code, code(r)) == (403, "SIN_PERMISO")
    assert not ctx.llamadas.get("obtener_jornada")
    ctx.conn.begin.assert_not_called()


def test_prevalidacion_cajero_sin_vinculo_interno_403(ctx: Contexto) -> None:
    ctx.como("CAJERO", id_interno=None)
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 403
    assert not ctx.llamadas.get("obtener_jornada")


def test_prevalidacion_jornada_de_otro_cajero_404(ctx: Contexto) -> None:
    """IDOR: la jornada de otro cajero no se revela ni se valida."""
    ctx.como("CAJERO", id_interno=ID_CAJERO + 1)
    r = ctx.cliente.post(RUTA, json={"tipo": "Retiro", **DEPOSITO, **PRESENTANTE})
    assert (r.status_code, code(r)) == (404, "JORNADA_NO_ENCONTRADA")
    assert not ctx.llamadas.get("obtener_cuenta")
    assert not ctx.llamadas.get("autorizar_operacion")
    sin_efectos(ctx)


def test_prevalidacion_sin_sesion_401(ctx: Contexto) -> None:
    ctx.sin_sesion()
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 401
    assert not ctx.llamadas.get("obtener_jornada")


@pytest.fixture
def catalogo(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, Mock]]:
    """Dependencias reales de ventanilla: canal y país desde el catálogo."""
    from app.modules.transacciones import contabilidad_ventanilla
    from app.modules.transacciones.dependencias import dependencias_operacion

    ctx.app.dependency_overrides.pop(dependencias_operacion)
    simulados = {
        "id_canal": Mock(return_value=4),
        "pais_agencia": Mock(return_value="ECU"),
    }
    for nombre, simulado in simulados.items():
        monkeypatch.setattr(
            contabilidad_ventanilla.catalogo_operacion, nombre, simulado
        )
    yield simulados


@pytest.mark.parametrize("tipo", ["Deposito", "Retiro"])
def test_prevalidacion_con_catalogo_real(
    ctx: Contexto, catalogo: dict[str, Mock], tipo: str
) -> None:
    ctx.fake("calcular_totales", TOTALES_CAJA)
    cuerpo = {"tipo": tipo, **DEPOSITO, **(PRESENTANTE if tipo == "Retiro" else {})}
    r = ctx.cliente.post(RUTA, json=cuerpo)
    assert r.status_code == 200, r.text
    catalogo["id_canal"].assert_called_once()
    assert catalogo["id_canal"].call_args.args[1] == "VENT"
    # La prevalidación no numera: no lee el país ni reserva consecutivos.
    sin_efectos(ctx)


def test_prevalidacion_sin_canal_responde_503_no_500(
    ctx: Contexto, catalogo: dict[str, Mock]
) -> None:
    catalogo["id_canal"].side_effect = service.problema(
        503, "CONFIGURACION_INCOMPLETA", "El canal VENT no está configurado."
    )
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 503
    assert code(r) == "CONFIGURACION_INCOMPLETA"
    sin_efectos(ctx)


def test_prevalidacion_funcion_apagada_no_lee_catalogo(
    ctx: Contexto, catalogo: dict[str, Mock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        service,
        "verificar_funcion",
        Mock(
            side_effect=service.problema(
                404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible."
            )
        ),
    )
    r = ctx.cliente.post(RUTA, json={"tipo": "Retiro", **DEPOSITO, **PRESENTANTE})
    assert r.status_code == 404 and code(r) == "FUNCION_NO_DISPONIBLE"
    catalogo["id_canal"].assert_not_called()
    catalogo["pais_agencia"].assert_not_called()


def test_prevalidacion_sin_dependencias_no_responde_500(ctx: Contexto) -> None:
    """Antes, `canal=0` lanzaba ValueError (500) antes de verificar dependencias."""
    from app.modules.transacciones.dependencias import (
        DependenciasNoConfiguradas,
        dependencias_operacion,
    )

    class SinConfigurar(DependenciasNoConfiguradas):
        pass

    ctx.app.dependency_overrides[dependencias_operacion] = lambda: SinConfigurar()
    # Sin definición vigente de la bandera.
    ctx.conn.execute.return_value.mappings.return_value.first.return_value = None
    r = ctx.cliente.post(RUTA, json={"tipo": "Deposito", **DEPOSITO})
    assert r.status_code == 404 and code(r) == "FUNCION_NO_DISPONIBLE"
