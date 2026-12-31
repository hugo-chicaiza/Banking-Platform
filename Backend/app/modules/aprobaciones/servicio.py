"""Doble autorizacion persistida y ejecucion con comprobante transaccional."""

import json
import logging
import re
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date
from hmac import compare_digest
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import Connection, Engine, bindparam
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.modules.aprobaciones import encargos, identidad
from app.modules.aprobaciones import repositorio as repo
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.aprobaciones.congelacion import congelar, verificar
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import (
    ACCESO_PERSONAL,
    CorrelacionSolicitud,
    Objetivo,
    Operacion,
    Registro,
)
from app.modules.parametros.service import hoy as hoy_ecuador

logger = logging.getLogger(__name__)

RECUPERACION = "APROBACION_PENDIENTE_RECUPERACION"
FALLO_BD = "FALLO_TRANSITORIO_BD"
# Un 4xx de estos estados es un rechazo de negocio del objetivo; los demas (401,
# 408, 423, 429, 5xx) y los errores SQL se tratan como transitorios.
_ESTADOS_DEFINITIVOS = frozenset({400, 403, 404, 409, 422})
# Rechazos que no prueban que la operacion no se aplico: nunca cierran como Fallida.
_INCIERTOS = frozenset({"CONTENIDO_ALTERADO"})
_CODIGO = re.compile(r"[A-Z0-9_]{1,60}")
# No pasan por reemplazo: el corte E2-01 es de Matriz y revalida a su aprobador, el
# alta de encargos no se encadena. Administrador y Directorio exigen decisión directa.
NO_DELEGABLES = frozenset(
    {
        "CON-CORTE-E201",
        "ORG-ENCARGO",
        "SEG-ADMIN-ROL",
        "SEG-ADMIN-ALTA",
        *ACCESO_PERSONAL,
    }
)


@dataclass(frozen=True)
class Delegacion:
    """El reemplazo decide con su identidad; el acceso es el del delegante."""

    id_encargo: int
    delegante: Actor
    # Quienes registraron y aprobaron el encargo
    autores: frozenset[int]
    hasta: date | None = None

    def constancia(self) -> dict[str, Any]:
        return {"idEncargo": self.id_encargo, "enNombreDe": self.delegante.sujeto}


def _delegacion(encargo: encargos.Encargo, delegante: Actor) -> Delegacion:
    autores = frozenset({encargo.creado_por, encargo.aprobado_por})
    return Delegacion(encargo.id_encargo, delegante, autores, encargo.hasta)


def delegable(operacion: Operacion) -> bool:
    return not operacion.solo_plataforma and operacion.codigo not in NO_DELEGABLES


def _cubre(actor: Actor, operacion: Operacion, agencia: str | None) -> bool:
    if agencia is None:
        return not operacion.agencia_asignada
    if operacion.agencia_asignada:
        return agencia in actor.agencias
    return actor.global_admin or agencia in actor.agencias


def causa(error: HTTPException) -> tuple[str, str | None]:
    """Codigo y mensaje fijo del rechazo; nunca texto libre ni datos de la peticion."""
    detalle: Any = error.detail
    if not isinstance(detalle, dict):
        return "APLICACION_RECHAZADA", None
    datos = cast(dict[str, Any], detalle)
    codigo = str(datos.get("code") or "")
    mensaje = datos.get("message")
    if not _CODIGO.fullmatch(codigo):
        return "APLICACION_RECHAZADA", None
    return codigo, mensaje[:300] if isinstance(mensaje, str) and mensaje else None


def es_definitivo(operacion: Operacion, error: HTTPException) -> bool:
    codigo, _ = causa(error)
    return (
        error.status_code in _ESTADOS_DEFINITIVOS
        and codigo not in _INCIERTOS
        and codigo not in operacion.rechazos_transitorios
    )


