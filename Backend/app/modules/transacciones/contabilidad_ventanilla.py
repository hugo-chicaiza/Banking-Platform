"""Adaptador contable de ventanilla. Usa la conexión del productor.

Canal, país, código de procesamiento, movimiento de caja, prefijo y plantilla salen de
los catálogos institucionales; ninguno depende de variables de entorno:

- Canal: `Canal.Canal` con código VENT (`catalogo_operacion.id_canal`).
- País de origen: agencia de la jornada → ciudad → país (`catalogo_operacion.pais_agencia`).
- Procesamiento, movimiento de caja, prefijo y plantilla: `TipoTransaccionCanal`.

Las operaciones exitosas y las rechazadas se numeran con la misma fila del catálogo.
"""

import copy
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Self

from fastapi import Depends
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.transacciones import catalogo_operacion
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    DependenciasNoConfiguradas,
    DependenciasOperacion,
    Numeracion,
    dependencias_operacion,
)
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    prefijo_valido,
    reservar_comprobante_ventanilla,
)

CODIGO_CANAL = "VENT"
# El catálogo VENT contiene el tipo contable. AC-01 selecciona por familia.
_FAMILIA_RETIRO = "RET_EFECTIVO_CAJA"
_CATALOGO = {
    # tipo: (movimiento de caja, plantilla del catálogo)
    "Deposito": ("DEPOSITO", "CAJA_DEPOSITO"),
    "Retiro": ("RETIRO", "CAJA_RETIRO"),
    # E7-10: el aporte entra a la caja como un depósito y se contabiliza con su familia
    # (paquete E4-03 AMPLIACION).
    "Aporte_Certificado": ("DEPOSITO", "APORTE_CERTIFICADO"),
    # E7-10: la redención pagada en caja sale como un retiro; su familia es la de E4-03
    # (la redención abonada a ahorro usa APORTE_REDENCION_AHORRO en SIS, E6-09).
    "Redencion_Certificado": ("RETIRO", "APORTE_REDENCION_CAJA"),
}


