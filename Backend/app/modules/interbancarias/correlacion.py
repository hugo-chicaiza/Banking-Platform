"""Correlación interbancaria atómica con el alta de E0-08 en SeguridadDB."""

from dataclasses import dataclass

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.interbancarias.modelos import Intencion


@dataclass(frozen=True)
class Decision:
    id_solicitud: int | None
    estado: str
    codigo: str | None = None
    actor: str | None = None
    id_actor: int | None = None


@dataclass(frozen=True)
class Correlacion:
    intencion: Intencion

    def _leer(self, conn: Connection) -> Decision | None:
        params = self.intencion.parametros()
        fila = (
            conn.execute(
                text("""
                    SELECT c.Huella,c.Cerrada,c.IdSolicitud,s.Estado,s.CodigoError,
                           s.ResueltoPor,s.IdInternoResolutor
                    FROM Seguridad.InterbancariaCorrelacion c WITH (UPDLOCK,HOLDLOCK)
                    LEFT JOIN Seguridad.SolicitudAprobacion s ON s.IdSolicitud=c.IdSolicitud
                    WHERE c.IdOrganizacion=:org AND c.Correlacion=:correlacion
                """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            return None
        if bytes(fila["Huella"]) != params["huella"]:
            raise problema(
                409, "CORRELACION_INCOMPATIBLE", "La correlación tiene otro contenido."
            )
        if fila["Cerrada"]:
            return Decision(None, "Cancelada")
        return Decision(
            fila["IdSolicitud"],
            fila["Estado"],
            fila["CodigoError"],
            fila["ResueltoPor"],
            fila["IdInternoResolutor"],
        )

    def decision(self, conn: Connection) -> Decision | None:
        return self._leer(conn)

    def recuperar(self, conn: Connection) -> int | None:
        decision = self._leer(conn)
        if decision is not None and decision.id_solicitud is None:
            raise problema(
                409,
                "CORRELACION_CANCELADA",
                "La intención se canceló antes de publicar.",
            )
        return decision.id_solicitud if decision else None

    def _guardar(self, conn: Connection, id_solicitud: int | None) -> None:
        guardada = conn.execute(
            text("""
                INSERT Seguridad.InterbancariaCorrelacion
                    (IdOrganizacion,Correlacion,Operacion,TipoObjetivo,IdObjetivo,IdAgencia,Actor,Huella,IdSolicitud,Cerrada)
                SELECT :org,:correlacion,:operacion,:tipo_objetivo,:objetivo,:agencia,:actor,:huella,:solicitud,:cerrada
                WHERE :cerrada=1 OR EXISTS (
                    SELECT 1 FROM Seguridad.SolicitudAprobacion
                    WHERE IdSolicitud=:solicitud AND IdOrganizacion=:org AND CodigoTransaccion=:operacion
                      AND TipoObjetivo=:tipo_objetivo AND IdObjetivo=:objetivo
                      AND IdAgencia=:agencia AND SolicitadoPor=:actor
                )
            """),
            self.intencion.parametros()
            | {"solicitud": id_solicitud, "cerrada": id_solicitud is None},
        ).rowcount
        if guardada != 1:
            raise problema(
                409,
                "CORRELACION_INCOMPATIBLE",
                "La solicitud no corresponde a la intención.",
            )

    def vincular(self, conn: Connection, id_solicitud: int) -> None:
        # E0-08 ya tomó el bloqueo de la correlación en esta misma transacción.
        self._guardar(conn, id_solicitud)

    def cerrar_sin_publicar(self, conn: Connection) -> Decision:
        existente = self._leer(conn)
        if existente is not None:
            return existente
        self._guardar(conn, None)
        return Decision(None, "Cancelada")
