"""E9-02: declaración financiera vigente y acceso auditable a sus datos."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    agencia_de_consulta,
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.parametros import general
from app.modules.parametros.service import hoy

Monto = Annotated[Decimal, Field(max_digits=18, decimal_places=2, ge=0), ValidarDecimal]
Patrimonio = Annotated[Decimal, Field(max_digits=18, decimal_places=2), ValidarDecimal]
Relacion = Literal["DEPENDIENTE", "INDEPENDIENTE", "EMPRESARIAL"]
Db = Annotated[Connection, Depends(cooperativa)]
IdCliente = Annotated[int, Path(gt=0, le=2147483647)]
IdPeticion = Annotated[UUID, Header(alias="Idempotency-Key")]
TABLA = "Credito.SituacionFinanciera"
VER_FINANCIERO = "cre-ver-financiero"


class SituacionCreate(CamelModel):
    model_config = ConfigDict(extra="forbid")

    relacion_laboral: Relacion
    antiguedad_laboral_meses: Annotated[int, Field(strict=True, ge=0, le=32767)]
    ingreso_mensual: Annotated[Monto, Field(gt=0)]
    gasto_mensual: Monto
    cuota_deuda_externa: Monto = Decimal(0)
    ingresos_anuales: Monto | None = None
    patrimonio_neto: Patrimonio | None = None
    ingresos_declarados: Monto | None = None


class Situacion(CamelModel):
    id_situacion: int
    id_cliente: int
    relacion_laboral: Relacion | None
    antiguedad_laboral_meses: int | None
    ingreso_mensual: Decimal | None
    gasto_mensual: Decimal | None
    cuota_deuda_externa: Decimal | None
    ingresos_anuales: Decimal | None
    patrimonio_neto: Decimal | None
    ingresos_declarados: Decimal | None
    capacidad_pago: Decimal | None
    fecha_declaracion: datetime
    vigente_hasta: date
    enmascarada: bool


router = APIRouter(
    prefix="/creditos/clientes",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)
_ROLES_ESCRITURA = ("ASESOR", "ADMIN")
_ROLES_LECTURA = ("ASESOR", "APROBADOR_CREDITO", "ADMIN")

_CLIENTE = text("""
    SELECT Estado FROM Clientes.Cliente WITH (HOLDLOCK)
    WHERE IdCliente=:cliente
      AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
""")
_CLIENTE_ESCRITURA = text("""
    SELECT Estado FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCliente=:cliente
      AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
""")
_VIGENTE = text("""
    SELECT IdSituacion AS id_situacion, IdCliente AS id_cliente,
           CASE WHEN :ver=1 THEN RelacionLaboral END AS relacion_laboral,
           CASE WHEN :ver=1 THEN AntiguedadLaboralMeses END AS antiguedad_laboral_meses,
           CASE WHEN :ver=1 THEN IngresoMensual END AS ingreso_mensual,
           CASE WHEN :ver=1 THEN GastoMensual END AS gasto_mensual,
           CASE WHEN :ver=1 THEN CuotaDeudaExterna END AS cuota_deuda_externa,
           CASE WHEN :ver=1 THEN IngresosAnuales END AS ingresos_anuales,
           CASE WHEN :ver=1 THEN PatrimonioNeto END AS patrimonio_neto,
           CASE WHEN :ver=1 THEN IngresosDeclarados END AS ingresos_declarados,
           CASE WHEN :ver=1 THEN CapacidadPago END AS capacidad_pago,
           FechaDeclaracion AS fecha_declaracion,
           VigenteHasta AS vigente_hasta,
           CAST(1-:ver AS bit) AS enmascarada
    FROM Credito.SituacionFinanciera
    WHERE IdCliente=:cliente AND EsVigente=1 AND VigenteHasta>=:fecha
""")
_CERRAR = text("""
    UPDATE Credito.SituacionFinanciera
    SET EsVigente=0,
        VigenteHasta=CASE WHEN VigenteHasta>:fecha THEN :fecha ELSE VigenteHasta END
    WHERE IdCliente=:cliente AND EsVigente=1
""")
_INSERTAR = text("""
    INSERT Credito.SituacionFinanciera (
        IdCliente, RelacionLaboral, AntiguedadLaboralMeses, IngresoMensual,
        GastoMensual, CuotaDeudaExterna, IngresosAnuales, PatrimonioNeto,
        IngresosDeclarados, EsVigente, FechaDeclaracion, RegistradoPor, VigenteHasta, IdPeticion
    )
    VALUES (
        :cliente, :relacion_laboral, :antiguedad_laboral_meses, :ingreso_mensual,
        :gasto_mensual, :cuota_deuda_externa, :ingresos_anuales, :patrimonio_neto,
        :ingresos_declarados, 1, SYSUTCDATETIME(), :actor, DATEADD(month,:meses,CAST(:fecha AS date)), :peticion
    )
""")

_REINTENTO = text("""
    SELECT IdSituacion AS id_situacion, EsVigente AS es_vigente,
           VigenteHasta AS vigente_hasta, RegistradoPor AS actor,
           RelacionLaboral AS relacion_laboral, AntiguedadLaboralMeses AS antiguedad_laboral_meses,
           IngresoMensual AS ingreso_mensual, GastoMensual AS gasto_mensual,
           CuotaDeudaExterna AS cuota_deuda_externa, IngresosAnuales AS ingresos_anuales,
           PatrimonioNeto AS patrimonio_neto, IngresosDeclarados AS ingresos_declarados
    FROM Credito.SituacionFinanciera
    WHERE IdCliente=:cliente AND IdPeticion=CAST(:peticion AS uniqueidentifier)
