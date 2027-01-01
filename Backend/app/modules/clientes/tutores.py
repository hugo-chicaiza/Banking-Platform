"""Alta y relevo directo del tutor de un menor existente (#387)."""

from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StringConstraints
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.csv import enmascarar_documento
from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.auth import (
    Usuario,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.core.security.operador import agencia_de_consulta, auditar
from app.modules.clientes import contacto_tutor
from app.modules.clientes.habilitacion import activar_si_cumple, respaldo_limpio
from app.modules.clientes.relaciones import edad_en, edad_mayoria, exigir_tipo_para_alta
from app.modules.clientes.representacion_empresarial import (
    CambioRepresentacion,
    ConsentimientoEmpresarial,
    ReglaRepresentacion,
    VersionRepresentacion,
    cambiar_version,
    listar_versiones,
)
from app.modules.clientes.schemas import (
    DatosAltaCliente,
    EmailNuevo,
    NombrePersona,
    RazonSocial,
    RiesgoCreate,
)
from app.modules.clientes.visibilidad import ficha_completa
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.seguridad import funciones


def _requiere_ficha_completa(
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> None:
    if not ficha_completa(usuario):
        raise problema(403, "SIN_PERMISO", "Se requiere acceso a la ficha completa.")


router = APIRouter(
    route_class=ProblemDetailsRoute, dependencies=[Depends(_requiere_ficha_completa)]
)
lectura = [Depends(require_roles("ADMIN", "ASESOR", "SUPERVISOR"))]
edicion = [Depends(require_roles("ADMIN", "ASESOR"))]
Db = Annotated[Connection, Depends(cooperativa)]


def _exigir_acceso_respaldos(
    conn: Connection, titular: int, usuario: Usuario | None
) -> None:
    from app.modules.clientes.archivos import _cliente

    if usuario is None:
        raise problema(403, "SIN_PERMISO", "Se requiere acceso a los respaldos.")
    autorizado = (
        "clientes.archivos.consultar" in funciones.efectivos(usuario).funciones
        if funciones.activa()
        else "cli-archivo-ver" in usuario.permisos
    )
    if not autorizado:
        raise problema(403, "SIN_PERMISO", "Se requiere acceso a los respaldos.")
    _cliente(conn, titular, usuario, escribir=True)


class AltaTutor(CamelModel):
    id_cliente_relacionado: int = Field(gt=0)
    fecha_efectiva: date
    tipo_respaldo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    referencia_respaldo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
    ]
    revision_correo_tutor: UUID | None = None
    id_archivo_soporte_alta: int | None = Field(default=None, gt=0, le=2**53 - 1)


class RelevoTutor(AltaTutor):
    id_relacion_anterior: int = Field(gt=0)
    id_archivo_soporte_fin: int | None = Field(default=None, gt=0, le=2**53 - 1)


class ClienteAlta(DatosAltaCliente):
    # Pydantic restringe los campos comunes según el tipo de alta.
    tipo_cliente: Literal["Natural"]  # pyright: ignore[reportIncompatibleVariableOverride]
    nombres: NombrePersona  # pyright: ignore[reportIncompatibleVariableOverride]
    apellidos: NombrePersona | None = None
    nombre_comercial: RazonSocial | None = None
    fecha_nacimiento: date  # pyright: ignore[reportIncompatibleVariableOverride]
    email: EmailNuevo | None = None
    tutor: AltaTutor | None = None
    # E5-06: la verificación de antecedentes es parte del alta; con ella se decide si el
    # cliente queda activo, pasa a revisión del supervisor o queda rechazado
    riesgo: RiesgoCreate


class ClienteAltaEmpresarial(DatosAltaCliente):
    tipo_cliente: Literal["Juridico"]  # pyright: ignore[reportIncompatibleVariableOverride]
    tipo_documento: Literal["R", "RUC"]  # pyright: ignore[reportIncompatibleVariableOverride]
    nombres: None = None  # pyright: ignore[reportIncompatibleVariableOverride]
    fecha_nacimiento: None = None  # pyright: ignore[reportIncompatibleVariableOverride]
    fecha_constitucion: date
    razon_social: RazonSocial | None = None
    nombre_comercial: RazonSocial | None = None
    email: EmailNuevo
    representacion: ReglaRepresentacion | None = None
    consentimiento_empresarial: ConsentimientoEmpresarial


class RequisitosAlta(CamelModel):
    edad_mayoria: int
    fecha_actual: date


@router.get(
    "/{idCliente}/relaciones/representacion",
    dependencies=lectura,
    response_model=list[VersionRepresentacion],
)
def versiones_representacion(
    idCliente: int,
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> list[VersionRepresentacion]:
    return listar_versiones(conn, idCliente, agencia_de_consulta(usuario, None))


@router.post(
    "/{idCliente}/relaciones/representacion", dependencies=edicion, status_code=201
)
def registrar_cambio_de_representacion(
    idCliente: int,
    cambio: CambioRepresentacion,
    conn: Db,
    actor: UsuarioAuditoria,
    usuario: Annotated[Usuario, Depends(require_auth)],
    request: Request,
) -> dict[str, int]:
    with auditar(
        "CLI_RELACION_INICIADA",
        "Clientes.RepresentacionEmpresarial",
        usuario,
        ip_cliente(request.scope),
        "Cambio de representación",
    ) as registro:
        try:
            adjuntos = cambio.adjuntos()
            if adjuntos:
                _exigir_acceso_respaldos(conn, idCliente, usuario)
            version = cambiar_version(
                conn,
                idCliente,
                agencia_de_consulta(usuario, None),
                cambio,
                actor,
                hoy(),
            )
            registro.id_registro = str(version)
            registro.confirmar(
                conn,
                cambios={
                    "antes": {"idVersion": cambio.id_version_anterior},
                    "despues": {"idVersion": version, "archivos": sorted(adjuntos)},
                },
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"idVersion": version}


class Tutor(CamelModel):
    id_relacion: int
    nombre: str
    # Enmascarado (LOPDP): distingue a dos tutores con el mismo nombre.
    identificacion: str
    fecha_inicio: date
    fecha_fin: date | None
    tipo_respaldo_alta: str | None
    respaldo_alta: str | None
    tipo_respaldo_fin: str | None
    respaldo_fin: str | None
    id_archivo_soporte_alta: int | None = None
    id_archivo_soporte_fin: int | None = None
    creado_por: int | None
    fecha_creacion: datetime
    finalizado_por: int | None
    finalizado_en: datetime | None


class HistorialTutor(CamelModel):
    admite_tutor: bool
    id_vigente: int | None
    historial: list[Tutor]


def _titular(
    conn: Connection,
    cliente: int,
    hoy_ecuador: date,
    fecha_efectiva: date | None = None,
) -> bool:
    sql = (
        "SELECT Estado,TipoCliente,FechaNacimiento FROM Clientes.Cliente "
        "WITH (UPDLOCK,HOLDLOCK) WHERE IdCliente=:id"
        if fecha_efectiva is not None
        else "SELECT Estado,TipoCliente,FechaNacimiento FROM Clientes.Cliente WHERE IdCliente=:id"
    )
    fila = conn.execute(text(sql), {"id": cliente}).first()
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    if (
        fecha_efectiva is not None
        and fila.FechaNacimiento
        and fecha_efectiva < fila.FechaNacimiento
    ):
        raise problema(
            422,
            "FECHA_INVALIDA",
            "La fecha efectiva es anterior al nacimiento del menor.",
        )
    return (
        fila.Estado != "Eliminado"
        and fila.TipoCliente == "Natural"
        and fila.FechaNacimiento is not None
        and edad_en(fila.FechaNacimiento, hoy_ecuador) < edad_mayoria(conn, hoy_ecuador)
    )


def _tiene_respaldo_fin(conn: Connection) -> bool:
    return (
        conn.execute(
            text(
                "SELECT COL_LENGTH(N'Clientes.ClienteRelacion', N'IdArchivoSoporteFin')"
            )
        ).scalar()
        is not None
    )


@router.get("/{idCliente}/relaciones/tutor", dependencies=lectura)
def listar(idCliente: int, conn: Db) -> HistorialTutor:
    fecha = hoy()
    admite = _titular(conn, idCliente, fecha)
    consulta = text("""
        SELECT r.IdRelacion AS id_relacion, CONCAT(c.Nombres,' ',c.Apellidos) AS nombre,
            c.Identificacion AS identificacion,
            r.FechaInicio AS fecha_inicio, r.FechaFin AS fecha_fin,
            r.TipoRespaldoAlta AS tipo_respaldo_alta, r.RespaldoAlta AS respaldo_alta,
            r.TipoRespaldoFin AS tipo_respaldo_fin, r.RespaldoFin AS respaldo_fin,
            r.IdArchivoSoporte AS id_archivo_soporte_alta,
            r.CreadoPor AS creado_por, r.FechaCreacion AS fecha_creacion,
            r.FinalizadoPor AS finalizado_por, r.FinalizadoEn AS finalizado_en
        FROM Clientes.ClienteRelacion AS r
        JOIN Clientes.Cliente AS c ON c.IdCliente=r.IdClienteRelacionado
        WHERE r.IdCliente=:id AND r.TipoRelacion='Tutor'
        ORDER BY r.FechaInicio DESC, r.IdRelacion DESC
        """)
    filas = conn.execute(consulta, {"id": idCliente}).mappings()
    historial = [
        Tutor.model_validate(
            {**fila, "identificacion": enmascarar_documento(fila["identificacion"])}
        )
        for fila in filas
    ]
    if historial and _tiene_respaldo_fin(conn):
        respaldos = conn.execute(
            text("""
                SELECT IdRelacion, IdArchivoSoporteFin
                FROM Clientes.ClienteRelacion
                WHERE IdCliente=:id AND TipoRelacion='Tutor'
                  AND IdArchivoSoporteFin IS NOT NULL
            """),
            {"id": idCliente},
        )
        por_relacion = {fila[0]: fila[1] for fila in respaldos}
        for tutor in historial:
            tutor.id_archivo_soporte_fin = por_relacion.get(tutor.id_relacion)
    vigentes = [
        tutor.id_relacion
        for tutor in historial
        if tutor.fecha_inicio <= fecha
        and (tutor.fecha_fin is None or tutor.fecha_fin >= fecha)
    ]
    if len(vigentes) > 1:
        raise problema(
            409, "RELACION_AMBIGUA", "Revisa el historial de tutores solapados."
        )
    return HistorialTutor(
        admite_tutor=admite, id_vigente=next(iter(vigentes), None), historial=historial
    )


def _validar_persona(
    conn: Connection, titular: int, datos: AltaTutor, fecha: date
) -> None:
    if datos.fecha_efectiva > fecha:
        raise problema(
            422,
            "FECHA_FUTURA",
            "Registra el cambio a partir de la fecha efectiva del documento.",
        )
    if datos.id_cliente_relacionado == titular:
        raise problema(422, "RELACIONADO_INVALIDO", "El tutor debe ser otra persona.")
    nacimiento = conn.execute(
        text("""
        SELECT FechaNacimiento FROM Clientes.Cliente WITH (HOLDLOCK)
        WHERE IdCliente=:persona AND TipoCliente='Natural' AND Estado='Activo'
        """),
        {"persona": datos.id_cliente_relacionado},
    ).scalar_one_or_none()
    if nacimiento is None or edad_en(nacimiento, datos.fecha_efectiva) < edad_mayoria(
        conn, datos.fecha_efectiva
    ):
        raise problema(
            422, "RELACIONADO_INVALIDO", "Elige una persona natural, adulta y activa."
        )


def _validar_respaldo(conn: Connection, titular: int, archivo: int | None) -> None:
    if archivo is not None and not respaldo_limpio(conn, titular, archivo):
        raise problema(
            422, "RESPALDO_INVALIDO", "Elige un respaldo limpio de esta ficha."
        )


def insertar_tutor(conn: Connection, titular: int, datos: AltaTutor, actor: int) -> int:
    exigir_tipo_para_alta(conn, "Tutor", hoy())
    _validar_respaldo(conn, titular, datos.id_archivo_soporte_alta)
    return conn.execute(
        text("""
            INSERT Clientes.ClienteRelacion
                (IdCliente,IdClienteRelacionado,TipoRelacion,FechaInicio,
                 TipoRespaldoAlta,RespaldoAlta,IdArchivoSoporte,CreadoPor)
            OUTPUT inserted.IdRelacion
            VALUES (:id,:persona,'Tutor',:inicio,:tipo,:referencia,:archivo,:actor)
        """),
        {
            "id": titular,
            "persona": datos.id_cliente_relacionado,
            "inicio": datos.fecha_efectiva,
            "tipo": datos.tipo_respaldo,
            "referencia": datos.referencia_respaldo,
            "actor": actor,
            "archivo": datos.id_archivo_soporte_alta,
        },
    ).scalar_one()


def registrar_tutor_inicial(
    conn: Connection, titular: int, datos: AltaTutor, actor: int, fecha: date
) -> int:
    """La ficha es nueva. El llamador conserva la transacción de su alta."""
    if not _titular(conn, titular, fecha, datos.fecha_efectiva):
        raise problema(
            422, "TUTOR_NO_APLICA", "El tutor se registra en la ficha de un menor."
        )
    _validar_persona(conn, titular, datos, fecha)
    return insertar_tutor(conn, titular, datos, actor)


def _guardar(
    conn: Connection,
    titular: int,
    datos: AltaTutor,
    actor: int,
    anterior: int | None,
    usuario: Usuario | None = None,
    direccion_ip: str = "desconocida",
) -> int:
    fecha = hoy()
    with conn.begin():
        if datos.id_archivo_soporte_alta is not None or (
            isinstance(datos, RelevoTutor) and datos.id_archivo_soporte_fin is not None
        ):
            _exigir_acceso_respaldos(conn, titular, usuario)
        # El bloqueo de la ficha serializa el alta y el relevo para este menor.
        if not _titular(conn, titular, fecha, datos.fecha_efectiva):
            raise problema(
                422, "TUTOR_NO_APLICA", "El tutor se registra en la ficha de un menor."
            )
        _validar_persona(conn, titular, datos, fecha)
        valores = {
            "id": titular,
            "persona": datos.id_cliente_relacionado,
            "inicio": datos.fecha_efectiva,
            "tipo": datos.tipo_respaldo,
            "referencia": datos.referencia_respaldo,
            "actor": actor,
            "anterior": anterior,
        }
        cruces = conn.execute(
            text("""
            SELECT IdRelacion, IdClienteRelacionado, FechaInicio, FechaFin
            FROM Clientes.ClienteRelacion WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCliente=:id AND TipoRelacion='Tutor'
              AND (FechaFin IS NULL OR FechaFin>=:inicio)
            """),
            valores,
        ).all()
        if anterior is None and cruces:
            raise problema(
                409,
                "TUTOR_YA_REGISTRADO",
                "El período ya tiene tutor. Revisa el historial.",
            )
        if anterior is not None:
            if (
                len(cruces) != 1
                or cruces[0].IdRelacion != anterior
                or cruces[0].FechaFin is not None
            ):
                raise problema(
                    409,
                    "TUTOR_CAMBIO",
                    "El tutor o su historial cambió. Vuelve a consultar.",
                )
            vigente = cruces[0]
            if vigente.IdClienteRelacionado == datos.id_cliente_relacionado:
                raise problema(
                    422, "RELACIONADO_INVALIDO", "Selecciona a un tutor diferente."
                )
            if vigente.FechaInicio >= datos.fecha_efectiva:
                raise problema(
                    422,
                    "FECHA_INVALIDA",
                    "El relevo debe ser posterior al inicio del tutor anterior.",
                )
            archivo_fin = (
                datos.id_archivo_soporte_fin if isinstance(datos, RelevoTutor) else None
            )
            if archivo_fin is not None and not _tiene_respaldo_fin(conn):
                raise problema(
                    503,
                    "RESPALDO_RELEVO_NO_DISPONIBLE",
                    "El respaldo digital del relevo requiere la migración de archivos.",
                )
            _validar_respaldo(conn, titular, archivo_fin)
            conn.execute(
                text("""
                UPDATE Clientes.ClienteRelacion SET FechaFin=:fin,
                    TipoRespaldoFin=:tipo, RespaldoFin=:referencia,
                    FinalizadoPor=:actor, FinalizadoEn=SYSUTCDATETIME()
                WHERE IdRelacion=:anterior
                """),
                {
                    **valores,
                    "fin": datos.fecha_efectiva - timedelta(days=1),
                },
            )
            if archivo_fin is not None:
                conn.execute(
                    text("""
                        UPDATE Clientes.ClienteRelacion
                        SET IdArchivoSoporteFin=:archivo
                        WHERE IdRelacion=:anterior AND IdCliente=:id
                    """),
                    {"archivo": archivo_fin, "anterior": anterior, "id": titular},
                )
        if anterior is not None:
            contacto_tutor.finalizar(conn, titular, "RELEVO")
        relacion = insertar_tutor(conn, titular, datos, actor)
        if datos.revision_correo_tutor is not None:
            contacto_tutor.confirmar(
                conn,
                titular,
                relacion,
                datos.id_cliente_relacionado,
                datos.revision_correo_tutor,
                actor,
                fecha,
            )
        if (
            datos.id_archivo_soporte_alta is not None
            and general.valor(conn, "CLI_EXIGE_ARCHIVOS", fecha) is True
        ):
            activar_si_cumple(conn, titular, fecha, actor, direccion_ip)
        return relacion


@router.get("/registro/tutores/{idTutor}/correo", dependencies=edicion)
def revisar_correo_alta(idTutor: int, conn: Db) -> contacto_tutor.CorreoParaRevisar:
    return contacto_tutor.revisar(conn, idTutor, hoy())


@router.get(
    "/{idCliente}/relaciones/tutor/candidatos/{idTutor}/correo", dependencies=edicion
)
def revisar_correo_relevo(
    idCliente: int, idTutor: int, conn: Db
) -> contacto_tutor.CorreoParaRevisar:
    fecha = hoy()
    if not _titular(conn, idCliente, fecha) or idCliente == idTutor:
        raise problema(
            422, "TUTOR_NO_APLICA", "El contacto delegado se registra para un menor."
        )
    return contacto_tutor.revisar(conn, idTutor, fecha)


@router.get("/{idCliente}/contacto-tutor", dependencies=lectura)
def ver_contacto(idCliente: int, conn: Db) -> contacto_tutor.ContactoTutor:
    fecha = hoy()
    propio = conn.execute(
        text("""
        SELECT Email FROM Clientes.Cliente WHERE IdCliente=:id
    """),
        {"id": idCliente},
    ).first()
    if propio is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    if propio.Email:
        return contacto_tutor.ContactoTutor(estado="Propio")
    correo = contacto_tutor.destinatario_delegado(conn, idCliente, fecha)
    return contacto_tutor.ContactoTutor(
        estado="Tutor" if correo is not None else "Pendiente",
        correo=contacto_tutor.enmascarar_email(correo),
        admite_tutor=_titular(conn, idCliente, fecha),
    )


class ConfirmarCorreoTutor(CamelModel):
    id_relacion: int = Field(gt=0)
    revision: UUID


@router.put("/{idCliente}/contacto-tutor", dependencies=edicion, status_code=204)
def reconfirmar_correo(
    idCliente: int, datos: ConfirmarCorreoTutor, conn: Db, actor: UsuarioAuditoria
) -> None:
    fecha = hoy()
    with conn.begin():
        if not _titular(conn, idCliente, fecha, fecha):
            raise problema(
                422,
                "TUTOR_NO_APLICA",
                "El contacto delegado se registra para un menor.",
            )
        tutor = contacto_tutor.tutor_vigente(conn, idCliente, fecha)
        if tutor is None or tutor[0] != datos.id_relacion:
            raise problema(
                409, "TUTOR_CAMBIO", "El tutor vigente cambió. Vuelve a consultar."
            )
        contacto_tutor.confirmar(conn, idCliente, *tutor, datos.revision, actor, fecha)


@router.get("/{idCliente}/contacto-tutor/revision", dependencies=edicion)
def revisar_contacto_actual(idCliente: int, conn: Db) -> dict:
    fecha = hoy()
    tutor = contacto_tutor.tutor_vigente(conn, idCliente, fecha)
    if not _titular(conn, idCliente, fecha) or tutor is None:
        raise problema(
            422,
            "TUTOR_NO_APLICA",
            "Registra un correo propio o comprueba el tutor vigente.",
        )
    return {
        "idRelacion": tutor[0],
        **contacto_tutor.revisar(conn, tutor[1], fecha).model_dump(by_alias=True),
    }


def auditar_tutor(accion: str, relacion: int, actor: int, direccion_ip: str) -> None:
    audit.registrar(
        audit.EventoAuditoria(
            accion=accion,
            tabla="Clientes.ClienteRelacion",
            id_registro=str(relacion),
            resultado="Exitoso",
            usuario=actor,
            ip=direccion_ip,
            descripcion="Actualización del tutor del menor.",
        )
    )


@router.post("/{idCliente}/relaciones/tutor", dependencies=edicion, status_code=201)
def alta(
    idCliente: int,
    datos: AltaTutor,
    conn: Db,
    actor: UsuarioAuditoria,
    request: Request,
) -> int:
    relacion = _guardar(
        conn,
        idCliente,
        datos,
        actor,
        None,
        getattr(request.state, "usuario", None),
        ip_cliente(request.scope),
    )
    auditar_tutor("CLI_RELACION_INICIADA", relacion, actor, ip_cliente(request.scope))
    return relacion


@router.post(
    "/{idCliente}/relaciones/tutor/relevo", dependencies=edicion, status_code=201
)
def relevo(
    idCliente: int,
    datos: RelevoTutor,
    conn: Db,
    actor: UsuarioAuditoria,
    request: Request,
) -> int:
    anterior = datos.id_relacion_anterior
    direccion_ip = ip_cliente(request.scope)
    relacion = _guardar(
        conn,
        idCliente,
        datos,
        actor,
        anterior,
        getattr(request.state, "usuario", None),
        direccion_ip,
    )
    auditar_tutor("CLI_RELACION_TERMINADA", anterior, actor, direccion_ip)
    auditar_tutor("CLI_RELACION_INICIADA", relacion, actor, direccion_ip)
    return relacion
