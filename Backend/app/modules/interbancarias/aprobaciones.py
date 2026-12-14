"""Dos decisiones E0-08 sobre objetivos distintos y sin solicitudes directas."""

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import ordenes


class Monetaria:
    def version(self, conn, objetivo):
        return objetivo.id

    def preparar(self, conn, objetivo, contenido, hoy):
        fila = ordenes.buscar_intencion(
            conn, contenido["org"], objetivo.agencia, objetivo.id
        )
        if (
            fila["IdOrden"] is not None
            or not fila["RequiereMonetaria"]
            or bytes(fila["Huella"]).hex() != contenido["huella"]
        ):
            raise problema(
                409, "SOLICITUD_DESACTUALIZADA", "La intención ya no es autorizable."
            )
        return Plan(
            contenido, {}, {"idIntencion": objetivo.id}, self.version(conn, objetivo)
        )

    def aplicar(
        self, conn: Connection, objetivo: Objetivo, contenido, solicitante, id_solicitud
    ):
        actor = identidad.vigente(solicitante, contenido["org"])
        if objetivo.agencia is None:
            raise problema(
                409, "SOLICITUD_DESACTUALIZADA", "Falta la agencia de la intención."
            )
        try:
            ordenes.aplicar_monetaria(
                conn,
                actor,
                objetivo.agencia,
                objetivo.id,
                contenido["huella"],
                id_solicitud,
            )
        except HTTPException as error:
            if causa(error)[0] in {
                "DIA_CERRADO",
                "PERIODO_CONTABLE_NO_ABIERTO",
                "FUNCION_NO_DISPONIBLE",
            }:
                raise problema(
                    409,
                    "SOLICITUD_DESACTUALIZADA",
                    "La política vigente impide el débito.",
                ) from None
            raise


class Envio:
    def version(self, conn, objetivo):
        return objetivo.id

    def preparar(self, conn, objetivo, contenido, hoy):
        fila = ordenes.buscar_orden(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id)
        )
        if fila["Estado"] != "Creada":
            raise problema(409, "SOLICITUD_DESACTUALIZADA", "La orden ya fue resuelta.")
        return Plan(
            contenido,
            {"estado": "Creada"},
            {"estado": "Aprobada", "principal": str(fila["Principal"])},
            self.version(conn, objetivo),
        )

    def aplicar(
        self, conn: Connection, objetivo: Objetivo, contenido, solicitante, id_solicitud
    ):
        if objetivo.agencia is None:
            raise problema(
                409, "SOLICITUD_DESACTUALIZADA", "Falta la agencia de la orden."
            )
        ordenes.aprobar(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id), solicitante
        )


OPERACIONES = (
    Operacion(
        ordenes.MONETARIA,
        ordenes.TIPO_INTENCION,
        "cooperativa",
        ordenes.ROLES,
        ordenes.APROBAR_MONETARIA,
        Monetaria(),
        permiso_ejecucion=ordenes.CREAR,
        solicitud_directa=False,
        solicitud_unica=True,
        aplicar_diferido=True,
        solicitud_correlacionada=True,
        agencia_asignada=True,
    ),
    Operacion(
        ordenes.ORDEN,
        ordenes.TIPO_ORDEN,
        "cooperativa",
        ordenes.ROLES,
        ordenes.APROBAR_ORDEN,
        Envio(),
        permiso_ejecucion=ordenes.CREAR,
        solicitud_directa=False,
        solicitud_unica=True,
        aplicar_diferido=True,
        solicitud_correlacionada=True,
        agencia_asignada=True,
    ),
)
