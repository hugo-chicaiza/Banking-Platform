"""Publicación y reconciliación interbancarias sin transacciones distribuidas."""

from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.interbancarias import trabajos
from app.modules.interbancarias.correlacion import Correlacion, Decision
from app.modules.interbancarias.trabajos import Trabajo

_CONTEXTO = ContextoAuditoria(canal="SISTEMA")
_TERMINALES = frozenset({"Ejecutada", "Rechazada", "Cancelada", "Fallida"})
_REINTENTABLES = frozenset(
    {
        "DIA_CERRADO",
        "PERIODO_CERRADO",
        "PERIODO_CONTABLE_NO_ABIERTO",
        "CONFIGURACION_INTERBANCARIA_INCOMPLETA",
    }
)
Reintegro = Callable[[Connection, Trabajo, Decision], None]


class Recuperador:
    def __init__(
        self,
        aprobaciones: Servicio,
        *,
        reintegrar: Reintegro | None = None,
        max_intentos: int = 10,
        plazo: int = 60,
    ):
        if max_intentos <= 0 or plazo <= 0:
            raise ValueError("Los límites de recuperación deben ser positivos.")
        self.aprobaciones = aprobaciones
        self.reintegrar = reintegrar
        self.max_intentos = max_intentos
        self.plazo = plazo

    def procesar_uno(self, organizacion: str) -> bool:
        with self.aprobaciones.cooperativa.begin() as conn:
            trabajo = trabajos.tomar(conn, organizacion, self.plazo)
        if trabajo is None:
            return False
        try:
            self._procesar(trabajo)
        except HTTPException as error:
            codigo, _ = causa(error)
            self._fallo(
                trabajo,
                codigo,
                error.status_code in {400, 403, 404, 409, 422}
                and codigo not in _REINTENTABLES,
            )
        except SQLAlchemyError:
            self._fallo(trabajo, "FALLO_TRANSITORIO_BD", False)
        return True

    def _fallo(self, trabajo: Trabajo, codigo: str, definitivo: bool) -> None:
        revision = definitivo or trabajo.intentos + 1 >= self.max_intentos
        with self.aprobaciones.cooperativa.begin() as conn:
            trabajos.resolver(
                conn,
                trabajo,
                estado="Revision" if revision else "Pendiente",
                codigo=codigo,
                demora=min(300, 2 ** min(trabajo.intentos + 1, 9)),
                fallo=True,
            )

    def _decision(self, correlacion: Correlacion) -> Decision | None:
        with self.aprobaciones.seguridad.begin() as conn:
            return correlacion.decision(conn)

    def _procesar(self, trabajo: Trabajo) -> None:
        intencion = trabajo.intencion
        if intencion.parametros()["huella"] != trabajo.huella:
            raise problema(
                409, "CONTENIDO_ALTERADO", "La integridad del trabajo no es válida."
            )
        correlacion = Correlacion(intencion)
        decision = self._decision(correlacion)
        if trabajo.tipo == "Publicar" and decision is None:
            actor = self.aprobaciones.identidad_vigente(
                intencion.actor, intencion.organizacion
            )
            try:
                id_solicitud = self.aprobaciones.solicitar(
                    actor,
                    intencion.operacion,
                    intencion.objetivo,
                    intencion.contenido,
                    intencion.fecha,
                    _CONTEXTO,
                    correlacion=correlacion,
                )
            except HTTPException as error:
                if causa(error)[0] != "CORRELACION_CANCELADA":
                    raise
                decision = Decision(None, "Cancelada")
            else:
                decision = Decision(id_solicitud, "Pendiente")
        elif trabajo.tipo == "Cancelar":
            decision = self._cancelar(correlacion)
        if decision is None:
            raise problema(
                503,
                "CORRELACION_PENDIENTE",
                "Todavía no existe decisión para la intención.",
            )
        if trabajo.tipo == "Reintegrar":
            self._reintegrar(trabajo, decision)
            return
        with self.aprobaciones.cooperativa.begin() as conn:
            if not trabajos.vigente(conn, trabajo):
                return
            if trabajo.tipo in {"Publicar", "Cancelar"}:
                trabajos.encolar(conn, intencion, "Observar")
                trabajos.resolver(
                    conn,
                    trabajo,
                    estado="Hecho",
                    resultado=decision.estado,
                    solicitud=decision.id_solicitud,
                )
            else:
                self._observar(conn, trabajo, decision)

    def _cancelar(self, correlacion: Correlacion) -> Decision:
        intencion = correlacion.intencion
        actor = self.aprobaciones.identidad_vigente(
            intencion.actor, intencion.organizacion
        )
        operacion = self.aprobaciones.registro.obtener(
            intencion.operacion, intencion.tipo_objetivo
        )
        self.aprobaciones.puede_solicitar(actor, operacion, intencion.objetivo)
        if (
            not operacion.solicitud_correlacionada
            or not operacion.cancelable_por_solicitante
        ):
            raise problema(
                403, "SIN_PERMISO", "La operación no permite cancelar esta intención."
            )
        with self.aprobaciones.seguridad.begin() as conn:
            decision = correlacion.cerrar_sin_publicar(conn)
        if decision.id_solicitud is not None and decision.estado == "Pendiente":
            try:
                self.aprobaciones.resolver(
                    actor, decision.id_solicitud, "Cancelada", "", _CONTEXTO
                )
            except HTTPException as error:
                if (
                    error.status_code != 409
                    and causa(error)[0] != "RECHAZO_PENDIENTE_RECUPERACION"
                ):
                    raise
            confirmada = self._decision(correlacion)
            if confirmada is None or confirmada.estado == "Pendiente":
                raise problema(
                    503,
                    "DECISION_PENDIENTE",
                    "La cancelación debe verificarse nuevamente.",
                )
            return confirmada
        return decision

    @staticmethod
    def _observar(conn: Connection, trabajo: Trabajo, decision: Decision) -> None:
        estado = decision.estado
        if estado not in _TERMINALES:
            trabajos.resolver(
                conn,
                trabajo,
                estado="Pendiente",
                resultado=estado,
                solicitud=decision.id_solicitud,
                demora=30,
            )
            return
        if estado in {"Rechazada", "Cancelada", "Fallida"}:
            from app.modules.interbancarias import recepcion, transito

            if trabajo.intencion.tipo_objetivo == transito.OBJETIVO:
                estado_trabajo = transito.observar(conn, trabajo.intencion, decision)
                trabajos.resolver(
                    conn,
                    trabajo,
                    estado=estado_trabajo,
                    resultado=estado,
                    solicitud=decision.id_solicitud,
                    codigo=decision.codigo,
                )
                return

            if trabajo.intencion.tipo_objetivo == recepcion.OBJETIVO:
                if estado == "Fallida" or decision.codigo is not None:
                    trabajos.resolver(
                        conn,
                        trabajo,
                        estado="Revision",
                        resultado=estado,
                        solicitud=decision.id_solicitud,
                        codigo=decision.codigo or "RECEPCION_PENDIENTE",
                    )
                    return
                recepcion.cerrar_sin_aplicar(
                    conn,
                    trabajo.intencion,
                    "Cancelado" if estado == "Cancelada" else "Rechazado",
                )
        if trabajo.intencion.obligacion:
            if estado in {"Rechazada", "Cancelada"} and decision.codigo is None:
                trabajos.encolar(conn, trabajo.intencion, "Reintegrar")
            elif estado != "Ejecutada":
                trabajos.resolver(
                    conn,
                    trabajo,
                    estado="Revision",
                    resultado=estado,
                    solicitud=decision.id_solicitud,
                    codigo=decision.codigo or "OBLIGACION_PENDIENTE",
                )
                return
        trabajos.resolver(
            conn,
            trabajo,
            estado="Hecho",
            resultado=estado,
            solicitud=decision.id_solicitud,
        )

    def _reintegrar(self, trabajo: Trabajo, decision: Decision) -> None:
        if (
            decision.estado not in {"Rechazada", "Cancelada"}
            or decision.codigo is not None
        ):
            raise problema(
                409, "REINTEGRO_SIN_DECISION", "El resultado exige revisión manual."
            )
        if self.reintegrar is None:
            raise problema(
                409, "REINTEGRO_NO_CONFIGURADO", "Falta el ejecutor de reintegros."
            )
        with self.aprobaciones.cooperativa.begin() as conn:
            if not trabajos.vigente(conn, trabajo):
                return
            self.reintegrar(conn, trabajo, decision)
            trabajos.resolver(conn, trabajo, estado="Hecho", resultado=decision.estado)
