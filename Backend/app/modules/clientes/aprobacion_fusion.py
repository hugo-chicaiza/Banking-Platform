"""CLI-I02.3 · Unir dos fichas de la misma persona, con aprobación (cola E0-08)."""

from datetime import date
from typing import Annotated, Any

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import fusion
from app.modules.clientes.schemas import FusionBody
from app.modules.parametros.service import hoy as fecha_contable

CODIGO_FUSION = "CLI-FUSION"
TIPO_OBJETIVO = "ClienteFusion"


def objetivo(id_cliente: int) -> Objetivo:
    """El objetivo es la ficha repetida: es la que se cierra."""
    return Objetivo(TIPO_OBJETIVO, str(id_cliente), None)


class ContenidoFusion(FusionBody):
    model_config = ConfigDict(extra="forbid")

    modificado_por: Annotated[int, Field(gt=0)]
    direccion_ip: str = Field(min_length=1, max_length=45)
    # Las llena `preparar` con lo que se vio al pedir la unión.
    huella_repetida: str = ""
    huella_principal: str = ""


def _contenido(contenido: dict[str, Any]) -> ContenidoFusion:
    try:
        return ContenidoFusion.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "La unión propuesta no cumple el contrato."
        ) from None


def _id_repetida(objetivo: Objetivo) -> int:
    if not objetivo.id.isdigit() or objetivo.agencia is not None:
        raise problema(422, "OBJETIVO_INVALIDO", "Seleccione el cliente objetivo.")
    return int(objetivo.id)


def _exigir_aprobador_ajeno(ficha: fusion.Ficha, id_interno: int) -> None:
    if ficha.datos["creado_por"] == id_interno:
        raise problema(
            403,
            "APROBADOR_INCOMPATIBLE",
            "Quien registró una de las fichas no puede aprobar su unión.",
        )


def validar_aprobador_fusion(objetivo: Objetivo, id_interno: int) -> None:
    with get_engine("cooperativa").connect() as conn:
        _exigir_aprobador_ajeno(fusion.leer(conn, _id_repetida(objetivo)), id_interno)


def _participantes(id_solicitud: int, objetivo: Objetivo) -> tuple[int, int]:
    with get_engine("seguridad").connect() as conn:
        fila = conn.execute(
            text("""
            SELECT IdInternoSolicitante, IdInternoResolutor
            FROM Seguridad.SolicitudAprobacion
            WHERE IdSolicitud = :id AND CodigoTransaccion = :codigo
              AND TipoObjetivo = :tipo AND IdObjetivo = :objetivo AND Estado = 'Aprobada'
              AND IdInternoResolutor <> IdInternoSolicitante
        """),
            {
                "id": id_solicitud,
                "codigo": CODIGO_FUSION,
                "tipo": TIPO_OBJETIVO,
                "objetivo": objetivo.id,
            },
        ).first()
    if fila is None:
        raise problema(
            409, "APROBACION_NO_VALIDA", "No se pudo acreditar al aprobador."
        )
    return int(fila[0]), int(fila[1])


class ManejadorFusion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _contenido(contenido)
        repetida, principal = fusion.leer_ambas(
            conn, _id_repetida(objetivo), datos.id_cliente_principal
        )
        fusion.exigir(fusion.impedimentos(conn, repetida, principal, hoy))
        propuesto = datos.model_copy(
            update={
                "huella_repetida": repetida.huella(),
                "huella_principal": principal.huella(),
            }
        )
        return Plan(
            propuesto.model_dump(mode="json", by_alias=True),
            {
                "idClienteRepetido": repetida.id,
                "estadoRepetida": repetida.estado,
                "productosRepetida": _cantidades(repetida),
                "idClientePrincipal": principal.id,
                "estadoPrincipal": principal.estado,
                "productosPrincipal": _cantidades(principal),
            },
            {
                "idClienteRepetido": repetida.id,
                "estadoRepetida": "Eliminado",
                "idClientePrincipal": principal.id,
                "estadoPrincipal": fusion.estado_resultante(repetida, principal),
                "reevaluarRiesgo": fusion.exige_reevaluar(conn, repetida, principal),
                "motivo": datos.motivo,
            },
            repetida.huella(),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return fusion.leer(conn, _id_repetida(objetivo)).huella()

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _contenido(contenido)
        repetida, principal = fusion.leer_ambas(
            conn, _id_repetida(objetivo), datos.id_cliente_principal, bloquear=True
        )
        if (repetida.huella(), principal.huella()) != (
            datos.huella_repetida,
            datos.huella_principal,
        ):
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "Una de las fichas cambió desde que se pidió la unión. Vuelva a pedirla.",
            )
        hoy = fecha_contable()
        solicitado_por, aprobado_por = _participantes(id_solicitud, objetivo)
        for ficha in (repetida, principal):
            _exigir_aprobador_ajeno(ficha, aprobado_por)
        fusion.cerrar_repetida(conn, repetida, principal)
        fusion.exigir(
            fusion.impedimentos(conn, repetida, principal, hoy, excluir=id_solicitud)
        )
        fusion.unir(
            conn,
            repetida,
            principal,
            motivo=datos.motivo,
            solicitado_por=solicitado_por,
            aprobado_por=aprobado_por,
            direccion_ip=datos.direccion_ip,
            id_solicitud=id_solicitud,
            hoy=hoy,
        )


def _cantidades(ficha: fusion.Ficha) -> dict[str, int]:
    return fusion.cantidades(ficha).model_dump()


MANEJADOR_FUSION = ManejadorFusion()

OPERACION_FUSION = Operacion(
    CODIGO_FUSION,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN", "ASESOR", "SUPERVISOR"}),
    "clientes:aprobar",
    MANEJADOR_FUSION,
    tabla_auditada="Clientes.Cliente",
    evento_ejecucion="CLI_FUSION",
    solicitud_directa=False,
    validar_aprobador=validar_aprobador_fusion,
)
