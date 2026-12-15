"""Dos decisiones E0-08 sobre objetivos distintos y sin solicitudes directas."""

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import ordenes, recepcion, transito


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


class Recepcion:
    def version(self, conn, objetivo):
        return objetivo.id

    def preparar(self, conn, objetivo, contenido, hoy):
        lote = recepcion.buscar(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id)
        )
        filas = recepcion.registros(conn, lote["IdLote"])
        recepcion.verificar_lote(lote, filas, contenido)
        admitidas = [fila for fila in filas if fila["Estado"] == "Pendiente"]
        return Plan(
            contenido,
            {"estado": "Pendiente"},
            {
                "estado": "Aplicado",
                "lineasAdmitidas": len(admitidas),
                "montoAdmitido": str(sum(fila["Monto"] for fila in admitidas)),
            },
            self.version(conn, objetivo),
        )

    def aplicar(self, conn, objetivo, contenido, solicitante, id_solicitud):
        lote = recepcion.buscar(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id)
        )
        if lote["CreadoPor"] != solicitante:
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "El solicitante no coincide con el lote.",
            )
        recepcion.aplicar(
            conn,
            lote,
            recepcion.registros(conn, lote["IdLote"]),
            contenido["id_actor"],
            id_solicitud,
            contenido,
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

OPERACION_RECEPCION = Operacion(
    recepcion.OPERACION,
    recepcion.OBJETIVO,
    "cooperativa",
    recepcion.ROLES,
    recepcion.APROBAR,
    Recepcion(),
    permiso_ejecucion=recepcion.PREPARAR,
    solicitud_directa=False,
    solicitud_unica=True,
    aplicar_diferido=True,
    solicitud_correlacionada=True,
    agencia_asignada=True,
    rechazos_transitorios=frozenset(
        {
            "DIA_CERRADO",
            "PERIODO_CONTABLE_NO_ABIERTO",
            "ROL_SIN_CUENTA",
            "PLANTILLA_NO_DEFINIDA",
        }
    ),
)


class ResolucionTransito:
    def version(self, conn, objetivo):
        return objetivo.id

    def preparar(self, conn, objetivo, contenido, hoy):
        recibida, res = transito.verificar(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id), contenido
        )
        return Plan(
            contenido,
            {"estado": "EnTransito", "monto": str(recibida["Monto"])},
            {"resolucion": res["Tipo"], "idRecibida": recibida["IdRecibida"]},
            self.version(conn, objetivo),
        )

    def aplicar(self, conn, objetivo, contenido, solicitante, id_solicitud):
        recibida, res = transito.verificar(
            conn, contenido["org"], objetivo.agencia, int(objetivo.id), contenido
        )
        if res["Actor"] != solicitante:
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "El solicitante no coincide con la resolución.",
            )
        transito.aplicar(conn, recibida, res, contenido, id_solicitud)


OPERACION_TRANSITO = Operacion(
    transito.OPERACION,
    transito.OBJETIVO,
    "cooperativa",
    recepcion.ROLES,
    recepcion.APROBAR,
    ResolucionTransito(),
    permiso_ejecucion=recepcion.PREPARAR,
    solicitud_directa=False,
    solicitud_unica=True,
    aplicar_diferido=True,
    solicitud_correlacionada=True,
    agencia_asignada=True,
    rechazos_transitorios=OPERACION_RECEPCION.rechazos_transitorios,
)
