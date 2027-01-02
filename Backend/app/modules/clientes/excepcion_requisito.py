"""CLI-I05 (#947): excepción temporal de una verificación pendiente, con aprobación (E0-08).

Cada requisito se exceptúa una sola vez por cliente: el plazo no se renueva encadenando
solicitudes. La excepción vale para todos los productos que exijan ese requisito.
"""

import hashlib
import json
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa, get_engine
from app.core.security.auth import Usuario, UsuarioActual, require_roles
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import requisitos_producto as requisitos
from app.modules.parametros.service import hoy as fecha_contable

CODIGO = "CLI-EXCEPCION"
TIPO_OBJETIVO = "ClienteExcepcion"
TABLA = "Clientes.ExcepcionRequisito"
_ROLES = ["ASESOR", "SUPERVISOR", "ADMIN"]

router = APIRouter(route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR)
Db = Annotated[Connection, Depends(cooperativa)]
Id = Annotated[int, Path(gt=0, le=2_147_483_647)]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
]


class ExcepcionNueva(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_sub_producto: Annotated[int, Field(gt=0, le=2_147_483_647)]
    codigos: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=40)]],
        Field(min_length=1, max_length=20),
    ]
    hasta: date
    motivo: Motivo


class RequisitosProducto(CamelModel):
    id_sub_producto: int
    cumple: bool
    requisitos: list[requisitos.RequisitoCliente]
    # Último día que puede pedirse hoy para una excepción
    excepcion_maxima: date
    solicitud_pendiente: int | None


def objetivo(id_cliente: int) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_cliente), None)


def _id_cliente(objetivo: Objetivo) -> int:
    if not objetivo.id.isdecimal() or objetivo.agencia is not None:
        raise problema(422, "OBJETIVO_INVALIDO", "Seleccione el cliente objetivo.")
    return int(objetivo.id)


def _contenido(contenido: dict[str, Any]) -> ExcepcionNueva:
    try:
        return ExcepcionNueva.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "La excepción propuesta no cumple el contrato."
        ) from None


def _cliente(conn: Connection, id_cliente: int) -> dict[str, Any]:
    fila = (
        conn.execute(
            text("""
            SELECT c.Estado AS estado, c.IdAgenciaRegistro AS agencia,
                   (SELECT TOP (1) r.NivelRiesgoLAFT FROM Clientes.RiesgoCliente AS r
                    WHERE r.IdCliente=c.IdCliente AND r.EsVigente=1
                    ORDER BY r.FechaEvaluacion DESC, r.IdEvaluacion DESC) AS nivel_riesgo
            FROM Clientes.Cliente AS c WHERE c.IdCliente=:id
        """),
            {"id": id_cliente},
        )
        .mappings()
        .first()
    )
    if fila is None or fila["estado"] == "Eliminado":
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "El cliente no existe.")
    return dict(fila)


def _excepciones(conn: Connection, id_cliente: int) -> list[dict[str, Any]]:
    return [
        dict(f)
        for f in conn.execute(
            text("""
            SELECT Codigo AS codigo, Hasta AS hasta
            FROM Clientes.ExcepcionRequisito WITH (UPDLOCK, HOLDLOCK)
            WHERE IdCliente=:id ORDER BY Codigo
        """),
            {"id": id_cliente},
        ).mappings()
    ]


def _por_exceptuar(
    conn: Connection, id_cliente: int, datos: ExcepcionNueva, hoy: date
) -> list[requisitos.RequisitoCliente]:
    """Los requisitos pedidos, si todos siguen pendientes y admiten excepción."""
    if len(set(datos.codigos)) != len(datos.codigos):
        raise problema(422, "REQUISITO_REPETIDO", "Hay requisitos repetidos.")
    actuales = {
        r.codigo: r
        for r in requisitos.evaluar(conn, id_cliente, datos.id_sub_producto, hoy)
    }
    elegidos = []
    for codigo in sorted(datos.codigos):
        requisito = actuales.get(codigo)
        if requisito is None or requisito.estado != "Pendiente":
            raise problema(
                409,
                "REQUISITO_NO_PENDIENTE",
                "Un requisito elegido ya no está pendiente para este producto.",
            )
        if not requisito.admite_excepcion:
            raise problema(
                422,
                "REQUISITO_SIN_EXCEPCION",
                f"«{requisito.nombre}» se exige desde el inicio y no admite excepción.",
            )
        if requisito.excepcion_hasta is not None:
            raise problema(
                409,
                "EXCEPCION_YA_USADA",
                f"«{requisito.nombre}» ya tuvo una excepción para este cliente.",
            )
        elegidos.append(requisito)
    return elegidos


def _participantes(id_solicitud: int, objetivo: Objetivo) -> tuple[int, int]:
    with get_engine("seguridad").connect() as conn:
        fila = conn.execute(
            text("""
            SELECT IdInternoSolicitante, IdInternoResolutor
            FROM Seguridad.SolicitudAprobacion
            WHERE IdSolicitud = :id AND CodigoTransaccion = :codigo
              AND TipoObjetivo = :tipo AND IdObjetivo = :objetivo AND Estado = 'Aprobada'
              AND IdInternoResolutor <> IdInternoSolicitante
        """),
            {
                "id": id_solicitud,
                "codigo": CODIGO,
                "tipo": TIPO_OBJETIVO,
                "objetivo": objetivo.id,
            },
        ).first()
    if fila is None:
        raise problema(
            409, "APROBACION_NO_VALIDA", "No se pudo acreditar al aprobador."
        )
    return int(fila[0]), int(fila[1])


