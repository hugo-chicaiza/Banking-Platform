"""Cancelacion de valores futuros (E1-10) y su variante aprobada PAR-CANCELAR (D10).

La cancelacion nunca borra filas: marca el valor con Estado='C' y restaura la cadena
de vigencias (el valor anterior recupera su fin y el siguiente se enlaza al anterior).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.parametros import general, minimo_apertura
from app.modules.parametros import service as parametros_servicio

CODIGO = "PAR-CANCELAR"


@dataclass(frozen=True)
class PlanCancelacion:
    objetivo: dict[str, Any]
    anterior: dict[str, Any] | None
    siguiente: dict[str, Any] | None

    @property
    def hasta_anterior(self) -> date | None:
        """Fin que recupera el valor anterior al cancelar el objetivo."""
        if self.siguiente is not None:
            return self.siguiente["VigenciaDesde"] - timedelta(days=1)
        return self.objetivo["VigenciaHastaAnterior"]


def planificar(
    conn: Connection, clave: str, id_valor: int, agencia: str | None, fecha: date
) -> PlanCancelacion:
    """Valida sin escribir; el llamador debe haber bloqueado la definicion."""
    valores = [
        v for v in general.historial(conn, clave, agencia) if v["IdAgencia"] == agencia
    ]
    objetivo = next((v for v in valores if v["IdParametroValor"] == id_valor), None)
    if objetivo is None:
        raise problema(
            404, "VALOR_NO_ENCONTRADO", "El valor no existe en este alcance."
        )
    if objetivo["VigenciaDesde"] <= fecha:
        raise problema(
            409,
            "VALOR_YA_VIGENTE",
            "Un valor cuya vigencia ya inicio no se puede cancelar.",
        )
    if objetivo["Estado"] != "A":
        raise problema(409, "VALOR_CANCELADO", "El valor ya esta cancelado.")
    anterior = next(
        (
            v
            for v in valores
            if v["IdParametroValor"] == objetivo["IdValorAnterior"]
            and v["Estado"] == "A"
        ),
        None,
    )
    siguientes = [
        v for v in valores if v["Estado"] == "A" and v["IdValorAnterior"] == id_valor
    ]
    if len(siguientes) > 1:
        raise problema(
            409,
            "CADENA_VIGENCIAS_INVALIDA",
            "La cadena de programacion requiere revision.",
        )
    if anterior and anterior["VigenciaHasta"] != objetivo["VigenciaDesde"] - timedelta(
        days=1
    ):
        raise problema(
            409,
            "VIGENCIA_DESACTUALIZADA",
            "El valor anterior cambio; vuelva a consultar.",
        )
    return PlanCancelacion(objetivo, anterior, siguientes[0] if siguientes else None)


def cancelar_futuro(
    conn: Connection, clave: str, id_valor: int, agencia: str | None, fecha: date
) -> None:
    general.definicion(conn, clave, bloquear=True)
    plan = planificar(conn, clave, id_valor, agencia, fecha)
    conn.execute(
        general._sql(
            "UPDATE Parametros.ParametroValor SET Estado='C' WHERE IdParametroValor=:id AND Estado='A'"
        ),
        {"id": id_valor},
    )
    if plan.anterior:
        conn.execute(
            general._sql(
                "UPDATE Parametros.ParametroValor SET VigenciaHasta=:hasta WHERE IdParametroValor=:id"
            ),
            {"id": plan.anterior["IdParametroValor"], "hasta": plan.hasta_anterior},
        )
    if plan.siguiente:
        conn.execute(
            general._sql(
                "UPDATE Parametros.ParametroValor SET IdValorAnterior=:anterior,VigenciaHastaAnterior=:hasta WHERE IdParametroValor=:id"
            ),
            {
                "id": plan.siguiente["IdParametroValor"],
                "anterior": plan.anterior["IdParametroValor"]
                if plan.anterior
                else None,
                "hasta": plan.objetivo["VigenciaHastaAnterior"],
            },
        )
    if clave == minimo_apertura.CLAVE:
        # Al cancelar un valor propio vuelve a regir el institucional, que puede ser mayor.
        minimo_apertura.validar_estado(conn, fecha)


class SolicitudCancelacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_parametro_valor: int = Field(strict=True, gt=0, le=2147483647)


def _contenido(contenido: dict[str, Any]) -> SolicitudCancelacion:
    try:
        return SolicitudCancelacion.model_validate(contenido)
    except ValidationError:
        raise problema(
            422,
            "CONTENIDO_INVALIDO",
            "La cancelacion propuesta no cumple el contrato del parametro.",
        ) from None


def _sensible(conn: Connection, clave: str) -> None:
    if not general.definicion(conn, clave, bloquear=True)["EsSensible"]:
        raise problema(
            409,
            "APROBACION_NO_REQUERIDA",
            "El parametro no requiere este flujo de aprobacion.",
        )


def _valor(v: dict[str, Any]) -> dict[str, Any]:
    return {
        "idParametroValor": v["IdParametroValor"],
        "valor": v["Valor"],
        "vigenciaDesde": v["VigenciaDesde"].isoformat(),
        "vigenciaHasta": v["VigenciaHasta"].isoformat() if v["VigenciaHasta"] else None,
    }


class CancelarValor:
    """Manejador E0-08: el solicitante propone y otra persona aprueba la cancelacion."""

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        datos = _contenido(contenido)
        _sensible(conn, objetivo.id)
        plan = planificar(
            conn, objetivo.id, datos.id_parametro_valor, objetivo.agencia, hoy
        )
        antes = {
            "clave": objetivo.id,
            "idAgencia": objetivo.agencia,
            "cancelado": {**_valor(plan.objetivo), "estado": "A"},
            "anterior": _valor(plan.anterior) if plan.anterior else None,
        }
        despues = {
            "clave": objetivo.id,
            "idAgencia": objetivo.agencia,
            "cancelado": {**_valor(plan.objetivo), "estado": "C"},
            "anterior": {
                **_valor(plan.anterior),
                "vigenciaHasta": plan.hasta_anterior.isoformat()
                if plan.hasta_anterior
                else None,
            }
            if plan.anterior
            else None,
        }
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            antes,
            despues,
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return general.version(conn, objetivo.id, objetivo.agencia)

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        # La fecha se vuelve a evaluar al ejecutar: si el valor ya entro en vigor,
        # VALOR_YA_VIGENTE (409) deja la solicitud Fallida sin tocar la cadena.
        datos = _contenido(contenido)
        _sensible(conn, objetivo.id)
        cancelar_futuro(
            conn,
            objetivo.id,
            datos.id_parametro_valor,
            objetivo.agencia,
            parametros_servicio.hoy(),
        )


OPERACION = Operacion(
    CODIGO,
    "Parametro",
    "cooperativa",
    frozenset({"ADMIN"}),
    "parametros:aprobar",
    CancelarValor(),
    tabla_auditada="Parametros.Parametro",
    evento_ejecucion="PAR_VALOR_CANCELADO",
    solicitud_directa=False,
    codigos_excluyentes=frozenset({"PAR-EDITAR"}),
)
