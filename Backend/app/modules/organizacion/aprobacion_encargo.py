"""PAR-I06: el alta de un encargo la aprueba un segundo administrador (cola E0-08)."""

from datetime import date
from typing import Any

from sqlalchemy import Connection, column, insert, select, table

from app.core.api.errors import problema
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.organizacion.organigrama import (
    CODIGO_ENCARGO,
    ENCARGO,
    TIPO_ENCARGO,
    EncargoAlta,
    exigir_usuario,
    traducir_rechazos,
)
from app.modules.parametros.service import hoy

_SOLICITUD = table(
    "SolicitudAprobacion",
    column("IdSolicitud"),
    column("IdInternoSolicitante"),
    column("IdInternoResolutor"),
    schema="Seguridad",
)


def validar_aprobador(objetivo: Objetivo, id_aprobador: int) -> None:
    if str(id_aprobador) in objetivo.id.split("-"):
        raise problema(
            403,
            "APROBADOR_ES_PARTE",
            "Ni el delegante ni el reemplazo aprueban su encargo.",
        )


def _exigir_participantes(conn: Connection, datos: EncargoAlta) -> None:
    exigir_usuario(conn, datos.id_delegante)
    sustituto = exigir_usuario(conn, datos.id_sustituto)
    if "AUDITOR" in (sustituto["RolesWorkOS"] or "").split(","):
        raise problema(
            422,
            "REEMPLAZO_INCOMPATIBLE",
            "Quien audita no puede reemplazar en aprobaciones.",
        )


class AltaEncargo:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = EncargoAlta.model_validate(contenido)
        if datos.desde < hoy:
            raise problema(422, "RANGO_PASADO", "El encargo no puede ser retroactivo.")
        _exigir_participantes(conn, datos)
        cambio = datos.model_dump(mode="json", by_alias=True)
        return Plan(cambio, {}, cambio, self.version(conn, objetivo))

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        # El encargo aún no existe: los participantes se revalidan al aplicar
        return "alta"

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = EncargoAlta.model_validate(contenido)
        if datos.hasta < hoy():
            raise problema(409, "ENCARGO_VENCIDO", "El rango ya terminó; rechácela.")
        _exigir_participantes(conn, datos)
        autores = conn.execute(
            select(
                _SOLICITUD.c.IdInternoSolicitante, _SOLICITUD.c.IdInternoResolutor
            ).where(_SOLICITUD.c.IdSolicitud == id_solicitud)
        ).one()
        # Nadie se entrega a sí mismo las aprobaciones de otro
        if datos.id_sustituto == autores[0]:
            raise problema(
                403,
                "AUTOASIGNACION_NO_PERMITIDA",
                "Otra persona debe registrar su encargo.",
            )
        with traducir_rechazos():
            conn.execute(
                insert(ENCARGO).values(
                    IdDelegante=datos.id_delegante,
                    IdSustituto=datos.id_sustituto,
                    Desde=datos.desde,
                    Hasta=datos.hasta,
                    Motivo=datos.motivo,
                    CreadoPor=autores[0],
                    AprobadoPor=autores[1],
                )
            )


OPERACION = Operacion(
    CODIGO_ENCARGO,
    TIPO_ENCARGO,
    "seguridad",
    frozenset({"ADMIN"}),
    "encargos:aprobar",
    AltaEncargo(),
    tabla_auditada="Organizacion.Encargo",
    evento_ejecucion="ORG_ENCARGO_CREADO",
    evento_solicitud="ORG_ENCARGO_SOLICITADO",
    solicitud_directa=False,
    validar_aprobador=validar_aprobador,
    roles_aprobacion=frozenset({"ADMIN"}),
)
