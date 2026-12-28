from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import get_engine
from app.core.documentos import (
    ArchivoMuyGrande,
    ArchivoRechazado,
    EntidadNoResuelta,
    ErrorDocumento,
    TipoNoPermitido,
    obtener_servicio,
    problema_documento,
)
from app.core.documentos.clamav import analizar_clamav
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones import identidad
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import plan_pdf, vencimiento
from app.modules.creditos.solicitudes_api import Db, IdSolicitud

router = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    dependencies=[
        Depends(require_roles("ASESOR")),
        Depends(require_permiso("cre-documento")),
    ],
)
Tipo = Literal["PAGARE", "CONTRATO"]
Version = Annotated[int, Path(gt=0, le=32767)]
_MAXIMO = 5 * 1024 * 1024
_TABLA = "Credito.CreditoFirmaSolicitud"


class ArchivoFisico(CamelModel):
    model_config = ConfigDict(extra="forbid")
    referencia: UUID


class Firma(CamelModel):
    tipo: Tipo
    version_plan: int
    soporte: Literal["PDF", "FISICO"]
    fecha_utc: datetime


_SEL = text("""
    SELECT Tipo AS tipo,VersionPlan AS version_plan,FechaUTC AS fecha_utc,
        CASE WHEN ClaveDocumento IS NULL THEN 'FISICO' ELSE 'PDF' END AS soporte
    FROM Credito.CreditoFirmaSolicitud WHERE IdSolicitud=:id
    ORDER BY VersionPlan DESC,Tipo
""")


def _identidad(usuario: UsuarioActual) -> tuple[str, int]:
    return exigir_agencia_autorizada(
        usuario, exigir_agencia(usuario)
    ), exigir_id_interno(usuario.interno())


@router.get("/{idSolicitud}/firmas", openapi_extra={"x-roles": ["ASESOR"]})
def listar(
    idSolicitud: IdSolicitud, conn: Db, usuario: UsuarioActual, response: Response
) -> list[Firma]:
    agencia, actor = _identidad(usuario)
    if not conn.execute(
        text("""
        SELECT 1 FROM Credito.CreditoSolicitud WHERE IdSolicitud=:id AND IdAgencia=:agencia AND CreadoPor=:actor
    """),
        {"id": idSolicitud, "agencia": agencia, "actor": actor},
    ).scalar():
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    response.headers["Cache-Control"] = "no-store"
    return [
        Firma.model_validate(dict(fila))
        for fila in conn.execute(_SEL, {"id": idSolicitud}).mappings()
    ]


