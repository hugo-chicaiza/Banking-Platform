"""E5-07: reincorporación de clientes eliminados con aprobación (cola E0-08)."""

import hashlib
from datetime import date
from typing import Annotated, Any

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import correo_principal, ficha_unica, repository, service
from app.modules.clientes.aprobacion_riesgo import validar_aprobador_riesgo
from app.modules.clientes.schemas import ClienteCreate, RiesgoCreate
from app.modules.parametros.service import hoy as hoy_ecuador

CODIGO_REINCORPORACION = "CLI-REINCORPORAR"
TIPO_OBJETIVO = "ClienteReincorporacion"


def objetivo(id_cliente: int) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_cliente), None)


def habilitar_evaluacion_reincorporado(
    conn: Connection, id_cliente: int, id_solicitud: int, solicitado_por: int
) -> bool:
    """Abre un turno de evaluación si el anterior ya se usó y no hay otro abierto.

    Sin evaluación previa no hace falta: la primera es libre. La apertura lleva la
    solicitud de reincorporación, así el turno queda trazado a quien la aprobó."""
    estado = repository.estado_evaluacion_riesgo(conn, id_cliente)
    if not estado["evaluado"] or estado["id_apertura"] is not None:
        return False
    repository.registrar_reevaluacion_riesgo(
        conn,
        id_cliente,
        motivo=f"Reincorporación (solicitud {id_solicitud})",
        solicitado_por=solicitado_por,
        id_solicitud=id_solicitud,
    )
    return True


class ContenidoReincorporacion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    datos: ClienteCreate
    # None solo en las solicitudes creadas antes de enviar los antecedentes aquí.
    riesgo: RiesgoCreate | None = None
    modificado_por: Annotated[int, Field(gt=0)]
    direccion_ip: str = Field(min_length=1, max_length=45)
    id_agencia: str | None = None


def _contenido(contenido: dict[str, Any]) -> ContenidoReincorporacion:
    try:
        return ContenidoReincorporacion.model_validate(contenido)
    except ValidationError:
        raise problema(
            422,
            "CONTENIDO_INVALIDO",
            "La solicitud de reincorporación no cumple el contrato.",
        ) from None