class ManejadorExcepcion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _contenido(contenido)
        id_cliente = _id_cliente(objetivo)
        cliente = _cliente(conn, id_cliente)
        elegidos = _por_exceptuar(conn, id_cliente, datos, hoy)
        maximo = requisitos.limite_excepcion(conn, hoy, cliente["agencia"])
        if not hoy <= datos.hasta <= maximo:
            raise problema(
                422,
                "PLAZO_EXCEPCION_INVALIDO",
                "La excepción dura como máximo cinco días laborables.",
            )
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            {
                "idCliente": id_cliente,
                "nivelRiesgo": cliente["nivel_riesgo"],
                "pendientes": [r.nombre for r in elegidos],
            },
            {
                "idSubProducto": datos.id_sub_producto,
                "exceptuados": [r.nombre for r in elegidos],
                "hasta": datos.hasta.isoformat(),
                "motivo": datos.motivo,
            },
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        id_cliente = _id_cliente(objetivo)
        estado = [_cliente(conn, id_cliente)["estado"], _excepciones(conn, id_cliente)]
        return hashlib.sha256(json.dumps(estado, default=str).encode()).hexdigest()

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _contenido(contenido)
        id_cliente = _id_cliente(objetivo)
        hoy = fecha_contable()
        if datos.hasta < hoy:
            raise problema(
                409, "EXCEPCION_VENCIDA", "El plazo pedido para la excepción ya pasó."
            )
        elegidos = _por_exceptuar(conn, id_cliente, datos, hoy)
        solicitado_por, aprobado_por = _participantes(id_solicitud, objetivo)
        conn.execute(
            text("""
            INSERT Clientes.ExcepcionRequisito
                (IdCliente,Codigo,Desde,Hasta,Motivo,IdSolicitud,SolicitadoPor,AprobadoPor)
            VALUES (:cliente,:codigo,:desde,:hasta,:motivo,:solicitud,:solicitado,:aprobado)
        """),
            [
                {
                    "cliente": id_cliente,
                    "codigo": r.codigo,
                    "desde": hoy,
                    "hasta": datos.hasta,
                    "motivo": datos.motivo,
                    "solicitud": id_solicitud,
                    "solicitado": solicitado_por,
                    "aprobado": aprobado_por,
                }
                for r in elegidos
            ],
        )


OPERACION_EXCEPCION = Operacion(
    CODIGO,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset(_ROLES),
    "clientes:aprobar",
    ManejadorExcepcion(),
    tabla_auditada=TABLA,
    evento_ejecucion="CLI_EXCEPCION",
    solicitud_directa=False,
)


def _solicitud_en_curso(id_cliente: int, organizacion: str | None) -> int | None:
    with get_engine("seguridad").connect() as conn:
        return conn.execute(
            text("""
            SELECT MAX(IdSolicitud) FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion=:organizacion AND CodigoTransaccion=:codigo
              AND TipoObjetivo=:tipo AND IdObjetivo=:objetivo AND EnCurso=1
        """),
            {
                "organizacion": organizacion,
                "codigo": CODIGO,
                "tipo": TIPO_OBJETIVO,
                "objetivo": str(id_cliente),
            },
        ).scalar()


@router.get(
    "/{idCliente}/requisitos-producto/{idSubProducto}",
    operation_id="CLIRequisitosProducto",
    dependencies=[Depends(require_roles(*_ROLES))],
    openapi_extra={"x-roles": _ROLES},
)
def consultar_requisitos(
    idCliente: Id, idSubProducto: Id, usuario: UsuarioActual, conn: Db
) -> RequisitosProducto:
    """Qué exige el subproducto a este cliente y qué le falta."""
    hoy = fecha_contable()
    cliente = _cliente(conn, idCliente)
    evaluados = requisitos.evaluar(conn, idCliente, idSubProducto, hoy)
    maximo = requisitos.limite_excepcion(conn, hoy, cliente["agencia"])
    conn.rollback()  # Solo lectura: soltar esta base antes de consultar la otra
    return RequisitosProducto(
        id_sub_producto=idSubProducto,
        cumple=all(r.estado != "Pendiente" for r in evaluados),
        requisitos=evaluados,
        excepcion_maxima=maximo,
        solicitud_pendiente=_solicitud_en_curso(idCliente, usuario.id_organizacion),
    )


@router.post(
    "/{idCliente}/excepciones-requisito",
    operation_id="CLIPedirExcepcion",
    status_code=202,
    openapi_extra={"x-roles": _ROLES},
)
def solicitar_excepcion(
    idCliente: Id,
    payload: ExcepcionNueva,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles(*_ROLES))],
) -> SolicitudAceptada:
    """Pide dejar pendiente una verificación por unos días. Otra persona lo aprueba."""
    return SolicitudAceptada(
        id_solicitud=aprobaciones.servicio().solicitar(
            aprobaciones.actual(usuario),
            CODIGO,
            objetivo(idCliente),
            payload.model_dump(mode="json", by_alias=True),
            fecha_contable(),
            aprobaciones.contexto(request, usuario),
        )
    )