def _registrar(
    id_: int,
    version: int,
    tipo: Tipo,
    usuario: UsuarioActual,
    ip: str,
    *,
    contenido: bytes | None = None,
    referencia: UUID | None = None,
) -> Firma:
    agencia, actor = _identidad(usuario)
    motor = get_engine("cooperativa")
    with (
        auditar(
            "CRE_DOCUMENTO_FIRMADO", _TABLA, usuario, ip, "registro de firma", str(id_)
        ) as evento,
        motor.begin() as conn,
    ):
        solicitud = (
            conn.execute(
                text("""
            SELECT Estado,
                   COALESCE(InicioVigenciaAprobacion, CAST(FechaResolucion AS date))
                       AS InicioVigencia
            FROM Credito.CreditoSolicitud WITH(UPDLOCK,HOLDLOCK)
            WHERE IdSolicitud=:id AND IdAgencia=:agencia AND CreadoPor=:actor
        """),
                {"id": id_, "agencia": agencia, "actor": actor},
            )
            .mappings()
            .one_or_none()
        )
        if solicitud is None:
            raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
        ultima = conn.execute(
            text("""
            SELECT MAX(VersionPlan) FROM Credito.CreditoPlanDocumento WHERE IdSolicitud=:id
        """),
            {"id": id_},
        ).scalar()
        fecha_contable = obtener_fecha_contable_actual(conn)["fecha"]
        if (
            solicitud["Estado"] != "APROBADA"
            or ultima != version
            or not _vigente(conn, solicitud["InicioVigencia"], fecha_contable)
        ):
            raise problema(
                409,
                "PLAN_NO_VIGENTE",
                "Se requiere la version actual del plan y una aprobacion vigente.",
            )
        if conn.execute(
            text("""
            SELECT 1 FROM Credito.CreditoFirmaSolicitud WHERE IdSolicitud=:id AND VersionPlan=:version AND Tipo=:tipo
        """),
            {"id": id_, "version": version, "tipo": tipo},
        ).scalar():
            raise problema(
                409, "FIRMA_DUPLICADA", "Ya existe un soporte para este documento."
            )
        clave = hash_ = None
        if contenido is not None:
            reserva = uuid4()
            with motor.begin() as recuperacion:
                recuperacion.execute(
                    text("""
                    INSERT Credito.CreditoPlanPendiente(ClaveDocumento,IdSolicitud) VALUES(:clave,:id)
                """),
                    {"clave": reserva.hex, "id": id_},
                )
            try:
                documentos = obtener_servicio()
                guardado = documentos.guardar(
                    contenido,
                    origen="creditos",
                    tipos=("application/pdf",),
                    analisis_adicional=analizar_clamav,
                    clave_reservada=reserva,
                )
                clave = guardado.clave
                hash_ = bytes.fromhex(guardado.sha256)
                plan_pdf.leer_plan_pdf(documentos, clave, hash_)
            except ArchivoMuyGrande as exc:
                raise problema(
                    413, "ARCHIVO_MUY_GRANDE", "El PDF excede el limite."
                ) from exc
            except (ArchivoRechazado, TipoNoPermitido) as exc:
                raise problema(
                    422, "ARCHIVO_RECHAZADO", "El PDF no cumple los controles."
                ) from exc
            except EntidadNoResuelta as exc:
                raise problema_documento(exc) from None
            except ErrorDocumento as exc:
                raise problema(
                    503, "DOCUMENTO_NO_DISPONIBLE", "No se pudo verificar el PDF."
                ) from exc
        fecha = conn.execute(
            text("""
            INSERT Credito.CreditoFirmaSolicitud
                (IdSolicitud,VersionPlan,Tipo,ClaveDocumento,HashSha256,ReferenciaFisica,RegistradoPor)
            OUTPUT inserted.FechaUTC
            VALUES(:id,:version,:tipo,:clave,:hash,CONVERT(uniqueidentifier,:referencia),:actor)
        """),
            {
                "id": id_,
                "version": version,
                "tipo": tipo,
                "clave": clave,
                "hash": hash_,
                "referencia": str(referencia) if referencia else None,
                "actor": actor,
            },
        ).scalar_one()
        if clave:
            conn.execute(
                text(
                    "DELETE FROM Credito.CreditoPlanPendiente WHERE ClaveDocumento=:clave"
                ),
                {"clave": clave},
            )
        evento.confirmar(
            conn,
            cambios={
                "tipo": tipo,
                "version": version,
                "soporte": "PDF" if clave else "FISICO",
            },
        )
        return Firma(
            tipo=tipo,
            version_plan=version,
            soporte="PDF" if clave else "FISICO",
            fecha_utc=fecha,
        )


@router.post(
    "/{idSolicitud}/firmas/{version}/{tipo}/archivo-fisico",
    status_code=201,
    openapi_extra={"x-roles": ["ASESOR"]},
)
def archivo_fisico(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: Tipo,
    datos: ArchivoFisico,
    usuario: UsuarioActual,
    request: Request,
) -> Firma:
    return _registrar(
        idSolicitud,
        version,
        tipo,
        usuario,
        ip_cliente(request.scope),
        referencia=datos.referencia,
    )


