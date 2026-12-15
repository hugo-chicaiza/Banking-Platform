"""E10-02: administración de terminales y gavetas.

Reglas: el código es único; el canal debe exigir terminal; cada cambio se audita dentro de
la misma transacción (el motivo del cambio de estado vive en la auditoría: la tabla no
tiene columna para él). Estados reales de ATM.ATM: A, I, M. Un terminal no activo rechaza operaciones porque cada operación del
cajero lee `ATM.ATM.Estado` (`service.validar_terminal`); no hace falta revocar sesiones.
"""

from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_agencia_autorizada
from app.modules.atm import historial_estados as historial
from app.modules.atm import terminales_repository as repo
from app.modules.atm import transacciones_personal
from app.modules.atm.terminales_schemas import (
    ATMTerminal,
    ATMTerminalCreate,
    ATMTerminalEstadoUpdate,
    ATMTerminalUpdate,
    Gaveta,
    GavetaConfig,
    HistorialEstado,
    PageATMTerminal,
)
from app.modules.atm.transacciones_personal import PageTransaccionTerminal
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.parametros import general as parametros

EVENTO = "ATM_TERMINAL_EDITADO"
TABLA = "ATM.ATM"
_NOMBRES = {
    "A": "activo",
    "I": "fuera de servicio",
    "M": "mantenimiento",
    "R": "retirado",
}
CLAVE_MINIMO_GAVETA = "ATM_MINIMO_GAVETA_PCT"
_MOTIVO_OBLIGATORIO = frozenset({"I", "M", "R"})


def _global(usuario: Usuario) -> bool:
    return "ADMIN" in usuario.roles and not ({"CAJERO", "ASESOR"} & set(usuario.roles))


def _terminal(fila: dict[str, Any]) -> ATMTerminal:
    return ATMTerminal.model_validate(fila)


def _no_encontrado():
    return problema(404, "ATM_NO_ENCONTRADO", "El terminal no existe.")


def _con_alcance(usuario: Usuario, fila: dict[str, Any] | None) -> dict[str, Any]:
    if fila is None:
        raise _no_encontrado()
    agencia = fila["id_agencia"]
    if agencia is None:
        if not _global(usuario):
            raise problema(403, "SIN_ACCESO_AGENCIA", "No tiene acceso a esa agencia.")
    else:
        exigir_agencia_autorizada(usuario, agencia)
    return fila


def listar_terminales(
    conn: Connection,
    usuario: Usuario,
    id_agencia: str | None,
    estado: str | None,
    page: int,
    page_size: int,
    sort: str,
) -> PageATMTerminal:
    if _global(usuario):
        agencias = None
    else:
        agencias = usuario.agencias_permitidas()
        if id_agencia is not None:
            exigir_agencia_autorizada(usuario, id_agencia)
    filas, total = repo.listar(
        conn, agencias, id_agencia, estado, page, page_size, sort
    )
    return PageATMTerminal(
        items=[_terminal(f) for f in filas], page=page, page_size=page_size, total=total
    )


def obtener_terminal(conn: Connection, usuario: Usuario, id_atm: int) -> ATMTerminal:
    return _terminal(_con_alcance(usuario, repo.obtener(conn, id_atm)))