""")


def _reintento(
    conn: Connection,
    cliente: int,
    peticion: str,
    actor: int,
    fecha: date,
    datos: SituacionCreate,
) -> bool:
    fila = (
        conn.execute(_REINTENTO, {"cliente": cliente, "peticion": peticion})
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return False
    if (
        any(fila[campo] != valor for campo, valor in datos.model_dump().items())
        or fila["actor"] != actor
    ):
        raise problema(
            409, "IDEMPOTENCIA_CONFLICTIVA", "La clave de la peticion ya se utilizo."
        )
    if not fila["es_vigente"] or fila["vigente_hasta"] < fecha:
        raise problema(
            409,
            "DECLARACION_YA_REEMPLAZADA",
            "La declaracion original ya no esta vigente.",
        )
    return True


def _situacion(
    conn: Connection, id_cliente: int, fecha: date, revelar: bool
) -> Situacion:
    fila = (
        conn.execute(
            _VIGENTE, {"cliente": id_cliente, "fecha": fecha, "ver": int(revelar)}
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(
            404,
            "SIN_SITUACION_VIGENTE",
            "El cliente no tiene una situación financiera vigente.",
        )
    return Situacion.model_validate(dict(fila))


@router.post(
    "/{idCliente}/situacion-financiera",
    operation_id="CRE03",
    status_code=201,
    response_model=Situacion,
    dependencies=[
        Depends(require_roles(*_ROLES_ESCRITURA)),
        Depends(require_permiso("cre-evaluacion")),
    ],
    openapi_extra={"x-roles": list(_ROLES_ESCRITURA)},
)
def guardar_situacion(
    idCliente: IdCliente,
    datos: SituacionCreate,
    peticion: IdPeticion,
    response: Response,
    usuario: UsuarioActual,
    request: Request,
    conn: Db,
) -> Situacion:
    """Guarda la declaración vigente y cierra la anterior de forma atómica."""
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CRE_SITUACION",
        TABLA,
        usuario,
        ip_cliente(request.scope),
        f"cliente={idCliente}",
    ) as registro:
        actor = exigir_id_interno(usuario.interno())
        agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
        fecha = hoy()
        with conn.begin():
            estado = conn.execute(
                _CLIENTE_ESCRITURA, {"cliente": idCliente, "agencia": agencia}
            ).scalar_one_or_none()
            if estado is None:
                raise problema(404, "CLIENTE_NO_EXISTE", "El cliente no existe.")
            if estado in ("Eliminado", "Bloqueado"):
                raise problema(
                    409,
                    "ESTADO_CLIENTE_INVALIDO",
                    "El cliente no admite una declaración financiera.",
                )
            reintento = _reintento(conn, idCliente, str(peticion), actor, fecha, datos)
            if not reintento:
                meses = general.valor(conn, "CRE_SITUACION_VIGENCIA_MESES", fecha)
                if type(meses) is not int or not 1 <= meses <= 120:
                    raise problema(
                        503,
                        "VIGENCIA_NO_CONFIGURADA",
                        "La vigencia de la declaración no está disponible.",
                    )
                conn.execute(_CERRAR, {"cliente": idCliente, "fecha": fecha})
                conn.execute(
                    _INSERTAR,
                    {
                        "cliente": idCliente,
                        "actor": actor,
                        "peticion": str(peticion),
                        "meses": meses,
                        "fecha": fecha,
                        **datos.model_dump(),
                    },
                )
            result = _situacion(
                conn, idCliente, fecha, VER_FINANCIERO in usuario.permisos
            )
            registro.id_registro = str(result.id_situacion)
            registro.confirmar(conn, cambios={"reintento": reintento})
    return result


@router.get(
    "/{idCliente}/situacion-financiera/vigente",
    operation_id="CRE04",
    response_model=Situacion,
    dependencies=[Depends(require_roles(*_ROLES_LECTURA))],
    openapi_extra={"x-roles": list(_ROLES_LECTURA)},
)
def consultar_situacion(
    idCliente: IdCliente,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
    conn: Db,
) -> Situacion:
    """Devuelve la declaración con datos financieros enmascarados según el permiso efectivo."""
    response.headers["Cache-Control"] = "no-store"
    with auditar(
        "CRE_DATO_FINANCIERO_LEIDO",
        TABLA,
        usuario,
        ip_cliente(request.scope),
        f"cliente={idCliente}",
    ) as registro:
        exigir_id_interno(usuario.interno())
        agencia = agencia_de_consulta(usuario, None)
        with conn.begin():
            if conn.execute(
                _CLIENTE, {"cliente": idCliente, "agencia": agencia}
            ).scalar_one_or_none() in (None, "Eliminado"):
                raise problema(404, "CLIENTE_NO_EXISTE", "El cliente no existe.")
            result = _situacion(
                conn, idCliente, hoy(), VER_FINANCIERO in usuario.permisos
            )
            registro.id_registro = str(result.id_situacion)
            registro.confirmar(conn, cambios={"enmascarada": result.enmascarada})
    return result