@router.post(
    "/{idSolicitud}/firmas/{version}/{tipo}/pdf",
    status_code=201,
    openapi_extra={"x-roles": ["ASESOR"]},
)
async def pdf(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: Tipo,
    usuario: UsuarioActual,
    request: Request,
) -> Firma:
    if (
        request.headers.get("content-type", "").split(";")[0].lower()
        != "application/pdf"
    ):
        raise problema(
            415, "TIPO_NO_PERMITIDO", "Envie el PDF como cuerpo de la solicitud."
        )
    contenido = bytearray()
    async for parte in request.stream():
        if len(contenido) + len(parte) > _MAXIMO:
            raise problema(413, "ARCHIVO_MUY_GRANDE", "El PDF excede el limite.")
        contenido.extend(parte)
    return await run_in_threadpool(
        _registrar,
        idSolicitud,
        version,
        tipo,
        usuario,
        ip_cliente(request.scope),
        contenido=bytes(contenido),
    )


def _vigente(conn: Connection, inicio: date | None, fecha: date) -> bool:
    return (
        inicio is not None and vencimiento.fecha_limite(conn, fecha) <= inicio <= fecha
    )


class Requisito(CamelModel):
    codigo: str
    estado: Literal["CUMPLIDO", "FALTANTE", "PENDIENTE_VALIDACION"]