def crear_terminal(
    conn: Connection, usuario: Usuario, datos: ATMTerminalCreate, ip: str
) -> ATMTerminal:
    if datos.id_agencia is not None:
        exigir_agencia_autorizada(usuario, datos.id_agencia)
    with auditar(EVENTO, TABLA, usuario, ip, f"alta codigo={datos.codigo_atm}") as aud:  # noqa: SIM117
        with conn.begin():
            canal = repo.canal(conn, datos.id_canal)
            if canal is None or str(canal["estado"]).strip() != "A":
                raise problema(
                    422, "CANAL_NO_VALIDO", "El canal no existe o no está activo."
                )
            if not canal["requiere_terminal"]:
                raise problema(
                    422, "CANAL_NO_REQUIERE_TERMINAL", "El canal no exige un terminal."
                )
            if datos.id_agencia is not None and not repo.agencia_activa(
                conn, datos.id_agencia
            ):
                raise problema(422, "AGENCIA_NO_ACTIVA", "La agencia no está activa.")
            if repo.codigo_existe(conn, datos.codigo_atm):
                raise problema(
                    409, "CODIGO_ATM_DUPLICADO", "Ya existe un terminal con ese código."
                )
            try:
                id_atm = repo.insertar(
                    conn,
                    {
                        "codigo_atm": datos.codigo_atm,
                        "codigo_adquirente": datos.codigo_adquirente,
                        "tipo_terminal": datos.tipo_terminal,
                        "id_canal": datos.id_canal,
                        "id_agencia": datos.id_agencia,
                        "ubicacion": datos.ubicacion,
                        "numero_serie_atm": datos.numero_serie_atm,
                        "fecha_instalacion": datos.fecha_instalacion,
                    },
                )
            except IntegrityError:
                raise problema(
                    409, "CODIGO_ATM_DUPLICADO", "Ya existe un terminal con ese código."
                ) from None
            aud.id_registro = str(id_atm)
            aud.confirmar(conn, cambios={"estado": "A", "idAgencia": datos.id_agencia})
            fila = repo.obtener(conn, id_atm)
    return _terminal(fila or {})


def editar_terminal(
    conn: Connection,
    usuario: Usuario,
    id_atm: int,
    datos: ATMTerminalUpdate,
    ip: str,
) -> ATMTerminal:
    campos = datos.model_dump(exclude_unset=True)
    if not campos:
        raise problema(422, "SIN_CAMBIOS", "No se indicó ningún dato para cambiar.")
    with auditar(EVENTO, TABLA, usuario, ip, f"edicion atm={id_atm}") as aud:  # noqa: SIM117
        with conn.begin():
            _con_alcance(usuario, repo.obtener(conn, id_atm, bloquear=True))
            repo.actualizar_datos(conn, id_atm, campos)
            aud.id_registro = str(id_atm)
            aud.confirmar(conn, cambios={"campos": sorted(campos)})
            return _terminal(repo.obtener(conn, id_atm) or {})


def cambiar_estado(
    conn: Connection,
    usuario: Usuario,
    id_atm: int,
    datos: ATMTerminalEstadoUpdate,
    ip: str,
    hoy: date | None = None,
) -> ATMTerminal:
    if datos.estado in _MOTIVO_OBLIGATORIO and not datos.motivo:
        raise problema(
            422,
            "MOTIVO_REQUERIDO",
            "Indique el motivo para dejar el terminal en este estado.",
        )
    with (
        auditar(
            EVENTO, TABLA, usuario, ip, f"estado atm={id_atm} nuevo={datos.estado}"
        ) as aud,
        conn.begin(),
    ):
        fila = _con_alcance(usuario, repo.obtener(conn, id_atm, bloquear=True))
        actual = fila["estado"]
        if actual == "R":
            raise problema(
                409, "TERMINAL_RETIRADO", "Un terminal retirado no cambia de estado."
            )
        if actual == datos.estado:
            raise problema(
                409,
                "ESTADO_SIN_CAMBIO",
                f"El terminal ya está {_NOMBRES[actual]}.",
            )
        if datos.estado == "R" and any(
            g["cantidad_actual"] > 0 for g in repo.gavetas(conn, id_atm, bloquear=True)
        ):
            raise problema(
                409,
                "TERMINAL_CON_EFECTIVO",
                "Descargue las gavetas antes de retirar el terminal.",
            )
        mantenimiento = (hoy or ahora_ecuador().date()) if datos.estado == "M" else None
        repo.cambiar_estado(
            conn,
            id_atm,
            datos.estado,
            mantenimiento,
        )
        aud.id_registro = str(id_atm)
        aud.confirmar(
            conn,
            cambios={
                "anterior": actual,
                "nuevo": datos.estado,
                "motivo": datos.motivo,
            },
        )
        return _terminal(repo.obtener(conn, id_atm) or {})


