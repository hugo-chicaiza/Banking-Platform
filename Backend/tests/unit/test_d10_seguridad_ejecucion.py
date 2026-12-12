"""D10 · Seguridad de la ejecución con banderas apagadas (sin BD).

- Cada operación de ventanilla consulta su bandera antes de cualquier efecto financiero.
- Una operación nueva con la bandera apagada no llega a validar, registrar ni contabilizar,
  tampoco dentro de la transacción de una aprobación E0-08 (ejecución diferida).
- El reverso aprobado vuelve a consultar FUNCION_TRANSACCION_REVERSO al ejecutarse.
- La repetición idempotente funciona apagada, pero exige el mismo tipo, cuenta, monto,
  huella, agencia, jornada y cajero.
- Cuadre, devolución y cierre: ver tests/d10_apagadas.py (CAJ13, CAJ15 a CAJ18).
"""

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import causa, es_definitivo
from app.modules.caja import aprobacion_monetaria, service
from app.modules.parametros import funciones
from app.modules.transacciones import idempotencia, nucleo, reversos
from tests.sesion import usuario_con_roles

APAGADA = problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")
BANDERAS = {
    "Deposito": "FUNCION_CAJA_DEPOSITO",
    "Retiro": "FUNCION_CAJA_RETIRO",
    "Aporte_Certificado": "FUNCION_CAJA_APORTE",
    "Redencion_Certificado": "FUNCION_CAJA_PAGO_REDENCION",
}
AHORA = datetime(2026, 12, 12, 10, 30)


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return error.value.status_code, causa(error.value)[0]


# --- Cada operación consulta su propia bandera ----------------------------------------


def test_cada_tipo_de_ventanilla_tiene_su_bandera() -> None:
    assert service.FUNCION_VENTANILLA == BANDERAS


def _ventanilla(tipo: str) -> service.AdaptadorVentanilla:
    return service.AdaptadorVentanilla(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        7,
        55,
        MagicMock(),
        tipo,  # type: ignore[arg-type]
        b"",
        "10.0.0.1",
    )


@pytest.mark.parametrize("tipo", sorted(BANDERAS))
def test_cada_operacion_consulta_su_bandera_en_la_agencia(monkeypatch, tipo) -> None:
    verificar = Mock()
    monkeypatch.setattr(service, "verificar_funcion", verificar)
    conn = MagicMock()
    _ventanilla(tipo).preparar(conn, AHORA)
    verificar.assert_called_once_with(conn, BANDERAS[tipo], AHORA.date(), "001")


# --- Núcleo: nada se registra con la bandera apagada ----------------------------------


class _Adaptador(nucleo.AdaptadorCanal[dict]):
    codigo_canal = "VENT"

    def __init__(self, repite: bool) -> None:
        super().__init__(MagicMock())
        self.repite_con_funcion_apagada = repite
        self.sin_fila = Mock()
        self.repeticion = Mock()

    def detalle(self) -> str:
        return "qa-d10"

    def preparar(self, conn, fecha_hora) -> None:
        raise APAGADA

    def resolver_canal(self, conn, canal: int) -> int:
        return 3

    def validar_repeticion(self, conn, previa) -> None:
        self.repeticion(previa)

    def resultado_previo(self, conn, previa) -> dict:
        return {"idTransaccion": previa["IdTransaccion"]}

    def recuperar_sin_fila(self, conn) -> None:
        self.sin_fila(conn)


PREVIA = {
    "IdTransaccion": 5001,
    "TipoTransaccion": "Deposito",
    "IdCuenta": 501,
    "Monto": Decimal("10.00"),
}


