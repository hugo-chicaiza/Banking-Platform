"""Adaptador contable de CAJ-09. Usa la conexión del productor."""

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
    reservar_comprobante_ventanilla,
)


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


class DependenciasDeposito(DependenciasNoConfiguradas):
    """Depósito sin comisión. El resto de las operaciones falla cerrado."""

    def __init__(self, canal: int, pais: str, movimiento: str, procesamiento: str):
        self._canal = canal
        self._pais = pais
        self._movimiento = movimiento
        self._procesamiento = procesamiento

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
        if (tipo_transaccion, naturaleza) != ("Deposito", "I"):
            return super().codigo_tipo_movimiento_caja(tipo_transaccion, naturaleza)
        return self._movimiento

    def numerar_deposito(
        self, conn: Connection, ahora: datetime, agencia: str
    ) -> Numeracion:
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        comprobante = reservar_comprobante_ventanilla(conn, agencia, self._canal)
        return numerar_transaccion(conn, ahora, "VEN", self._procesamiento, comprobante)

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        if (datos.tipo_transaccion, datos.tipo_operacion) != ("Deposito", "Normal"):
            return super().contabilizar(conn, datos)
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
            raise problema(409, "AGENCIA_NO_ASIGNADA", "El depósito requiere agencia.")
        return contabilizar_deposito(
            conn,
            id_transaccion=datos.id_transaccion,
            id_subproducto=fila["IdSubProducto"],
            id_agencia=datos.id_agencia,
            id_fecha_contable=datos.id_fecha_contable,
            id_cajero=fila["CreadoPor"],
            fecha_hora=fila["FechaHoraSistema"],
            monto=datos.monto,
        )

    def registrar_comision(
        self, conn: Connection, id_transaccion: int, monto: Decimal
    ) -> None:
        raise problema(
            409,
            "COMISION_DEPOSITO_NO_DISPONIBLE",
            "El depósito requiere una comisión no habilitada.",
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
) -> int:
    calendario = obtener_por_id(conn, id_fecha_contable)
    if calendario is None:
        raise problema(409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable.")
    capital = cuenta_contable(conn, id_subproducto, "CAPITAL", calendario["fecha"])
    try:
        return generar_asiento(
            conn,
            OperacionContable(
                "CAJA_DEPOSITO",
                f"CAJA_DEPOSITO:{id_transaccion}",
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
            "CONTABILIZACION_DEPOSITO_RECHAZADA",
            "No se pudo contabilizar el depósito.",
        ) from error
