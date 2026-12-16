"""E10-03: abastecimiento y descarga de gavetas con doble custodia.

Quien registra la solicitud no puede confirmarla. Al confirmar, en UNA transacción:
bóveda (inventario por denominación) + gavetas + movimientos + asiento `DOT_ATM`/`DEV_ATM`.
Si la plantilla contable falta o falla, no se mueve nada.
"""

import json
from decimal import Decimal
from typing import Literal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_agencia_autorizada
from app.modules.atm import efectivo_repository as repo
from app.modules.atm import retiros_repository as gavetas_repo
from app.modules.atm import terminales_repository as terminales
from app.modules.atm.efectivo_schemas import (
    PiezasGaveta,
    RechazoSolicitud,
    SolicitudEfectivo,
    SolicitudEfectivoCreate,
    TipoEfectivo,
)
from app.modules.boveda import service as boveda
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.trazabilidad import _nombres
from app.modules.transacciones import nucleo

EVENTO = "ATM_EFECTIVO"
TABLA = "ATM.SolicitudEfectivoATM"
_PLANTILLA = {"Abastecimiento": "DOT_ATM", "Descarga": "DEV_ATM"}
_TIPO_BOVEDA: dict[str, Literal["AbastecimientoATM", "RemanenteATM"]] = {
    "Abastecimiento": "AbastecimientoATM",
    "Descarga": "RemanenteATM",
}


def _modelo(f: dict) -> SolicitudEfectivo:
    return SolicitudEfectivo.model_validate(
        {
            **f,
            "gavetas": [
                PiezasGaveta.model_validate(
                    {"numeroGaveta": g["numero_gaveta"], "cantidad": g["cantidad"]}
                )
                for g in f["gavetas"]
            ],
        }
    )


def _con_alcance(usuario: Usuario, fila: dict | None) -> dict:
    if fila is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    if fila["id_agencia"] is None:
        if "ADMIN" not in usuario.roles:
            raise problema(403, "SIN_ACCESO_AGENCIA", "No tiene acceso a esa agencia.")
    else:
        exigir_agencia_autorizada(usuario, fila["id_agencia"])
    return fila


def _no_retirado(terminal: dict) -> None:
    if terminal["estado"] == "R":
        raise problema(
            409, "TERMINAL_RETIRADO", "El terminal está retirado y no admite efectivo."
        )


def _piezas_por_denominacion(
    conn: Connection,
    id_atm: int,
    detalle: list[dict],
    tipo: TipoEfectivo,
    comprometidas: dict[int, int] | None = None,
) -> tuple[dict[int, int], list[tuple[int, int]]]:
    """Valida cada gaveta (activa, capacidad, piezas) y agrupa por denominación."""
    por_numero = {
        g["numero_gaveta"]: g for g in terminales.gavetas(conn, id_atm, bloquear=True)
    }
    piezas: dict[int, int] = {}
    por_gaveta: list[tuple[int, int]] = []
    for item in detalle:
        g = por_numero.get(item["numero_gaveta"])
        if g is None or g["estado"] != "A":
            raise problema(
                422, "GAVETA_NO_DISPONIBLE", "Una gaveta no existe o no está activa."
            )
        n = item["cantidad"]
        if tipo == "Abastecimiento" and g["cantidad_actual"] + n > g["capacidad"]:
            raise problema(
                422,
                "GAVETA_SIN_CAPACIDAD",
                "La cantidad supera la capacidad de la gaveta.",
            )
        libres = g["cantidad_actual"] - (comprometidas or {}).get(g["numero_gaveta"], 0)
        if tipo == "Descarga" and libres < n:
            raise problema(
                422,
                "GAVETA_SIN_PIEZAS",
                "La gaveta no tiene tantas piezas sin comprometer en descargas pendientes.",
            )
        piezas[g["id_denominacion"]] = piezas.get(g["id_denominacion"], 0) + n
        por_gaveta.append((g["id_gaveta"], n))
    return piezas, por_gaveta


def crear(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_atm: int,
    tipo: TipoEfectivo,
    datos: SolicitudEfectivoCreate,
    ip: str,
) -> SolicitudEfectivo:
    with auditar(EVENTO, TABLA, usuario, ip, f"solicitud {tipo} atm={id_atm}") as aud:  # noqa: SIM117
        with conn.begin():
            terminal = terminales.obtener(conn, id_atm, bloquear=True)
            if terminal is None:
                raise problema(404, "ATM_NO_ENCONTRADO", "El terminal no existe.")
            _no_retirado(terminal)
            if terminal["id_agencia"] is None:
                raise problema(
                    409, "ATM_SIN_AGENCIA", "El terminal no tiene agencia asignada."
                )
            exigir_agencia_autorizada(usuario, terminal["id_agencia"])
            detalle = [g.model_dump() for g in datos.gavetas]
            comprometidas = (
                repo.piezas_por_descargar(conn, id_atm) if tipo == "Descarga" else None
            )
            piezas, _ = _piezas_por_denominacion(
                conn, id_atm, detalle, tipo, comprometidas
            )
            valores: dict[int, Decimal] = {}
            for i in piezas:
                billete = terminales.denominacion(conn, i)
                if billete is None:
                    raise problema(
                        422, "DENOMINACION_NO_VALIDA", "La denominación no existe."
                    )
                valores[i] = Decimal(str(billete["valor"]))
            monto = sum((valores[i] * n for i, n in piezas.items()), Decimal(0))
            id_solicitud = repo.insertar(
                conn,
                {
                    "atm": id_atm,
                    "boveda": datos.id_boveda,
                    "tipo": tipo,
                    "detalle": json.dumps(detalle),
                    "monto": monto,
                    "obs": datos.observaciones,
                    "actor": actor,
                    "ahora": nucleo.reloj(conn),
                },
            )
            aud.id_registro = str(id_solicitud)
            aud.confirmar(conn, cambios={"tipo": tipo, "monto": str(monto)})
            return _modelo(repo.obtener(conn, id_solicitud) or {})


