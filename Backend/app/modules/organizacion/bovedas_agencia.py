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
