"""NOT-I04 · Reglas de alertas de negocio: catálogo y cambio con segunda persona.

El catálogo (nombre, unidad y rango del umbral) vive en código; cada entidad guarda en
Notificaciones.ReglaNegocio su umbral, su frecuencia y su responsable.
"""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, get_args

from fastapi import HTTPException
from pydantic import ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import (
    Connection,
    DateTime,
    Numeric,
    column,
    select,
    table,
    update,
)
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.organizacion import organigrama

logger = logging.getLogger(__name__)

CODIGO_OPERACION = "NOT-REGLA-NEGOCIO"
TIPO_OBJETIVO = "ReglaNegocio"
TABLA = "Notificaciones.ReglaNegocio"

CodigoRegla = Literal[
    "SALDO_NEGATIVO",
    "SALDO_BOVEDA_BAJO",
    "LIMITE_SUPERADO",
    "EXCEPCION_VENCIDA",
    "POLIZA_POR_CADUCAR",
    "CALENDARIO_POR_VENCER",
]
Unidad = Literal["USD", "PORCENTAJE", "DIAS"]


@dataclass(frozen=True)
class ReglaCatalogo:
    nombre: str
    unidad: Unidad  # del umbral
    minimo: Decimal
    maximo: Decimal
    unidad_valor: Unidad  # de lo observado y del límite aplicado en la alerta
    con_fuente: bool = True


CATALOGO: dict[str, ReglaCatalogo] = {
    "SALDO_NEGATIVO": ReglaCatalogo(
        "Cuenta con saldo negativo", "USD", Decimal(-1_000_000), Decimal(0), "USD"
    ),
    "SALDO_BOVEDA_BAJO": ReglaCatalogo(
        "Bóveda bajo su límite mínimo", "PORCENTAJE", Decimal(1), Decimal(200), "USD"
    ),
    "LIMITE_SUPERADO": ReglaCatalogo(
        "Bóveda o caja sobre su límite máximo",
        "PORCENTAJE",
        Decimal(1),
        Decimal(200),
        "USD",
    ),
    "EXCEPCION_VENCIDA": ReglaCatalogo(
        "Diferencia de cajero vencida sin resolver",
        "DIAS",
        Decimal(0),
        Decimal(365),
        "DIAS",
    ),
    # Sin fuente: todavía no hay tabla de pólizas, por eso no se puede activar
    "POLIZA_POR_CADUCAR": ReglaCatalogo(
        "Póliza por caducar", "DIAS", Decimal(0), Decimal(365), "DIAS", con_fuente=False
    ),
    "CALENDARIO_POR_VENCER": ReglaCatalogo(
        "Calendario contable por terminar", "DIAS", Decimal(1), Decimal(365), "DIAS"
    ),
}
assert set(CATALOGO) == set(get_args(CodigoRegla))  # nosec B101 - error de programación

REGLA = table(
    "ReglaNegocio",
    column("IdEntidad"),
    column("Codigo"),
    column("Umbral", Numeric(18, 2)),
    column("FrecuenciaMinutos"),
    column("IdUsuarioResponsable"),
    column("IdCargoResponsable"),
    column("Activa"),
    column("UltimaEvaluacionUtc", DateTime),
    column("Version"),
    column("ModificadoPor"),
    column("FechaModificacionUtc", DateTime),
    schema="Notificaciones",
)

Referencia = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]


class ReglaNegocioEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")

    umbral: Annotated[Decimal, Field(max_digits=18, decimal_places=2), ValidarDecimal]
    frecuencia_minutos: int = Field(strict=True, ge=5, le=10_080)
    id_usuario_responsable: Referencia | None = None
    id_cargo_responsable: Referencia | None = None
    activa: Annotated[bool, Field(strict=True)]

    @model_validator(mode="after")
    def coherente(self) -> "ReglaNegocioEntrada":
        usuario, cargo = self.id_usuario_responsable, self.id_cargo_responsable
        if usuario is not None and cargo is not None:
            raise ValueError("El responsable es un usuario o un cargo, no ambos.")
        if self.activa and usuario is None and cargo is None:
            raise ValueError("Una regla activa exige un responsable.")
        return self