def confirmar(
    conn: Connection, usuario: Usuario, actor: int, id_solicitud: int, ip: str
) -> SolicitudEfectivo:
    with (
        auditar(
            EVENTO, TABLA, usuario, ip, f"confirmacion solicitud={id_solicitud}"
        ) as aud,
        conn.begin(),
    ):
        fila = _con_alcance(usuario, repo.obtener(conn, id_solicitud, bloquear=True))
        if fila["estado"] != "Pendiente":
            raise problema(
                409, "SOLICITUD_YA_RESUELTA", "La solicitud ya fue resuelta."
            )
        if fila["solicitado_por"] == actor:
            raise problema(
                409,
                "DOBLE_CUSTODIA_REQUERIDA",
                "La confirmación debe hacerla una persona distinta de quien solicitó.",
            )
        tipo: TipoEfectivo = fila["tipo"]
        terminal = terminales.obtener(conn, fila["id_atm"], bloquear=True)
        if terminal is None:
            raise problema(404, "ATM_NO_ENCONTRADO", "El terminal no existe.")
        _no_retirado(terminal)
        ahora = nucleo.reloj(conn)
        id_fecha = nucleo.fecha_contable(conn, ahora)
        piezas, por_gaveta = _piezas_por_denominacion(
            conn, fila["id_atm"], fila["gavetas"], tipo
        )
        id_mov, monto = boveda.movimiento_efectivo_atm(
            conn,
            fila["id_boveda"],
            _TIPO_BOVEDA[tipo],
            piezas,
            actor=actor,
            autorizador=fila["solicitado_por"],
            fecha_contable=id_fecha,
            observaciones=f"Solicitud ATM {id_solicitud}",
            agencia=fila["id_agencia"],
        )
        if monto != Decimal(str(fila["monto"])):
            raise problema(
                409,
                "MONTO_CAMBIO",
                "El monto cambió desde la solicitud; vuelva a solicitar.",
            )
        try:
            id_asiento = generar_asiento(
                conn,
                OperacionContable(
                    codigo_plantilla=_PLANTILLA[tipo],
                    clave_evento=f"ATM_EFECTIVO:{id_solicitud}",
                    id_agencia=fila["id_agencia"],
                    id_fecha_contable=id_fecha,
                    id_usuario=actor,
                    fecha_hora=ahora,
                    importes={"PRINCIPAL": monto},
                ),
            )
        except ErrorContable as error:
            raise problema(
                409,
                "CONTABILIZACION_RECHAZADA",
                "No se pudo contabilizar el movimiento.",
            ) from error
        boveda.vincular_asiento_movimiento(conn, id_mov, id_asiento)
        signo = 1 if tipo == "Abastecimiento" else -1
        for id_gaveta, cantidad in por_gaveta:
            gavetas_repo.mover_gaveta(
                conn,
                id_gaveta,
                signo * cantidad,
                gavetas_repo.MOV_ABASTECIMIENTO
                if tipo == "Abastecimiento"
                else gavetas_repo.MOV_DESCARGA,
                id_fecha,
                id_movimiento_boveda=id_mov,
                registrado_por=fila["solicitado_por"],
                autorizado_por=actor,
                es_remanente=False if tipo == "Descarga" else None,
            )
        repo.vincular_asiento_gavetas(conn, id_mov, id_asiento)
        repo.resolver(
            conn,
            id_solicitud,
            "Confirmada",
            actor,
            ahora,
            None,
            id_mov,
            id_asiento,
        )
        aud.id_registro = str(id_solicitud)
        aud.confirmar(conn, cambios={"tipo": tipo, "idAsientoContable": id_asiento})
        return _modelo(repo.obtener(conn, id_solicitud) or {})


def rechazar(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_solicitud: int,
    datos: RechazoSolicitud,
    ip: str,
) -> SolicitudEfectivo:
    with (
        auditar(EVENTO, TABLA, usuario, ip, f"rechazo solicitud={id_solicitud}") as aud,
        conn.begin(),
    ):
        fila = _con_alcance(usuario, repo.obtener(conn, id_solicitud, bloquear=True))
        if fila["estado"] != "Pendiente":
            raise problema(
                409, "SOLICITUD_YA_RESUELTA", "La solicitud ya fue resuelta."
            )
        repo.resolver(
            conn,
            id_solicitud,
            "Rechazada",
            actor,
            nucleo.reloj(conn),
            datos.motivo,
            None,
            None,
        )
        aud.id_registro = str(id_solicitud)
        aud.confirmar(conn, cambios={"estado": "Rechazada"})
        return _modelo(repo.obtener(conn, id_solicitud) or {})


def listar(
    conn: Connection,
    seg: Connection,
    usuario: Usuario,
    id_atm: int | None,
    estado: str | None,
) -> list[SolicitudEfectivo]:
    global_ = "ADMIN" in usuario.roles and not (
        {"CAJERO", "ASESOR"} & set(usuario.roles)
    )
    agencias = None if global_ else list(usuario.agencias_permitidas())
    filas = repo.listar(conn, agencias, id_atm, estado)
    ids = {f[k] for f in filas for k in ("solicitado_por", "resuelto_por") if f[k]}
    nombres = _nombres(seg, ids)
    return [
        _modelo(
            {
                **f,
                "solicitado_por_nombre": nombres.get(f["solicitado_por"]),
                "resuelto_por_nombre": nombres.get(f["resuelto_por"]),
            }
        )
        for f in filas
    ]
