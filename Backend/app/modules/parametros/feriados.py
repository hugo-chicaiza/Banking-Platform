"""E1-11 holiday catalogue and transactional accounting integration boundary."""

from datetime import date, timedelta
from typing import Annotated, Self

from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.contabilidad.feriados import reconciliar


class FeriadoEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")

    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    fecha_desde: date
    fecha_hasta: date
    id_ciudad: Annotated[int, Field(gt=0, le=2147483647)] | None = None
    fecha_original: date | None = None
    motivo_traslado: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
        ]
        | None
    ) = None
    es_extraordinario: bool = False

    @model_validator(mode="after")
    def validar(self) -> Self:
        if self.fecha_hasta < self.fecha_desde:
            raise ValueError("La fecha final precede a la inicial.")
        if bool(self.fecha_original) != bool(self.motivo_traslado):
            raise ValueError("El traslado requiere fecha original y motivo.")
        if self.fecha_original == self.fecha_desde:
            raise ValueError("La fecha trasladada debe diferir de la original.")
        return self


class FeriadoParche(CamelModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str | None = None
    fecha_desde: date | None = None
    fecha_hasta: date | None = None
    id_ciudad: int | None = None
    fecha_original: date | None = None
    motivo_traslado: str | None = None
    es_extraordinario: bool | None = None


class Feriado(FeriadoEntrada):
    id_feriado: int
    anulado: bool


_SELECT = """
SELECT IdFeriado AS id_feriado, Nombre AS nombre, FechaDesde AS fecha_desde,
       FechaHasta AS fecha_hasta, IdCiudad AS id_ciudad, FechaOriginal AS fecha_original,
       MotivoTraslado AS motivo_traslado, EsExtraordinario AS es_extraordinario, Anulado AS anulado
FROM Contabilidad.Feriado
"""


def bloquear(conn: Connection, recurso: str) -> None:
    resultado = conn.execute(
        text("""
        DECLARE @r int;
        EXEC @r=sys.sp_getapplock @Resource=:recurso, @LockMode='Exclusive',
             @LockOwner='Transaction', @LockTimeout=5000;
        SELECT @r;
    """),
        {"recurso": recurso},
    ).scalar_one()
    if resultado < 0:
        raise problema(409, "PARAMETRO_OCUPADO", "Intente nuevamente el cambio.")


def listar(conn: Connection, anio: int, incluir_anulados: bool) -> list[Feriado]:
    filas = conn.execute(
        text(
            _SELECT
            + """
            WHERE FechaDesde <= :fin AND FechaHasta >= :inicio
              AND (Anulado=0 OR :incluir=1)
            ORDER BY FechaDesde, IdFeriado
        """
        ),
        {
            "inicio": date(anio, 1, 1),
            "fin": date(anio, 12, 31),
            "incluir": incluir_anulados,
        },
    ).mappings()
    return [Feriado.model_validate(dict(fila)) for fila in filas]


def es_habil(conn: Connection, fecha: date, ciudad: int | None) -> bool:
    if fecha.weekday() >= 5:
        return False
    return not conn.execute(
        text("""
        SELECT TOP (1) 1 FROM Contabilidad.Feriado
        WHERE Anulado=0 AND FechaDesde<=:fecha AND FechaHasta>=:fecha
          AND (FestivaNacional=1 OR (FestivaLocal=1 AND IdCiudad=:ciudad))
    """),
        {"fecha": fecha, "ciudad": ciudad},
    ).scalar()


def feriados_efectivos(conn: Connection, anio: int) -> dict[date, int] | None:
    """A national calendar consumes only explicitly certified coverage."""
    disponible = conn.execute(
        text("""
        SELECT CASE WHEN OBJECT_ID(N'Contabilidad.CoberturaFeriado', N'U') IS NOT NULL
                     AND COL_LENGTH(N'Contabilidad.Feriado', N'Anulado') IS NOT NULL
                    THEN 1 ELSE 0 END
    """)
    ).scalar()
    if not disponible:
        return None
    bloquear(conn, "Contabilidad.Feriado")
    confirmado = conn.execute(
        text("""
        SELECT Anio FROM Contabilidad.CoberturaFeriado WITH (HOLDLOCK) WHERE Anio=:anio
    """),
        {"anio": anio},
    ).scalar()
    if confirmado is None:
        return None
    nacionales = conn.execute(
        text("""
        SELECT IdFeriado, FechaDesde, FechaHasta FROM Contabilidad.Feriado WITH (HOLDLOCK)
        WHERE Anulado=0 AND FestivaNacional=1 AND FechaDesde<=:fin AND FechaHasta>=:inicio
        ORDER BY FechaDesde, IdFeriado
    """),
        {"inicio": date(anio, 1, 1), "fin": date(anio, 12, 31)},
    )
    dias: dict[date, int] = {}
    for id_feriado, desde, hasta in nacionales:
        inicio = max(desde, date(anio, 1, 1))
        fin = min(hasta, date(anio, 12, 31))
        for desplazamiento in range((fin - inicio).days + 1):
            dia = inicio + timedelta(days=desplazamiento)
            if dia in dias:
                return None
            dias[dia] = id_feriado
    return dias


def _obtener(conn: Connection, id_feriado: int) -> Feriado:
    fila = (
        conn.execute(text(_SELECT + " WHERE IdFeriado=:id"), {"id": id_feriado})
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "FERIADO_NO_ENCONTRADO", "El feriado no existe.")
    return Feriado.model_validate(dict(fila))


def guardar(
    conn: Connection,
    actor: Usuario,
    ip: str,
    datos: FeriadoEntrada | FeriadoParche | None,
    id_feriado: int | None = None,
) -> Feriado:
    interno = exigir_id_interno(actor.interno())
    with (
        auditar(
            "PAR_FERIADO_EDITADO", "Contabilidad.Feriado", actor, ip, "feriado"
        ) as registro,
        conn.begin(),
    ):
        bloquear(conn, "Contabilidad.Feriado")
        anterior = _obtener(conn, id_feriado) if id_feriado is not None else None
        if anterior and anterior.anulado:
            if datos is None:
                return anterior
            raise problema(409, "FERIADO_ANULADO", "El feriado ya fue anulado.")
        if isinstance(datos, FeriadoParche):
            if anterior is None or not datos.model_fields_set:
                raise problema(
                    422, "CAMBIO_INVALIDO", "Indique los campos por actualizar."
                )
            base = anterior.model_dump(exclude={"id_feriado", "anulado"})
            try:
                datos = FeriadoEntrada.model_validate(
                    {**base, **datos.model_dump(exclude_unset=True)}
                )
            except ValidationError:
                raise problema(
                    422, "FERIADO_INVALIDO", "El cambio produce un feriado inválido."
                ) from None
        parametros = {}
        if datos is not None:
            parametros = {**datos.model_dump(), "id": id_feriado, "actor": interno}
            if (
                datos.id_ciudad is not None
                and not conn.execute(
                    text("SELECT 1 FROM Catalogo.Ciudad WHERE IdCiudad=:id"),
                    {"id": datos.id_ciudad},
                ).scalar()
            ):
                raise problema(422, "CIUDAD_NO_VALIDA", "La ciudad no existe.")
            duplicado = conn.execute(
                text("""
                SELECT TOP (1) 1 FROM Contabilidad.Feriado
                WHERE Anulado=0 AND (:id IS NULL OR IdFeriado<>:id)
                  AND ((:id_ciudad IS NULL AND FestivaNacional=1)
                       OR (FestivaLocal=1 AND IdCiudad=:id_ciudad))
                  AND FechaDesde<=:fecha_hasta AND FechaHasta>=:fecha_desde
            """),
                parametros,
            ).scalar()
            if duplicado:
                raise problema(
                    409,
                    "FERIADO_DUPLICADO",
                    "La fecha efectiva se solapa con otro feriado del mismo alcance.",
                )
        if datos is None:
            conn.execute(
                text("UPDATE Contabilidad.Feriado SET Anulado=1 WHERE IdFeriado=:id"),
                {"id": id_feriado},
            )
        elif id_feriado is None:
            id_feriado = conn.execute(
                text("""
                SET NOCOUNT ON;
                DECLARE @ids TABLE(id int);
                INSERT Contabilidad.Feriado
                    (Nombre,FechaDesde,FechaHasta,IdCiudad,FechaOriginal,MotivoTraslado,
                     FestivaNacional,FestivaLocal,EsTrasladado,EsExtraordinario,FechaRegistro,RegistradoPor)
                OUTPUT inserted.IdFeriado INTO @ids
                VALUES (:nombre,:fecha_desde,:fecha_hasta,:id_ciudad,:fecha_original,:motivo_traslado,
                        IIF(:id_ciudad IS NULL,1,0),IIF(:id_ciudad IS NULL,0,1),
                        IIF(:fecha_original IS NULL,0,1),:es_extraordinario,SYSUTCDATETIME(),:actor);
                SELECT id FROM @ids
            """),
                parametros,
            ).scalar_one()
        else:
            conn.execute(
                text("""
                UPDATE Contabilidad.Feriado
                SET Nombre=:nombre,FechaDesde=:fecha_desde,FechaHasta=:fecha_hasta,
                    IdCiudad=:id_ciudad,FechaOriginal=:fecha_original,MotivoTraslado=:motivo_traslado,
                    FestivaNacional=IIF(:id_ciudad IS NULL,1,0),FestivaLocal=IIF(:id_ciudad IS NULL,0,1),
                    EsTrasladado=IIF(:fecha_original IS NULL,0,1),EsExtraordinario=:es_extraordinario
                WHERE IdFeriado=:id
            """),
                parametros,
            )
        if id_feriado is None:
            raise RuntimeError("La escritura no devolvio el identificador del feriado.")
        reconciliar(conn, anterior, datos)
        resultado = _obtener(conn, id_feriado)
        registro.id_registro = str(id_feriado)
        registro.confirmar(
            conn,
            cambios={
                "antes": anterior.model_dump(mode="json") if anterior else None,
                "despues": resultado.model_dump(mode="json"),
            },
        )
        return resultado
