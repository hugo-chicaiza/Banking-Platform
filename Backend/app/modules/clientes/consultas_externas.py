"""Consultas de demostración con consentimiento específico y trazabilidad."""

import re
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Row, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente, obtener_trace_id
from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.integrations.conectores.contrato import ErrorConector, Rechazada
from app.integrations.conectores.identidad import ConsultaIdentidad
from app.integrations.conectores.simulador import identidad_simulada
from app.integrations.conectores.sri_contribuyente import (
    ConsultaContribuyente,
    contribuyente_simulado,
)
from app.modules.clientes.archivos import sin_cache
from app.modules.clientes.representacion_empresarial import (
    regla_empresarial_vigente,
    validar_firmante_apertura,
)
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.parametros.service import hoy
from app.modules.seguridad import funciones

Finalidad = Literal["CONSULTA_IDENTIDAD", "CONSULTA_SRI"]
Motivo = Literal["ALTA_CLIENTE", "ACTUALIZACION_FICHA"]
Resultado = Literal[
    "ENCONTRADO", "NO_ENCONTRADO", "NO_DISPONIBLE", "ACTIVO", "SUSPENDIDO", "CANCELADO"
]
ClienteId = Annotated[int, Path(gt=0, le=2**31 - 1)]
ConsentimientoId = Annotated[int, Path(gt=0, le=2**53 - 1)]
Lector = Annotated[Usuario, Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))]
Editor = Annotated[Usuario, Depends(require_roles("ASESOR", "ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
router = APIRouter(
    prefix="/{idCliente}/consultas-externas",
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(sin_cache)],
)


class Otorgamiento(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finalidad: Finalidad
    versionAviso: Annotated[int, Field(gt=0)]
    idArchivo: Annotated[int, Field(gt=0, le=2**53 - 1)]
    idRepresentante: Annotated[int, Field(gt=0, le=2**31 - 1)] | None = None
    confirmaFirma: Literal[True]


class PeticionConsulta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finalidad: Finalidad
    motivo: Motivo


class Opcion(BaseModel):
    finalidad: Finalidad
    versionAviso: int
    aviso: str
    idConsentimiento: int | None
    vigente: bool
    aplicable: bool = True


class RegistroConsulta(BaseModel):
    idConsulta: int
    idConsentimiento: int
    finalidad: Finalidad
    versionAviso: int
    fechaConsentimiento: AwareDatetime
    fecha: AwareDatetime
    resultado: Resultado


class VistaConsultas(BaseModel):
    simulado: Literal[True] = True
    opciones: list[Opcion]
    historial: list[RegistroConsulta]
    siguiente: int | None


_CLIENTE = text("""
    SELECT IdAgenciaRegistro, Estado, TipoCliente, TipoDocumento, Identificacion, FechaNacimiento
    FROM Clientes.Cliente
    WHERE IdEntidad=:entidad AND IdCliente=:cliente
""")
_CLIENTE_BLOQUEADO = text("""
    SELECT IdAgenciaRegistro, Estado, TipoCliente, TipoDocumento, Identificacion, FechaNacimiento
    FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCliente=:cliente
""")
_OPCIONES = text("""
    SELECT f.Codigo AS finalidad, f.VersionAviso AS versionAviso, f.Aviso AS aviso,
           c.IdConsentimiento AS idConsentimiento,
           CONVERT(bit, CASE WHEN c.VersionAviso=f.VersionAviso THEN 1 ELSE 0 END) AS vigente
    FROM Clientes.FinalidadConsentimiento f
    LEFT JOIN Clientes.ConsentimientoFinalidad c
        ON c.IdEntidad=:entidad AND c.IdCliente=:cliente
        AND c.Finalidad=f.Codigo AND c.RevocadoUTC IS NULL
    WHERE f.Vigente=1 AND f.Codigo IN ('CONSULTA_IDENTIDAD','CONSULTA_SRI')
    ORDER BY f.Codigo
""")
_HISTORIAL = text("""
    SELECT TOP (26) q.IdConsulta AS idConsulta, q.IdConsentimiento AS idConsentimiento,
           q.Finalidad AS finalidad, q.VersionAviso AS versionAviso, q.FechaUTC AS fecha,
           c.OtorgadoUTC AS fechaConsentimiento, q.Resultado AS resultado
    FROM Clientes.ConsultaExterna q JOIN Clientes.ConsentimientoFinalidad c
      ON c.IdEntidad=q.IdEntidad AND c.IdConsentimiento=q.IdConsentimiento
    WHERE q.IdEntidad=:entidad AND q.IdCliente=:cliente
      AND (CAST(:antes AS bigint) IS NULL OR q.IdConsulta<:antes)
      AND (CAST(:consulta AS bigint) IS NULL OR q.IdConsulta=:consulta)
    ORDER BY q.IdConsulta DESC
""")
_DOCUMENTOS = {
    "CONSULTA_IDENTIDAD": ("C", r"[0-9]{10}"),
    "CONSULTA_SRI": ("R", r"[0-9]{13}"),
}


def _cliente(
    conn: Connection, usuario: Usuario, id_cliente: int, *, escritura: bool = False
) -> tuple[dict[str, int], Row]:
    if get_settings().app_env == "production":
        raise problema(
            404,
            "CONSULTAS_NO_DISPONIBLES",
            "Las consultas simuladas no están habilitadas.",
        )
    roles = set(usuario.roles)
    permitidos = {"ASESOR", "ADMIN"} if escritura else {"ASESOR", "SUPERVISOR", "ADMIN"}
    if roles.isdisjoint(permitidos):
        raise problema(403, "SIN_PERMISO", "No tiene permiso sobre esta operación.")
    funcion = "clientes.editar" if escritura else "clientes.consultar"
    if funciones.activa() and funcion not in funciones.efectivos(usuario).funciones:
        raise problema(403, "SIN_PERMISO", "No tiene permiso sobre esta operación.")
    parametros = {"entidad": entidad_sesion(), "cliente": id_cliente}
    cliente = conn.execute(
        _CLIENTE_BLOQUEADO if escritura else _CLIENTE, parametros
    ).one_or_none()
    global_admin = "ADMIN" in roles and roles.isdisjoint({"ASESOR", "CAJERO"})
    if (
        cliente is None
        or cliente.Estado == "Eliminado"
        or (
            not global_admin
            and cliente.IdAgenciaRegistro not in usuario.agencias_permitidas()
        )
    ):
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    instalado = conn.execute(
        text("""
        SELECT CASE WHEN OBJECT_ID(N'Clientes.ConsultaExterna', N'U') IS NOT NULL
                     AND OBJECT_ID(N'Clientes.ConsentimientoFinalidad', N'U') IS NOT NULL
                     AND OBJECT_ID(N'Clientes.FinalidadConsentimiento', N'U') IS NOT NULL
                    THEN 1 ELSE 0 END
    """)
    ).scalar_one()
    if not instalado:
        raise problema(
            503,
            "CONSULTAS_NO_DISPONIBLES",
            "La consulta simulada aún no está habilitada.",
        )
    return parametros, cliente


def _opciones(conn: Connection, params: dict[str, int]) -> list[Opcion]:
    return [
        Opcion.model_validate(fila)
        for fila in conn.execute(_OPCIONES, params).mappings()
    ]


def _registro(fila: Row) -> RegistroConsulta:
    datos = dict(fila._mapping)
    for campo in ("fecha", "fechaConsentimiento"):
        momento: datetime = datos[campo]
        datos[campo] = (
            momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento
        )
    return RegistroConsulta.model_validate(datos)


@router.get("")
def ver_consultas(
    idCliente: ClienteId,
    usuario: Lector,
    conn: Db,
    antes: Annotated[int | None, Query(gt=0, le=2**53 - 1)] = None,
) -> VistaConsultas:
    params, cliente = _cliente(conn, usuario, idCliente)
    filas = conn.execute(_HISTORIAL, {**params, "antes": antes, "consulta": None}).all()
    registros = [_registro(fila) for fila in filas[:25]]
    opciones = _opciones(conn, params)
    for opcion in opciones:
        opcion.aplicable = cliente.TipoDocumento == _DOCUMENTOS[opcion.finalidad][0]
    return VistaConsultas(
        opciones=opciones,
        historial=registros,
        siguiente=registros[-1].idConsulta if len(filas) > 25 else None,
    )


def _version_representacion(
    conn: Connection, cliente: Row, id_cliente: int, firmante: int | None
) -> int | None:
    fecha = hoy()
    if cliente.TipoCliente != "Natural":
        regla = regla_empresarial_vigente(conn, id_cliente, fecha)
        if regla is None or regla[1] != 1 or firmante is None:
            raise problema(
                422,
                "REPRESENTACION_NO_VERIFICABLE",
                "Se requiere un firmante autorizado.",
            )
        validar_firmante_apertura(conn, regla[0], firmante, fecha)
        return regla[0]
    nacimiento: date | None = cliente.FechaNacimiento
    if (
        nacimiento is None
        or fecha.year
        - nacimiento.year
        - ((fecha.month, fecha.day) < (nacimiento.month, nacimiento.day))
        < 18
        or firmante is not None
    ):
        raise problema(
            422,
            "FIRMA_NO_VERIFICABLE",
            "Este recorrido requiere el consentimiento documentado del titular adulto.",
        )
    return None


def _documento(cliente: Row, finalidad: Finalidad) -> str:
    tipo, patron = _DOCUMENTOS[finalidad]
    if cliente.TipoDocumento != tipo or not re.fullmatch(
        patron, cliente.Identificacion or ""
    ):
        raise problema(
            422,
            "DOCUMENTO_NO_APLICABLE",
            "El documento no corresponde a esta consulta.",
        )
    return cliente.Identificacion


@router.post("/consentimientos", status_code=204)
def otorgar(
    idCliente: ClienteId,
    entrada: Otorgamiento,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> Response:
    with (
        auditar(
            "CLI_CONSENTIMIENTO_OTORGADO",
            "Clientes.ConsentimientoFinalidad",
            usuario,
            ip_cliente(request.scope),
            "Consentimiento específico registrado",
        ) as evento,
        conn.begin(),
    ):
        params, cliente = _cliente(conn, usuario, idCliente, escritura=True)
        if cliente.Estado == "Bloqueado":
            raise problema(
                409, "CLIENTE_BLOQUEADO", "El cliente no puede realizar esta operación."
            )
        _documento(cliente, entrada.finalidad)
        representacion = _version_representacion(
            conn, cliente, idCliente, entrada.idRepresentante
        )
        opcion = next(
            (o for o in _opciones(conn, params) if o.finalidad == entrada.finalidad),
            None,
        )
        if opcion is None or opcion.versionAviso != entrada.versionAviso:
            raise problema(
                409, "AVISO_CAMBIO", "Revisa el aviso de consentimiento vigente."
            )
        if opcion.idConsentimiento is not None:
            raise problema(
                409,
                "CONSENTIMIENTO_EXISTENTE",
                "Retira el registro anterior antes de registrar otro.",
            )
        evidencia = conn.execute(
            text("""
            SELECT 1 FROM Clientes.ClienteArchivo WITH (HOLDLOCK)
            WHERE IdEntidad=:entidad AND IdCliente=:cliente AND IdArchivo=:archivo
              AND ClaseDocumento='CONSENTIMIENTO' AND EstadoAnalisis='Limpio' AND Reemplazado=0
              AND NOT EXISTS (
                 SELECT 1 FROM Clientes.ConsentimientoFinalidad
                 WHERE IdEntidad=:entidad AND IdArchivo=:archivo
              )
        """),
            {**params, "archivo": entrada.idArchivo},
        ).scalar_one_or_none()
        if evidencia is None:
            raise problema(
                422,
                "EVIDENCIA_NO_VALIDA",
                "Selecciona un consentimiento firmado y vigente de la ficha.",
            )
        id_consentimiento = conn.execute(
            text("""
            INSERT Clientes.ConsentimientoFinalidad (
                IdEntidad, IdCliente, Finalidad, VersionAviso, Canal, IdArchivo,
                IdVersionRepresentacion, IdFirmante, OtorgadoPor
            )
            OUTPUT INSERTED.IdConsentimiento
            VALUES (:entidad,:cliente,:finalidad,:version,'VENTANILLA',:archivo,:regla,:firmante,:actor)
        """),
            {
                **params,
                "finalidad": entrada.finalidad,
                "version": entrada.versionAviso,
                "archivo": entrada.idArchivo,
                "regla": representacion,
                "firmante": entrada.idRepresentante,
                "actor": exigir_id_interno(usuario.interno()),
            },
        ).scalar_one()
        evento.id_registro = str(id_consentimiento)
        evento.confirmar(conn)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete("/consentimientos/{idConsentimiento}", status_code=204)
def retirar(
    idCliente: ClienteId,
    idConsentimiento: ConsentimientoId,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> Response:
    with (
        auditar(
            "CLI_CONSENTIMIENTO_REVOCADO",
            "Clientes.ConsentimientoFinalidad",
            usuario,
            ip_cliente(request.scope),
            "Consentimiento específico retirado",
            str(idConsentimiento),
        ) as evento,
        conn.begin(),
    ):
        params, _ = _cliente(conn, usuario, idCliente, escritura=True)
        encontrado = conn.execute(
            text("""
            UPDATE Clientes.ConsentimientoFinalidad
            SET RevocadoUTC=SYSUTCDATETIME(), RevocadoPor=:actor
            OUTPUT INSERTED.IdConsentimiento
            WHERE IdEntidad=:entidad AND IdCliente=:cliente
              AND IdConsentimiento=:id AND RevocadoUTC IS NULL
        """),
            {
                **params,
                "id": idConsentimiento,
                "actor": exigir_id_interno(usuario.interno()),
            },
        ).scalar_one_or_none()
        if encontrado is None:
            raise problema(
                404,
                "CONSENTIMIENTO_NO_VIGENTE",
                "No se encontró un consentimiento pendiente de retirar.",
            )
        evento.confirmar(conn)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def _resultado(finalidad: Finalidad, documento: str) -> Resultado:
    try:
        if finalidad == "CONSULTA_IDENTIDAD":
            datos = identidad_simulada().ejecutar(ConsultaIdentidad(cedula=documento))
            return "NO_ENCONTRADO" if isinstance(datos, Rechazada) else "ENCONTRADO"
        tributario = contribuyente_simulado().ejecutar(
            ConsultaContribuyente(ruc=documento)
        )
        return (
            "NO_ENCONTRADO"
            if isinstance(tributario, Rechazada)
            else tributario.datos.estado_inscripcion
        )
    except ErrorConector:
        return "NO_DISPONIBLE"


@router.post("", status_code=201)
def ejecutar(
    idCliente: ClienteId,
    entrada: PeticionConsulta,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> RegistroConsulta:
    with (
        auditar(
            "CLI_CONSULTA_SIMULADA",
            "Clientes.ConsultaExterna",
            usuario,
            ip_cliente(request.scope),
            "Consulta externa simulada",
        ) as evento,
        conn.begin(),
    ):
        params, cliente = _cliente(conn, usuario, idCliente, escritura=True)
        consentimiento = conn.execute(
            text("""
            SELECT c.IdConsentimiento, c.VersionAviso, c.IdVersionRepresentacion,
                   c.IdFirmante, f.BaseLegal
            FROM Clientes.ConsentimientoFinalidad c WITH (HOLDLOCK)
            JOIN Clientes.FinalidadConsentimiento f WITH (HOLDLOCK)
                 ON f.Codigo=c.Finalidad AND f.VersionAviso=c.VersionAviso AND f.Vigente=1
            WHERE c.IdEntidad=:entidad AND c.IdCliente=:cliente
              AND c.Finalidad=:finalidad AND c.RevocadoUTC IS NULL
        """),
            {**params, "finalidad": entrada.finalidad},
        ).one_or_none()
        if consentimiento is None:
            raise problema(
                409,
                "CONSENTIMIENTO_REQUERIDO",
                "Registra el consentimiento vigente para esta finalidad.",
            )
        if cliente.Estado == "Bloqueado":
            raise problema(
                409, "CLIENTE_BLOQUEADO", "El cliente no puede realizar esta operación."
            )
        if _version_representacion(
            conn, cliente, idCliente, consentimiento.IdFirmante
        ) != (consentimiento.IdVersionRepresentacion):
            raise problema(
                409,
                "REPRESENTACION_CAMBIO",
                "Actualiza el consentimiento de la representación vigente.",
            )
        actor = exigir_id_interno(usuario.interno())
        resultado = _resultado(
            entrada.finalidad, _documento(cliente, entrada.finalidad)
        )
        id_consulta = conn.execute(
            text("""
            INSERT Clientes.ConsultaExterna (
                IdEntidad, IdCliente, IdConsentimiento, Finalidad, VersionAviso,
                BaseLegal, Motivo, Resultado, Actor, IdTrace
            )
            OUTPUT INSERTED.IdConsulta
            VALUES (:entidad,:cliente,:consentimiento,:finalidad,:version,:base,:motivo,:resultado,:actor,:trace)
        """),
            {
                **params,
                "consentimiento": consentimiento.IdConsentimiento,
                "finalidad": entrada.finalidad,
                "version": consentimiento.VersionAviso,
                "base": consentimiento.BaseLegal,
                "motivo": entrada.motivo,
                "resultado": resultado,
                "actor": actor,
                "trace": obtener_trace_id(request.scope),
            },
        ).scalar_one()
        evento.id_registro = str(id_consulta)
        evento.confirmar(conn)
        fila = conn.execute(
            _HISTORIAL, {**params, "antes": None, "consulta": id_consulta}
        ).one()
        return _registro(fila)