class ReglaNegocioItem(CamelModel):
    codigo: CodigoRegla
    nombre: str
    unidad: Unidad
    umbral: Money
    umbral_minimo: Money
    umbral_maximo: Money
    frecuencia_minutos: int
    id_usuario_responsable: int | None
    id_cargo_responsable: int | None
    nombre_responsable: str | None
    activa: bool
    con_fuente: bool
    ultima_evaluacion_utc: datetime | None


def utc(valor: datetime | None) -> datetime | None:
    return None if valor is None else valor.replace(tzinfo=UTC)


def listar(conn: Connection) -> list[ReglaNegocioItem]:
    filas = {
        str(f["Codigo"]): f
        for f in conn.execute(
            select(REGLA).where(REGLA.c.IdEntidad == id_actual())
        ).mappings()
    }
    responsables = nombres_de_responsables(
        [(f["IdUsuarioResponsable"], f["IdCargoResponsable"]) for f in filas.values()]
    )
    return [
        ReglaNegocioItem.model_validate(
            {
                "codigo": codigo,
                "nombre": regla.nombre,
                "unidad": regla.unidad,
                "umbral": filas[codigo]["Umbral"],
                "umbral_minimo": regla.minimo,
                "umbral_maximo": regla.maximo,
                "frecuencia_minutos": filas[codigo]["FrecuenciaMinutos"],
                "id_usuario_responsable": filas[codigo]["IdUsuarioResponsable"],
                "id_cargo_responsable": filas[codigo]["IdCargoResponsable"],
                "nombre_responsable": responsables.de(
                    filas[codigo]["IdUsuarioResponsable"],
                    filas[codigo]["IdCargoResponsable"],
                ),
                "activa": filas[codigo]["Activa"],
                "con_fuente": regla.con_fuente,
                "ultima_evaluacion_utc": utc(filas[codigo]["UltimaEvaluacionUtc"]),
            }
        )
        for codigo, regla in CATALOGO.items()
        if codigo in filas
    ]


def nombres_de_responsables(
    pares: Iterable[tuple[int | None, int | None]],
) -> organigrama.Nombres:
    """De cada (usuario, cargo), en una sola consulta a SeguridadDB. Si no responde, van
    sin nombre: el cambio que se muestra pudo guardarse ya."""
    pares = list(pares)
    try:
        with get_engine("seguridad").connect() as conn:
            return organigrama.nombres_de(
                conn,
                {usuario for usuario, _ in pares if usuario is not None},
                {cargo for _, cargo in pares if cargo is not None},
            )
    except SQLAlchemyError as error:
        logger.warning("responsables sin nombre tipo=%s", type(error).__name__)
        return organigrama.Nombres()


def exigir_responsable(
    conn: Connection, usuario: int | None, cargo: int | None
) -> None:
    """SeguridadDB. 422 si el responsable no puede recibir la alerta hoy; lo de otra
    entidad no se ve, así que responde igual que si no existiera."""
    if usuario is not None:
        organigrama.exigir_persona(conn, usuario)
    if cargo is not None and not organigrama.ocupantes_de(conn, cargo):
        raise problema(
            422, "CARGO_SIN_OCUPANTE", "El cargo no está vigente o nadie lo ocupa hoy."
        )


def destinatarios(conn: Connection, usuario: int | None, cargo: int | None) -> set[int]:
    """SeguridadDB. A quién avisar hoy: la persona o todos los que ocupan el cargo."""
    if cargo is not None:
        return organigrama.ocupantes_de(conn, cargo)
    try:
        exigir_responsable(conn, usuario, None)
    except HTTPException:  # ya no está activo; quien llama lo deja en el log
        return set()
    return set() if usuario is None else {usuario}


