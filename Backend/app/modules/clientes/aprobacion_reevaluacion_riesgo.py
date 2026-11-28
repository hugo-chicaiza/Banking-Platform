"""E5-06: reabrir la evaluación de riesgo de un cliente (cola E0-08).

La evaluación se calcula sola y cada cliente tiene un único turno: para volver a
evaluarlo, el personal pide una reevaluación con motivo y un SUPERVISOR o ADMIN
(distinto de quien la pide) la autoriza. Al aplicarse queda una apertura que
alcanza para UNA evaluación (Clientes.RiesgoReevaluacion).
"""

import hashlib
import json
from datetime import date
from typing import Annotated, Any

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import repository, service

CODIGO_REEVALUACION = "CLI-REEVALUAR-RIESGO"
TIPO_OBJETIVO = "ClienteReevaluacionRiesgo"
ROLES_AUTORIZAN = frozenset({"SUPERVISOR", "ADMIN"})


def objetivo(id_cliente: int) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_cliente), None)


class ContenidoReevaluacion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    motivo: str = Field(min_length=10, max_length=300)
    solicitado_por: Annotated[int, Field(gt=0)]
    direccion_ip: str = Field(min_length=1, max_length=45)


def _contenido(contenido: dict[str, Any]) -> ContenidoReevaluacion:
    try:
        return ContenidoReevaluacion.model_validate(contenido)
    except ValidationError:
        raise problema(
            422,
            "CONTENIDO_INVALIDO",
            "La solicitud de reevaluación no cumple el contrato.",
        ) from None


def _leer(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    if not objetivo.id.isdigit() or objetivo.agencia is not None:
        raise problema(422, "OBJETIVO_INVALIDO", "Seleccione el cliente objetivo.")
    fila = repository.bloquear_cliente(conn, int(objetivo.id))
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    service._validar_cliente_no_eliminado(fila, int(objetivo.id))
    return fila


class ReevaluacionRiesgo:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _contenido(contenido)
        fila = _leer(conn, objetivo)
        service.validar_reevaluable(conn, fila["id_cliente"])
        vigentes = repository.listar_evaluaciones_riesgo(
            conn, fila["id_cliente"], solo_vigente=True
        )
        antes = (
            {
                "resultado": vigentes[0]["resultado_evaluacion"],
                "nivel": vigentes[0]["nivel_riesgo_laft"],
            }
            if vigentes
            else {}
        )
        despues = {"reevaluacion": "Autorizada", "motivo": datos.motivo}
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            antes,
            despues,
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        fila = _leer(conn, objetivo)
        estado = repository.estado_evaluacion_riesgo(conn, fila["id_cliente"])
        huella = {**estado, "estado": fila["estado"]}
        return hashlib.sha256(json.dumps(huella, sort_keys=True).encode()).hexdigest()

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _contenido(contenido)
        fila = _leer(conn, objetivo)
        service.validar_reevaluable(conn, fila["id_cliente"])
        repository.registrar_reevaluacion_riesgo(
            conn,
            fila["id_cliente"],
            motivo=datos.motivo,
            solicitado_por=datos.solicitado_por,
            id_solicitud=id_solicitud,
        )


OPERACION_REEVALUACION = Operacion(
    CODIGO_REEVALUACION,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN", "ASESOR", "SUPERVISOR"}),
    "clientes:aprobar",
    ReevaluacionRiesgo(),
    tabla_auditada="Clientes.RiesgoReevaluacion",
    evento_ejecucion="CLI_RIESGO_REEVALUACION",
    solicitud_directa=False,
    roles_aprobacion=ROLES_AUTORIZAN,
)
