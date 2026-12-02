"""Configuración de la jerarquía de bóvedas de una agencia."""

from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.aprobaciones.identidad import Actor
from app.modules.boveda import repository as bovedas
from app.modules.organizacion import repository as agencias
from app.modules.organizacion.schemas import (
    BovedaAgencia,
    BovedaAgenciaCreate,
    BovedaEstadoUpdate,
    ConfiguracionBovedasAgencia,
)
from app.modules.organizacion.service import bloqueos_activacion


def consultar(conn: Connection, id_agencia: str) -> ConfiguracionBovedasAgencia:
    if agencias.obtener_agencia(conn, id_agencia) is None:
        raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")
    return ConfiguracionBovedasAgencia(
        bovedas=[
            BovedaAgencia.model_validate(fila)
            for fila in bovedas.listar_bovedas(conn, id_agencia, None)
        ],
        superiores_mayor=[
            BovedaAgencia.model_validate(fila)
            for fila in bovedas.generales_de_matriz(conn)
        ],
        bloqueos_activacion=bloqueos_activacion(conn, id_agencia),
    )


def _validar_superior(
    conn: Connection, id_agencia: str, datos: BovedaAgenciaCreate
) -> None:
    if datos.id_boveda_superior is None:
        return
    superior = bovedas.obtener_boveda(conn, datos.id_boveda_superior, bloquear=True)
    if superior and superior["estado"] == "A":
        if datos.tipo_boveda == "Menor":
            if (
                superior["tipo_boveda"] == "Mayor"
                and superior["id_agencia"] == id_agencia
            ):
                return
        elif superior["tipo_boveda"] == "General":
            matriz = agencias.obtener_agencia(conn, superior["id_agencia"])
            if (
                matriz
                and matriz["TipoAgencia"] == "Matriz"
                and matriz["Estado"] in ("A", "I")
            ):
                return
    raise problema(
        409,
        "BOVEDA_SUPERIOR_INVALIDA",
        "Use la General activa de la Matriz para una Mayor, o una Mayor activa de la misma agencia para una Pulmón.",
    )


def crear(
    conn: Connection,
    id_agencia: str,
    datos: BovedaAgenciaCreate,
    actor: Actor,
    contexto: ContextoAuditoria,
) -> BovedaAgencia:
    try:
        with conn.begin():
            agencia = agencias.obtener_agencia(conn, id_agencia, bloquear=True)
            if agencia is None:
                raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")
            if agencia["Estado"] not in ("A", "I"):
                raise problema(
                    409,
                    "AGENCIA_NO_OPERABLE",
                    "Seleccione una agencia activa o inactiva.",
                )
            if datos.tipo_boveda == "General" and agencia["TipoAgencia"] != "Matriz":
                raise problema(
                    409,
                    "BOVEDA_GENERAL_SOLO_MATRIZ",
                    "La bóveda General pertenece a la Matriz.",
                )
            _validar_superior(conn, id_agencia, datos)
            id_boveda = bovedas.insertar_boveda(conn, id_agencia, datos.model_dump())
            creada = BovedaAgencia.model_validate(
                bovedas.obtener_boveda(conn, id_boveda)
            )
            encolar(
                conn,
                "ORG_BOVEDA_CREADA",
                actor,
                None,
                id_agencia,
                contexto,
                cambios={
                    "antes": None,
                    "despues": creada.model_dump(mode="json", by_alias=True),
                },
                tabla="Boveda.Boveda",
                objetivo=str(id_boveda),
            )
    except DBAPIError as exc:
        if "UQ_Boveda_Codigo" in str(exc.orig):
            raise problema(
                409, "CODIGO_BOVEDA_DUPLICADO", "Ya existe una bóveda con ese código."
            ) from None
        raise traducir_error_bd(exc) from None
    return creada


def cambiar_estado(
    conn: Connection,
    id_agencia: str,
    id_boveda: int,
    datos: BovedaEstadoUpdate,
    actor: Actor,
    contexto: ContextoAuditoria,
) -> BovedaAgencia:
    try:
        with conn.begin():
            # Mismo orden que el alta y la activación de la agencia.
            agencia = agencias.obtener_agencia(conn, id_agencia, bloquear=True)
            if agencia is None:
                raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")
            fila = bovedas.obtener_boveda(conn, id_boveda, bloquear=True)
            if fila is None or fila["id_agencia"] != id_agencia:
                raise problema(
                    404, "BOVEDA_NO_ENCONTRADA", "La bóveda no existe en esta agencia."
                )
            anterior = BovedaAgencia.model_validate(fila)
            if anterior.estado == datos.estado:
                return anterior
            _validar_baja(conn, id_boveda, fila, agencia["Estado"], datos.estado == "E")
            bovedas.actualizar_estado(conn, id_boveda, datos.estado)
            actual = anterior.model_copy(update={"estado": datos.estado})
            encolar(
                conn,
                "ORG_BOVEDA_EDITADA",
                actor,
                None,
                id_agencia,
                contexto,
                cambios={
                    "antes": anterior.model_dump(mode="json", by_alias=True),
                    "despues": actual.model_dump(mode="json", by_alias=True),
                },
                tabla="Boveda.Boveda",
                objetivo=str(id_boveda),
            )
    except DBAPIError as exc:
        raise traducir_error_bd(exc) from None
    return actual


def _validar_baja(
    conn: Connection,
    id_boveda: int,
    fila: bovedas.Fila,
    estado_agencia: str,
    eliminar: bool,
) -> None:
    if eliminar and estado_agencia == "A":
        raise problema(
            409, "AGENCIA_ACTIVA", "Desactive la agencia antes de eliminar la bóveda."
        )
    esperado = "I" if eliminar else "A"
    if fila["estado"] != esperado:
        raise problema(
            409,
            "BOVEDA_TRANSICION_INVALIDA",
            "Desactive la bóveda antes de eliminarla."
            if eliminar
            else "Solo se puede desactivar una bóveda activa.",
        )
    if fila["saldo_actual"] != 0 or bovedas.tiene_inventario(conn, id_boveda):
        raise problema(
            409,
            "BOVEDA_CON_SALDO",
            "Retire el efectivo de la bóveda antes de continuar.",
        )
    if bovedas.tiene_subordinadas(conn, id_boveda, eliminar):
        raise problema(
            409,
            "BOVEDA_CON_SUBORDINADAS",
            "Elimine primero las bóvedas subordinadas."
            if eliminar
            else "Desactive primero las bóvedas subordinadas activas.",
        )
    if bovedas.tiene_operacion_pendiente(conn, id_boveda):
        raise problema(
            409,
            "BOVEDA_CON_OPERACION",
            "Resuelva los movimientos, dotaciones y arqueos pendientes antes de continuar.",
        )
