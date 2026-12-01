"""Aprobaciones de ventanilla sobre el registro y ejecutor de E0-08."""

from datetime import date
from typing import Any, Literal, NoReturn

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import verificar
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.caja.schemas import OperacionVentanilla, RetiroVentanilla

CODIGO = "CAJA-MONETARIA"
TIPO_OBJETIVO = "OperacionVentanilla"
Tipo = Literal["Deposito", "Retiro"]


class Pendiente(Exception):
    def __init__(self, id_solicitud: int):
        super().__init__(id_solicitud)
        self.respuesta = SolicitudAceptada(id_solicitud=id_solicitud)


def _objetivo(jornada: int, datos: OperacionVentanilla) -> str:
    return f"{jornada}:{datos.registro_unico}"


def _contenido(
    usuario: Usuario, datos: OperacionVentanilla, tipo: Tipo, cajero: int, ip: str
) -> dict[str, Any]:
    peticion = datos.model_dump(mode="json")
    peticion["monto"] = f"{datos.monto:.2f}"
    return {
        "peticion": peticion,
        "tipo": tipo,
        "organizacion": usuario.id_organizacion,
        "cajero": cajero,
        "ip": ip,
        "sesion": usuario.id_sesion,
    }


def recuperar_pendiente(
    usuario: Usuario,
    jornada: int,
    datos: OperacionVentanilla,
    tipo: Tipo,
    cajero: int,
    agencia: str,
) -> None:
    from app.modules.aprobaciones.router import servicio

    with servicio().seguridad.connect() as seg:
        fila = (
            seg.execute(
                text("""
                SELECT IdSolicitud,IdObjetivo,IdAgencia,Contenido,HashContenido,SolicitadoPor
                FROM Seguridad.SolicitudAprobacion
                WHERE IdOrganizacion=:org AND CodigoTransaccion=:codigo
                  AND TipoObjetivo=:tipo AND RIGHT(IdObjetivo,12)=:clave AND EnCurso=1
                """),
                {
                    "org": usuario.id_organizacion,
                    "codigo": CODIGO,
                    "tipo": TIPO_OBJETIVO,
                    "clave": datos.registro_unico,
                },
            )
            .mappings()
            .first()
        )
    if fila is None:
        return
    cambio = verificar(fila["Contenido"], bytes(fila["HashContenido"]))["cambio"]
    actual = _contenido(usuario, datos, tipo, cajero, "")
    if (
        fila["IdObjetivo"] != _objetivo(jornada, datos)
        or fila["IdAgencia"].strip() != agencia
        or fila["SolicitadoPor"] != usuario.id_usuario
        or any(
            cambio[k] != actual[k]
            for k in ("peticion", "tipo", "organizacion", "cajero")
        )
    ):
        raise problema(
            409, "REGISTRO_UNICO_REUTILIZADO", "La clave ya se uso en otra operacion."
        )
    raise Pendiente(fila["IdSolicitud"])


def solicitar(
    conn: Connection,
    usuario: Usuario,
    jornada: int,
    datos: OperacionVentanilla,
    tipo: Tipo,
    cajero: int,
    agencia: str,
    fecha: date,
    ip: str,
) -> NoReturn:
    from app.modules.aprobaciones.router import actual, servicio

    actor = actual(usuario)
    if actor.id_interno != cajero:
        raise problema(
            403, "SIN_PERMISO", "No se pudo verificar al cajero solicitante."
        )
    id_solicitud = servicio().solicitar(
        actor,
        CODIGO,
        Objetivo(TIPO_OBJETIVO, _objetivo(jornada, datos), agencia),
        _contenido(usuario, datos, tipo, cajero, ip),
        fecha,
        ContextoAuditoria(usuario.id_sesion, ip, canal="VENT", agencia_actor=agencia),
        conexion_objetivo=conn,
    )
    # The request has its own E0-08 commit. Roll back any tentative account activation.
    raise Pendiente(id_solicitud)


def verificar_sin_pendientes(organizacion: str, jornada: int) -> None:
    from app.modules.aprobaciones.router import servicio

    with servicio().seguridad.connect() as seg:
        existe = seg.execute(
            text("""
            SELECT TOP (1) 1 FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion=:org AND CodigoTransaccion=:codigo AND TipoObjetivo=:tipo
              AND IdObjetivo LIKE :jornada AND EnCurso=1
        """),
            {
                "org": organizacion,
                "codigo": CODIGO,
                "tipo": TIPO_OBJETIVO,
                "jornada": f"{jornada}:%",
            },
        ).scalar()
    if existe is not None:
        raise problema(
            409,
            "SOLICITUDES_PENDIENTES",
            "La jornada tiene solicitudes monetarias pendientes.",
        )


class Monetaria:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        # E0-08 verifies the frozen content. Cash, account and policies are checked at execution.
        return objetivo.id

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        peticion = contenido["peticion"]
        despues = {
            "tipo": contenido["tipo"],
            "idCuenta": peticion["id_cuenta"],
            "monto": peticion["monto"],
            "idJornada": int(objetivo.id.split(":", 1)[0]),
        }
        return Plan(contenido, {}, despues, self.version(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.caja.service import operacion_ventanilla
        from app.modules.transacciones.contabilidad_ventanilla import (
            dependencias_deposito,
            dependencias_retiro,
        )
        from app.modules.transacciones.dependencias import DependenciasNoConfiguradas

        tipo: Tipo = contenido["tipo"]
        retiro = tipo == "Retiro"
        modelo = RetiroVentanilla if retiro else OperacionVentanilla
        datos = modelo.model_validate(contenido["peticion"])
        actor = identidad.vigente(solicitante, contenido["organizacion"])
        actor.alcance(objetivo.agencia)
        if objetivo.agencia is None or actor.id_interno != contenido["cajero"]:
            raise problema(
                403, "SIN_PERMISO", "El cajero solicitante ya no esta autorizado."
            )
        jornada = int(objetivo.id.split(":", 1)[0])
        usuario = Usuario(
            actor.sujeto,
            contenido["sesion"],
            actor.organizacion,
            actor.nombre or "",
            "",
            actor.roles,
            tuple(actor.permisos),
            objetivo.agencia,
            actor.id_interno,
            id_agencias=actor.agencias,
        )
        fabrica = dependencias_retiro if retiro else dependencias_deposito
        operacion_ventanilla(
            conn,
            usuario,
            actor.id_interno,
            jornada,
            datos,
            contenido["ip"],
            fabrica(DependenciasNoConfiguradas()),
            tipo,
            id_solicitud_aprobada=id_solicitud,
        )


OPERACION = Operacion(
    CODIGO,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"CAJERO"}),
    "caja:aprobar-monetaria",
    Monetaria(),
    solicitud_directa=False,
    aplicar_diferido=True,
)