@router.get(
    "/{idSolicitud}/requisitos-desembolso", openapi_extra={"x-roles": ["ASESOR"]}
)
def requisitos_desembolso(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> list[Requisito]:
    agencia, actor = _identidad(usuario)
    fila = (
        conn.execute(
            text("""
        SELECT s.Estado,
               COALESCE(s.InicioVigenciaAprobacion,CAST(s.FechaResolucion AS date)) AS InicioVigencia,
               p.VersionPlan,
               CASE WHEN EXISTS(
                   SELECT 1 FROM Cuentas.Cuenta c JOIN ProductosFinancieros.Producto producto
                     ON producto.IdProducto=c.IdProducto
                   WHERE c.IdCuenta=s.IdCuentaDestino AND c.IdCliente=s.IdCliente
                     AND c.Estado='Activa' AND producto.TipoProducto='Cuenta' AND producto.TipoCuenta='Ahorro'
               ) THEN 1 ELSE 0 END AS CuentaActiva
        FROM Credito.CreditoSolicitud s
        OUTER APPLY (
          SELECT MAX(d.VersionPlan) AS VersionPlan FROM Credito.CreditoPlanDocumento d
          WHERE d.IdSolicitud=s.IdSolicitud
        ) p
        WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia AND s.CreadoPor=:actor
    """),
            {"id": idSolicitud, "agencia": agencia, "actor": actor},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    response.headers["Cache-Control"] = "no-store"
    fecha_contable = obtener_fecha_contable_actual(conn)["fecha"]
    return evaluar_requisitos(
        conn,
        idSolicitud,
        fila,
        fecha_contable,
        cuenta_activa=bool(fila["CuentaActiva"]),
    )


def evaluar_requisitos(
    conn: Connection,
    id_solicitud: int,
    fila: RowMapping,
    fecha: date,
    *,
    cuenta_activa: bool,
) -> list[Requisito]:
    soportes = set(
        conn.execute(
            text("""
        SELECT Tipo FROM Credito.CreditoFirmaSolicitud
        WHERE IdSolicitud=:id AND VersionPlan=:version
    """),
            {"id": id_solicitud, "version": fila["VersionPlan"]},
        ).scalars()
    )
    evidencias = {
        codigo: valida
        for codigo, valida in conn.execute(
            text("""
                SELECT Tipo, MAX(CASE WHEN ValidadoPor IS NOT NULL THEN 1 ELSE 0 END)
                FROM Credito.CreditoEvidenciaDesembolso
                WHERE IdSolicitud=:id AND VersionPlan=:version
                GROUP BY Tipo
            """),
            {"id": id_solicitud, "version": fila["VersionPlan"]},
        ).all()
    }
    return [
        Requisito(codigo=codigo, estado="CUMPLIDO" if cumple else "FALTANTE")
        for codigo, cumple in (
            ("SOLICITUD_APROBADA", fila["Estado"] == "APROBADA"),
            (
                "APROBACION_VIGENTE",
                fila["Estado"] == "APROBADA"
                and _vigente(conn, fila["InicioVigencia"], fecha),
            ),
            ("PLAN_VERSIONADO", fila["VersionPlan"] is not None),
            ("PAGARE_FIRMADO", "PAGARE" in soportes),
            ("CONTRATO_FIRMADO", "CONTRATO" in soportes),
            ("CUENTA_DESTINO_ACTIVA", cuenta_activa),
        )
    ] + [
        Requisito(
            codigo=codigo,
            estado=(
                "CUMPLIDO"
                if evidencias.get(codigo)
                else "PENDIENTE_VALIDACION"
                if codigo in evidencias
                else "FALTANTE"
            ),
        )
        for codigo in ("GARANTIA_CONSTITUIDA", "SEGURO_ACEPTADO")
    ]


TipoEvidencia = Literal["GARANTIA_CONSTITUIDA", "SEGURO_ACEPTADO"]
_TABLA_EVIDENCIA = "Credito.CreditoEvidenciaDesembolso"


class DatosEvidencia(CamelModel):
    model_config = ConfigDict(extra="forbid")
    referencia: UUID
    version_condiciones: Annotated[int, Field(gt=0, le=2147483647)] | None = None


class Evidencia(CamelModel):
    tipo: TipoEvidencia
    version_plan: int
    fecha_utc: datetime
    estado: Literal["PENDIENTE_VALIDACION"] = "PENDIENTE_VALIDACION"


@router.post(
    "/{idSolicitud}/planes/{version}/evidencias-desembolso/{tipo}",
    status_code=201,
    openapi_extra={"x-roles": ["ASESOR"]},
)
def registrar_evidencia(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: TipoEvidencia,
    datos: DatosEvidencia,
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> Evidencia:
    if (tipo == "SEGURO_ACEPTADO") != (datos.version_condiciones is not None):
        raise problema(
            422,
            "VERSION_CONDICIONES_INVALIDA",
            "Indique la version de condiciones solo para el seguro.",
        )
    agencia, actor = _identidad(usuario)
    with (
        auditar(
            "CRE_EVIDENCIA_DESEMBOLSO",
            _TABLA_EVIDENCIA,
            usuario,
            ip_cliente(request.scope),
            "registro de evidencia",
            str(idSolicitud),
        ) as evento,
        get_engine("cooperativa").begin() as conn,
    ):
        parametros = {
            "id": idSolicitud,
            "agencia": agencia,
            "actor": actor,
            "version": version,
            "tipo": tipo,
            "referencia": str(datos.referencia),
            "condiciones": datos.version_condiciones,
        }
        solicitud = (
            conn.execute(
                text("""
                SELECT Estado,
                    COALESCE(InicioVigenciaAprobacion, CAST(FechaResolucion AS date))
                        AS InicioVigencia
                FROM Credito.CreditoSolicitud WITH(UPDLOCK,HOLDLOCK)
                WHERE IdSolicitud=:id AND IdAgencia=:agencia AND CreadoPor=:actor
            """),
                parametros,
            )
            .mappings()
            .one_or_none()
        )
        if solicitud is None:
            raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
        ultima = conn.execute(
            text("""
                SELECT MAX(VersionPlan) FROM Credito.CreditoPlanDocumento
                WHERE IdSolicitud=:id
            """),
            parametros,
        ).scalar()
        fecha_contable = obtener_fecha_contable_actual(conn)["fecha"]
        if (
            solicitud["Estado"] != "APROBADA"
            or ultima != version
            or not _vigente(conn, solicitud["InicioVigencia"], fecha_contable)
        ):
            raise problema(
                409, "PLAN_NO_VIGENTE", "Se requiere una aprobacion vigente."
            )
        if conn.execute(
            text("""
                SELECT 1 FROM Credito.CreditoEvidenciaDesembolso
                WHERE IdSolicitud=:id AND VersionPlan=:version
                  AND Tipo=:tipo AND Referencia=:referencia
            """),
            parametros,
        ).scalar():
            raise problema(
                409, "EVIDENCIA_DUPLICADA", "La referencia ya esta registrada."
            )
        fecha_utc = conn.execute(
            text("""
                INSERT Credito.CreditoEvidenciaDesembolso
                    (IdSolicitud,VersionPlan,Tipo,Referencia,VersionCondiciones,RegistradoPor,Agencia)
                OUTPUT inserted.FechaUTC
                VALUES (:id,:version,:tipo,:referencia,:condiciones,:actor,:agencia)
            """),
            parametros,
        ).scalar_one()
        evento.confirmar(
            conn,
            cambios={
                "tipo": tipo,
                "versionPlan": version,
                "estado": "PENDIENTE_VALIDACION",
            },
        )
    response.headers["Cache-Control"] = "no-store"
    return Evidencia(tipo=tipo, version_plan=version, fecha_utc=fecha_utc)


router_validacion = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    dependencies=[
        Depends(require_roles("SUPERVISOR", "ADMIN")),
        Depends(require_permiso("cre-documento:validar")),
    ],
)


@router_validacion.post(
    "/{idSolicitud}/planes/{version}/evidencias-desembolso/{tipo}/validacion",
    status_code=204,
    openapi_extra={"x-roles": ["SUPERVISOR", "ADMIN"]},
)
def validar_evidencia(
    idSolicitud: IdSolicitud,
    version: Version,
    tipo: TipoEvidencia,
    datos: ArchivoFisico,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    agencia, actor = _identidad(usuario)
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organización activa."
        )
    vigente = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    vigente.alcance(agencia)
    if (
        vigente.id_interno != actor
        or not {"SUPERVISOR", "ADMIN"} & set(vigente.roles)
        or "cre-documento:validar" not in vigente.permisos
    ):
        raise problema(
            403, "SIN_PERMISO", "La identidad ya no puede validar evidencias."
        )
    with (
        auditar(
            "CRE_EVIDENCIA_DESEMBOLSO",
            _TABLA_EVIDENCIA,
            usuario,
            ip_cliente(request.scope),
            "validación de evidencia",
            str(idSolicitud),
        ) as evento,
        get_engine("cooperativa").begin() as conn,
    ):
        solicitud = (
            conn.execute(
                text("""
                SELECT s.Estado,s.CreadoPor,s.AprobadoPor,
                       COALESCE(s.InicioVigenciaAprobacion,CAST(s.FechaResolucion AS date)) AS Inicio,
                       (SELECT MAX(d.VersionPlan) FROM Credito.CreditoPlanDocumento d
                        WHERE d.IdSolicitud=s.IdSolicitud) AS PlanActual
                FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
                WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia
            """),
                {"id": idSolicitud, "agencia": agencia},
            )
            .mappings()
            .one_or_none()
        )
        if solicitud is None:
            raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
        if actor in (solicitud["CreadoPor"], solicitud["AprobadoPor"]):
            raise problema(
                403, "SEGREGACION_EVIDENCIA", "Otra persona debe validar la evidencia."
            )
        fecha_contable = obtener_fecha_contable_actual(conn)["fecha"]
        if (
            solicitud["Estado"] != "APROBADA"
            or solicitud["PlanActual"] != version
            or not _vigente(conn, solicitud["Inicio"], fecha_contable)
        ):
            raise problema(
                409, "PLAN_NO_VIGENTE", "Se requiere una aprobación vigente."
            )
        resultado = conn.execute(
            text("""
                UPDATE Credito.CreditoEvidenciaDesembolso
                SET ValidadoPor=:actor,ValidadoUTC=SYSUTCDATETIME()
                OUTPUT inserted.Tipo
                WHERE IdSolicitud=:id AND VersionPlan=:version AND Tipo=:tipo
                  AND Referencia=:referencia AND RegistradoPor<>:actor AND ValidadoPor IS NULL
            """),
            {
                "id": idSolicitud,
                "version": version,
                "tipo": tipo,
                "referencia": str(datos.referencia),
                "actor": actor,
            },
        ).scalar_one_or_none()
        if resultado is None:
            raise problema(
                409, "EVIDENCIA_NO_VALIDABLE", "La evidencia no se puede validar."
            )
        evento.confirmar(
            conn, cambios={"tipo": tipo, "version": version, "validada": True}
        )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