def dependencias_deposito(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    return DependenciasDeposito()


def dependencias_retiro(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    return DependenciasRetiro()


def dependencias_aporte(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    return DependenciasAporte()


def dependencias_pago_redencion(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    return DependenciasPagoRedencion()


def _sin_resolver(dato: str) -> RuntimeError:
    return RuntimeError(f"El {dato} de ventanilla no se resolvió desde el catálogo.")


class DependenciasVentanilla(DependenciasNoConfiguradas):
    """Adaptador SQL de ventanilla. Cada resolución devuelve una copia: no se muta
    una instancia que pueda compartirse entre peticiones."""

    tipo: str
    naturaleza: str

    def __init__(self) -> None:
        self._canal: int | None = None
        self._pais: str | None = None
        self._config: ConfiguracionCanal | None = None

    def _copia(self, **cambios: object) -> Self:
        nueva = copy.copy(self)
        for nombre, valor in cambios.items():
            setattr(nueva, nombre, valor)
        return nueva

    def con_canal(self, conn: Connection) -> Self:
        """Canal VENT del catálogo. Se llama después de validar las banderas."""
        return self._copia(_canal=catalogo_operacion.id_canal(conn, CODIGO_CANAL))

    def con_pais(self, conn: Connection, agencia: str) -> Self:
        """País de origen: el de la ciudad de la agencia que registra la operación."""
        return self._copia(_pais=catalogo_operacion.pais_agencia(conn, agencia))

    def con_catalogo(self, conn: Connection) -> Self:
        """Configuración institucional del tipo, exigiendo que el canal lo permita."""
        config = configuracion_canal(
            conn, self.tipo, self.id_canal_ventanilla, CODIGO_CANAL, sin_jornada=False
        )
        _validar_catalogo(self.tipo, config)
        return self._copia(_config=config)

    def _catalogo_numeracion(self, conn: Connection) -> "ConfiguracionCanal":
        """Fila del catálogo con la que se numera.

        Una operación rechazada se numera antes de `con_catalogo` (puede rechazarse
        justamente porque el canal no la permite): se lee la misma fila sin exigir
        `Permitido`, para que procesamiento y prefijo coincidan con los de las exitosas.
        """
        if self._config is not None:
            return self._config
        config = configuracion_canal(
            conn,
            self.tipo,
            self.id_canal_ventanilla,
            CODIGO_CANAL,
            sin_jornada=False,
            reverso=True,
        )
        _validar_catalogo(self.tipo, config)
        return config

    def verificar_habilitadas(self) -> None:
        return None

    @property
    def id_canal_ventanilla(self) -> int:
        if self._canal is None:
            raise _sin_resolver("canal")
        return self._canal

    @property
    def codigo_pais_origen(self) -> str:
        if self._pais is None:
            raise _sin_resolver("país")
        return self._pais

    def codigo_tipo_movimiento_caja(
        self, tipo_transaccion: str, naturaleza: str
    ) -> str:
        if (tipo_transaccion, naturaleza) != (self.tipo, self.naturaleza):
            return super().codigo_tipo_movimiento_caja(tipo_transaccion, naturaleza)
        if self._config is None:
            raise _sin_resolver("movimiento de caja")
        return self._config.movimiento

    def numerar_ventanilla(
        self, conn: Connection, ahora: datetime, agencia: str
    ) -> Numeracion:
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        config = self._catalogo_numeracion(conn)
        comprobante = reservar_comprobante_ventanilla(
            conn, agencia, self.id_canal_ventanilla, config.prefijo
        )
        return numerar_transaccion(
            conn, ahora, config.prefijo, config.procesamiento, comprobante
        )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        if (datos.tipo_transaccion, datos.tipo_operacion) != (self.tipo, "Normal"):
            return super().contabilizar(conn, datos)
        evento = _FAMILIA_RETIRO if self.tipo == "Retiro" else _CATALOGO[self.tipo][1]
        return contabilizar_por_plantilla(conn, datos, evento)

    def registrar_comision(
        self, conn: Connection, id_transaccion: int, monto: Decimal
    ) -> None:
        raise problema(
            409,
            f"COMISION_{self.tipo.upper()}_NO_DISPONIBLE",
            "La operación requiere una comisión no habilitada.",
        )


class DependenciasDeposito(DependenciasVentanilla):
    tipo = "Deposito"
    naturaleza = "I"

    def numerar_deposito(
        self, conn: Connection, ahora: datetime, agencia: str
    ) -> Numeracion:
        return self.numerar_ventanilla(conn, ahora, agencia)


class DependenciasRetiro(DependenciasVentanilla):
    tipo = "Retiro"
    naturaleza = "E"


class DependenciasAporte(DependenciasVentanilla):
    tipo = "Aporte_Certificado"
    naturaleza = "I"


class DependenciasPagoRedencion(DependenciasVentanilla):
    tipo = "Redencion_Certificado"
    naturaleza = "E"


def _validar_catalogo(tipo: str, config: "ConfiguracionCanal") -> None:
    if (config.movimiento, config.asiento) != _CATALOGO[tipo]:
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "El catálogo del canal es inválido."
        )


@dataclass(frozen=True)
class ConfiguracionCanal:
    """Fila validada de TipoTransaccionCanal para un tipo en un canal."""

    procesamiento: str
    asiento: str
    movimiento: str
    prefijo: str


def configuracion_canal(
    conn: Connection,
    tipo: str,
    id_canal: int,
    codigo_canal: str,
    *,
    sin_jornada: bool,
    prefijo_sis: str | None = None,
    reverso: bool = False,
) -> ConfiguracionCanal:
    """Configuración institucional del tipo en el canal; falla cerrada (503).

    Canales sin jornada (SIS) solo se aceptan si el canal lo declara.
    """
    fila = (
        conn.execute(
            text("""
                SELECT c.CodigoProcesamiento, c.CodigoTipoAsiento,
                       c.CodigoMovimientoCaja, c.PrefijoComprobante
                FROM Transacciones.TipoTransaccionCanal c WITH (HOLDLOCK)
                JOIN Canal.Canal canal WITH (HOLDLOCK) ON canal.IdCanal = c.IdCanal
                WHERE c.CodigoTipo = :tipo AND c.IdCanal = :canal
                  AND canal.CodigoCanal = :codigo AND (c.Permitido = 1 OR :reverso = 1)
                  AND canal.Estado = 'A'
                  AND (:sin_jornada = 0 OR canal.RequiereJornadaCaja = 0)
            """),
            {
                "tipo": tipo,
                "canal": id_canal,
                "codigo": codigo_canal,
                "sin_jornada": 1 if sin_jornada else 0,
                "reverso": 1 if reverso else 0,
            },
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(503, "CONFIGURACION_INCOMPLETA", "Falta el catálogo del canal.")
    configuracion = ConfiguracionCanal(
        str(fila["CodigoProcesamiento"] or "").strip(),
        str(fila["CodigoTipoAsiento"] or "").strip(),
        str(fila["CodigoMovimientoCaja"] or "").strip(),
        str(
            fila["PrefijoComprobante"] or (prefijo_sis if sin_jornada else None) or ""
        ).strip(),
    )
    if (
        len(configuracion.procesamiento) != 6
        or not configuracion.procesamiento.isascii()
        or not configuracion.procesamiento.isdecimal()
        or not configuracion.asiento
        or not prefijo_valido(configuracion.prefijo)
    ):
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "El catálogo del canal es inválido."
        )
    return configuracion


def contabilizar_por_plantilla(
    conn: Connection, datos: DatosAsiento, evento: str
) -> int:
    """Asiento de la operación con la plantilla del catálogo y el CAPITAL del subproducto."""
    fila = (
        conn.execute(
            text("""
            SELECT t.CreadoPor, t.FechaHoraSistema, c.IdSubProducto
            FROM Transacciones.Transaccion AS t
            JOIN Cuentas.Cuenta AS c ON c.IdCuenta = t.IdCuenta
            WHERE t.IdTransaccion = :id
        """),
            {"id": datos.id_transaccion},
        )
        .mappings()
        .one()
    )
    if datos.id_agencia is None:
        raise problema(409, "AGENCIA_NO_ASIGNADA", "La operación requiere agencia.")
    return contabilizar_deposito(
        conn,
        id_transaccion=datos.id_transaccion,
        id_subproducto=fila["IdSubProducto"],
        id_agencia=datos.id_agencia,
        id_fecha_contable=datos.id_fecha_contable,
        id_cajero=fila["CreadoPor"],
        fecha_hora=fila["FechaHoraSistema"],
        monto=datos.monto,
        evento=evento,
    )


def contabilizar_deposito(
    conn: Connection,
    *,
    id_transaccion: int,
    id_subproducto: int,
    id_agencia: str,
    id_fecha_contable: int,
    id_cajero: int,
    fecha_hora: datetime,
    monto: Decimal,
    evento: str = "CAJA_DEPOSITO",
) -> int:
    calendario = obtener_por_id(conn, id_fecha_contable)
    if calendario is None:
        raise problema(409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable.")
    capital = cuenta_contable(conn, id_subproducto, "CAPITAL", calendario["fecha"])
    try:
        return generar_asiento(
            conn,
            OperacionContable(
                evento,
                f"{evento}:{id_transaccion}",
                id_agencia,
                id_fecha_contable,
                id_cajero,
                fecha_hora,
                {"PRINCIPAL": monto, "COMISION": Decimal(0)},
                id_transaccion=id_transaccion,
                cuentas_por_rol={("PRODUCTO", "CAPITAL"): capital},
            ),
        )
    except ErrorContable as error:
        raise problema(
            409,
            f"CONTABILIZACION_{evento.removeprefix('CAJA_')}_RECHAZADA",
            "No se pudo contabilizar la operación de ventanilla.",
        ) from error


def contabilizar_retiro(
    conn: Connection,
    *,
    id_transaccion: int,
    id_subproducto: int,
    id_agencia: str,
    id_fecha_contable: int,
    id_cajero: int,
    fecha_hora: datetime,
    monto: Decimal,
) -> int:
    return contabilizar_deposito(
        conn,
        id_transaccion=id_transaccion,
        id_subproducto=id_subproducto,
        id_agencia=id_agencia,
        id_fecha_contable=id_fecha_contable,
        id_cajero=id_cajero,
        fecha_hora=fecha_hora,
        monto=monto,
        evento=_FAMILIA_RETIRO,
    )