def _validar(codigo: str, contenido: dict[str, Any]) -> ReglaNegocioEntrada:
    regla = CATALOGO.get(codigo)
    if regla is None:
        raise problema(404, "REGLA_NO_ENCONTRADA", "La regla de alerta no existe.")
    try:
        datos = ReglaNegocioEntrada.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "Los datos de la regla de alerta no son válidos."
        ) from None
    if not regla.minimo <= datos.umbral <= regla.maximo:
        raise problema(
            422,
            "UMBRAL_FUERA_DE_RANGO",
            f"El umbral debe estar entre {regla.minimo} y {regla.maximo}.",
        )
    if regla.unidad == "DIAS" and datos.umbral % 1:
        raise problema(
            422, "UMBRAL_NO_ENTERO", "Los días del umbral van sin decimales."
        )
    if datos.activa and not regla.con_fuente:
        raise problema(
            409,
            "REGLA_SIN_FUENTE",
            "Todavía no hay datos registrados para esta alerta; no se puede activar.",
        )
    if datos.id_usuario_responsable or datos.id_cargo_responsable:
        with get_engine("seguridad").connect() as conn:
            exigir_responsable(
                conn, datos.id_usuario_responsable, datos.id_cargo_responsable
            )
    return datos


def _cargar(conn: Connection, codigo: str) -> Mapping[str, Any]:
    fila = (
        conn.execute(
            select(REGLA)
            .with_hint(REGLA, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            .where(REGLA.c.IdEntidad == id_actual(), REGLA.c.Codigo == codigo)
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(404, "REGLA_NO_ENCONTRADA", "La regla de alerta no existe.")
    return {str(k): v for k, v in fila.items()}


class ReglaNegocioManejador:
    """La solicita un ADMIN y rige cuando otra persona la aprueba."""

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        del hoy
        datos = _validar(objetivo.id, contenido)
        actual = _cargar(conn, objetivo.id)
        antes = ReglaNegocioEntrada.model_construct(
            umbral=actual["Umbral"],
            frecuencia_minutos=actual["FrecuenciaMinutos"],
            id_usuario_responsable=actual["IdUsuarioResponsable"],
            id_cargo_responsable=actual["IdCargoResponsable"],
            activa=bool(actual["Activa"]),
        ).model_dump(mode="json", by_alias=True)
        propuesto = datos.model_dump(mode="json", by_alias=True)
        return Plan(
            contenido=propuesto,
            antes={"codigo": objetivo.id, **antes},
            despues={"codigo": objetivo.id, **propuesto},
            version=str(actual["Version"]),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return str(_cargar(conn, objetivo.id)["Version"])

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.notificaciones.alertas_negocio import dejar_de_vigilar

        del id_solicitud
        # El responsable pudo darse de baja entre la solicitud y la aprobación
        datos = _validar(objetivo.id, contenido)
        conn.execute(
            update(REGLA)
            .where(REGLA.c.IdEntidad == id_actual(), REGLA.c.Codigo == objetivo.id)
            .values(
                Umbral=datos.umbral,
                FrecuenciaMinutos=datos.frecuencia_minutos,
                IdUsuarioResponsable=datos.id_usuario_responsable,
                IdCargoResponsable=datos.id_cargo_responsable,
                Activa=datos.activa,
                UltimaEvaluacionUtc=None,  # lo nuevo rige desde la próxima corrida
                Version=REGLA.c.Version + 1,
                ModificadoPor=solicitante,
                FechaModificacionUtc=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        if not datos.activa:
            dejar_de_vigilar(conn, objetivo.id)


OPERACION_REGLA_NEGOCIO = Operacion(
    codigo=CODIGO_OPERACION,
    tipo_objetivo=TIPO_OBJETIVO,
    base="cooperativa",
    roles_ejecucion=frozenset({"ADMIN"}),
    permiso_aprobacion="parametros:aprobar",
    manejador=ReglaNegocioManejador(),
    tabla_auditada=TABLA,
    evento_ejecucion="NOT_REGLA_NEGOCIO_ACTUALIZADA",
    solicitud_directa=False,
)
