"""Contrato de las piezas que una operación de dinero necesita y su respaldo cerrado.

`DependenciasOperacion` describe lo que el núcleo E7-01 (`nucleo.ejecutar_operacion`)
pide a cada canal: canal y país de origen, tipo de movimiento de caja, numeración,
asiento en la misma transacción y comisiones. Las brechas que este módulo dejaba
abiertas ya están resueltas en código y catálogo:

- Numeración (G-11): `transacciones/numeracion.py`. Comprobante por agencia y canal
  en `SecuenciaComprobante`; secuencial, STAN y RRN diarios bajo el applock
  `Transacciones.Numeracion` (ver `docs/E7-01-03-04-ventanilla.md`).
- Asiento (G-06 / AC-01): motor E4-01, con la plantilla que indica
  `TipoTransaccionCanal.CodigoTipoAsiento`.
- Canal, país, procesamiento y movimiento de caja: catálogos institucionales
  (`catalogo_operacion.py` y `TipoTransaccionCanal`), sin variables de entorno.
- Comisiones: `usp_AutorizarOperacion` con `@ComisionAplicada` (E7-05).

Implementaciones: `DependenciasDeposito` y `DependenciasRetiro` (ventanilla),
`DependenciasSistema` (canal SIS) y `DependenciasATM`. `DependenciasNoConfiguradas`
sigue siendo el valor por defecto de `dependencias_operacion` para los canales que aún
no tienen adaptador: la ruta responde 501 OPERACION_NO_HABILITADA (falla cerrada).
Ventanilla siempre usa su adaptador y falla cerrada (503) si el catálogo está
incompleto. Las pruebas reemplazan las dependencias con `dependency_overrides`.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy import Connection

from app.core.api.errors import problema


@dataclass(frozen=True)
class Numeracion:
    numero_comprobante: str  # varchar(30)
    secuencial: str  # char(6)
    codigo_procesamiento: str  # char(6)
    stan: str | None  # char(6)
    rrn: str | None  # char(12)
    numero_autorizacion: str | None  # char(6)
    # char(12). Solo para filas que genera el sistema (reversos); en ventanilla el
    # registroUnico lo envía el cliente para la idempotencia.
    registro_unico: str | None = None


@dataclass(frozen=True)
class DatosAsiento:
    id_transaccion: int
    tipo_transaccion: str
    tipo_operacion: str  # Normal | Reverso
    monto: Decimal
    id_agencia: str | None
    id_fecha_contable: int
    id_transaccion_original: int | None = None


class DependenciasOperacion(Protocol):
    def verificar_habilitadas(self) -> None:
        """Lanza 501 si alguna pieza no está configurada."""
        ...

    @property
    def id_canal_ventanilla(self) -> int: ...

    @property
    def codigo_pais_origen(self) -> str: ...

    def codigo_tipo_movimiento_caja(
        self, tipo_transaccion: str, naturaleza: str
    ) -> str:
        """Código de Caja.TipoMovimientoCaja; naturaleza 'I' ingreso, 'E' egreso."""
        ...

    def numerar(
        self, conn: Connection, tipo_transaccion: str, tipo_operacion: str
    ) -> Numeracion: ...

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        """Crea el asiento (o el inverso) en la misma transacción; devuelve su id."""
        ...

    def registrar_comision(
        self, conn: Connection, id_transaccion: int, monto: Decimal
    ) -> None: ...

    def revertir_comisiones(
        self, conn: Connection, id_original: int, id_reverso: int
    ) -> None: ...


def _no_habilitada() -> Exception:
    return problema(
        501,
        "OPERACION_NO_HABILITADA",
        "La operación aún no está habilitada en este ambiente.",
    )


def contabilizar_operacion(
    conn: Connection, deps: DependenciasOperacion, datos: DatosAsiento
) -> int:
    id_asiento = deps.contabilizar(conn, datos)
    if id_asiento is None or id_asiento <= 0:
        raise problema(
            500,
            "ASIENTO_NO_GENERADO",
            "No se pudo generar el asiento de la operación.",
        )
    return id_asiento


class DependenciasNoConfiguradas:
    """Falla cerrada (501) en un ambiente sin la configuración del canal.

    Los adaptadores heredan de ella y sobrescriben solo lo que implementan; lo demás
    sigue respondiendo 501.
    """

    def verificar_habilitadas(self) -> None:
        raise _no_habilitada()

    @property
    def id_canal_ventanilla(self) -> int:
        raise _no_habilitada()

    @property
    def codigo_pais_origen(self) -> str:
        raise _no_habilitada()

    def codigo_tipo_movimiento_caja(
        self, tipo_transaccion: str, naturaleza: str
    ) -> str:
        raise _no_habilitada()

    def numerar(
        self, conn: Connection, tipo_transaccion: str, tipo_operacion: str
    ) -> Numeracion:
        raise _no_habilitada()

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        raise _no_habilitada()

    def registrar_comision(
        self, conn: Connection, id_transaccion: int, monto: Decimal
    ) -> None:
        raise _no_habilitada()

    def revertir_comisiones(
        self, conn: Connection, id_original: int, id_reverso: int
    ) -> None:
        raise _no_habilitada()


def dependencias_operacion() -> DependenciasOperacion:
    """Dependencia FastAPI. Las pruebas la reemplazan con dependency_overrides."""
    return DependenciasNoConfiguradas()
