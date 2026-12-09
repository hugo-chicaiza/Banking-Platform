"""Tratamiento tributario de cada comisión: versiones con aprobación E0-08 (E7-05, D-18)."""

import hashlib
import json
from datetime import date
from typing import Any, Literal, Self

from pydantic import Field, ValidationError, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.parametros import repository as repo
from app.modules.parametros.schemas import Entrada

Tratamiento = Literal["GRAVADA", "EXENTA", "NO_SUJETA"]


class PropuestaImpuesto(Entrada):
    tratamiento: Tratamiento
    tarifa_incluye_impuesto: bool | None = Field(
        default=None,
        description="Obligatorio si es GRAVADA; no se admite en las demás.",
    )
    vigencia_desde: date

    @model_validator(mode="after")
    def coherente(self) -> Self:
        if (self.tratamiento == "GRAVADA") != (
            self.tarifa_incluye_impuesto is not None
        ):
            raise ValueError("tarifaIncluyeImpuesto corresponde solo a GRAVADA")
        return self


class TratamientoImpuesto(CamelModel):
    id_comision_impuesto: int
    tratamiento: Tratamiento
    tarifa_incluye_impuesto: bool | None
    vigencia_desde: date
    vigencia_hasta: date | None


def versiones(conn: Connection, id_comision: int) -> list[dict[str, Any]]:
    return [
        dict(f)
        for f in conn.execute(
            text("""
            SELECT IdComisionImpuesto AS id_comision_impuesto, Tratamiento AS tratamiento,
                   TarifaIncluyeImpuesto AS tarifa_incluye_impuesto,
                   VigenciaDesde AS vigencia_desde, VigenciaHasta AS vigencia_hasta
            FROM Transacciones.ComisionImpuesto
            WHERE IdComision=:id ORDER BY VigenciaDesde
            """),
            {"id": id_comision},
        ).mappings()
    ]


def listar(conn: Connection, id_comision: int) -> list[TratamientoImpuesto]:
    if repo.obtener_comision(conn, id_comision) is None:
        raise problema(404, "COMISION_NO_ENCONTRADA", "La comisión no existe.")
    return [TratamientoImpuesto.model_validate(f) for f in versiones(conn, id_comision)]


def _estado(
    conn: Connection, objetivo: Objetivo
) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
    if (
        objetivo.agencia is not None
        or not objetivo.id.isascii()
        or not objetivo.id.isdecimal()
        or not 1 <= int(objetivo.id) <= 2147483647
    ):
        raise problema(422, "OBJETIVO_INVALIDO", "La comisión es un objetivo global.")
    id_ = int(objetivo.id)
    # El bloqueo de la tabla de comisiones serializa también los tratamientos.
    repo.bloquear_comisiones(conn)
    comision = repo.obtener_comision(conn, id_)
    if comision is None:
        raise problema(404, "COMISION_NO_ENCONTRADA", "La comisión no existe.")
    return id_, comision, versiones(conn, id_)


def _huella(comision: dict[str, Any], filas: list[dict[str, Any]]) -> str:
    contenido = [comision["id_comision"], comision["estado"], filas]
    return hashlib.sha256(
        json.dumps(contenido, sort_keys=True, default=str).encode()
    ).hexdigest()


def _validar(
    comision: dict[str, Any],
    filas: list[dict[str, Any]],
    contenido: dict[str, Any],
    hoy: date,
    *,
    aprobando: bool = False,
) -> PropuestaImpuesto:
    try:
        datos = PropuestaImpuesto.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "El tratamiento propuesto no es válido."
        ) from None
    if comision["estado"] != "A":
        raise problema(409, "COMISION_INACTIVA", "La comisión no está activa.")
    if datos.vigencia_desde <= hoy:
        raise problema(
            409 if aprobando else 422,
            "VIGENCIA_IMPUESTO_NO_FUTURA",
            "El tratamiento debe empezar después de hoy.",
        )
    if filas and datos.vigencia_desde <= filas[-1]["vigencia_desde"]:
        raise problema(
            409,
            "IMPUESTO_VIGENCIA_SOLAPADA",
            "Ya hay un tratamiento con inicio igual o posterior.",
        )
    return datos


class ImpuestoDeComision:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        id_, comision, filas = _estado(conn, objetivo)
        datos = _validar(comision, filas, contenido, hoy)
        propuesta = datos.model_dump(mode="json", by_alias=True)
        anterior = (
            TratamientoImpuesto.model_validate(filas[-1]).model_dump(
                mode="json", by_alias=True
            )
            if filas
            else None
        )
        return Plan(
            propuesta,
            {"idComision": id_, "tratamiento": anterior},
            {"idComision": id_, **propuesta},
            _huella(comision, filas),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        _, comision, filas = _estado(conn, objetivo)
        return _huella(comision, filas)

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.parametros.service import hoy

        id_, comision, filas = _estado(conn, objetivo)
        datos = _validar(comision, filas, contenido, hoy(), aprobando=True)
        if filas:
            conn.execute(
                text("""
                UPDATE Transacciones.ComisionImpuesto SET VigenciaHasta=:desde
                WHERE IdComisionImpuesto=:id
                """),
                {
                    "desde": datos.vigencia_desde,
                    "id": filas[-1]["id_comision_impuesto"],
                },
            )
        conn.execute(
            text("""
            INSERT Transacciones.ComisionImpuesto
                (IdComision, Tratamiento, TarifaIncluyeImpuesto, VigenciaDesde, IdSolicitud)
            VALUES (:comision, :tratamiento, :incluye, :desde, :solicitud)
            """),
            {
                "comision": id_,
                "tratamiento": datos.tratamiento,
                "incluye": datos.tarifa_incluye_impuesto,
                "desde": datos.vigencia_desde,
                "solicitud": id_solicitud,
            },
        )


# Mismo código, rol y permiso que la tarifa: ya están en el catálogo de E0-08.
OPERACION_IMPUESTO = Operacion(
    "PAR-COMISION",
    "ComisionImpuesto",
    "cooperativa",
    frozenset({"ADMIN"}),
    "parametros:aprobar",
    ImpuestoDeComision(),
    tabla_auditada="Transacciones.ComisionImpuesto",
    solicitud_directa=False,
)