@pytest.fixture
def nucleo_aislado(monkeypatch) -> tuple[dict[str, Mock], Mock]:
    efectos = {
        nombre: Mock() for nombre in ("_validar", "registrar_operacion", "_insertar")
    }
    for nombre, falso in efectos.items():
        monkeypatch.setattr(nucleo, nombre, falso)

    @contextmanager
    def auditar(*_a: Any, **_k: Any):
        yield Mock()

    monkeypatch.setattr(nucleo, "auditar", auditar)
    monkeypatch.setattr(nucleo, "reloj", lambda _conn: AHORA)
    monkeypatch.setattr(nucleo, "verificar_canal", Mock())
    monkeypatch.setattr(nucleo.idempotencia, "recuperar", Mock(return_value=None))
    buscar = Mock(return_value=None)
    monkeypatch.setattr(nucleo.repository, "buscar_por_clave", buscar)
    return efectos, buscar


def _ejecutar(
    adaptador: _Adaptador,
    *,
    aprobada: int | None = None,
    tipo: str = "Deposito",
    cuenta: int = 501,
    monto: str = "10.00",
):
    peticion = nucleo.Peticion(
        usuario_con_roles("CAJERO"),
        7,
        "10.0.0.1",
        "D10QA0001",
        b"huella",
        id_solicitud_aprobada=aprobada,
    )
    conn = MagicMock()
    conn.in_transaction.return_value = aprobada is not None
    return nucleo.ejecutar_operacion(
        conn,
        tipo,
        0,
        cuenta,
        Decimal(monto),
        nucleo.ContextoOperacion(adaptador, peticion),
    )


@pytest.mark.parametrize("repite", [True, False], ids=["ventanilla", "otro_canal"])
@pytest.mark.parametrize("aprobada", [None, 99], ids=["directa", "diferida_e008"])
def test_operacion_nueva_apagada_no_produce_efectos(
    nucleo_aislado, repite, aprobada
) -> None:
    efectos, buscar = nucleo_aislado
    adaptador = _Adaptador(repite)
    with pytest.raises(HTTPException) as error:
        _ejecutar(adaptador, aprobada=aprobada)
    assert _codigo(error) == (404, "FUNCION_NO_DISPONIBLE")
    assert not any(falso.called for falso in efectos.values())
    if not repite:
        buscar.assert_not_called()  # sin opción de repetición: ni siquiera busca


def test_repeticion_apagada_devuelve_el_original_sin_efectos(nucleo_aislado) -> None:
    efectos, buscar = nucleo_aislado
    buscar.return_value = PREVIA
    adaptador = _Adaptador(True)
    assert _ejecutar(adaptador) == ({"idTransaccion": 5001}, True)
    adaptador.repeticion.assert_called_once_with(PREVIA)
    assert not any(falso.called for falso in efectos.values())


@pytest.mark.parametrize(
    "cambio",
    [{"tipo": "Retiro"}, {"cuenta": 502}, {"monto": "10.01"}],
    ids=["otro_tipo", "otra_cuenta", "otro_monto"],
)
def test_repeticion_apagada_exige_los_mismos_datos(nucleo_aislado, cambio) -> None:
    efectos, buscar = nucleo_aislado
    buscar.return_value = PREVIA
    with pytest.raises(HTTPException) as error:
        _ejecutar(_Adaptador(True), **cambio)
    assert _codigo(error) == (409, "REGISTRO_UNICO_REUTILIZADO")
    assert not any(falso.called for falso in efectos.values())


def test_repeticion_exige_la_misma_huella() -> None:
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "Huella": b"otra",
        "Comprobante": "{}",
    }
    with pytest.raises(HTTPException) as error:
        idempotencia.recuperar(conn, 5001, b"huella")
    assert error.value.status_code == 409


@pytest.mark.parametrize(
    ("previa", "valida"),
    [
        ({"IdAgencia": "001", "IdJornadaCaja": 55, "CreadoPor": 7}, True),
        ({"IdAgencia": "002", "IdJornadaCaja": 55, "CreadoPor": 7}, False),
        ({"IdAgencia": "001", "IdJornadaCaja": 56, "CreadoPor": 7}, False),
        ({"IdAgencia": "001", "IdJornadaCaja": 55, "CreadoPor": 8}, False),
    ],
    ids=["misma_identidad", "otra_agencia", "otra_jornada", "otro_cajero"],
)
def test_repeticion_de_ventanilla_exige_identidad_y_alcance(previa, valida) -> None:
    adaptador = _ventanilla("Deposito")
    adaptador.agencia = "001"
    if valida:
        adaptador.validar_repeticion(MagicMock(), previa)
        return
    with pytest.raises(HTTPException) as error:
        adaptador.validar_repeticion(MagicMock(), previa)
    assert _codigo(error) == (409, "REGISTRO_UNICO_REUTILIZADO")