def historial_estados(
    conn: Connection, seguridad: Connection, usuario: Usuario, id_atm: int
) -> list[HistorialEstado]:
    _con_alcance(usuario, repo.obtener(conn, id_atm))
    return historial.listar(seguridad, id_atm)


def transacciones(
    conn: Connection,
    usuario: Usuario,
    id_atm: int,
    desde: date | None,
    hasta: date | None,
    tipo: str | None,
    estado: str | None,
    page: int,
    page_size: int,
) -> PageTransaccionTerminal:
    _con_alcance(usuario, repo.obtener(conn, id_atm))
    return transacciones_personal.listar(
        conn, id_atm, desde, hasta, tipo, estado, page, page_size
    )


def listar_gavetas(conn: Connection, usuario: Usuario, id_atm: int) -> list[Gaveta]:
    terminal = _con_alcance(usuario, repo.obtener(conn, id_atm))
    umbral = _umbral_pct(conn, terminal["id_agencia"])
    return [_gaveta(f, umbral) for f in repo.gavetas(conn, id_atm)]


def _umbral_pct(conn: Connection, agencia: str | None) -> int | None:
    """Porcentaje mínimo vigente; sin parámetro (migración pendiente) no hay alerta."""
    try:
        valor = parametros.valor(
            conn, CLAVE_MINIMO_GAVETA, ahora_ecuador().date(), agencia
        )
    except HTTPException as error:
        if error.status_code not in (404, 422):
            raise
        return None
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else None


def _gaveta(fila: dict[str, Any], umbral: int | None = None) -> Gaveta:
    valor = fila.get("valor")
    minimo = None if umbral is None else -(-fila["capacidad"] * umbral // 100)
    return Gaveta(
        id_gaveta=fila["id_gaveta"],
        numero_gaveta=fila["numero_gaveta"],
        id_denominacion=fila["id_denominacion"],
        valor=float(valor) if valor is not None else None,
        capacidad=fila["capacidad"],
        cantidad_actual=fila["cantidad_actual"],
        monto=float(valor) * fila["cantidad_actual"] if valor is not None else None,
        estado=fila["estado"],
        minimo_piezas=minimo,
        efectivo_bajo=minimo is not None
        and fila["estado"] == "A"
        and fila["cantidad_actual"] <= minimo,
    )


def configurar_gaveta(
    conn: Connection,
    usuario: Usuario,
    id_atm: int,
    numero: int,
    datos: GavetaConfig,
    ip: str,
) -> list[Gaveta]:
    with auditar(EVENTO, TABLA, usuario, ip, f"gaveta atm={id_atm} n={numero}") as aud:  # noqa: SIM117
        with conn.begin():
            _con_alcance(usuario, repo.obtener(conn, id_atm, bloquear=True))
            billete = repo.denominacion(conn, datos.id_denominacion)
            if (
                billete is None
                or billete["estado"] != "A"
                or billete["tipo_pieza"] != "Billete"
            ):
                raise problema(
                    422,
                    "DENOMINACION_NO_VALIDA",
                    "La denominación no existe, no está activa o no es un billete.",
                )
            existente = repo.gaveta(conn, id_atm, numero)
            config = {
                "denominacion": datos.id_denominacion,
                "capacidad": datos.capacidad,
                "estado": datos.estado,
            }
            if existente is None:
                repo.insertar_gaveta(conn, id_atm, numero, config)
            else:
                if existente["cantidad_actual"] > 0 and (
                    existente["id_denominacion"] != datos.id_denominacion
                ):
                    raise problema(
                        409,
                        "GAVETA_CON_EFECTIVO",
                        "Descargue la gaveta antes de cambiar su denominación.",
                    )
                if datos.capacidad < existente["cantidad_actual"]:
                    raise problema(
                        422,
                        "CAPACIDAD_MENOR_AL_EFECTIVO",
                        "La capacidad no puede ser menor que las piezas actuales.",
                    )
                repo.actualizar_gaveta(conn, existente["id_gaveta"], config)
            aud.id_registro = str(id_atm)
            aud.confirmar(conn, cambios={"gaveta": numero, "estado": datos.estado})
            return [_gaveta(f) for f in repo.gavetas(conn, id_atm)]
