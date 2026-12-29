"""Regla de días y vencimientos por subproducto, por la cola de aprobaciones (PAR-I03, #867).

La tabla solo admite altas. Corregir o anular la regla de una fecha agrega otra revisión
de esa misma fecha y vale la más alta; las anteriores quedan como historial.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import ConfigDict, ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.parametros import service as parametros
from app.modules.parametros.calendario import (
    BASE_360,
    BASE_365,
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
    Regla,
)
from app.modules.parametros.feriados_repository import fecha_contable_vigente
from app.modules.productos import programacion
from app.modules.productos.repository import (
    regla_calendario_vigente,
    reglas_calendario_instaladas,
)

CODIGO = programacion.CODIGO
TIPO_OBJETIVO = "SubProductoCalendario"
TABLA = "ProductosFinancieros.SubProductoCalendario"

Base = Literal[360, 365]


@dataclass(frozen=True)
class Opciones:
    """Lo que el cálculo de cada tipo de producto sabe aplicar hoy."""

    desplazamientos: tuple[Desplazamiento, ...] = (REGLA_BASE.desplazamiento,)
    bases_dias: tuple[Base, ...] = (BASE_360,)
    conteos_meses: tuple[ConteoMeses, ...] = (REGLA_BASE.conteo_meses,)


# En créditos la base queda en 360 hasta confirmar la norma citada en CAR1-I01. En
# cuentas el interés es diario: no hay vencimientos que mover ni meses que contar.
_OPCIONES = {
    "Credito": Opciones(tuple(Desplazamiento), conteos_meses=tuple(ConteoMeses)),
    "Cuenta": Opciones(bases_dias=(BASE_360, BASE_365)),
}


class ReglaCalendarioNueva(CamelModel):
    model_config = ConfigDict(extra="forbid")

    vigencia_desde: date
    desplazamiento: Desplazamiento
    base_dias: Base
    conteo_meses: ConteoMeses

    def regla(self) -> Regla:
        return Regla(self.desplazamiento, self.base_dias, self.conteo_meses)


def objetivo_de(id_sub: int) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_sub), None)


def _id_subproducto(objetivo: Objetivo) -> int:
    valido = (
        objetivo.tipo == TIPO_OBJETIVO
        and objetivo.agencia is None
        and objetivo.id.isascii()
        and objetivo.id.isdecimal()
        and 1 <= int(objetivo.id) <= 2147483647
    )
    if not valido:
        raise problema(
            422, "OBJETIVO_INVALIDO", "Seleccione el subproducto del catálogo."
        )
    return int(objetivo.id)


def opciones(tipo_producto: str) -> Opciones | None:
    return _OPCIONES.get(tipo_producto)


def filas(conn: Connection, id_sub: int) -> list[dict[str, Any]]:
    """Historial completo, de la más antigua a la más reciente."""
    if not reglas_calendario_instaladas(conn):
        return []
    return [
        dict(f)
        for f in conn.execute(
            text(
                """
                SELECT IdSubProductoCalendario AS id_regla, VigenciaDesde AS vigencia_desde,
                       Revision AS revision, Desplazamiento AS desplazamiento,
                       BaseDias AS base_dias, ConteoMeses AS conteo_meses,
                       IdSolicitud AS id_solicitud, FechaCreacion AS fecha_creacion
                FROM ProductosFinancieros.SubProductoCalendario
                WHERE IdSubProducto = :id
                ORDER BY VigenciaDesde, Revision
                """
            ),
            {"id": id_sub},
        ).mappings()
    ]


def _validar(
    conn: Connection, id_sub: int, tipo: str, nueva: ReglaCalendarioNueva, hoy: date
) -> Regla:
    """Devuelve la regla que regiría en esa fecha sin el cambio."""
    if not reglas_calendario_instaladas(conn):
        raise problema(
            503,
            "REGLAS_CALENDARIO_NO_DISPONIBLES",
            "Las reglas de calendario todavía no están habilitadas.",
        )
    permitidas = opciones(tipo)
    if permitidas is None:
        raise problema(
            422,
            "PRODUCTO_SIN_CALENDARIO",
            "Este tipo de producto no usa reglas de calendario.",
        )
    if nueva.base_dias not in permitidas.bases_dias:
        raise problema(
            422, "BASE_NO_PERMITIDA", "Los créditos se calculan con base de 360 días."
        )
    if (
        nueva.desplazamiento not in permitidas.desplazamientos
        or nueva.conteo_meses not in permitidas.conteos_meses
    ):
        raise problema(
            422,
            "REGLA_NO_APLICA",
            "Las cuentas no tienen vencimientos: solo se elige la base de cálculo.",
        )
    contable = fecha_contable_vigente(conn)
    if nueva.vigencia_desde < max(hoy, contable or hoy):
        raise problema(
            422,
            "VIGENCIA_PASADA",
            "La regla rige desde hoy o desde una fecha posterior.",
        )
    anterior = regla_calendario_vigente(conn, id_sub, nueva.vigencia_desde)
    if anterior == nueva.regla():
        raise problema(
            422, "SIN_CAMBIOS", "Esa regla ya es la que rige desde la fecha indicada."
        )
    return anterior


def _visible(sub: dict[str, Any], vigencia: date, regla: Regla) -> dict[str, Any]:
    return {
        "subproducto": sub["NombreSubProducto"],
        "producto": sub["NombreProducto"],
        "vigenciaDesde": vigencia.isoformat(),
        "desplazamiento": regla.desplazamiento.value,
        "baseDias": regla.base_dias,
        "conteoMeses": regla.conteo_meses.value,
    }


class ProgramadorCalendario:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        id_sub = _id_subproducto(objetivo)
        # El bloqueo del subproducto ordena las altas de sus reglas
        datos = {
            "subproducto": programacion.subproducto(conn, id_sub),
            "reglas": filas(conn, id_sub),
        }
        return hashlib.sha256(
            json.dumps(
                programacion.normalizar(datos), sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        id_sub = _id_subproducto(objetivo)
        try:
            nueva = ReglaCalendarioNueva.model_validate(contenido)
        except ValidationError as exc:
            raise problema(
                422, "CONTENIDO_INVALIDO", "Revise la regla de calendario."
            ) from exc
        sub = programacion.subproducto(conn, id_sub)
        anterior = _validar(conn, id_sub, sub["TipoProducto"], nueva, hoy)
        return Plan(
            contenido=nueva.model_dump(mode="json", by_alias=True),
            antes=_visible(sub, nueva.vigencia_desde, anterior),
            despues=_visible(sub, nueva.vigencia_desde, nueva.regla()),
            version=self.version(conn, objetivo),
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        id_sub = _id_subproducto(objetivo)
        nueva = ReglaCalendarioNueva.model_validate(contenido)
        sub = programacion.subproducto(conn, id_sub)
        # La fecha pudo pasar mientras la solicitud esperaba
        _validar(conn, id_sub, sub["TipoProducto"], nueva, parametros.hoy())
        conn.execute(
            text(
                """
                INSERT ProductosFinancieros.SubProductoCalendario
                    (IdSubProducto, Desplazamiento, BaseDias, ConteoMeses, VigenciaDesde,
                     Revision, IdSolicitud, CreadoPor)
                SELECT :sub, :desplazamiento, :base_dias, :conteo_meses, :desde,
                       COALESCE(MAX(Revision), 0) + 1, :solicitud, :actor
                FROM ProductosFinancieros.SubProductoCalendario
                WHERE IdSubProducto = :sub AND VigenciaDesde = :desde
                """
            ),
            {
                "sub": id_sub,
                "desplazamiento": nueva.desplazamiento.value,
                "base_dias": nueva.base_dias,
                "conteo_meses": nueva.conteo_meses.value,
                "desde": nueva.vigencia_desde,
                "solicitud": id_solicitud,
                "actor": solicitante,
            },
        )


def operacion() -> Operacion:
    return Operacion(
        CODIGO,
        TIPO_OBJETIVO,
        "cooperativa",
        frozenset({"ADMIN"}),
        "productos:aprobar",
        ProgramadorCalendario(),
        tabla_auditada=TABLA,
        evento_ejecucion="PRD_CONDICION_PROGRAMADA",
        solicitud_directa=False,
        permiso_ejecucion="prd-condicion",
    )