# --- Ejecución diferida (E0-08) --------------------------------------------------------


def test_reverso_aprobado_vuelve_a_consultar_la_bandera(monkeypatch) -> None:
    verificar = Mock(side_effect=APAGADA)
    efectos = {
        nombre: Mock()
        for nombre in (
            "exigir_control_denominaciones",
            "_validar_reverso",
            "_insertar_espejo",
            "_invertir_partidas",
            "bloquear_numeracion",
        )
    }
    monkeypatch.setattr(reversos, "verificar_funcion", verificar)
    for nombre, falso in efectos.items():
        monkeypatch.setattr(reversos, nombre, falso)
    monkeypatch.setattr(
        reversos, "ahora_ecuador", lambda: datetime(2026, 12, 12, 11, 0)
    )
    conn = MagicMock()
    with pytest.raises(HTTPException) as error:
        reversos.Reverso().aplicar(
            conn,
            Objetivo("Transaccion", "55", "001"),
            {"motivo": "x", "id_solicitante": 7, "organizacion": "org", "ip": "::1"},
            "user_cajero",
            901,
        )
    assert _codigo(error) == (404, "FUNCION_NO_DISPONIBLE")
    verificar.assert_called_once_with(
        conn, "FUNCION_TRANSACCION_REVERSO", date(2026, 12, 12), "001"
    )
    assert not any(falso.called for falso in efectos.values())


@pytest.mark.parametrize(
    "operacion",
    [reversos.OPERACION, aprobacion_monetaria.OPERACION],
    ids=["reverso", "monetaria"],
)
def test_bandera_apagada_al_ejecutar_cierra_la_solicitud_como_fallida(
    operacion,
) -> None:
    """404 es definitivo: sin comprobante, E0-08 la deja Fallida y no la reintenta."""
    assert operacion.aplicar_diferido
    assert es_definitivo(operacion, APAGADA)


# --- Sin vías alternativas -------------------------------------------------------------


def test_solo_ventanilla_repite_con_la_bandera_apagada() -> None:
    from app.modules.atm.retiros_nucleo import AdaptadorATM

    assert service.AdaptadorVentanilla.repite_con_funcion_apagada is True
    assert AdaptadorATM.repite_con_funcion_apagada is False
    assert nucleo.AdaptadorCanal.repite_con_funcion_apagada is False


def test_funcion_pendiente_no_es_un_control_de_bandera(monkeypatch) -> None:
    """Hallazgo D10 documentado: E9-09 (pago de crédito en efectivo y su reverso
    supervisado) envuelve su ejecución en `funcion_pendiente`, que solo consulta la
    bandera cuando la rama devuelve 501. Esas operaciones no dependen de
    FUNCION_CAJA_DEPOSITO ni de FUNCION_TRANSACCION_REVERSO; cambiarlo es una decisión
    institucional pendiente (ver docs/D10-banderas-sensibles.md)."""
    consulta = Mock(side_effect=APAGADA)
    monkeypatch.setattr(funciones, "requiere_funcion", lambda _clave: consulta)
    with funciones.funcion_pendiente("FUNCION_CAJA_DEPOSITO", MagicMock(), None):
        pass
    consulta.assert_not_called()
    with (
        pytest.raises(HTTPException) as error,
        funciones.funcion_pendiente("FUNCION_CAJA_DEPOSITO", MagicMock(), None),
    ):
        raise problema(501, "PENDIENTE", "Pendiente.")
    assert _codigo(error) == (404, "FUNCION_NO_DISPONIBLE")