class Servicio:
    def __init__(
        self,
        seguridad: Engine,
        cooperativa: Engine,
        registro: Registro,
        resolver: Callable[[str, str], Actor] = identidad.vigente,
        reloj: Callable[[], date] = hoy_ecuador,
    ):
        self.seguridad = seguridad
        self.cooperativa = cooperativa
        self.registro = registro
        self.identidad_vigente = resolver
        self.reloj = reloj

    def delegaciones(
        self, actor: Actor, *, tolerante: bool = False
    ) -> list[Delegacion]:
        """Encargos vigentes hoy a favor del actor, con el delegante revalidado.

        `tolerante` (lecturas): si no se puede verificar a un delegante, su encargo
        no cuenta y el actor conserva su propia bandeja. Al decidir, se informa.
        """
        # Separación de funciones: quien audita no decide por otro
        if "AUDITOR" in actor.roles:
            return []
        resultado = []
        for encargo in encargos.vigentes(
            self.seguridad, actor.id_interno, self.reloj()
        ):
            try:
                delegante = self.identidad_vigente(
                    encargo.sujeto_delegante, actor.organizacion
                )
            except HTTPException as error:
                omitidos = (403, 404, 503) if tolerante else (403, 404)
                if error.status_code not in omitidos:
                    raise
                continue
            resultado.append(_delegacion(encargo, delegante))
        return resultado

    @staticmethod
    def delegacion_para(
        delegaciones: list[Delegacion],
        actor: Actor,
        operacion: Operacion,
        fila: dict[str, Any],
    ) -> Delegacion | None:
        """El primer encargo que permite decidir esta solicitud. Nunca la propia,
        la del delegante ni la de quien registró o aprobó el encargo, y solo
        dentro de las agencias de ambos."""
        if not delegable(operacion):
            return None
        agencia = fila["IdAgencia"]
        if not _cubre(actor, operacion, agencia):
            return None
        for delegacion in delegaciones:
            delegante = delegacion.delegante
            if (
                delegante.sujeto != fila["SolicitadoPor"]
                and delegante.id_interno != fila["IdInternoSolicitante"]
                and fila["IdInternoSolicitante"] not in delegacion.autores
                and _cubre(delegante, operacion, agencia)
                and operacion.permite_aprobar(delegante)
            ):
                return delegacion
        return None

    def _autorizar_decision(
        self,
        actor: Actor,
        operacion: Operacion,
        fila: dict[str, Any],
        mensaje: str,
    ) -> Delegacion | None:
        """None: acceso propio. 403 si no lo tiene ni por un encargo vigente."""
        if operacion.permite_aprobar(actor):
            if not operacion.permite_intervenir(actor, fila.get("IdObjetivo")):
                raise problema(
                    403,
                    "AUTOGESTION_NO_PERMITIDA",
                    "No puede decidir sobre su propio acceso.",
                )
            return None
        if operacion.codigo in ACCESO_PERSONAL:
            raise problema(403, "SIN_PERMISO", mensaje)
        delegacion = self.delegacion_para(
            self.delegaciones(actor), actor, operacion, fila
        )
        if delegacion is None:
            raise problema(403, "SIN_PERMISO", mensaje)
        # Las segundas personas del objetivo valen también para el delegante, antes
        # de registrar la decisión
        if operacion.validar_aprobador is not None:
            operacion.validar_aprobador(
                self._objetivo(fila), delegacion.delegante.id_interno
            )
        return delegacion

    def _confirmar_delegacion(self, conn, delegacion: Delegacion | None) -> None:
        """Revocado o vencido entre la comprobación y el registro: no decide."""
        if delegacion is not None and not encargos.sigue_vigente(
            conn, delegacion.id_encargo, self.reloj()
        ):
            raise problema(403, "SIN_PERMISO", "El encargo ya no está vigente.")

    @staticmethod
    def _anotar_encargo(conn, id_: int, delegacion: Delegacion | None) -> None:
        if delegacion is not None:
            conn.execute(
                repo.consulta(
                    "UPDATE Seguridad.SolicitudAprobacion SET IdEncargo=:encargo WHERE IdSolicitud=:id"
                ),
                {"encargo": delegacion.id_encargo, "id": id_},
            )

    def _resolutor_delegado(
        self, resolutor: Actor, operacion: Operacion, fila: dict[str, Any]
    ) -> bool:
        """Para terminar de aplicar una decisión tomada con un encargo entonces
        vigente: se revalida al delegante, no la fecha."""
        id_encargo = fila.get("IdEncargo")
        if id_encargo is None:
            return False
        encargo = encargos.delegante_de_decision(
            self.seguridad, id_encargo, resolutor.id_interno
        )
        if encargo is None:
            return False
        delegante = self.identidad_vigente(
            encargo.sujeto_delegante, fila["IdOrganizacion"]
        )
        return (
            self.delegacion_para(
                [_delegacion(encargo, delegante)], resolutor, operacion, fila
            )
            is not None
        )

    @staticmethod
    def alcance(actor: Actor, operacion: Operacion, agencia: str | None) -> None:
        actor.alcance(agencia)
        if operacion.agencia_asignada and agencia not in actor.agencias:
            raise problema(
                403, "SIN_PERMISO", "La operación exige una agencia asignada."
            )

    @staticmethod
    def puede_solicitar(actor: Actor, operacion: Operacion, objetivo: Objetivo) -> None:
        Servicio.alcance(actor, operacion, objetivo.agencia)
        if not operacion.permite_intervenir(actor, objetivo.id):
            raise problema(
                403, "SIN_PERMISO", "Se requiere otro administrador con alcance global."
            )
        if (
            operacion.permiso_ejecucion
            and operacion.permiso_ejecucion not in actor.permisos
        ):
            raise problema(
                403,
                "SIN_PERMISO",
                "Falta el permiso efectivo para solicitar esta operacion.",
            )
        if not set(actor.roles) & operacion.roles_ejecucion:
            raise problema(
                403, "SIN_PERMISO", "Falta el acceso de ejecucion de la operacion."
            )

    def _motor(self, operacion: Operacion) -> Engine:
        if operacion.motor_privado:
            return operacion.motor_privado()
        return self.seguridad if operacion.base == "seguridad" else self.cooperativa

    @staticmethod
    def _objetivo(fila: dict[str, Any]) -> Objetivo:
        return Objetivo(fila["TipoObjetivo"], fila["IdObjetivo"], fila["IdAgencia"])

    def _catalogo(self, conn, operacion: Operacion) -> None:
        fila = (
            conn.execute(
                repo.consulta(
                    "SELECT * FROM Seguridad.TransaccionesInterfaz WITH(UPDLOCK,HOLDLOCK) WHERE CodigoTransaccion=:codigo AND Estado='A'"
                ),
                {"codigo": operacion.codigo},
            )
            .mappings()
            .first()
        )
        if (
            fila is None
            or fila["BaseObjetivo"] != operacion.base
            or fila["PermisoAprobacion"] != operacion.permiso_aprobacion
            or set(json.loads(fila["RolesEjecucion"])) != operacion.roles_ejecucion
        ):
            raise problema(
                503,
                "OPERACION_NO_CONFIGURADA",
                "La configuracion de la operacion requiere revision.",
            )

    def solicitar(
        self,
        actor: Actor,
        codigo: str,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        hoy: date,
        contexto: ContextoAuditoria,
        *,
        conexion_objetivo: Connection | None = None,
        correlacion: CorrelacionSolicitud | None = None,
    ) -> int:
        operacion = self.registro.obtener(codigo, objetivo.tipo)
        self.puede_solicitar(actor, operacion, objetivo)
        if operacion.solicitud_correlacionada != (correlacion is not None):
            raise problema(
                409,
                "CORRELACION_INVALIDA",
                "La operación requiere su circuito de solicitud.",
            )
        with self.seguridad.begin() as seg:
            if correlacion is not None:
                existente = correlacion.recuperar(seg)
                if existente is not None:
                    return existente
            self._catalogo(seg, operacion)
            if operacion.aplicar_diferido and not operacion.motor_privado:
                operacion.manejador.version(seg, objetivo)
            codigos = sorted(operacion.codigos_excluyentes | {codigo})
            existe = seg.execute(
                repo.consulta("""SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion WITH(UPDLOCK,HOLDLOCK)
                WHERE IdOrganizacion=:org AND CodigoTransaccion IN :codigos AND TipoObjetivo=:tipo AND IdObjetivo=:objetivo
                AND (IdAgencia=:agencia OR (IdAgencia IS NULL AND :agencia IS NULL)) AND (EnCurso=1 OR :unica=1)""").bindparams(
                    bindparam("codigos", expanding=True)
                ),
                {
                    "org": actor.organizacion,
                    "codigos": codigos,
                    "tipo": objetivo.tipo,
                    "objetivo": objetivo.id,
                    "agencia": objetivo.agencia,
                    "unica": operacion.solicitud_unica,
                },
            ).scalar()
            if existe is not None:
                raise problema(
                    409,
                    "SOLICITUD_YA_PENDIENTE",
                    "Ya existe una solicitud en curso para ese objetivo.",
                )
            if operacion.base == "seguridad":
                plan = operacion.manejador.preparar(seg, objetivo, contenido, hoy)
            elif conexion_objetivo is not None:
                plan = operacion.manejador.preparar(
                    conexion_objetivo, objetivo, contenido, hoy
                )
            else:
                with self._motor(operacion).begin() as coop:
                    plan = operacion.manejador.preparar(coop, objetivo, contenido, hoy)
            congelado = congelar(
                {
                    "cambio": plan.contenido,
                    "antes": plan.antes,
                    "despues": plan.despues,
                    "version": plan.version,
                }
            )
            id_ = int(
                seg.execute(
                    repo.consulta("""INSERT Seguridad.SolicitudAprobacion
                (IdOrganizacion,CodigoTransaccion,TipoObjetivo,IdObjetivo,IdAgencia,Contenido,HashContenido,Antes,Despues,VersionObjetivo,SolicitadoPor,NombreSolicitante,IdInternoSolicitante)
                OUTPUT inserted.IdSolicitud VALUES(:org,:codigo,:tipo,:objetivo,:agencia,:contenido,:hash,:antes,:despues,:version,:actor,:nombre,:interno)"""),
                    {
                        "org": actor.organizacion,
                        "codigo": codigo,
                        "tipo": objetivo.tipo,
                        "objetivo": objetivo.id,
                        "agencia": objetivo.agencia,
                        "contenido": congelado.texto,
                        "hash": congelado.huella,
                        "antes": json.dumps(plan.antes, ensure_ascii=False),
                        "despues": json.dumps(plan.despues, ensure_ascii=False),
                        "version": plan.version,
                        "actor": actor.sujeto,
                        "nombre": actor.nombre,
                        "interno": actor.id_interno,
                    },
                ).scalar_one()
            )
            if correlacion is not None:
                correlacion.vincular(seg, id_)
            repo.evento(
                seg,
                id_,
                None,
                "Pendiente",
                actor.sujeto,
                actor.nombre,
                actor.id_interno,
            )
            encolar(seg, "APR_SOLICITUD_CREADA", actor, id_, objetivo.agencia, contexto)
            if operacion.evento_solicitud is not None:
                encolar(
                    seg,
                    operacion.evento_solicitud,
                    actor,
                    id_,
                    objetivo.agencia,
                    contexto,
                    tabla=operacion.tabla_auditada or "Seguridad.SolicitudAprobacion",
                    objetivo=objetivo.id if operacion.tabla_auditada else None,
                )
        return id_

    def _intento_propio(
        self, actor: Actor, id_: int, contexto: ContextoAuditoria
    ) -> None:
        with self.seguridad.begin() as seg:
            fila = repo.obtener(seg, id_, actor.organizacion)
            encolar(
                seg,
                "APR_AUTOAPROBACION_INTENTO",
                actor,
                id_,
                fila["IdAgencia"],
                contexto,
                resultado="Fallido",
            )

    def aprobar(
        self,
        actor: Actor,
        id_: int,
        comentario: str | None,
        contexto: ContextoAuditoria,
        *,
        hash_plan: str | None = None,
    ) -> dict[str, Any]:
        with self.seguridad.connect() as seg:
            fila = repo.obtener(seg, id_, actor.organizacion)
        actor.alcance(fila["IdAgencia"])
        if (
            actor.sujeto == fila["SolicitadoPor"]
            or actor.id_interno == fila["IdInternoSolicitante"]
        ):
            self._intento_propio(actor, id_, contexto)
            raise problema(
                403, "APROBADOR_ES_SOLICITANTE", "Debe aprobar otra persona."
            )
        operacion = self.registro.obtener(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
        self.alcance(actor, operacion, fila["IdAgencia"])
        delegacion = self._autorizar_decision(
            actor, operacion, fila, "Falta el permiso efectivo de aprobacion."
        )
        if operacion.validar_aprobador is not None:
            operacion.validar_aprobador(self._objetivo(fila), actor.id_interno)
        constancia = delegacion.constancia() if delegacion else {}
        try:
            solicitante = self.identidad_vigente(
                fila["SolicitadoPor"], actor.organizacion
            )
            self.puede_solicitar(solicitante, operacion, self._objetivo(fila))
            if (
                operacion.codigo in ACCESO_PERSONAL
                and solicitante.id_interno != fila["IdInternoSolicitante"]
            ):
                raise problema(
                    409, "VINCULO_CAMBIO", "Cambió el vínculo del solicitante."
                )
        except HTTPException as error:
            if error.status_code not in (403, 404):
                raise
            if not operacion.cancelar_por_revocacion:
                raise problema(
                    409,
                    "SOLICITANTE_SIN_PERMISO",
                    "El solicitante perdió acceso. Revise la solicitud o rechácela con un motivo.",
                ) from None
            self.cancelar_sistema(
                id_, actor.organizacion, "SOLICITANTE_SIN_PERMISO", contexto
            )
            raise problema(
                409,
                "SOLICITANTE_SIN_PERMISO",
                "La solicitud se cancelo por perdida de acceso del solicitante.",
            ) from None
        with self.seguridad.begin() as seg:
            self._catalogo(seg, operacion)
            fila = repo.obtener(seg, id_, actor.organizacion, True)
            repo.pendiente(fila)
            congelado = verificar(fila["Contenido"], bytes(fila["HashContenido"]))
            if operacion.comparacion_completa and not operacion.comparacion_completa(
                congelado
            ):
                raise problema(
                    409,
                    "COMPARACION_INCOMPLETA",
                    "Falta información para aprobar. Rechace o cancele la solicitud según sus permisos.",
                )
            if operacion.codigo == "CON-CORTE-E201":
                if not comentario or not comentario.strip() or not hash_plan:
                    raise problema(
                        422,
                        "REVISION_REQUERIDA",
                        "Confirme el hash y el motivo de la aprobación.",
                    )
                if not compare_digest(
                    hash_plan.upper(), congelado["cambio"]["hashPlan"]
                ):
                    raise problema(
                        409, "PLAN_NO_APROBABLE", "El hash no coincide con el plan."
                    )
                if solicitante.id_interno != fila["IdInternoSolicitante"]:
                    raise problema(
                        409, "VINCULO_CAMBIO", "Cambió la identidad del preparador."
                    )
            elif hash_plan is not None:
                raise problema(
                    422, "HASH_INESPERADO", "La operación no admite hashPlan."
                )
            self._confirmar_delegacion(seg, delegacion)
            seg.execute(
                repo.consulta("""UPDATE Seguridad.SolicitudAprobacion SET Estado='Aprobada',ResueltoPor=:actor,
                NombreResolutor=:nombre,IdInternoResolutor=:interno,FechaResolucion=SYSUTCDATETIME(),Comentario=:comentario
                WHERE IdSolicitud=:id AND Estado='Pendiente'"""),
                {
                    "id": id_,
                    "actor": actor.sujeto,
                    "nombre": actor.nombre,
                    "interno": actor.id_interno,
                    "comentario": comentario,
                },
            )
            self._anotar_encargo(seg, id_, delegacion)
            repo.evento(
                seg,
                id_,
                "Pendiente",
                "Aprobada",
                actor.sujeto,
                actor.nombre,
                actor.id_interno,
                comentario,
            )
            encolar(
                seg,
                "APR_SOLICITUD_RESUELTA",
                actor,
                id_,
                fila["IdAgencia"],
                contexto,
                {
                    "solicitante": fila["SolicitadoPor"],
                    "estado": "Aprobada",
                    "idSolicitud": id_,
                    **({"hashPlan": hash_plan.upper()} if hash_plan else {}),
                    **constancia,
                },
            )
            if operacion.base == "seguridad" and not operacion.aplicar_diferido:
                self._aplicar(seg, fila, operacion, actor, contexto)
                self._terminar(seg, fila, actor, contexto)
                return {"idSolicitud": id_, "estado": "Ejecutada"}
        return self.ejecutar(id_, actor.organizacion, actor, contexto)

    @staticmethod
    def _bloquear(conn, fila: dict[str, Any]) -> None:
        lock = conn.execute(
            repo.consulta("""DECLARE @resultado int;
            EXEC @resultado=sys.sp_getapplock @Resource=:recurso,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=15000;
            SELECT @resultado"""),
            {
                "recurso": "APR:"
                + fila["IdOrganizacion"]
                + ":"
                + str(fila["IdSolicitud"])
            },
        ).scalar_one()
        if lock < 0:
            raise problema(
                503, "APROBACION_OCUPADA", "La solicitud esta siendo recuperada."
            )

    @staticmethod
    def _comprobante(
        conn: Connection, fila: dict[str, Any], operacion: Operacion
    ) -> bytes | None:
        if operacion.comprobante is not None:
            return operacion.comprobante(conn, fila)
        comprobante = conn.execute(
            repo.consulta(
                "SELECT HashContenido FROM Seguridad.AprobacionAplicada WHERE IdOrganizacion=:org AND IdSolicitud=:id"
            ),
            {"org": fila["IdOrganizacion"], "id": fila["IdSolicitud"]},
        ).scalar()
        return None if comprobante is None else bytes(comprobante)

    def _estado_vigente(self, conn, fila: dict[str, Any], operacion: Operacion) -> None:
        """Bajo el bloqueo de aplicacion: una solicitud cerrada en paralelo no se aplica."""
        if operacion.base == "seguridad":
            actual = repo.obtener(conn, fila["IdSolicitud"], fila["IdOrganizacion"])
        else:
            with self.seguridad.connect() as seg:
                actual = repo.obtener(seg, fila["IdSolicitud"], fila["IdOrganizacion"])
        if actual["Estado"] != "Aprobada":
            raise problema(
                409,
                "SOLICITUD_NO_PENDIENTE",
                "La solicitud no esta pendiente de aplicacion.",
            )

    def _aplicar(
        self,
        conn,
        fila: dict[str, Any],
        operacion: Operacion,
        actor: Actor | None,
        contexto: ContextoAuditoria,
    ) -> None:
        self._bloquear(conn, fila)
        contenido = verificar(fila["Contenido"], bytes(fila["HashContenido"]))
        comprobante = self._comprobante(conn, fila, operacion)
        if comprobante is not None:
            if not compare_digest(comprobante, bytes(fila["HashContenido"])):
                raise problema(
                    409,
                    "CONTENIDO_ALTERADO",
                    "El comprobante no coincide con la solicitud.",
                )
            return
        self._estado_vigente(conn, fila, operacion)
        objetivo = self._objetivo(fila)
        if operacion.aplicar_diferido:
            solicitante = self.identidad_vigente(
                fila["SolicitadoPor"], fila["IdOrganizacion"]
            )
            resolutor = self.identidad_vigente(
                fila["ResueltoPor"], fila["IdOrganizacion"]
            )
            self.puede_solicitar(solicitante, operacion, objetivo)
            self.alcance(resolutor, operacion, objetivo.agencia)
            if (
                resolutor.sujeto == solicitante.sujeto
                or resolutor.id_interno == solicitante.id_interno
                or not (
                    operacion.permite_aprobar(resolutor)
                    or self._resolutor_delegado(resolutor, operacion, fila)
                )
            ):
                raise problema(
                    403, "SIN_PERMISO", "La aprobación ya no está autorizada."
                )
            if operacion.validar_aprobador is not None:
                operacion.validar_aprobador(objetivo, resolutor.id_interno)
            if operacion.aplicar_con_decision is not None:
                if (
                    solicitante.id_interno != fila["IdInternoSolicitante"]
                    or resolutor.id_interno != fila["IdInternoResolutor"]
                    or fila["VersionObjetivo"] != contenido["version"]
                ):
                    raise problema(
                        409,
                        "VINCULO_CAMBIO",
                        "La decisión ya no corresponde a las identidades o versión originales.",
                    )
                operacion.aplicar_con_decision(conn, fila, contenido["cambio"])
                if self._comprobante(conn, fila, operacion) != bytes(
                    fila["HashContenido"]
                ):
                    raise problema(
                        503, "SIN_COMPROBANTE", "Falta el comprobante del corte."
                    )
                return
        if operacion.manejador.version(conn, objetivo) != fila["VersionObjetivo"]:
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "El objetivo cambio desde la solicitud.",
            )
        if operacion.aplicar_con_aprobador is not None:
            if actor is None or actor.id_interno != fila["IdInternoResolutor"]:
                raise RuntimeError("No se pudo acreditar al aprobador de la operacion.")
            operacion.aplicar_con_aprobador(conn, objetivo, actor.id_interno)
        else:
            operacion.manejador.aplicar(
                conn,
                objetivo,
                contenido["cambio"],
                fila["SolicitadoPor"],
                fila["IdSolicitud"],
            )
        conn.execute(
            repo.consulta(
                "INSERT Seguridad.AprobacionAplicada(IdOrganizacion,IdSolicitud,HashContenido,CodigoTransaccion) VALUES(:org,:id,:hash,:codigo)"
            ),
            {
                "org": fila["IdOrganizacion"],
                "id": fila["IdSolicitud"],
                "hash": fila["HashContenido"],
                "codigo": fila["CodigoTransaccion"],
            },
        )
        encolar(
            conn,
            operacion.evento_ejecucion(contenido["cambio"])
            if callable(operacion.evento_ejecucion)
            else operacion.evento_ejecucion,
            actor,
            fila["IdSolicitud"],
            fila["IdAgencia"],
            contexto,
            {
                "solicitante": fila["SolicitadoPor"],
                "aprobador": actor.sujeto if actor else fila["ResueltoPor"],
                "antes": contenido["antes"],
                "despues": contenido["despues"],
                **(
                    {"motivo": contenido["cambio"].get("motivo")}
                    if operacion.tabla_auditada
                    else {}
                ),
            },
            tabla=operacion.tabla_auditada or "Seguridad.SolicitudAprobacion",
            objetivo=objetivo.id if operacion.tabla_auditada else None,
        )

    @staticmethod
    def _terminar(
        seg, fila: dict[str, Any], actor: Actor | None, contexto: ContextoAuditoria
    ) -> None:
        seg.execute(
            repo.consulta(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Ejecutada',EnCurso=0,CodigoError=NULL WHERE IdSolicitud=:id AND Estado='Aprobada'"
            ),
            {"id": fila["IdSolicitud"]},
        )
        repo.evento(
            seg,
            fila["IdSolicitud"],
            "Aprobada",
            "Ejecutada",
            actor.sujeto if actor else None,
            actor.nombre if actor else None,
            actor.id_interno if actor else None,
        )
        encolar(
            seg,
            "APR_SOLICITUD_RESUELTA",
            actor,
            fila["IdSolicitud"],
            fila["IdAgencia"],
            contexto,
            {"estado": "Ejecutada"},
        )

    def _evidencia_aprobacion(
        self, fila: dict[str, Any], contexto: ContextoAuditoria
    ) -> tuple[Actor, ContextoAuditoria]:
        with self.seguridad.connect() as seg:
            registro = seg.execute(
                repo.consulta("""SELECT TOP(1) Contenido FROM Auditoria.EventoPendiente
                    WHERE CodigoEvento='APR_SOLICITUD_RESUELTA'
                    AND JSON_VALUE(Contenido,'$.idObjetivo')=:id
                    AND JSON_VALUE(Contenido,'$.organizacion')=:org
                    AND JSON_VALUE(Contenido,'$.sujeto')=:aprobador
                    AND JSON_VALUE(Contenido,'$.cambios.estado')='Aprobada'
                    ORDER BY FechaCreacionUTC"""),
                {
                    "id": str(fila["IdSolicitud"]),
                    "org": fila["IdOrganizacion"],
                    "aprobador": fila["ResueltoPor"],
                },
            ).scalar()
        if registro is None:
            raise problema(
                503, "APROBACION_SIN_EVIDENCIA", "Falta la evidencia del aprobador."
            )
        evidencia = json.loads(registro)
        actor = Actor(
            fila["ResueltoPor"],
            fila["IdOrganizacion"],
            fila["NombreResolutor"],
            fila["IdInternoResolutor"],
            tuple(evidencia["roles"]),
            frozenset(),
            (),
        )
        return actor, replace(
            contexto,
            sesion=evidencia["sesion"],
            origen=evidencia["origen"],
            correlacion=evidencia["correlacion"],
            agencia_actor=evidencia.get("agenciaActor"),
        )

    def ejecutar(
        self, id_: int, org: str, actor: Actor | None, contexto: ContextoAuditoria
    ) -> dict[str, Any]:
        with self.seguridad.connect() as seg:
            fila = repo.obtener(seg, id_, org)
        if fila["Estado"] == "Ejecutada":
            return {"idSolicitud": id_, "estado": "Ejecutada"}
        if fila["Estado"] != "Aprobada":
            raise problema(
                409,
                "SOLICITUD_NO_PENDIENTE",
                "La solicitud no esta pendiente de aplicacion.",
            )
        operacion = self.registro.obtener(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
        try:
            if actor is None and operacion.tabla_auditada:
                actor, contexto = self._evidencia_aprobacion(fila, contexto)
            contexto_externo = operacion.contexto_aplicacion or nullcontext
            with contexto_externo(), self._motor(operacion).begin() as conn:
                self._aplicar(conn, fila, operacion, actor, contexto)
        except HTTPException as error:
            if not es_definitivo(operacion, error):
                self._registrar_intento(id_, org, causa(error)[0])
                if operacion.aplicar_diferido:
                    raise problema(
                        503,
                        RECUPERACION,
                        "La solicitud aprobada requiere conciliación antes de cerrarse.",
                    ) from None
                raise
            codigo, motivo = causa(error)
            try:
                resultado = self._cerrar_sin_efecto(
                    fila, operacion, codigo, motivo, actor, contexto, "Automatica"
                )
            except SQLAlchemyError:
                resultado = "Incierta"
            if resultado in ("Fallida", "Cerrada"):
                raise
            if resultado == "Incierta":
                self._registrar_intento(id_, org, codigo)
                raise problema(
                    503,
                    RECUPERACION,
                    "No se pudo confirmar que la operacion no se aplico; no la vuelva a crear.",
                ) from None
            # Aplicada: otro proceso dejo el comprobante; solo falta cerrar la solicitud.
        except SQLAlchemyError:
            self._registrar_intento(id_, org, FALLO_BD)
            raise problema(
                503,
                RECUPERACION,
                "La solicitud aprobada requiere recuperacion; no la vuelva a crear.",
            ) from None
        try:
            with self.seguridad.begin() as seg:
                actual = repo.obtener(seg, id_, org, True)
                if actual["Estado"] == "Aprobada":
                    self._terminar(seg, actual, actor, contexto)
        except SQLAlchemyError:
            raise problema(
                503,
                RECUPERACION,
                "La operacion tiene comprobante; falta confirmar su cierre. No cree otra solicitud.",
            ) from None
        return {"idSolicitud": id_, "estado": "Ejecutada"}

    def _registrar_intento(self, id_: int, org: str, codigo: str) -> None:
        """Cuenta el intento fallido y conserva el codigo real de la causa."""
        try:
            with self.seguridad.begin() as seg:
                seg.execute(
                    repo.consulta("""
                        UPDATE Seguridad.SolicitudAprobacion
                        SET Intentos=Intentos+1,CodigoError=:error
                        WHERE IdSolicitud=:id AND IdOrganizacion=:org AND Estado='Aprobada'
                    """),
                    {"id": id_, "org": org, "error": codigo},
                )
        except SQLAlchemyError:
            # Sin SeguridadDB tampoco hay recuperacion: el siguiente ciclo lo reintenta.
            logger.warning("No se pudo registrar el intento de la solicitud %s", id_)

    def _cerrar_sin_efecto(
        self,
        fila: dict[str, Any],
        operacion: Operacion,
        codigo: str,
        motivo: str | None,
        actor: Actor | None,
        contexto: ContextoAuditoria,
        resolucion: str,
        delegacion: Delegacion | None = None,
    ) -> str:
        """Fallida solo si, bajo el bloqueo de aplicacion, no hay comprobante ni efecto.

        Devuelve Fallida, Cerrada (otro proceso ya la cerro), Aplicada (existe el
        comprobante) o Incierta (no se pudo confirmar la ausencia del efecto externo).
        """
        objetivo = self._objetivo(fila)
        contenido = verificar(fila["Contenido"], bytes(fila["HashContenido"]))
        with self._motor(operacion).begin() as conn:
            self._bloquear(conn, fila)
            comprobante = self._comprobante(conn, fila, operacion)
            if comprobante is not None:
                if operacion.comprobante is not None and not compare_digest(
                    comprobante, bytes(fila["HashContenido"])
                ):
                    return "Incierta"
                return "Aplicada"
            if operacion.confirmar_sin_efecto is not None:
                try:
                    confirmado = operacion.confirmar_sin_efecto(
                        conn, objetivo, contenido["cambio"]
                    )
                except HTTPException:
                    confirmado = False
                if not confirmado:
                    return "Incierta"
            if operacion.base == "seguridad":
                self._confirmar_delegacion(conn, delegacion)
                return self._marcar_fallida(
                    conn,
                    fila,
                    codigo,
                    motivo,
                    actor,
                    contexto,
                    resolucion,
                    delegacion,
                )
            # El cierre se confirma en SeguridadDB antes de soltar el bloqueo de la
            # base destino: ningun proceso puede aplicar una solicitud ya Fallida.
            with self.seguridad.begin() as seg:
                self._confirmar_delegacion(seg, delegacion)
                return self._marcar_fallida(
                    seg,
                    fila,
                    codigo,
                    motivo,
                    actor,
                    contexto,
                    resolucion,
                    delegacion,
                )

    @staticmethod
    def _marcar_fallida(
        seg,
        fila: dict[str, Any],
        codigo: str,
        motivo: str | None,
        actor: Actor | None,
        contexto: ContextoAuditoria,
        resolucion: str,
        delegacion: Delegacion | None = None,
    ) -> str:
        id_ = fila["IdSolicitud"]
        actual = repo.obtener(seg, id_, fila["IdOrganizacion"], True)
        if actual["Estado"] != "Aprobada":
            return "Cerrada"
        seg.execute(
            repo.consulta(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Fallida',EnCurso=0,CodigoError=:error WHERE IdSolicitud=:id AND Estado='Aprobada'"
            ),
            {"id": id_, "error": codigo},
        )
        repo.evento(
            seg,
            id_,
            "Aprobada",
            "Fallida",
            actor.sujeto if actor else None,
            actor.nombre if actor else None,
            actor.id_interno if actor else None,
            motivo or codigo,
        )
        cambios: dict[str, Any] = {
            "estado": "Fallida",
            "codigo": codigo,
            "resolucion": resolucion,
            **(delegacion.constancia() if delegacion else {}),
        }
        # El encargo de la aprobación sigue en la solicitud; el cierre no lo pisa
        if actual.get("IdEncargo") is not None:
            cambios["idEncargoAprobacion"] = actual["IdEncargo"]
        if resolucion == "Automatica" and motivo:
            # Mensaje fijo del rechazo; la justificacion administrativa queda solo en
            # el historial inmutable de la solicitud.
            cambios["motivo"] = motivo
        encolar(
            seg,
            "APR_SOLICITUD_RESUELTA",
            actor,
            id_,
            fila["IdAgencia"],
            contexto,
            cambios,
            "Fallido",
        )
        return "Fallida"

    def conciliar(self, id_: int, org: str, contexto: ContextoAuditoria) -> bool:
        """Cierra como Ejecutada solo con el comprobante de la base destino; no aplica."""
        with self.seguridad.connect() as seg:
            fila = repo.obtener(seg, id_, org)
        if fila["Estado"] != "Aprobada":
            return False
        operacion = self.registro.obtener(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
        with self._motor(operacion).begin() as conn:
            self._bloquear(conn, fila)
            comprobante = self._comprobante(conn, fila, operacion)
        if comprobante is None or not compare_digest(
            comprobante, bytes(fila["HashContenido"])
        ):
            return False
        with self.seguridad.begin() as seg:
            actual = repo.obtener(seg, id_, org, True)
            if actual["Estado"] != "Aprobada":
                return False
            self._terminar(seg, actual, None, contexto)
        return True

    def cerrar_fallida(
        self,
        actor: Actor,
        id_: int,
        comentario: str,
        contexto: ContextoAuditoria,
        *,
        revocar: bool = False,
    ) -> dict[str, Any]:
        """Resolucion administrativa de una solicitud aprobada que no pudo aplicarse.

        Otra persona con el permiso de aprobacion de la operacion la cierra como
        Fallida con justificacion. Nunca la marca como aplicada ni la cierra si existe
        el comprobante o si no se puede confirmar que el efecto no ocurrio.
        """
        with self.seguridad.connect() as seg:
            fila = repo.obtener(seg, id_, actor.organizacion)
        actor.alcance(fila["IdAgencia"])
        operacion = self.registro.obtener(
            fila["CodigoTransaccion"], fila["TipoObjetivo"]
        )
        self.alcance(actor, operacion, fila["IdAgencia"])
        if (
            actor.sujeto == fila["SolicitadoPor"]
            or actor.id_interno == fila["IdInternoSolicitante"]
        ):
            raise problema(
                403,
                "SIN_PERMISO",
                "Se requiere otra persona con acceso de aprobacion.",
            )
        delegacion = self._autorizar_decision(
            actor,
            operacion,
            fila,
            "Se requiere otra persona con acceso de aprobacion.",
        )
        justificacion = comentario.strip()
        if not justificacion:
            raise problema(422, "COMENTARIO_REQUERIDO", "El comentario es obligatorio.")
        if fila["Estado"] != "Aprobada":
            raise problema(
                409,
                "SOLICITUD_NO_PENDIENTE",
                "La solicitud no esta pendiente de aplicacion.",
            )
        if revocar and operacion.codigo != "CON-CORTE-E201":
            raise problema(
                409, "REVOCACION_NO_DISPONIBLE", "Solo se revocan cortes E2-01."
            )
        if not revocar and fila["Intentos"] < 1:
            raise problema(
                409,
                "APLICACION_SIN_FALLOS",
                "La solicitud no registra intentos fallidos de aplicacion.",
            )
        resultado = self._cerrar_sin_efecto(
            fila,
            operacion,
            "CORTE_REVOCADO" if revocar else fila["CodigoError"] or RECUPERACION,
            justificacion,
            actor,
            contexto,
            "Administrativa",
            delegacion,
        )
        if resultado == "Aplicada":
            raise problema(
                409,
                "APROBACION_APLICADA",
                "La operacion ya se aplico; la recuperacion la cerrara como ejecutada.",
            )
        if resultado == "Incierta":
            raise problema(
                409,
                "RESULTADO_INCIERTO",
                "No se pudo confirmar que la operacion no se aplico.",
            )
        if resultado == "Cerrada":
            raise problema(
                409,
                "SOLICITUD_NO_PENDIENTE",
                "La solicitud no esta pendiente de aplicacion.",
            )
        return {"idSolicitud": id_, "estado": "Fallida"}

    def resolver(
        self,
        actor: Actor,
        id_: int,
        estado: str,
        comentario: str,
        contexto: ContextoAuditoria,
    ) -> dict[str, Any]:
        if estado not in ("Rechazada", "Cancelada"):
            raise ValueError("Resolucion no valida")
        with self.seguridad.begin() as seg:
            fila = repo.obtener(seg, id_, actor.organizacion, True)
            actor.alcance(fila["IdAgencia"])
            repo.pendiente(fila)
            delegacion = None
            if estado == "Cancelada":
                operacion = self.registro.buscar(
                    fila["CodigoTransaccion"], fila["TipoObjetivo"]
                )
                if operacion is not None and not operacion.cancelable_por_solicitante:
                    raise problema(
                        403, "SIN_PERMISO", "La solicitud debe resolverla otra persona."
                    )
                if operacion is not None and operacion.agencia_asignada:
                    self.puede_solicitar(actor, operacion, self._objetivo(fila))
                if actor.sujeto != fila["SolicitadoPor"]:
                    raise problema(
                        403, "SIN_PERMISO", "Solo el solicitante puede cancelar."
                    )
                resolutor = None
            else:
                operacion = self.registro.obtener(
                    fila["CodigoTransaccion"], fila["TipoObjetivo"]
                )
                self.alcance(actor, operacion, fila["IdAgencia"])
                if (
                    actor.sujeto == fila["SolicitadoPor"]
                    or actor.id_interno == fila["IdInternoSolicitante"]
                ):
                    raise problema(
                        403,
                        "SIN_PERMISO",
                        "Se requiere otra persona con acceso de aprobacion.",
                    )
                delegacion = self._autorizar_decision(
                    actor,
                    operacion,
                    fila,
                    "Se requiere otra persona con acceso de aprobacion.",
                )
                if not comentario.strip():
                    raise problema(
                        422, "COMENTARIO_REQUERIDO", "El comentario es obligatorio."
                    )
                resolutor = actor.sujeto
            self._confirmar_delegacion(seg, delegacion)
            seg.execute(
                repo.consulta("""UPDATE Seguridad.SolicitudAprobacion SET Estado=:estado,EnCurso=0,ResueltoPor=:resolutor,
                NombreResolutor=:nombre,IdInternoResolutor=:interno,FechaResolucion=SYSUTCDATETIME(),Comentario=:comentario WHERE IdSolicitud=:id AND Estado='Pendiente'"""),
                {
                    "id": id_,
                    "estado": estado,
                    "resolutor": resolutor,
                    "nombre": actor.nombre,
                    "interno": actor.id_interno,
                    "comentario": comentario,
                },
            )
            self._anotar_encargo(seg, id_, delegacion)
            repo.evento(
                seg,
                id_,
                "Pendiente",
                estado,
                actor.sujeto,
                actor.nombre,
                actor.id_interno,
                comentario,
            )
            encolar(
                seg,
                "APR_SOLICITUD_CANCELADA"
                if estado == "Cancelada"
                else "APR_SOLICITUD_RESUELTA",
                actor,
                id_,
                fila["IdAgencia"],
                contexto,
                {
                    "estado": estado,
                    **(delegacion.constancia() if delegacion else {}),
                },
            )
            if estado == "Rechazada" and fila["CodigoTransaccion"] == "SEG-EXPORTAR":
                encolar(
                    seg,
                    "SEG_EXPORT_RECHAZADA",
                    actor,
                    id_,
                    fila["IdAgencia"],
                    contexto,
                    {"solicitante": fila["IdInternoSolicitante"]},
                    resultado="Fallido",
                )
        if operacion is not None and operacion.aplicar_descarte is not None:
            try:
                with self._motor(operacion).begin() as conn:
                    operacion.aplicar_descarte(
                        conn,
                        {
                            **fila,
                            "Estado": estado,
                            "Comentario": comentario,
                            "IdInternoResolutor": actor.id_interno,
                        },
                    )
            except (HTTPException, SQLAlchemyError):
                raise problema(
                    503,
                    "RECHAZO_PENDIENTE_RECUPERACION",
                    "La decisión quedó registrada y su aplicación continúa en segundo plano.",
                ) from None
        return {"idSolicitud": id_, "estado": estado}

    def cancelar_sistema(
        self, id_: int, org: str, motivo: str, contexto: ContextoAuditoria
    ) -> None:
        with self.seguridad.begin() as seg:
            self.cancelar_en(seg, id_, org, motivo, contexto)

    @staticmethod
    def cancelar_en(
        seg: Connection,
        id_: int,
        org: str,
        motivo: str,
        contexto: ContextoAuditoria,
    ) -> None:
        """`cancelar_sistema` dentro de la transacción de quien llama."""
        fila = repo.obtener(seg, id_, org, True)
        if fila["Estado"] != "Pendiente":
            return
        seg.execute(
            repo.consulta(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Cancelada',EnCurso=0,FechaResolucion=SYSUTCDATETIME(),CodigoError=:error WHERE IdSolicitud=:id AND Estado='Pendiente'"
            ),
            {"id": id_, "error": motivo},
        )
        repo.evento(seg, id_, "Pendiente", "Cancelada", None, None, None, motivo)
        encolar(
            seg,
            "APR_SOLICITUD_CANCELADA",
            None,
            id_,
            fila["IdAgencia"],
            contexto,
            {"motivo": motivo},
        )
