"""Adaptador contable de ventanilla. Usa la conexión del productor."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import obtener_por_id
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

# El catálogo VENT contiene el tipo contable. AC-01 selecciona por familia.
_FAMILIA_RETIRO = "RET_EFECTIVO_CAJA"


def dependencias_deposito(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    cfg = get_settings()
    canal = cfg.caja_deposito_canal
    pais = cfg.caja_deposito_pais
    movimiento = cfg.caja_deposito_movimiento
    procesamiento = cfg.caja_deposito_procesamiento
    if (
        canal is None
        or canal <= 0
        or not pais
        or len(pais) != 3
        or movimiento != "DEPOSITO"
        or not procesamiento
        or len(procesamiento) != 6
        or not procesamiento.isascii()
        or not procesamiento.isdecimal()
    ):
        return base
    return DependenciasDeposito(canal, pais, movimiento, procesamiento)


def dependencias_retiro(
    base: Annotated[DependenciasOperacion, Depends(dependencias_operacion)],
) -> DependenciasOperacion:
    if type(base) is not DependenciasNoConfiguradas:
        return base
    cfg = get_settings()
    canal = cfg.caja_retiro_canal
    pais = cfg.caja_retiro_pais
    movimiento = cfg.caja_retiro_movimiento
    procesamiento = cfg.caja_retiro_procesamiento
    if (
        canal is None
        or canal <= 0
        or not pais
        or len(pais) != 3
        or movimiento != "RETIRO"
        or not procesamiento
        or len(procesamiento) != 6
        or not procesamiento.isascii()
        or not procesamiento.isdecimal()
    ):
        return base
    return DependenciasRetiro(canal, pais, movimiento, procesamiento)


class DependenciasVentanilla(DependenciasNoConfiguradas):
    """Adaptador SQL de ventanilla."""

    tipo: str
    naturaleza: str

    def __init__(self, canal: int, pais: str, movimiento: str, procesamiento: str):
        self._canal = canal
        self._pais = pais
        self._movimiento = movimiento
        self._procesamiento = procesamiento
        self._evento: str | None = None
        self._prefijo: str | None = None

    def con_catalogo(self, conn: Connection) -> "DependenciasVentanilla":
        """Resuelve la configuración institucional sin mutar el adaptador compartido."""
        config = configuracion_canal(
            conn, self.tipo, self._canal, "VENT", sin_jornada=False
        )
        if config.movimiento != {"Deposito": "DEPOSITO", "Retiro": "RETIRO"}.get(
            self.tipo
        ) or config.asiento != {
            "Deposito": "CAJA_DEPOSITO",
            "Retiro": "CAJA_RETIRO",
        }.get(self.tipo):
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El catálogo del canal es inválido."
            )
        configurado = type(self)(
            self._canal, self._pais, config.movimiento, config.procesamiento
        )
        configurado._evento = (
            _FAMILIA_RETIRO if self.tipo == "Retiro" else config.asiento
        )
        configurado._prefijo = config.prefijo
        return configurado

    def _prefijo_comprobante(self, conn: Connection) -> str:
        """Prefijo del catálogo; también para rechazos numerados antes de `con_catalogo`."""
        if self._prefijo is not None:
            return self._prefijo
        prefijo = str(
            conn.execute(
                text("""
                    SELECT c.PrefijoComprobante
                    FROM Transacciones.TipoTransaccionCanal c WITH (HOLDLOCK)
                    WHERE c.CodigoTipo=:tipo AND c.IdCanal=:canal
                """),
                {"tipo": self.tipo, "canal": self._canal},
            ).scalar_one_or_none()
            or ""
        ).strip()
        if not prefijo_valido(prefijo):
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "Falta el prefijo del comprobante."
            )
        return prefijo

    def verificar_habilitadas(self) -> None:
        return None

    @property
    def id_canal_ventanilla(self) -> int:
        return self._canal

    @property
    def codigo_pais_origen(self) -> str:
        return self._pais

    def codigo_tipo_movimiento_caja(
        self, tipo_transaccion: str, naturaleza: str
    ) -> str:
        if (tipo_transaccion, naturaleza) != (self.tipo, self.naturaleza):
            return super().codigo_tipo_movimiento_caja(tipo_transaccion, naturaleza)
        return self._movimiento

    def numerar_ventanilla(
        self, conn: Connection, ahora: datetime, agencia: str
    ) -> Numeracion:
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        prefijo = self._prefijo_comprobante(conn)
        comprobante = reservar_comprobante_ventanilla(
            conn, agencia, self._canal, prefijo
        )
        return numerar_transaccion(
            conn, ahora, prefijo, self._procesamiento, comprobante
        )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        if (datos.tipo_transaccion, datos.tipo_operacion) != (self.tipo, "Normal"):
            return super().contabilizar(conn, datos)
        evento = self._evento or (
            "CAJA_DEPOSITO" if self.tipo == "Deposito" else _FAMILIA_RETIRO
        )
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