def _leer(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    if not objetivo.id.isdigit() or objetivo.agencia is not None:
        raise problema(422, "OBJETIVO_INVALIDO", "Seleccione el cliente objetivo.")
    # Trae tipo de cliente y de documento (bloquear_cliente no los devuelve).
    fila = repository.bloquear_datos_sensibles(conn, int(objetivo.id))
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    return fila


def _reincorporable(
    conn: Connection, objetivo: Objetivo, datos: ContenidoReincorporacion
) -> dict[str, Any]:
    """Solo un cliente Eliminado, con los mismos tipos de cliente y documento."""
    fila = _leer(conn, objetivo)
    if fila["estado"] != "Eliminado":
        raise problema(
            409,
            "CLIENTE_NO_ELIMINADO",
            "El cliente no está en estado Eliminado.",
        )
    if repository.ficha_vigente(conn, int(objetivo.id)) is not None:
        raise problema(
            409,
            "FICHA_UNIDA",
            "Esta ficha se unió a otra. Usa la ficha principal.",
        )
    if (
        datos.datos.tipo_cliente != fila["tipo_cliente"]
        or datos.datos.tipo_documento != fila["tipo_documento"]
    ):
        raise problema(
            422,
            "DATOS_NO_COINCIDEN",
            "El tipo de cliente y el tipo de documento deben coincidir con los registrados.",
        )
    return fila


def _resumen_riesgo(
    conn: Connection, datos: ContenidoReincorporacion
) -> dict[str, Any]:
    """Lo que aprueba la otra persona: lo declarado y el resultado que se registrará."""
    if datos.riesgo is None:
        return {}
    contenido, tipos = service.contenido_evaluacion(
        conn, datos.riesgo, datos.modificado_por, datos.direccion_ip
    )
    return {
        "esPEP": contenido.es_pep,
        "antecedentes": "; ".join(sorted(t["nombre"] for t in tipos)) or "Ninguno",
        "nivelRiesgoLAFT": contenido.nivel_riesgo_laft,
        "resultadoEvaluacion": contenido.resultado_evaluacion,
        "observaciones": contenido.observaciones,
    }


def _iso(valor: Any) -> str | None:
    return valor.isoformat() if valor is not None else None


def _historial_previo(conn: Connection, id_cliente: int) -> dict[str, Any]:
    """Lo que se sabía del cliente antes de eliminarlo, para que quien aprueba decida
    con los antecedentes y observaciones reales y no solo con lo que se declara ahora.

    Va bajo una clave propia: el comparador oculta los campos iguales y esto debe verse
    siempre. Los datos personales no se incluyen: la baja los anonimizó."""
    evaluaciones = repository.listar_evaluaciones_riesgo(conn, id_cliente)
    nombres = repository.nombres_antecedentes(
        conn, sorted({a for e in evaluaciones for a in e["antecedentes"]})
    )
    baja = repository.datos_baja_cliente(conn, id_cliente)
    return {
        "motivoEliminacion": baja["motivo"] or "Sin motivo registrado",
        "fechaEliminacion": _iso(baja["fecha_baja"]),
        "evaluacionesPrevias": [
            {
                "fecha": _iso(e["fecha_evaluacion"]),
                "esPEP": e["es_pep"],
                "antecedentes": "; ".join(
                    sorted(nombres.get(a, f"Tipo {a}") for a in e["antecedentes"])
                )
                or "Ninguno",
                "nivelRiesgoLAFT": e["nivel_riesgo_laft"],
                "resultadoEvaluacion": e["resultado_evaluacion"],
                "observaciones": e["observaciones"] or "Sin observaciones",
            }
            for e in evaluaciones
        ]
        or "El cliente nunca fue evaluado",
    }


def _huella(fila: dict[str, Any]) -> str:
    return hashlib.sha256(fila["estado"].encode()).hexdigest()


class ManejadorReincorporacion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _contenido(contenido)
        fila = _reincorporable(conn, objetivo, datos)
        correo_principal.validar_dominio(conn, datos.datos.email, hoy)
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            {
                "estado": "Eliminado",
                "historialPrevio": _historial_previo(conn, int(objetivo.id)),
            },
            {"estado": "Pendiente", **_resumen_riesgo(conn, datos)},
            _huella(fila),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _huella(_leer(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _contenido(contenido)
        _reincorporable(conn, objetivo, datos)
        cliente_datos = datos.datos
        correo_principal.validar_dominio(conn, cliente_datos.email, hoy_ecuador())
        id_cliente = int(objetivo.id)

        # 1. Actualización SQL de datos personales y estado a Pendiente
        with correo_principal.traducir_conflicto():
            repository.reincorporar_cliente(
                conn,
                id_cliente,
                cliente_datos,
                id_agencia=datos.id_agencia,
                id_solicitud=id_solicitud,
            )

        # 1b. Si ya constaba como garante externo: el enlace inicial omite las bajas
        ficha_unica.enlazar_garantes(
            conn,
            id_cliente,
            actor=datos.modificado_por,
            ip=datos.direccion_ip,
            id_solicitud=id_solicitud,
        )

        # 2. Inserción de nueva dirección principal
        # snake_case: es lo que espera repository.insertar_direccion
        dir_payload = cliente_datos.direccion.model_dump()
        repository.insertar_direccion(
            conn,
            id_cliente,
            dir_payload,
            modificado_por=datos.modificado_por,
            direccion_ip=datos.direccion_ip,
        )

        # 3. Marcar no vigentes evaluaciones de riesgo anteriores
        repository.invalidar_riesgos_cliente(conn, id_cliente)
        # 3b. La reincorporación ya la aprobó otra persona: abre un turno de evaluación
        #     (de un solo uso) sin pedir otra autorización
        habilitar_evaluacion_reincorporado(
            conn, id_cliente, id_solicitud, datos.modificado_por
        )

        # 4. Inserción de historial inmutable sin datos personales
        motivo = f"Reincorporación (solicitud {id_solicitud})"
        observaciones_estado = repository.observaciones_cambio(
            "Eliminado", "Pendiente", motivo
        )
        repository.insertar_historial_cliente(
            conn,
            id_cliente=id_cliente,
            tipo_operacion="U",
            campo="Estado",
            modificado_por=datos.modificado_por,
            direccion_ip=datos.direccion_ip,
            observaciones=observaciones_estado,
            valor_anterior="Eliminado",
            valor_nuevo="Pendiente",
            id_solicitud=id_solicitud,
        )
        observaciones_reinc = repository.observaciones_cambio(
            None, "Datos personales registrados de nuevo", motivo
        )
        repository.insertar_historial_cliente(
            conn,
            id_cliente=id_cliente,
            tipo_operacion="U",
            campo="REINCORPORACION",
            modificado_por=datos.modificado_por,
            direccion_ip=datos.direccion_ip,
            observaciones=observaciones_reinc,
            valor_anterior=None,
            valor_nuevo="Datos personales registrados de nuevo",
            id_solicitud=id_solicitud,
        )

        # 5. La verificación de antecedentes se aprobó en la misma solicitud
        if datos.riesgo is not None:
            service.aplicar_evaluacion_reincorporado(
                conn,
                id_cliente,
                datos.riesgo,
                evaluador=datos.modificado_por,
                direccion_ip=datos.direccion_ip,
                id_solicitud=id_solicitud,
            )


MANEJADOR_REINCORPORACION = ManejadorReincorporacion()

OPERACION_REINCORPORACION = Operacion(
    CODIGO_REINCORPORACION,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN", "ASESOR", "SUPERVISOR"}),
    "clientes:aprobar",
    MANEJADOR_REINCORPORACION,
    tabla_auditada="Clientes.Cliente",
    evento_ejecucion="CLI_REINCORPORADO",
    solicitud_directa=False,
    # Aprueba también la evaluación de riesgo: no puede ser quien registró al cliente.
    validar_aprobador=validar_aprobador_riesgo,
)
